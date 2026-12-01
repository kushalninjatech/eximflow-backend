"""TypeSafe AI "Jev" adapter: typed decisions with a confidence per answer.

Verified on 2026-12-01 against https://docs.typesafe.ai/introduction/quickstart.md and
https://docs.typesafe.ai/confidence.md:

- `POST {base}/systemone`, `Authorization: Bearer <key>`, JSON body
  `{"state": <input>, "model": "jev-latest", "questions": {<key>: {type, instructions, criteria}}}`.
- `type`: `choice` (criteria = {label: description}), `score`, `noul` (yes/no, answers a 0..1 value),
  `box` (experimental; not used).
- Response: `{"model": "jev-1.x", "answers": {<key>: {"type", "choice", "confidence",
  "probabilities"} | {"type", "noul"}}, "usage": {"input_tokens", "output_tokens"}}`.

Jev answers questions, it does not write free text, so only output models made of `Literal`/`StrEnum`
fields (→ `choice`), `bool` fields (→ `noul`) and an optional `confidence: float` (filled with the
lowest choice confidence) can be routed here. Other fields must have defaults; otherwise the adapter
raises `ProviderRejectedError` and the router falls back to the next model.

Jev's `confidence` is a concentration measure of its probability distribution (docs), not a
calibration against observed accuracy; we still calibrate it ourselves (`app/ai/confidence.py`).

TODO(verify): Jev's error body format, rate-limit headers and request-id header are not documented
publicly; we map HTTP status codes only and read `x-request-id` if present.
TODO(verify): Jev pricing is not public; its cost entry in tasks.yaml is marked unverified.
"""

from __future__ import annotations

import enum
import json
import time
import typing
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import httpx
from pydantic import BaseModel
from pydantic.fields import FieldInfo

from app.clients.llm.base import (
    BatchItem,
    BatchPoll,
    BatchSubmission,
    ImagePart,
    LLMRequest,
    LLMUsage,
    ProviderName,
    ProviderRejectedError,
    ProviderUnavailableError,
    StreamEvent,
    StructuredResponse,
    ToolSpec,
    TurnEvent,
    parse_output,
    unsupported_batch,
    unsupported_turn,
)

CONFIDENCE_FIELD = "confidence"


