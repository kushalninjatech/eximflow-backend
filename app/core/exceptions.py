"""Domain exceptions + client-safe error rendering as RFC 9457 problem+json.

Turn any failure into a structured, client-safe payload carrying a trace id — never leak internals.
`context` goes to the logs only; `details` goes to the client and must be safe to show.
"""

from __future__ import annotations

from typing import Any, TypedDict

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.constants import ErrorClass
from app.core.logging import get_logger

log = get_logger("errors")

PROBLEM_BASE = "https://eximflow.online/problems/"
PROBLEM_MEDIA_TYPE = "application/problem+json"

_TITLES: dict[ErrorClass, str] = {
    ErrorClass.UNKNOWN: "Something went wrong",
    ErrorClass.BAD_REQUEST: "The request is not valid",
    ErrorClass.VALIDATION: "Some fields need attention",
    ErrorClass.NOT_FOUND: "Not found",
    ErrorClass.UNAUTHORIZED: "Sign in required",
    ErrorClass.PERMISSION: "You don't have permission to do that",
    ErrorClass.CONFLICT: "Conflict",
    ErrorClass.PRECONDITION_FAILED: "The record changed since you loaded it",
    ErrorClass.PRECONDITION_REQUIRED: "Reload the record before changing it",
    ErrorClass.PAYLOAD_TOO_LARGE: "The file is too large",
    ErrorClass.UNSUPPORTED_MEDIA_TYPE: "This kind of file isn't supported",
    ErrorClass.FILE_REJECTED: "The file was rejected",
    ErrorClass.UNAVAILABLE: "A connected service isn't responding",
    ErrorClass.RATE_LIMITED: "Too many requests",
    ErrorClass.HTTP: "Request failed",
}


class FieldError(TypedDict):
    """One field a business rule refused, shaped like a request-validation error (ADR 0119):
    `loc` from the request root (`["body", "tax_ids", 0, "value"]`), display copy in `msg`, a
    stable `type` code."""

    loc: list[str | int]
    msg: str
    type: str


class AppError(Exception):
    """Base application error. Carries a client-safe message + a machine class."""

    http_status: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_class: ErrorClass = ErrorClass.UNKNOWN

    def __init__(
        self,
        message: str = "",
        *,
        context: dict[str, Any] | None = None,
        details: dict[str, Any] | None = None,
        errors: list[FieldError] | None = None,
    ) -> None:
        super().__init__(message or self.__class__.__name__)
        self.message = message or "Something went wrong."
        self.context = context or {}
        self.details = details
        # Rendered as the problem's top-level `errors`, like request validation (422).
        self.field_errors = errors

    @property
    def safe_message(self) -> str:
        """The message that may be shown to the client. Override when `message` can carry raw
        upstream text."""
        return self.message


class BadRequestError(AppError):
    http_status = status.HTTP_400_BAD_REQUEST
    error_class = ErrorClass.BAD_REQUEST


class NotFoundError(AppError):
    http_status = status.HTTP_404_NOT_FOUND
    error_class = ErrorClass.NOT_FOUND


class UnprocessableError(AppError):
    """Well-formed input that breaks a business rule (a FOB price with freight, a supplier that
    isn't one). `details` carries a stable `code`."""

    http_status = status.HTTP_422_UNPROCESSABLE_CONTENT
    error_class = ErrorClass.VALIDATION


class UnauthorizedError(AppError):
    """Not authenticated (missing/invalid/expired token)."""

    http_status = status.HTTP_401_UNAUTHORIZED
    error_class = ErrorClass.UNAUTHORIZED


class PermissionDeniedError(AppError):
    http_status = status.HTTP_403_FORBIDDEN
    error_class = ErrorClass.PERMISSION


class JurisdictionRestrictedError(PermissionDeniedError):
    """The workspace's jurisdiction is one EximFlow can't serve (ADR 0120): sign-up screening
    refused it. `details.code` is `jurisdiction_restricted` with the matched jurisdiction and the
    dated list it was checked against."""

    def __init__(self, message: str, *, jurisdiction: str, list_version: str) -> None:
        super().__init__(
            message,
            context={"jurisdiction": jurisdiction},
            details={
                "code": "jurisdiction_restricted",
                "jurisdiction": jurisdiction,
                "list_version": list_version,
            },
        )
        self.jurisdiction = jurisdiction


class ConflictError(AppError):
    http_status = status.HTTP_409_CONFLICT
    error_class = ErrorClass.CONFLICT


class AIFeatureDisabledError(ConflictError):
    """The AI feature this request needs is turned off (ADR 0080). `details.code` is
    `ai_feature_disabled`, with the feature key and the reason it is off."""

    def __init__(self, feature: str, reason: str, message: str) -> None:
        super().__init__(
            message,
            context={"feature": feature, "reason": reason},
            details={"code": "ai_feature_disabled", "feature": feature, "reason": reason},
        )
        self.feature = feature
        self.reason = reason


