"""The ClamAV adapter against the real daemon (ADR 0431): the public `clamav/clamav` image, with
its bundled signatures, EICAR and a clean synthetic PDF, clamd's own size limit, `/readyz`, and
document uploads end to end (infected → 422 file-rejected, clamd down → 503 scanner_unavailable).

Slow and opt-in (the ticket's "mark slow"; pyproject has no `slow` marker): the module runs only
with `EXIMFLOW_CLAMAV_TESTS=1`, so the default suite and every CI shard skip it. The image is
large and clamd loads its signatures on start (under a minute natively, longer under emulation on
arm64 hosts: the image is published for amd64 only). The fixture waits for `PING` → `PONG` before
any test runs. If the image can't be pulled (registry down, rate limit) the module is skipped.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Iterator

import docker
import httpx
import pytest
from fastapi import FastAPI
from testcontainers.core.container import DockerContainer

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.base import ScannerUnavailableError
from app.clients.scanning.clamav import ClamAVScanner
from app.clients.scanning.factory import get_clamav_scanner, get_virus_scanner
from app.clients.storage.fake import FakeStorage
from app.core.config import get_settings
from tests.integration.conftest import Workspace
from tests.synthetic_documents import pdf

CLAMAV_IMAGE = "clamav/clamav"
# An exact patch release of the 1.4 LTS line (non-`_base` tags carry the signature databases).
# Signature updates can still change a tag's contents; the tests use EICAR and synthetic files.
CLAMAV_TAG = "1.4.7"
PLATFORM = "linux/amd64"
# clamd's StreamMaxLength in the container, small so a test can cross it.
STREAM_MAX = 1024 * 1024
# clamd answered PING in under a minute here (arm64, emulated); the image's own HEALTHCHECK allows
# a 360 s start period.
STARTUP_TIMEOUT_S = 360
DOCS = "/api/v1/documents"

pytestmark = pytest.mark.skipif(
    os.environ.get("EXIMFLOW_CLAMAV_TESTS") != "1",
    reason="slow: real clamd (image pull + signature load); set EXIMFLOW_CLAMAV_TESTS=1 to run",
)

EICAR = rb"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


def pdf_with_attachment(payload: bytes) -> bytes:
    """A minimal PDF carrying `payload` as an uncompressed embedded file. The upload path only
    accepts PDFs and images, and clamd scans a PDF's embedded files, so EICAR rides in one."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R "
        b"/Names << /EmbeddedFiles << /Names [(test.com) 5 0 R] >> >> >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>",
        b"<< /Type /EmbeddedFile /Length %d >>\nstream\n" % len(payload) + payload + b"\nendstream",
        b"<< /Type /Filespec /F (test.com) /EF << /F 4 0 R >> >>",
    ]
    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def _ensure_image() -> None:
    """Pull the image unless it is local. A registry failure skips the module, never fails it."""
    client = docker.from_env()
    try:
        client.images.get(f"{CLAMAV_IMAGE}:{CLAMAV_TAG}")
    except docker.errors.ImageNotFound:
        try:
            client.images.pull(CLAMAV_IMAGE, tag=CLAMAV_TAG, platform=PLATFORM)
        except docker.errors.APIError as exc:  # ImageNotFound, rate limits, registry errors
            pytest.skip(f"can't pull {CLAMAV_IMAGE}:{CLAMAV_TAG}: {exc}")


async def _wait_for_pong(scanner: ClamAVScanner) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    while True:
        try:
            await scanner.ping()
        except ScannerUnavailableError:
            if time.monotonic() > deadline:
                raise
            await asyncio.sleep(5)
        else:
            return


@pytest.fixture(scope="module")
def clamd_address() -> Iterator[tuple[str, int]]:
    _ensure_image()
    container = (
        DockerContainer(f"{CLAMAV_IMAGE}:{CLAMAV_TAG}", platform=PLATFORM)
        .with_exposed_ports(3310)
        # No signature downloads during tests; the image's bundled databases are enough.
        .with_env("CLAMAV_NO_FRESHCLAMD", "true")
        .with_env("CLAMD_CONF_StreamMaxLength", f"{STREAM_MAX // 1024}K")
    )
    with container:
        yield container.get_container_host_ip(), int(container.get_exposed_port(3310))


@pytest.fixture(scope="module")
async def clamd(clamd_address: tuple[str, int]) -> ClamAVScanner:
    host, port = clamd_address
    scanner = ClamAVScanner(host, port, timeout_s=60, max_bytes=4 * STREAM_MAX)
    await _wait_for_pong(scanner)
    return scanner


# ---------------------------------------------------------------- the adapter


async def test_eicar_is_found_with_its_signature(clamd: ClamAVScanner) -> None:
    result = await clamd.scan(EICAR, "eicar.com")
    assert result.clean is False
    assert result.signature is not None
    assert "eicar" in result.signature.lower()


async def test_eicar_inside_a_pdf_is_found(clamd: ClamAVScanner) -> None:
    result = await clamd.scan(pdf_with_attachment(EICAR), "invoice.pdf")
    assert result.clean is False
    assert result.signature