class JevProvider:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    @classmethod
    def from_api_key(cls, api_key: str, base_url: str) -> JevProvider:
        return cls(
            httpx.AsyncClient(
                base_url=base_url.rstrip("/") + "/",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=30,
            )
        )

    @property
    def name(self) -> str:
        return ProviderName.JEV.value

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, output_type: type[T]
    ) -> StructuredResponse[T]:
        questions = jev_questions(output_type, request)
        if any(isinstance(p, ImagePart) for m in request.messages for p in m.parts):
            raise ProviderRejectedError(self.name, request.model, "images are not routed to Jev")
        state = "\n\n".join(m.text for m in request.messages if m.role == "user")
        body = {"state": state, "model": request.model, "questions": questions}
        started = time.perf_counter()
        try:
            resp = await self._client.post("systemone", json=body, timeout=request.timeout_s)
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(self.name, request.model, type(exc).__name__) from exc
        request_id = resp.headers.get("x-request-id")
        if resp.status_code >= 500 or resp.status_code in (408, 429):
            raise ProviderUnavailableError(
                self.name, request.model, f"HTTP {resp.status_code}", request_id=request_id
            )
        if resp.status_code >= 400:
            raise ProviderRejectedError(
                self.name, request.model, f"HTTP {resp.status_code}", request_id=request_id
            )
        latency_ms = int((time.perf_counter() - started) * 1000)
        try:
            payload = resp.json()
            answers = payload["answers"]
            usage_raw = payload.get("usage") or {}
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderRejectedError(
                self.name, request.model, "malformed response", request_id=request_id
            ) from exc
        usage = LLMUsage(
            input_tokens=int(usage_raw.get("input_tokens", 0)),
            output_tokens=int(usage_raw.get("output_tokens", 0)),
        )
        raw = json.dumps(answers_to_output(output_type, answers))
        parsed, error = parse_output(raw, output_type)
        return StructuredResponse(
            model=str(payload.get("model", request.model)),
            provider=self.name,
            raw_text=raw,
            parsed=parsed,
            validation_error=error,
            usage=usage,
            latency_ms=latency_ms,
            request_id=request_id,
        )

    async def stream_text(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
        raise ProviderRejectedError(self.name, request.model, "Jev does not stream chat text")
        yield  # pragma: no cover - makes this an async generator

    def stream_turn(
        self, request: LLMRequest, tools: Sequence[ToolSpec], *, tools_enabled: bool
    ) -> AsyncIterator[TurnEvent]:
        # TODO(verify): tool use on this provider for Purser (ADR 0058); Claude only for now.
        return unsupported_turn(self.name, request.model)

    async def submit_batch(
        self, items: Sequence[BatchItem], output_type: type[BaseModel]
    ) -> BatchSubmission:
        # Jev publishes no batch API; batch tasks never route here (no `batch_price_factor`).
        raise unsupported_batch(self.name, items[0].request.model if items else "")

    async def collect_batch[T: BaseModel](
        self, batch_id: str, model: str, output_type: type[T]
    ) -> BatchPoll[T]:
        raise unsupported_batch(self.name, model)

    async def close(self) -> None:
        await self._client.aclose()


def _labels(annotation: Any) -> list[str] | None:
    origin = typing.get_origin(annotation)
    if origin is typing.Literal:
        args = typing.get_args(annotation)
        if all(isinstance(a, str) for a in args):
            return [str(a) for a in args]
    if isinstance(annotation, type) and issubclass(annotation, enum.StrEnum):
        return [m.value for m in annotation]
    return None


def _is_bool(annotation: Any) -> bool:
    return annotation is bool


def _field_question(name: str, field: FieldInfo, instructions: str) -> dict[str, Any] | None:
    text = f"{instructions}\n\n{field.description or name}".strip()
    labels = _labels(field.annotation)
    if labels is not None:
        extra = field.json_schema_extra if isinstance(field.json_schema_extra, Mapping) else {}
        given = extra.get("jev_criteria")
        criteria = dict(given) if isinstance(given, Mapping) else {}
        return {
            "type": "choice",
            "instructions": text,
            "criteria": {label: str(criteria.get(label, label)) for label in labels},
        }
    if _is_bool(field.annotation):
        return {"type": "noul", "instructions": text}
    return None


def jev_questions(output_type: type[BaseModel], request: LLMRequest) -> dict[str, Any]:
    """One Jev question per decision field. Raises when the model has fields Jev can't answer."""
    questions: dict[str, Any] = {}
    for name, field in output_type.model_fields.items():
        if name == CONFIDENCE_FIELD:
            continue
        question = _field_question(name, field, request.system)
        if question is not None:
            questions[name] = question
        elif field.is_required():
            raise ProviderRejectedError(
                ProviderName.JEV.value, request.model, f"field {name!r} is not a Jev decision"
            )
    if not questions:
        raise ProviderRejectedError(ProviderName.JEV.value, request.model, "no decision fields")
    return questions


def answers_to_output(output_type: type[BaseModel], answers: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    confidences: list[float] = []
    for name, answer in answers.items():
        if not isinstance(answer, Mapping):
            continue
        kind = answer.get("type")
        if kind == "choice":
            out[name] = answer.get("choice")
            if isinstance(answer.get("confidence"), int | float):
                confidences.append(float(answer["confidence"]))
        elif kind == "noul" and isinstance(answer.get("noul"), int | float):
            p_yes = float(answer["noul"])
            out[name] = p_yes >= 0.5
            confidences.append(abs(p_yes - 0.5) * 2)
    if CONFIDENCE_FIELD in output_type.model_fields and confidences:
        out[CONFIDENCE_FIELD] = min(confidences)
    return out
