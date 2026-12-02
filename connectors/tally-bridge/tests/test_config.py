from __future__ import annotations

from pathlib import Path

import pytest

from bridge_support import TOKEN
from eximflow_tally_bridge.config import (
    ConfigError,
    Secret,
    build_config,
    load_config,
    read_settings_file,
)


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_settings_file_and_key_file(tmp_path: Path) -> None:
    write(tmp_path / "bridge.key", TOKEN + "\n")
    settings = write(
        tmp_path / "bridge.conf",
        "# EximFlow Tally bridge\n"
        "api_url = https://app.eximflow.example/\n"
        "api_key_file = bridge.key\n"
        "tally_url = http://127.0.0.1:9000\n"
        "companies = Meridian Exports Synthetic Pvt Ltd; Second Synthetic Co, Ltd\n"
        'machine_name = "ACCOUNTS-PC"\n'
        "poll_interval_s = 15\n",
    )
    config = load_config(settings, env={})
    assert config.api_url == "https://app.eximflow.example"
    assert config.api_key == Secret(TOKEN)
    assert config.companies == ("Meridian Exports Synthetic Pvt Ltd", "Second Synthetic Co, Ltd")
    assert config.machine_name == "ACCOUNTS-PC"
    assert config.poll_interval_s == 15
    assert config.tally_encoding == "utf-16"
    assert config.job_log_path.name == "joblog.sqlite3"


def test_environment_overrides_the_file(tmp_path: Path) -> None:
    settings = write(tmp_path / "bridge.conf", "api_url = https://a.example\nlease_limit = 5\n")
    env = {
        "EXIMFLOW_BRIDGE_KEY": TOKEN,
        "EXIMFLOW_BRIDGE_API_URL": "https://b.example",
        "EXIMFLOW_BRIDGE_TALLY_ENCODING": "UTF-8",
        "EXIMFLOW_BRIDGE_DATA_DIR": str(tmp_path / "data"),
    }
    config = load_config(settings, env=env)
    assert config.api_url == "https://b.example"
    assert config.tally_encoding == "utf-8"
    assert config.lease_limit == 5
    assert config.data_dir == tmp_path / "data"


def test_config_path_from_environment(tmp_path: Path) -> None:
    settings = write(tmp_path / "bridge.conf", "api_url = https://a.example\n")
    env = {"EXIMFLOW_BRIDGE_CONFIG": str(settings), "EXIMFLOW_BRIDGE_KEY": TOKEN}
    assert load_config(None, env=env).api_url == "https://a.example"


def test_the_key_is_never_shown() -> None:
    config = build_config({"api_url": "https://a.example"}, key=Secret(TOKEN))
    assert TOKEN not in repr(config)
    assert TOKEN not in str(config.api_key)
    assert config.api_key.reveal() == TOKEN


def test_a_key_in_the_settings_file_is_refused(tmp_path: Path) -> None:
    settings = write(tmp_path / "bridge.conf", f"api_url = https://a.example\napi_key = {TOKEN}\n")
    with pytest.raises(ConfigError, match="Don't put the bridge key") as err:
        load_config(settings, env={})
    assert TOKEN not in str(err.value)


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "No bridge key"),
        ({"EXIMFLOW_BRIDGE_KEY": "not-a-key"}, "doesn't look like"),
        ({"EXIMFLOW_BRIDGE_KEY": "eftb_short.x"}, "doesn't look like"),
    ],
)
def test_bad_or_missing_key(tmp_path: Path, env: dict[str, str], message: str) -> None:
    settings = write(tmp_path / "bridge.conf", "api_url = https://a.example\n")
    with pytest.raises(ConfigError, match=message):
        load_config(settings, env=env)


def test_missing_key_file(tmp_path: Path) -> None:
    settings = write(tmp_path / "bridge.conf", "api_url = https://a.example\napi_key_file = nope\n")
    with pytest.raises(ConfigError, match="Can't read the key file"):
        load_config(settings, env={})


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({}, "api_url is required"),
        ({"api_url": "http://app.eximflow.example"}, "must start with https"),
        ({"api_url": "ftp://x.example"}, "must start with https"),
        ({"api_url": "https://"}, "full address"),
        ({"api_url": "https://a.example", "tally_url": "localhost:9000"}, "tally_url"),
        ({"api_url": "https://a.example", "tally_encoding": "latin-1"}, "tally_encoding"),
        ({"api_url": "https://a.example", "poll_interval_s": "soon"}, "must be a number"),
        ({"api_url": "https://a.example", "poll_interval_s": "1"}, "between"),
        ({"api_url": "https://a.example", "lease_limit": "1000"}, "between"),
    ],
)
def test_invalid_settings(values: dict[str, str], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        build_config(values, key=Secret(TOKEN))


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
def test_plain_http_only_on_this_machine(host: str) -> None:
    config = build_config({"api_url": f"http://{host}:8000"}, key=Secret(TOKEN))
    assert config.api_url == f"http://{host}:8000"


def test_settings_file_syntax(tmp_path: Path) -> None:
    good = write(tmp_path / "a.conf", "; comment\n\nKEY_ONE = 'quoted value'\nkey_two=plain\n")
    assert read_settings_file(good) == {"key_one": "quoted value", "key_two": "plain"}
    bad = write(tmp_path / "b.conf", "this line has no equals sign\n")
    with pytest.raises(ConfigError, match="line 1"):
        read_settings_file(bad)
    with pytest.raises(ConfigError, match="Can't read the settings file"):
        read_settings_file(tmp_path / "missing.conf")


def test_default_data_dir_uses_programdata(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path))
    config = build_config({"api_url": "https://a.example"}, key=Secret(TOKEN))
    assert config.data_dir == tmp_path / "EximFlow" / "TallyBridge"
    monkeypatch.delenv("PROGRAMDATA")
    config = build_config({"api_url": "https://a.example"}, key=Secret(TOKEN))
    assert config.data_dir.name == ".eximflow-tally-bridge"