async def test_clean_pdf_is_clean(clamd: ClamAVScanner) -> None:
    result = await clamd.scan(pdf(), "bl.pdf")
    assert result.clean is True
    assert result.signature is None


async def test_clean_pdf_with_an_attachment_is_clean(clamd: ClamAVScanner) -> None:
    assert (await clamd.scan(pdf_with_attachment(b"Synthetic packing note"), "pl.pdf")).clean


async def test_a_multi_chunk_file_is_scanned(clamd: ClamAVScanner) -> None:
    # Several 64 KiB chunks, under clamd's StreamMaxLength.
    data = pdf() + b"\n%" + b"A" * (STREAM_MAX // 2)
    assert (await clamd.scan(data, "long.pdf")).clean


async def test_clamd_size_limit_fails_closed(clamd: ClamAVScanner) -> None:
    with pytest.raises(ScannerUnavailableError):
        await clamd.scan(b"%PDF-1.7\n" + b"A" * (2 * STREAM_MAX), "huge.pdf")


async def test_ping_answers_pong(clamd: ClamAVScanner) -> None:
    await clamd.ping()


# ---------------------------------------------------------------- /readyz through the real wiring


@pytest.fixture
def clamav_settings(
    monkeypatch: pytest.MonkeyPatch, clamd_address: tuple[str, int]
) -> Iterator[pytest.MonkeyPatch]:
    host, port = clamd_address
    monkeypatch.setenv("VIRUS_SCANNER", "clamav")
    monkeypatch.setenv("CLAMAV_HOST", host)
    monkeypatch.setenv("CLAMAV_PORT", str(port))
    caches = (get_settings, get_virus_scanner, get_clamav_scanner)
    for cached in caches:
        cached.cache_clear()
    yield monkeypatch
    for cached in caches:
        cached.cache_clear()


async def test_readyz_reports_clamd_pong(
    clamd: ClamAVScanner, clamav_settings: pytest.MonkeyPatch, client: httpx.AsyncClient
) -> None:
    body = (await client.get("/api/v1/readyz")).json()
    assert body["dependencies"]["clamav"]["status"] == "ok", body


async def test_readyz_reports_unreachable_clamd(
    clamav_settings: pytest.MonkeyPatch, client: httpx.AsyncClient
) -> None:
    clamav_settings.setenv("CLAMAV_PORT", "1")
    get_settings.cache_clear()
    get_clamav_scanner.cache_clear()
    r = await client.get("/api/v1/readyz")
    assert r.status_code == 503
    assert r.json()["dependencies"]["clamav"]["status"] == "error"


# ---------------------------------------------------------------- uploads end to end


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def upload_app(app: FastAPI, storage: FakeStorage) -> FastAPI:
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_queue] = lambda: FakeTaskQueue()
    return app


async def _upload(client: httpx.AsyncClient, ws: Workspace, data: bytes) -> httpx.Response:
    return await client.post(
        DOCS,
        files={"file": ("doc.pdf", data, "application/pdf")},
        headers=ws.headers(),
    )


async def _document_count(client: httpx.AsyncClient, ws: Workspace) -> int:
    r = await client.get(DOCS, headers=ws.headers())
    assert r.status_code == 200, r.text
    return len(r.json()["items"])


async def test_infected_upload_is_refused_with_the_file_rejected_problem(
    clamd: ClamAVScanner,
    upload_app: FastAPI,
    storage: FakeStorage,
    client: httpx.AsyncClient,
    ws: Workspace,
) -> None:
    upload_app.dependency_overrides[get_upload_scanner] = lambda: clamd
    r = await _upload(client, ws, pdf_with_attachment(EICAR))
    assert r.status_code == 422, r.text
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    assert body["type"].endswith("/file-rejected")
    assert "eicar" not in r.text.lower()  # the signature stays in the logs
    assert await _document_count(client, ws) == 0
    assert not storage.objects


async def test_clean_upload_is_stored(
    clamd: ClamAVScanner, upload_app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    upload_app.dependency_overrides[get_upload_scanner] = lambda: clamd
    r = await _upload(client, ws, pdf((("Synthetic commercial invoice CI-0042",),)))
    assert r.status_code == 201, r.text
    assert await _document_count(client, ws) == 1


async def test_upload_with_clamd_down_is_503_scanner_unavailable(
    upload_app: FastAPI, storage: FakeStorage, client: httpx.AsyncClient, ws: Workspace
) -> None:
    down = ClamAVScanner("127.0.0.1", 1, timeout_s=2, max_bytes=4 * STREAM_MAX)
    upload_app.dependency_overrides[get_upload_scanner] = lambda: down
    r = await _upload(client, ws, pdf())
    assert r.status_code == 503, r.text
    assert r.headers["content-type"] == "application/problem+json"
    assert r.json()["details"] == {"code": "scanner_unavailable"}
    assert await _document_count(client, ws) == 0
    assert not storage.objects
