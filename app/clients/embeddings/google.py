"""Gemini embeddings (google-genai 3.6.1), model `gemini-embedding-2` (ADR 0014).

Verified 2026-12-01 against https://aistudio.google.com/docs/embeddings:
- Multilingual (100+ languages), 8,192 input tokens, output 128-3072 dims (768 recommended);
  truncated dimensions are normalised by the service.
- `task_type` is NOT supported on `gemini-embedding-2`; the task goes in the text:
  queries `task: search result | query: {text}`, documents `title: {title|none} | text: {text}`.
- Several strings in one `contents` list are aggregated into ONE embedding; each input must be
  its own `Content` to get one embedding per input.
"""

from __future__ import annotations

from collections.abc import Sequence

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from app.clients.embeddings.base import EmbeddingDocument, EmbeddingError

MAX_BATCH = 100


def document_text(doc: EmbeddingDocument) -> str:
    return f"title: {doc.title or 'none'} | text: {doc.text}"


def query_text(text: str) -> str:
    return f"task: search result | query: {text}"


class GoogleEmbeddings:
    def __init__(self, client: genai.Client, *, model: str, dimensions: int) -> None:
        self._client = client
        self._model = model
        self._dimensions = dimensions

    @classmethod
    def from_api_key(cls, api_key: str, *, model: str, dimensions: int) -> GoogleEmbeddings:
        return cls(genai.Client(api_key=api_key), model=model, dimensions=dimensions)

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def _embed(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for start in range(0, len(texts), MAX_BATCH):
            batch = texts[start : start + MAX_BATCH]
            try:
                response = await self._client.aio.models.embed_content(
                    model=self._model,
                    contents=[types.Content(parts=[types.Part(text=t)]) for t in batch],
                    config=types.EmbedContentConfig(output_dimensionality=self._dimensions),
                )
            except genai_errors.APIError as exc:
                raise EmbeddingError(f"{exc.code} {type(exc).__name__}") from exc
            embeddings = response.embeddings or []
            if len(embeddings) != len(batch):
                raise EmbeddingError(f"expected {len(batch)} embeddings, got {len(embeddings)}")
            for e in embeddings:
                values = list(e.values or [])
                if len(values) != self._dimensions:
                    raise EmbeddingError(f"expected {self._dimensions} dims, got {len(values)}")
                out.append(values)
        return out

    async def embed_documents(self, docs: Sequence[EmbeddingDocument]) -> list[list[float]]:
        return await self._embed([document_text(d) for d in docs])

    async def embed_query(self, text: str) -> list[float]:
        return (await self._embed([query_text(text)]))[0]

    async def close(self) -> None:
        await self._client.aio.aclose()