class ScreeningUnresolvedError(ConflictError):
    """A party of the record has a possible sanctions or denied-party match nobody has decided
    (ADR 0235). `details.code` is `screening_unresolved`, with the parties and their matches."""

    def __init__(self, message: str, *, parties: list[dict[str, Any]]) -> None:
        super().__init__(
            message,
            context={"parties": [str(p.get("party_id")) for p in parties]},
            details={"code": "screening_unresolved", "parties": parties},
        )


class PreconditionFailedError(AppError):
    """`If-Match` did not match the current version (optimistic concurrency)."""

    http_status = status.HTTP_412_PRECONDITION_FAILED
    error_class = ErrorClass.PRECONDITION_FAILED


class PreconditionRequiredError(AppError):
    """A write to a versioned resource came without `If-Match`."""

    http_status = status.HTTP_428_PRECONDITION_REQUIRED
    error_class = ErrorClass.PRECONDITION_REQUIRED


class ValidationFailedError(AppError):
    """Input that passed schema validation but not a business rule (a date that isn't a date)."""

    http_status = status.HTTP_422_UNPROCESSABLE_CONTENT
    error_class = ErrorClass.VALIDATION


class PayloadTooLargeError(AppError):
    http_status = status.HTTP_413_CONTENT_TOO_LARGE
    error_class = ErrorClass.PAYLOAD_TOO_LARGE


class UnsupportedMediaTypeError(AppError):
    http_status = status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
    error_class = ErrorClass.UNSUPPORTED_MEDIA_TYPE


class FileRejectedError(AppError):
    """The virus scan (or another safety check) refused the file."""

    http_status = status.HTTP_422_UNPROCESSABLE_CONTENT
    error_class = ErrorClass.FILE_REJECTED


class UpstreamUnavailableError(AppError):
    """A third-party service we depend on for this request didn't answer. Safe to retry."""

    http_status = status.HTTP_503_SERVICE_UNAVAILABLE
    error_class = ErrorClass.UNAVAILABLE


