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


class TradeDirection(StrEnum):
    """ADR 0003: imports and exports share one model."""

    EXPORT = "export"
    IMPORT = "import"
