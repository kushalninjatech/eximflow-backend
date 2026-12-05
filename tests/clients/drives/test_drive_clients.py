"""The drive port (ADR 0418): the in-memory drive's contract, the Google Drive adapter's tool calls
and result parsing over a scripted Composio, error mapping, toolkit pinning and the factory.
Hermetic: no network."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from pydantic import JsonValue

from app.clients.composio.base import (
    ComposioRejectedError,
    ComposioUnavailableError,
    ToolResult,
    toolkit_of,
)
from app.clients.composio.fake import FakeComposioClient
from app.clients.drives.base import (
    MAX_UPLOAD_BYTES,
    SUPPORTED_PROVIDERS,
    DriveClient,
    DriveFileTooLargeError,
    DriveProvider,
    DriveRejectedError,
    DriveUnavailableError,
)
from app.clients.drives.composio import (
    FOLDER_MIME,
    TOOLKIT,
    TOOLKIT_VERSION,
    ComposioGoogleDrive,
    DriveComposioClient,
    Tools,
    drive_toolkit_of,
    parse_listing,
    quote,
)
from app.clients.drives.factory import build_drive_clients, drive_toolkit_versions
from app.clients.drives.fake import FakeDrive, FakeDriveComposioClient
from app.core.config import AppEnv, Settings
from app.core.exceptions import ConfigError
from tests.clients.test_composio_sdk import Recorded, Transfer, real_sdk

ACCOUNT = "ca_drive"


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type,call-arg]


# ---------------------------------------------------------------- the port's contract (fake)


async def test_fake_drive_contract_find_create_upload_list_download() -> None:
    drive: DriveClient = FakeDrive()
    root = await drive.create_folder(ACCOUNT, None, "EximFlow")
    assert await drive.find_folder(ACCOUNT, None, "EximFlow") == root
    assert await drive.find_folder(ACCOUNT, None, "eximflow") is None  # exact names only
    year = await drive.create_folder(ACCOUNT, root, "2026")
    file_id = await drive.upload_file(
        ACCOUNT, year, name="CI-1-v1.pdf", mime="application/pdf", content=b"%PDF-1"
    )
    assert await drive.find_file(ACCOUNT, year, "CI-1-v1.pdf") == file_id
    assert await drive.find_file(ACCOUNT, root, "CI-1-v1.pdf") is None  # not in that folder
    # Uploading the same name again makes a second file: callers find before uploading.
    second = await drive.upload_file(
        ACCOUNT, year, name="CI-1-v1.pdf", mime="application/pdf", content=b"%PDF-1"
    )
    assert second != file_id
    top = await drive.list_folder(ACCOUNT, None)
    assert [(f.id, f.name) for f in top.folders] == [(root, "EximFlow")]
    assert top.files == []
    inside = await drive.list_folder(ACCOUNT, year)
    assert {f.name for f in inside.files} == {"CI-1-v1.pdf"}
    assert inside.files[0].size == 6
    assert inside.files[0].mime == "application/pdf"
    assert await drive.download_file(ACCOUNT, file_id, max_bytes=10) == b"%PDF-1"
    with pytest.raises(DriveFileTooLargeError):
        await drive.download_file(ACCOUNT, file_id, max_bytes=5)
    with pytest.raises(DriveRejectedError):
        await drive.download_file(ACCOUNT, "nope", max_bytes=10)
    with pytest.raises(DriveRejectedError):
        await drive.list_folder(ACCOUNT, "missing-folder")


async def test_fake_drive_pages_and_keeps_accounts_apart() -> None:
    drive = FakeDrive(page_size=2)
    for n in range(3):
        drive.add_file(ACCOUNT, f"f{n}.pdf", b"x")
    first = await drive.list_folder(ACCOUNT, None)
    assert len(first.files) == 2
    assert first.next_page_token == "2"
    second = await drive.list_folder(ACCOUNT, None, page_token=first.next_page_token)
    assert [f.name for f in second.files] == ["f2.pdf"]
    assert second.next_page_token is None
    assert (await drive.list_folder("ca_other", None)).files == []


async def test_fake_drive_scripted_failures() -> None:
    drive = FakeDrive()
    drive.fail("upload", DriveUnavailableError("down"))
    with pytest.raises(DriveUnavailableError):
        await drive.upload_file(ACCOUNT, "root", name="a.pdf", mime="application/pdf", content=b"x")
    assert drive.uploads == []
    # A lost answer: the file landed, the caller saw an error.
    drive.fail("after_upload", DriveUnavailableError("timeout"))
    with pytest.raises(DriveUnavailableError):
        await drive.upload_file(ACCOUNT, "root", name="a.pdf", mime="application/pdf", content=b"x")
    assert await drive.find_file(ACCOUNT, "root", "a.pdf") is not None


# ---------------------------------------------------------------- Google Drive over Composio


def _ok(data: dict[str, JsonValue]) -> ToolResult:
    return ToolResult(successful=True, data=data)


def _gdrive() -> tuple[ComposioGoogleDrive, FakeComposioClient]:
    composio = FakeDriveComposioClient()
    return ComposioGoogleDrive(composio), composio


async def test_list_folder_calls_find_file_with_the_folder_and_parses_files() -> None:
    drive, composio = _gdrive()
    composio.push(
        Tools.FIND_FILE,
        _ok(
            {
                "response_data": {
                    "files": [
                        {"id": "f1", "name": "2026", "mimeType": FOLDER_MIME},
                        {
                            "id": "f2",
                            "name": "BL.pdf",
                            "mimeType": "application/pdf",
                            "size": "2048",
                            "modifiedTime": "2026-11-30T10:00:00.000Z",
                        },
                        {"name": "no id"},
                    ],
                    "nextPageToken": "tok-2",
                }
            }
        ),
    )
    listing = await drive.list_folder(ACCOUNT, "fld-1", page_token="tok-1")
    [call] = composio.executed
    assert (call.slug, call.account_id) == (Tools.FIND_FILE, ACCOUNT)
    assert call.arguments["folder_id"] == "fld-1"
    assert call.arguments["pageToken"] == "tok-1"
    assert call.arguments["q"] == "trashed = false"
    assert [(f.id, f.name) for f in listing.folders] == [("f1", "2026")]
    [file] = listing.files
    assert (file.id, file.size, file.mime) == ("f2", 2048, "application/pdf")
    assert file.modified_at is not None
    assert file.modified_at.year == 2026
    assert listing.next_page_token == "tok-2"


async def test_the_top_level_is_root() -> None:
    drive, composio = _gdrive()
    composio.push(Tools.FIND_FILE, _ok({"files": []}))
    await drive.list_folder(ACCOUNT, None)
    assert composio.executed[0].arguments["folder_id"] == "root"
    assert "pageToken" not in composio.executed[0].arguments


async def test_find_folder_queries_the_exact_name_and_quotes_it() -> None:
    drive, composio = _gdrive()
    composio.push(
        Tools.FIND_FILE,
        _ok({"files": [{"id": "x", "name": "EXP-0418", "mimeType": FOLDER_MIME}]}),
        _ok({"files": [{"id": "y", "name": "other", "mimeType": FOLDER_MIME}]}),
    )
    assert await drive.find_folder(ACCOUNT, "p1", "EXP-0418") == "x"
    q = composio.executed[0].arguments["q"]
    assert q == f"name = 'EXP-0418' and mimeType = '{FOLDER_MIME}' and trashed = false"
    # A result whose name doesn't match exactly is not taken.
    assert await drive.find_folder(ACCOUNT, "p1", "EXP-0418") is None
    assert quote("O'Neil\\x") == "'O\\'Neil\\\\x'"


async def test_find_file_excludes_folders() -> None:
    drive, composio = _gdrive()
    composio.push(Tools.FIND_FILE, _ok({"files": [{"id": "f", "name": "a.pdf"}]}))
    assert await drive.find_file(ACCOUNT, "fld", "a.pdf") == "f"
    assert "mimeType != " in str(composio.executed[0].arguments["q"])


async def test_create_folder_passes_the_parent_id_and_reads_the_new_id() -> None:
    drive, composio = _gdrive()
    composio.push(Tools.CREATE_FOLDER, _ok({"response_data": {"id": "new-1", "name": "2026"}}))
    assert await drive.create_folder(ACCOUNT, "root-1", "2026") == "new-1"
    assert composio.executed[0].arguments == {"name": "2026", "parent_id": "root-1"}
    composio.push(Tools.CREATE_FOLDER, _ok({"no": "id"}))
    with pytest.raises(DriveRejectedError, match="no folder id"):
        await drive.create_folder(ACCOUNT, None, "x")
    assert composio.executed[1].arguments == {"name": "x"}


async def test_upload_stages_the_file_then_uploads_into_the_folder() -> None:
    drive, composio = _gdrive()
    composio.push(Tools.UPLOAD_FILE, _ok({"id": "file-9"}))
    file_id = await drive.upload_file(
        ACCOUNT, "fld-3", name="CI-1-v1.pdf", mime="application/pdf", content=b"%PDF"
    )
    assert file_id == "file-9"
    [staged] = composio.staged
    assert (staged.tool_slug, staged.toolkit, staged.content) == (
        Tools.UPLOAD_FILE,
        TOOLKIT,
        b"%PDF",
    )
    [call] = composio.executed
    assert call.arguments == {
        "file_to_upload": staged.file.as_argument(),
        "folder_to_upload_to": "fld-3",
    }


async def test_download_fetches_the_returned_file_with_the_cap() -> None:
    drive, composio = _gdrive()
    remote = composio.serve("https://files.composio.example/f1", b"%PDF-drive")
    composio.push(
        Tools.DOWNLOAD_FILE,
        _ok({"downloaded_file_content": {"s3url": remote.s3url, "name": "a.pdf"}}),
    )
    assert await drive.download_file(ACCOUNT, "f1", max_bytes=100) == b"%PDF-drive"
    assert composio.executed[0].arguments == {"fileId": "f1"}
    composio.push(
        Tools.DOWNLOAD_FILE,
        _ok({"downloaded_file_content": {"s3url": remote.s3url}}),
    )
    with pytest.raises(DriveFileTooLargeError):
        await drive.download_file(ACCOUNT, "f1", max_bytes=3)
    composio.push(Tools.DOWNLOAD_FILE, _ok({"nothing": "here"}))
    with pytest.raises(DriveRejectedError):
        await drive.download_file(ACCOUNT, "f1", max_bytes=100)


Call = Callable[[ComposioGoogleDrive], Awaitable[Any]]
STEPS: dict[str, tuple[str, Call, bool]] = {
    # step: (slug, call, a read: certainly sent nothing)
    "list": (Tools.FIND_FILE, lambda d: d.list_folder(ACCOUNT, None), True),
    "create": (Tools.CREATE_FOLDER, lambda d: d.create_folder(ACCOUNT, None, "x"), False),
    "download": (Tools.DOWNLOAD_FILE, lambda d: d.download_file(ACCOUNT, "f", max_bytes=1), True),
}


@pytest.mark.parametrize("step", sorted(STEPS))
async def test_errors_map_to_retry_or_refuse(step: str) -> None:
    slug, call, read = STEPS[step]
    drive, composio = _gdrive()
    composio.push(slug, ComposioUnavailableError("timeout"))
    with pytest.raises(DriveUnavailableError) as unavailable:
        await call(drive)
    assert unavailable.value.not_sent is read
    composio.push(slug, ComposioRejectedError("revoked"))
    with pytest.raises(DriveRejectedError):
        await call(drive)
    composio.push(slug, ToolResult(successful=False, data={}, error="nope"))
    with pytest.raises(DriveRejectedError):
        await call(drive)


async def test_a_failed_staging_sent_nothing() -> None:
    drive, composio = _gdrive()
    composio.stage_failures.append(ComposioUnavailableError("down"))
    with pytest.raises(DriveUnavailableError) as exc:
        await drive.upload_file(ACCOUNT, "f", name="a.pdf", mime="application/pdf", content=b"x")
    assert exc.value.not_sent is True
    assert composio.executed == []


def test_parse_listing_tolerates_odd_shapes() -> None:
    assert parse_listing({}).files == []
    assert parse_listing({"files": "nope"}).folders == []
    listing = parse_listing({"data": {"files": [{"id": "a", "name": "b", "size": True}]}})
    assert listing.files[0].size is None


# ---------------------------------------------------------------- toolkit pin (ADR 0108)


DRIVE_SLUGS = (Tools.FIND_FILE, Tools.CREATE_FOLDER, Tools.UPLOAD_FILE, Tools.DOWNLOAD_FILE)


def test_googledrive_slugs_belong_to_the_drive_toolkit_only() -> None:
    for slug in DRIVE_SLUGS:
        assert drive_toolkit_of(slug) == TOOLKIT
        # The shared messaging client's toolkits are unchanged (ADR 0108).
        assert toolkit_of(slug) is None
    assert drive_toolkit_of("SLACK_SEND_MESSAGE") is None
    assert drive_toolkit_of("GMAIL_SEND_EMAIL") is None


@pytest.mark.parametrize(
    "slug", [Tools.FIND_FILE, Tools.CREATE_FOLDER, Tools.UPLOAD_FILE, Tools.DOWNLOAD_FILE]
)
async def test_every_drive_tool_executes_at_the_pinned_version(slug: str) -> None:
    pins = drive_toolkit_versions(_settings(app_env=AppEnv.TEST))
    assert pins[TOOLKIT] == TOOLKIT_VERSION
    recorded = Recorded()
    adapter = DriveComposioClient(
        "ak_test", toolkit_versions=pins, sdk=real_sdk(recorded, pins), transfer=Transfer()
    )
    await adapter.execute(slug, account_id=ACCOUNT, arguments={"x": "y"})
    [(executed, body)] = recorded.executions()
    assert (executed, body["version"]) == (slug, TOOLKIT_VERSION)


async def test_without_a_pin_a_drive_tool_is_refused_before_any_request() -> None:
    recorded = Recorded()
    pins = {"gmail": "20261120_00"}
    adapter = DriveComposioClient(
        "ak_test", toolkit_versions=pins, sdk=real_sdk(recorded, pins), transfer=Transfer()
    )
    with pytest.raises(ComposioRejectedError, match="no pinned toolkit version"):
        await adapter.execute(Tools.FIND_FILE, account_id=ACCOUNT, arguments={})
    # The drive client runs drive tools only, even when a messaging toolkit is pinned.
    with pytest.raises(ComposioRejectedError, match="no pinned toolkit version"):
        await adapter.execute("GMAIL_SEND_EMAIL", account_id=ACCOUNT, arguments={})
    assert recorded.calls == []


async def test_the_drive_fake_stages_drive_tools_only() -> None:
    composio = FakeDriveComposioClient()
    with pytest.raises(ComposioRejectedError, match="no pinned toolkit version"):
        await composio.stage_file(
            tool_slug="GMAIL_SEND_EMAIL", filename="a.pdf", mimetype="application/pdf", content=b""
        )
    # The shared fake still knows the messaging toolkits only.
    with pytest.raises(ComposioRejectedError, match="no pinned toolkit version"):
        await FakeComposioClient().stage_file(
            tool_slug=Tools.UPLOAD_FILE, filename="a.pdf", mimetype="application/pdf", content=b""
        )


def test_a_settings_pin_overrides_the_drive_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMPOSIO_TOOLKIT_VERSIONS", '{"googledrive": "20261201_02"}')
    assert drive_toolkit_versions(_settings())[TOOLKIT] == "20261201_02"


# ---------------------------------------------------------------- factory and providers


def test_only_google_drive_is_offered() -> None:
    assert frozenset({DriveProvider.GOOGLE_DRIVE}) == SUPPORTED_PROVIDERS
    assert set(MAX_UPLOAD_BYTES) == {DriveProvider.GOOGLE_DRIVE}


def test_factory_builds_fakes_in_test_and_the_composio_adapter_with_a_key() -> None:
    fakes = build_drive_clients(_settings(app_env=AppEnv.TEST, composio_provider="fake"))
    assert set(fakes) == {DriveProvider.GOOGLE_DRIVE}
    assert isinstance(fakes[DriveProvider.GOOGLE_DRIVE], FakeDrive)
    real = build_drive_clients(
        _settings(app_env=AppEnv.TEST, composio_provider="composio", composio_api_key="ak_x")
    )
    drive = real[DriveProvider.GOOGLE_DRIVE]
    assert isinstance(drive, ComposioGoogleDrive)
    assert isinstance(drive._composio, DriveComposioClient)
    assert real[DriveProvider.GOOGLE_DRIVE].provider is DriveProvider.GOOGLE_DRIVE


def test_factory_refuses_fakes_in_production() -> None:
    with pytest.raises(ConfigError):
        build_drive_clients(
            Settings.model_construct(
                app_env=AppEnv.PRODUCTION, composio_provider="fake", composio_api_key=None
            )
        )


# ---------------------------------------------------------------- the outbox sender's registration


def test_approved_saves_have_a_sender_with_a_composio_key() -> None:
    """The production wiring in `build_action_senders` (ADR 0418): with a Composio key the
    `approval.save_to_drive` kind is carried by the drive sender over the drive clients."""
    from app.clients.messaging.factory import build_action_senders
    from app.services.drive_service import SAVE_KIND, DriveSaveSender

    assert SAVE_KIND == "approval.save_to_drive"
    settings = _settings(
        app_env=AppEnv.TEST,
        messaging_provider="fake",
        mailer_provider="none",
        composio_provider="composio",
        composio_api_key="ak_x",
    )
    sender = build_action_senders(settings, sessions=object())  # type: ignore[arg-type]
    assert isinstance(sender[SAVE_KIND], DriveSaveSender)
    assert sender[SAVE_KIND].kinds == frozenset({SAVE_KIND})


@pytest.mark.parametrize(
    "overrides",
    [{"composio_provider": "fake"}, {"composio_provider": "composio", "composio_api_key": None}],
)
def test_without_a_composio_key_approved_saves_have_no_sender(overrides: dict[str, Any]) -> None:
    """The in-memory drive lives in each process, so a worker's upload would land in a drive the
    API never shows: without a real account an approved save fails visibly (`no_handler`)."""
    from app.clients.messaging.factory import build_action_senders
    from app.services.drive_service import SAVE_KIND

    settings = _settings(
        app_env=AppEnv.TEST, messaging_provider="fake", mailer_provider="none", **overrides
    )
    assert SAVE_KIND not in build_action_senders(settings)