class TooManyRequestsError(AppError):
    """A request limit was reached (ADR 0066). `retry_after_s` becomes the Retry-After header."""

    http_status = status.HTTP_429_TOO_MANY_REQUESTS
    error_class = ErrorClass.RATE_LIMITED

    def __init__(self, message: str = "", *, retry_after_s: int, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.retry_after_s = max(1, retry_after_s)


class ConfigError(AppError):
    """Misconfiguration found at boot (unknown provider, fake adapter in production)."""


def _trace_id(request: Request) -> str | None:
    rid = getattr(request.state, "request_id", None)
    return rid if isinstance(rid, str) else None


def problem(
    error_class: ErrorClass,
    http_status: int,
    detail: str | None,
    request: Request,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": PROBLEM_BASE + error_class.value,
        "title": _TITLES[error_class],
        "status": http_status,
        "instance": request.url.path,
    }
    if detail:
        body["detail"] = detail
    trace_id = _trace_id(request)
    if trace_id:
        body["traceId"] = trace_id
    if extra:
        body.update(extra)
    _localize_problem(body, error_class)  # --- #338 languages
    return JSONResponse(body, status_code=http_status, media_type=PROBLEM_MEDIA_TYPE)


async def app_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    log.warning(
        "app_error",
        trace_id=_trace_id(request),
        error_class=exc.error_class.value,
        error_message=exc.message,
        **exc.context,
    )
    if (undeclared := _check_problem_code(request, exc)) is not None:  # --- #972 problem codes
        return undeclared
    extra: dict[str, Any] = {}
    if exc.details:
        extra["details"] = exc.details
    if exc.field_errors:
        extra["errors"] = exc.field_errors
    response = problem(exc.error_class, exc.http_status, exc.safe_message, request, extra or None)
    if isinstance(exc, TooManyRequestsError):
        response.headers["retry-after"] = str(exc.retry_after_s)
    return response


async def validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    errors = [
        {"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
        for e in exc.errors()
    ]
    return problem(
        ErrorClass.VALIDATION,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        None,
        request,
        {"errors": errors},
    )


async def http_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    error_class = ErrorClass.NOT_FOUND if exc.status_code == 404 else ErrorClass.HTTP
    return problem(error_class, exc.status_code, str(exc.detail), request)


FOREIGN_KEY_VIOLATION = "23503"


async def integrity_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """A constraint the service didn't pre-check (usually a race): 409, never a 500."""
    assert isinstance(exc, IntegrityError)
    cause = getattr(exc.orig, "__cause__", None)
    constraint = getattr(cause, "constraint_name", None)
    log.warning("integrity_error", trace_id=_trace_id(request), constraint=constraint)
    if getattr(cause, "sqlstate", None) == FOREIGN_KEY_VIOLATION:
        # A link to a record that doesn't exist in this workspace (ADR 0040), or a delete of a
        # record other records still point at.
        return problem(
            ErrorClass.VALIDATION,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "This links to a record that doesn't exist in your workspace, or a record that other "
            "records still depend on.",
            request,
            {"details": {"code": "linked_record", "constraint": constraint}},
        )
    return problem(
        ErrorClass.CONFLICT,
        status.HTTP_409_CONFLICT,
        "This conflicts with an existing record. Reload and try again.",
        request,
    )


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    trace_id = _trace_id(request)
    log.error("unhandled_error", trace_id=trace_id, exc_info=exc)
    # Never leak internals to the client.
    response = problem(
        ErrorClass.UNKNOWN, status.HTTP_500_INTERNAL_SERVER_ERROR, "Internal server error.", request
    )
    # Starlette sends this from its outermost middleware, outside RequestContextMiddleware.
    if trace_id:
        response.headers["x-request-id"] = trace_id
    return response


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_error_handler)
    app.add_exception_handler(IntegrityError, integrity_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)
    # --- #89 ClamAV scanner (ADR 0431)
    app.add_exception_handler(ScannerUnavailableError, scanner_unavailable_handler)


# --- #89 ClamAV scanner (ADR 0431)
from app.clients.scanning.base import ScannerUnavailableError  # noqa: E402

SCANNER_UNAVAILABLE = "scanner_unavailable"


async def scanner_unavailable_handler(request: Request, exc: Exception) -> JSONResponse:
    """The virus scanner gave no verdict (unreachable, timed out, or an error): the upload was
    refused, never stored unscanned (fail closed). 503 with `details.code` `scanner_unavailable`;
    the scanner's own message goes to the logs only. Safe to retry."""
    assert isinstance(exc, ScannerUnavailableError)
    log.warning("scanner_unavailable", trace_id=_trace_id(request), reason=str(exc))
    return problem(
        ErrorClass.UNAVAILABLE,
        status.HTTP_503_SERVICE_UNAVAILABLE,
        "Files can't be checked for viruses right now, so this file wasn't saved. "
        "Try again in a few minutes.",
        request,
        {"details": {"code": SCANNER_UNAVAILABLE}},
    )


# --- #338 languages (ADR 0419)
from app.core.localization import (  # noqa: E402
    DEFAULT_LANGUAGE,
    LocalizedGroup,
    current_language,
)

# The problem titles as a copy group, so a catalog can translate them (keys: the `type` slugs).
PROBLEM_TITLES: LocalizedGroup[str] = LocalizedGroup(
    "PROBLEM_TITLES", {error_class.value: title for error_class, title in _TITLES.items()}
)


def _localize_problem(body: dict[str, Any], error_class: ErrorClass) -> None:
    """A problem answered in another language than English carries its translated title and
    `lang`; English problems stay byte-identical. `type`, `status` and every `code` never
    change: clients key on codes, never on text."""
    language = current_language()
    if language == DEFAULT_LANGUAGE:
        return
    body["title"] = PROBLEM_TITLES[error_class.value]
    body["lang"] = language


# --- end #338


# --- #972 problem codes (x-problem-codes)
from app.core.config import get_settings  # noqa: E402
from app.core.constants import AppEnv  # noqa: E402
from app.core.problem_codes import GLOBAL_CODES, declared  # noqa: E402

PROBLEM_CODE_UNDECLARED = "problem_code_undeclared"
# The English problem titles by error class, for the OpenAPI examples (`app/api/openapi.py`).
PROBLEM_TITLES_EN: dict[ErrorClass, str] = _TITLES


def _check_problem_code(request: Request, exc: AppError) -> JSONResponse | None:
    """A route that declares its problem codes (`problems(...)` in `openapi_extra`) raised a
    `(code, status)` it didn't declare: log it; under `APP_ENV=test` answer 500
    `problem_code_undeclared` so the route's tests fail until the declaration is fixed. Codeless
    problems, global codes and routes that haven't opted in pass through (None)."""
    code = (exc.details or {}).get("code")
    if not isinstance(code, str) or code in GLOBAL_CODES:
        return None
    route = request.scope.get("route")
    allowed = declared(getattr(route, "openapi_extra", None))
    if allowed is None or (code, exc.http_status) in allowed:
        return None
    operation_id = getattr(route, "operation_id", None) or getattr(route, "name", None)
    log.error(
        PROBLEM_CODE_UNDECLARED,
        trace_id=_trace_id(request),
        operation_id=operation_id,
        code=code,
        status=exc.http_status,
    )
    if get_settings().app_env is not AppEnv.TEST:
        return None
    return problem(
        ErrorClass.UNKNOWN,
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        "This route raised a problem code it does not declare.",
        request,
        {
            "details": {
                "code": PROBLEM_CODE_UNDECLARED,
                "operation_id": operation_id,
                "undeclared": {"code": code, "status": exc.http_status},
            }
        },
    )


# --- end #972
