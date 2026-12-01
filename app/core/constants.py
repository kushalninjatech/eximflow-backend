"""Fixed value sets every layer shares. Lowest layer: imports nothing from the app."""

from __future__ import annotations

from enum import StrEnum


class AppEnv(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class ErrorClass(StrEnum):
    """Machine-readable error kind. Becomes the problem+json `type` slug."""

    UNKNOWN = "internal"
    VALIDATION = "validation"
    NOT_FOUND = "not-found"
    UNAUTHORIZED = "unauthenticated"
    PERMISSION = "forbidden"
    CONFLICT = "conflict"
    PRECONDITION_FAILED = "precondition-failed"
    HTTP = "http"


class ActorType(StrEnum):
    HUMAN = "human"
    AI = "ai"
    SYSTEM = "system"


class TaskQueueName(StrEnum):
    DEFAULT = "default"
    INGEST = "ingest"
    AI_FAST = "ai_fast"
    AI_HEAVY = "ai_heavy"
    INTEGRATIONS = "integrations"


class DependencyName(StrEnum):
    POSTGRES = "postgres"
    REDIS = "redis"
    VECTORS = "vectors"
    STORAGE = "storage"


class AIRunStatus(StrEnum):
    """Outcome of one `ModelRouter` run (`ai_runs.status`)."""

    RUNNING = "running"
    SUCCEEDED = "succeeded"
    # A person must look: every model failed validation, models disagreed, or output was refused.
    NEEDS_REVIEW = "needs_review"
    # Nothing was decided: providers down, rate limit or budget hit. Re-queue and run later.
    DEFERRED = "deferred"
    FAILED = "failed"


class LLMCallStatus(StrEnum):
    """Outcome of one provider call (`llm_calls.status`)."""

    OK = "ok"
    INVALID_OUTPUT = "invalid_output"
    UNAVAILABLE = "unavailable"
    REJECTED = "rejected"
    REFUSED = "refused"


class LLMCallPurpose(StrEnum):
    PRIMARY = "primary"
    VALIDATION_RETRY = "validation_retry"
    FALLBACK = "fallback"
    SECOND_OPINION = "second_opinion"
    CHAT = "chat"


class ModelTier(StrEnum):
    DECIDE = "decide"
    FAST = "fast"
    FRONTIER = "frontier"
