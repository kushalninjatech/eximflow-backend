"""`scripts/composio_smoke.py` (ADR 0108) without a Composio account: it prints the schemas, is a
dry run unless --send, sends through our own adapter, and --inspect runs read-only tools only."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.integration_constants import DEFAULT_COMPOSIO_TOOLKIT_VERSIONS
from scripts import composio_smoke as smoke


class FakeTool:
    version = "20261120_00"

    def __init__(self, slug: str) -> None:
        self.input_parameters = {"properties": {"slug": slug}}


class FakeSDK:
    """Stands in for `composio.Composio`: schemas, accounts and executions are recorded."""

    instances: ClassVar[list[FakeSDK]] = []

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.schemas: list[str] = []
        self.executed: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        self.tools = self
        self.connected_accounts = self
        FakeSDK.instances.append(self)

    def get_raw_composio_tool_by_slug(self, slug: str) -> FakeTool:
        self.schemas.append(slug)
        if slug == "GMAIL_FETCH_MESSAGE_BY_MESSAGE_ID":
            raise RuntimeError("schema service down")
        return FakeTool(slug)

    def get(self, account_id: str) -> Any:
        return type("Account", (), {"status": "ACTIVE", "toolkit": None})()

    def execute(self, slug: str, arguments: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        self.executed.append((slug, arguments, kwargs))
        data: dict[str, Any] = {"id": "gm-smoke"}
        if slug == "GMAIL_GET_ATTACHMENT":
            data = {"file": {"name": "a.pdf", "s3url": "https://s3.example/a.pdf?sig=secret"}}
        return {"data": data, "successful": True, "error": None}


@pytest.fixture
def sdk(monkeypatch: pytest.MonkeyPatch) -> type[FakeSDK]:
    import composio

    FakeSDK.instances = []
    monkeypatch.setattr(composio, "Composio", FakeSDK)
    settings = Settings(_env_file=None, composio_api_key=SecretStr("ak_test"))  # type: ignore[call-arg]
    monkeypatch.setattr(smoke, "get_settings", lambda: settings)
    return FakeSDK


async def test_without_a_key_it_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(smoke, "get_settings", lambda: Settings(_env_file=None))  # type: ignore[call-arg]
    assert await smoke.run(smoke.parse(["--schemas-only"])) == 2


async def test_schemas_for_every_tool_we_call_at_the_pinned_versions(
    sdk: type[FakeSDK], capsys: pytest.CaptureFixture[str]
) -> None:
    assert await smoke.run(smoke.parse(["--schemas-only"])) == 0
    [instance] = sdk.instances
    assert instance.kwargs["toolkit_versions"] == DEFAULT_COMPOSIO_TOOLKIT_VERSIONS
    assert instance.kwargs["allow_tracking"] is False
    assert instance.schemas == [s for p in smoke.SLUGS for s in smoke.SLUGS[p]]
    out = capsys.readouterr().out
    assert '"slug": "WHATSAPP_SEND_TEMPLATE_MESSAGE"' in out
    assert "could not read the schema: RuntimeError" in out
    assert instance.executed == []


async def test_a_dry_run_prints_the_payload_and_sends_nothing(
    sdk: type[FakeSDK], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.7 smoke")
    argv = ["--provider", "gmail", "--account", "ca_1", "--to", "me@example.com"]
    assert await smoke.run(smoke.parse([*argv, "--attach", str(pdf)])) == 0
    out = capsys.readouterr().out
    assert '"to": [\n    "me@example.com"\n  ]' in out
    assert "dry run: nothing staged or sent" in out
    assert sdk.instances[0].executed == []


async def test_send_goes_through_our_adapter_at_the_pinned_version(
    sdk: type[FakeSDK], capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["--provider", "outlook", "--account", "ca_1", "--to", "me@example.com", "--send"]
    assert await smoke.run(smoke.parse(argv)) == 0
    [(slug, arguments, kwargs)] = sdk.instances[0].executed
    assert slug == "OUTLOOK_SEND_EMAIL"
    assert arguments["to"] == "me@example.com"
    assert arguments["save_to_sent_items"] is True
    assert kwargs == {"connected_account_id": "ca_1", "version": "20261120_00"}
    assert "sent: provider=outlook" in capsys.readouterr().out


async def test_a_whatsapp_template_payload_carries_its_variables(
    sdk: type[FakeSDK], capsys: pytest.CaptureFixture[str]
) -> None:
    argv = [
        "--provider", "whatsapp", "--account", "ca_1", "--to", "+4915100000000",
        "--phone-number-id", "123", "--template", "shipment_booked", "--param", "EXP-0418",
    ]  # fmt: skip
    assert await smoke.run(smoke.parse(argv)) == 0
    assert '"template_parameters": [\n    "EXP-0418"\n  ]' in capsys.readouterr().out


async def test_inspect_shows_the_result_shape_of_read_only_tools_only(
    sdk: type[FakeSDK], capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["--account", "ca_1", "--inspect", "GMAIL_GET_ATTACHMENT", "--args", '{"a": 1}']
    assert await smoke.run(smoke.parse(argv)) == 0
    out = capsys.readouterr().out
    assert "<url https://s3.example/a.pdf>" in out
    assert "secret" not in out
    refused = ["--account", "ca_1", "--inspect", "GMAIL_SEND_EMAIL"]
    assert await smoke.run(smoke.parse(refused)) == 2
    assert [s for s, _, _ in sdk.instances[-1].executed] == []
