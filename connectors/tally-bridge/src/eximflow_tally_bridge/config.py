"""Bridge settings: a small `key = value` file plus `EXIMFLOW_BRIDGE_*` environment variables.

The bridge key never sits in the settings file itself: it comes from `EXIMFLOW_BRIDGE_KEY` or from
the file named by `api_key_file` (keep that file readable by the service account only). The key is
held in a `Secret`, whose `repr` and `str` never show it.
"""

from __future__ import annotations

import os
import re
import socket
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

ENV_PREFIX = "EXIMFLOW_BRIDGE_"
KEY_ENV = "EXIMFLOW_BRIDGE_KEY"
CONFIG_ENV = "EXIMFLOW_BRIDGE_CONFIG"
ENCODINGS = ("utf-16", "utf-8")
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
# `eftb_<key id>.<secret>`: the shape EximFlow issues (shown once on the Tally integration page).
KEY_PATTERN = re.compile(r"^eftb_[A-Za-z0-9]{4,64}\.[A-Za-z0-9_-]{16,200}$")
_LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


class ConfigError(ValueError):
    """The settings can't be used; the message says which one and why (never a secret)."""


class Secret:
    """A string that is never printed: `repr`/`str` show `***`; `reveal()` returns it."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret('***')"

    __str__ = __repr__

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Secret) and other._value == self._value

    def __hash__(self) -> int:
        return hash(self._value)


def default_data_dir() -> Path:
    """`%PROGRAMDATA%\\EximFlow\\TallyBridge` on Windows, `~/.eximflow-tally-bridge` elsewhere."""
    program_data = os.environ.get("PROGRAMDATA")
    if program_data:
        return Path(program_data) / "EximFlow" / "TallyBridge"
    return Path.home() / ".eximflow-tally-bridge"


@dataclass(frozen=True)
class BridgeConfig:
    api_url: str
    api_key: Secret
    machine_name: str
    data_dir: Path
    tally_url: str = "http://127.0.0.1:9000"
    # TODO(verify): Tally's documentation doesn't state the request encoding. UTF-16 (little
    # endian, `charset=utf-16`) is what a working MIT-licensed integration sends; switch to utf-8
    # if a Tally installation answers with garbled names.
    tally_encoding: str = "utf-16"
    companies: tuple[str, ...] = ()
    # TODO(verify): how to read the running Tally Prime's release over XML; set it here meanwhile.
    tally_version: str | None = None
    poll_interval_s: float = 30.0
    max_backoff_s: float = 900.0
    http_timeout_s: float = 30.0
    tally_timeout_s: float = 60.0
    job_log_retention_days: int = 30
    lease_limit: int = 10
    log_level: str = "INFO"

    @property
    def job_log_path(self) -> Path:
        return self.data_dir / "joblog.sqlite3"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"


def read_settings_file(path: Path) -> dict[str, str]:
    """`key = value` lines; `#` starts a comment line; keys are case-insensitive."""
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"Can't read the settings file {path}: {exc.strerror}") from None
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        match = _LINE.match(line)
        if match is None:
            raise ConfigError(f"{path}, line {number}: expected `key = value`.")
        key, value = match.group(1).lower(), match.group(2)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def load_config(path: Path | None = None, env: Mapping[str, str] | None = None) -> BridgeConfig:
    """Settings file (if any) overridden by `EXIMFLOW_BRIDGE_<KEY>` environment variables."""
    env = os.environ if env is None else env
    if path is None and env.get(CONFIG_ENV):
        path = Path(env[CONFIG_ENV])
    values = read_settings_file(path) if path is not None else {}
    if "api_key" in values:
        raise ConfigError(
            "Don't put the bridge key in the settings file: set api_key_file to a file only the "
            f"service account can read, or the {KEY_ENV} environment variable."
        )
    for name, value in env.items():
        if name.startswith(ENV_PREFIX) and name not in (KEY_ENV, CONFIG_ENV):
            values[name[len(ENV_PREFIX) :].lower()] = value
    return build_config(values, key=_read_key(values, env, base=path.parent if path else None))


def _read_key(values: Mapping[str, str], env: Mapping[str, str], *, base: Path | None) -> Secret:
    token = env.get(KEY_ENV, "").strip()
    if not token and values.get("api_key_file"):
        key_path = Path(values["api_key_file"])
        if not key_path.is_absolute() and base is not None:
            key_path = base / key_path
        try:
            token = key_path.read_text(encoding="utf-8-sig").strip()
        except OSError as exc:
            raise ConfigError(f"Can't read the key file {key_path}: {exc.strerror}") from None
    if not token:
        raise ConfigError(f"No bridge key: set {KEY_ENV} or api_key_file.")
    if not KEY_PATTERN.fullmatch(token):
        raise ConfigError(
            "That doesn't look like an EximFlow bridge key (it starts with eftb_). Copy it again "
            "from Integrations → Tally in EximFlow."
        )
    return Secret(token)


def build_config(values: Mapping[str, str], *, key: Secret) -> BridgeConfig:
    api_url = values.get("api_url", "").strip().rstrip("/")
    if not api_url:
        raise ConfigError("api_url is required (for example https://app.eximflow.online).")
    _check_api_url(api_url)
    tally_url = values.get("tally_url", "http://127.0.0.1:9000").strip().rstrip("/")
    if urlsplit(tally_url).scheme not in ("http", "https") or not urlsplit(tally_url).hostname:
        raise ConfigError("tally_url must look like http://127.0.0.1:9000.")
    encoding = values.get("tally_encoding", "utf-16").strip().lower()
    if encoding not in ENCODINGS:
        raise ConfigError("tally_encoding must be utf-16 or utf-8.")
    companies = tuple(
        c.strip() for c in values.get("companies", "").split(";") if c.strip()
    )  # `;` because company names may contain commas
    data_dir = Path(values["data_dir"]) if values.get("data_dir") else default_data_dir()
    return BridgeConfig(
        api_url=api_url,
        api_key=key,
        machine_name=(values.get("machine_name") or socket.gethostname()).strip()[:100],
        data_dir=data_dir,
        tally_url=tally_url,
        tally_encoding=encoding,
        companies=companies,
        tally_version=(values.get("tally_version") or "").strip()[:64] or None,
        poll_interval_s=_number(values, "poll_interval_s", 30.0, low=5, high=3600),
        max_backoff_s=_number(values, "max_backoff_s", 900.0, low=10, high=86_400),
        http_timeout_s=_number(values, "http_timeout_s", 30.0, low=1, high=600),
        tally_timeout_s=_number(values, "tally_timeout_s", 60.0, low=1, high=3600),
        job_log_retention_days=int(_number(values, "job_log_retention_days", 30, low=1, high=3650)),
        lease_limit=int(_number(values, "lease_limit", 10, low=1, high=100)),
        log_level=values.get("log_level", "INFO").strip().upper() or "INFO",
    )


def _check_api_url(url: str) -> None:
    parts = urlsplit(url)
    if not parts.hostname:
        raise ConfigError(
            "api_url must be a full address, for example https://app.eximflow.online."
        )
    if parts.scheme == "https":
        return
    if parts.scheme == "http" and parts.hostname in LOCAL_HOSTS:
        return  # a developer's own machine
    raise ConfigError("api_url must start with https:// (the bridge key never travels in clear).")


def _number(
    values: Mapping[str, str], key: str, default: float, *, low: float, high: float
) -> float:
    raw = values.get(key)
    if raw is None or not raw.strip():
        return default
    try:
        number = float(raw)
    except ValueError:
        raise ConfigError(f"{key} must be a number.") from None
    if not low <= number <= high:
        raise ConfigError(f"{key} must be between {low:g} and {high:g}.")
    return number
