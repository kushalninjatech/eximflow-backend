"""AWS KMS as the field-encryption KEK end to end (ADR 0430): a party bank account saved and read
back through `app/db/field_encryption.py` (AC4), and `scripts/rewrap_field_keys.py` moving stored
data keys from the configured keyring to KMS (AC5). KMS is stubbed in memory on a real boto3
client: botocore validates every request against the KMS model, and the HTTP call is answered at
`before-call`, the hook `botocore.stub.Stubber` uses (Stubber itself needs every response queued in
advance, and the data keys here are random)."""

from __future__ import annotations

import base64
import json
import os
import struct
import uuid
from collections import Counter
from typing import Any

import boto3
import httpx
import pytest
from botocore.awsrequest import AWSResponse
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from scripts.rewrap_field_keys import Counts, Rewrapper
from sqlalchemy import select, text

from app.clients.kms import aws_kms
from app.clients.kms.aws_kms import CLIENT_CONFIG, AwsKmsKeyEncryptionKeys, kid_for_arn
from app.clients.kms.base import KeyEncryptionKeys, KeyUnavailableError
from app.clients.kms.local import LocalKeyEncryptionKeys
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db import field_encryption
from app.db.field_encryption import PREFIX, EnvelopeCipher, is_ciphertext
from app.db.session import tenant_session
from app.models.party_bank import PartyBankAccount
from scripts import rewrap_field_keys
from tests.access_support import DE_BIC, DE_IBAN
from tests.integration.access.conftest import API, Member, add_member
from tests.integration.conftest import Workspace

ARN = "arn:aws:kms:ap-south-1:111122223333:key/1234abcd-12ab-34cd-56ef-1234567890ab"
ALIAS = "alias/eximflow-field"
SECRET_COLUMNS = ("account_holder", "bank_name", "iban", "swift_bic")


class InMemoryKms:
    """KMS `Encrypt`/`Decrypt` for one symmetric key, with encryption-context checks."""

    def __init__(self) -> None:
        self.client = boto3.session.Session().client(
            "kms",
            region_name="ap-south-1",
            aws_access_key_id="testing",
            aws_secret_access_key="testing",
            config=CLIENT_CONFIG,
        )
        self._material = {ARN: AESGCM.generate_key(bit_length=256)}
        self.calls: Counter[str] = Counter()
        self.disabled = False
        self.client.meta.events.register("before-call.kms", self._answer)

    @staticmethod
    def _resolve(key_id: str) -> str | None:
        return ARN if key_id in (ARN, ALIAS, ARN.rsplit("/", 1)[1]) else None

    def _answer(self, model: Any, params: dict[str, Any], **_: Any) -> tuple[AWSResponse, Any]:
        operation = model.name
        self.calls[operation] += 1
        body = json.loads(params["body"])
        context = json.dumps(body.get("EncryptionContext", {}), sort_keys=True).encode()
        arn = self._resolve(body.get("KeyId", ""))
        if self.disabled:
            return _error("DisabledException")
        if arn is None:
            return _error("NotFoundException")
        if operation == "Encrypt":
            nonce = os.urandom(12)
            sealed = AESGCM(self._material[arn]).encrypt(
                nonce, base64.b64decode(body["Plaintext"]), context
            )
            blob = struct.pack(">H", len(arn)) + arn.encode() + nonce + sealed
            return _ok({"CiphertextBlob": blob, "KeyId": arn})
        if operation == "Decrypt":
            blob = base64.b64decode(body["CiphertextBlob"])
            (size,) = struct.unpack(">H", blob[:2])
            wrapped_by = blob[2 : 2 + size].decode()
            if wrapped_by != arn:
                return _error("IncorrectKeyException")
            rest = blob[2 + size :]
            try:
                plain = AESGCM(self._material[arn]).decrypt(rest[:12], rest[12:], context)
            except InvalidTag:
                return _error("InvalidCiphertextException")
            return _ok({"Plaintext": plain, "KeyId": arn})
        raise AssertionError(f"unexpected KMS call {operation}")


def _ok(parsed: dict[str, Any]) -> tuple[AWSResponse, Any]:
    return AWSResponse(None, 200, {}, None), {  # type: ignore[arg-type]
        **parsed,
        "EncryptionAlgorithm": "SYMMETRIC_DEFAULT",
        "ResponseMetadata": {"HTTPStatusCode": 200},
    }


def _error(code: str) -> tuple[AWSResponse, Any]:
    return AWSResponse(None, 400, {}, None), {  # type: ignore[arg-type]
        "Error": {"Code": code, "Message": code},
        "ResponseMetadata": {"HTTPStatusCode": 400},
    }


@pytest.fixture
def kms() -> InMemoryKms:
    return InMemoryKms()


@pytest.fixture
def keyring() -> LocalKeyEncryptionKeys:
    return LocalKeyEncryptionKeys({"p1": os.urandom(32)})


def kms_keks(kms: InMemoryKms, legacy: KeyEncryptionKeys | None = None) -> AwsKmsKeyEncryptionKeys:
    return AwsKmsKeyEncryptionKeys(kms.client, ALIAS, legacy=legacy)


def use_keks(monkeypatch: pytest.MonkeyPatch, keks: KeyEncryptionKeys) -> EnvelopeCipher:
    """What a process started with these KEKs uses: a fresh cipher (no data key cached yet)."""
    cipher = EnvelopeCipher(keks)
    monkeypatch.setattr(field_encryption, "get_field_cipher", lambda: cipher)
    return cipher


async def party_account(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, str, Member]:
    purchasing = await add_member(client, ws, Role.PURCHASING)
    finance = await add_member(client, ws, Role.FINANCE)
    r = await client.post(
        f"{API}/parties",
        json={"legal_name": f"Rhein Chemie Synthetic {uuid.uuid4().hex[:6]}",
              "roles": ["supplier"], "country": "DE"},
        headers=ws.headers(),
    )  # fmt: skip
    assert r.status_code == 201, r.text
    party_id = r.json()["id"]
    r = await client.post(
        f"{API}/parties/{party_id}/bank-accounts",
        json={"label": "EUR main", "currency": "EUR", "country": "DE",
              "account_holder": "Rhein Chemie Synthetic GmbH", "bank_name": "Synthetic Bank AG",
              "iban": DE_IBAN, "swift_bic": DE_BIC},
        headers=purchasing.headers,
    )  # fmt: skip
    assert r.status_code == 201, r.text
    return party_id, r.json()["id"], finance


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def raw(ws: Workspace, account_id: str) -> dict[str, Any]:
    """The row as stored: a Core select skips the decrypting ORM events."""
    async with tenant_session(ctx(ws), ws.sessions) as s:
        row = await s.execute(
            text("SELECT * FROM party_bank_accounts WHERE id = :id"), {"id": account_id}
        )
        return dict(row.mappings().one())


async def read_back(ws: Workspace, account_id: str) -> PartyBankAccount:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        found = await s.scalar(
            select(PartyBankAccount).where(PartyBankAccount.id == uuid.UUID(account_id))
        )
        assert found is not None
        return found


def kid_of(token: Any) -> str:
    assert is_ciphertext(token), token
    return str(token)[len(PREFIX) :].split(":")[0]


def body_of(token: Any) -> str:
    return str(token).rsplit(":", 1)[1]


# ---------------------------------------------------------------- AC4


async def test_ac4_party_bank_account_round_trip_with_kms(
    client: httpx.AsyncClient, ws: Workspace, kms: InMemoryKms, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_keks(monkeypatch, kms_keks(kms))
    party_id, account_id, finance = await party_account(client, ws)
    # Every identifying column is ciphertext under the KMS key ARN; one data key, one Encrypt.
    stored = await raw(ws, account_id)
    for column in SECRET_COLUMNS:
        assert kid_of(stored[column]) == kid_for_arn(ARN), column
    assert DE_IBAN not in str(stored)
    assert kms.calls["Encrypt"] == 1
    # The API reads plaintext back.
    full = (
        await client.get(f"{API}/parties/{party_id}/bank-accounts", headers=finance.headers)
    ).json()
    assert full[0]["iban"] == DE_IBAN

    # A new process: one KMS Decrypt for the data key, then every column from the cache.
    kms.calls.clear()
    use_keks(monkeypatch, kms_keks(kms))
    loaded = await read_back(ws, account_id)
    assert (loaded.iban, loaded.swift_bic) == (DE_IBAN, DE_BIC)
    assert loaded.account_holder == "Rhein Chemie Synthetic GmbH"
    assert kms.calls == Counter({"Decrypt": 1})

    # Key disabled in KMS: a new process can't read the account (fails closed, no plaintext).
    kms.disabled = True
    use_keks(monkeypatch, kms_keks(kms))
    with pytest.raises(field_encryption.FieldDecryptionError):
        await read_back(ws, account_id)


# ---------------------------------------------------------------- AC5


async def test_ac5_rewrap_moves_stored_data_keys_from_local_to_kms(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    kms: InMemoryKms,
    keyring: LocalKeyEncryptionKeys,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Written while the workspace ran on the configured keyring.
    use_keks(monkeypatch, keyring)
    _, account_id, _ = await party_account(client, ws)
    _, other_account_id, _ = await party_account(client, other_ws)
    # One more value whose data key the keyring can't unwrap (written under a lost key `p0`).
    lost = LocalKeyEncryptionKeys({"p0": os.urandom(32)})
    orphan = EnvelopeCipher(lost).encrypt(
        "Orphan Bank AG", aad=field_encryption.value_aad(ws.tenant_id, "party_bank_accounts", "x")
    )
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE party_bank_accounts SET bank_address = :v WHERE id = :id"),
            {"v": orphan, "id": account_id},
        )
    before = await raw(ws, account_id)
    for column in SECRET_COLUMNS:
        assert kid_of(before[column]) == "p1"

    rewrapper = Rewrapper(keyring, kms_keks(kms), to_kms=True)

    # Dry run: counts, writes nothing, never calls KMS.
    dry = await rewrap_field_keys.run(ws.sessions, rewrapper, apply=False, tenant=ws.tenant_id)
    for column in SECRET_COLUMNS:
        assert dry.pending[f"party_bank_accounts.{column}"] == 1, column
    assert dry.unreadable["party_bank_accounts.bank_address"] == 1
    assert sum(dry.rewrapped.values()) == 0
    assert dry.failed_columns == []
    assert await raw(ws, account_id) == before
    assert kms.calls == Counter()

    # Apply: every value of the workspace now carries a KMS-wrapped data key.
    done = await rewrap_field_keys.run(ws.sessions, rewrapper, apply=True, tenant=ws.tenant_id)
    assert done.rewrapped == dry.pending
    assert done.unreadable == dry.unreadable
    assert kms.calls == Counter({"Encrypt": 1})  # one data key wrote them all: one Encrypt
    after = await raw(ws, account_id)
    for column in SECRET_COLUMNS:
        assert kid_of(after[column]) == kid_for_arn(ARN), column
        assert body_of(after[column]) == body_of(before[column])  # values not re-encrypted
    assert after["bank_address"] == orphan  # unreadable: left as it was
    assert (after["updated_at"], after["version"]) == (before["updated_at"], before["version"])
    # Only that workspace: the other one is still on the keyring.
    other = await raw(other_ws, other_account_id)
    assert kid_of(other["iban"]) == "p1"

    # Idempotent: a second run finds nothing left to do and calls KMS no more.
    kms.calls.clear()
    again = await rewrap_field_keys.run(
        ws.sessions, Rewrapper(keyring, kms_keks(kms), to_kms=True), apply=True, tenant=ws.tenant_id
    )
    assert sum(again.rewrapped.values()) == 0
    assert sum(again.pending.values()) == 0
    for column in SECRET_COLUMNS:
        assert again.already[f"party_bank_accounts.{column}"] == 1
    assert kms.calls == Counter()
    assert await raw(ws, account_id) == after

    # Values still decrypt, on KMS alone (no keyring left in the process). The orphan never will.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE party_bank_accounts SET bank_address = NULL WHERE id = :id"),
            {"id": account_id},
        )
    use_keks(monkeypatch, kms_keks(kms))
    loaded = await read_back(ws, account_id)
    assert (loaded.iban, loaded.swift_bic, loaded.bank_name) == (
        DE_IBAN,
        DE_BIC,
        "Synthetic Bank AG",
    )


async def test_ac5_rewrap_keeps_working_while_the_app_runs_kms_with_the_old_keyring(
    client: httpx.AsyncClient,
    ws: Workspace,
    kms: InMemoryKms,
    keyring: LocalKeyEncryptionKeys,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The switch-over: the app moves to aws_kms keeping FIELD_ENCRYPTION_KEYS, so values from
    before still read; new ones are KMS-wrapped; the script then moves the old ones."""
    use_keks(monkeypatch, keyring)
    _, old_id, _ = await party_account(client, ws)
    use_keks(monkeypatch, kms_keks(kms, legacy=keyring))
    _, new_id, _ = await party_account(client, ws)
    assert (await read_back(ws, old_id)).iban == DE_IBAN
    assert kid_of((await raw(ws, new_id))["iban"]) == kid_for_arn(ARN)

    counts = await rewrap_field_keys.rewrap_tenant(
        ws.sessions, ws.tenant_id, Rewrapper(keyring, kms_keks(kms), to_kms=True), apply=True
    )
    assert counts.rewrapped["party_bank_accounts.iban"] == 1
    assert counts.already["party_bank_accounts.iban"] == 1
    use_keks(monkeypatch, kms_keks(kms))
    assert (await read_back(ws, old_id)).iban == DE_IBAN
    assert (await read_back(ws, new_id)).iban == DE_IBAN


async def test_rewrap_aborts_without_writing_when_kms_refuses_to_wrap(
    client: httpx.AsyncClient,
    ws: Workspace,
    kms: InMemoryKms,
    keyring: LocalKeyEncryptionKeys,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_keks(monkeypatch, keyring)
    _, account_id, _ = await party_account(client, ws)
    before = await raw(ws, account_id)
    kms.disabled = True
    with pytest.raises(rewrap_field_keys.RewrapAbortedError):
        await rewrap_field_keys.rewrap_tenant(
            ws.sessions, ws.tenant_id, Rewrapper(keyring, kms_keks(kms), to_kms=True), apply=True
        )
    assert await raw(ws, account_id) == before


def test_rewrap_walks_json_and_bytes_values(keyring: LocalKeyEncryptionKeys) -> None:
    kms = InMemoryKms()
    cipher = EnvelopeCipher(keyring)
    token = cipher.encrypt("x", aad=b"a")
    rewrapper = Rewrapper(keyring, kms_keks(kms), to_kms=True)
    counts = Counts()
    out = rewrapper.value(
        {"value": token, "rows": [token, 3, None], "plain": "enc"}, "t.c", counts, apply=True
    )
    assert kid_of(out["value"]) == kid_for_arn(ARN)
    assert out["rows"][0] == out["value"]
    assert out["rows"][1:] == [3, None]
    assert out["plain"] == "enc"
    assert kid_of(rewrapper.value(token.encode(), "t.b", counts, apply=True).decode()) == (
        kid_for_arn(ARN)
    )
    assert counts.rewrapped == Counter({"t.c": 2, "t.b": 1})
    assert kms.calls == Counter({"Encrypt": 1})
    assert EnvelopeCipher(kms_keks(kms)).decrypt(out["value"], aad=b"a") == "x"


def test_the_script_needs_kms_on_one_side() -> None:
    args = rewrap_field_keys.parse_args(["--from", "local", "--to", "aws_kms"])
    assert (args.source, args.target, args.apply) == ("local", "aws_kms", False)
    from app.core.config import Settings

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    with pytest.raises(SystemExit):
        rewrap_field_keys.build_rewrapper(settings, "local", "fake")
    with pytest.raises(SystemExit):
        rewrap_field_keys.build_rewrapper(settings, "aws_kms", "aws_kms")
    assert aws_kms.is_kms_kid(kid_for_arn(ARN))
    assert not aws_kms.is_kms_kid("p1")


def test_ac3_kms_refuses_an_unwrap_under_a_different_aad(kms: InMemoryKms) -> None:
    """AC3's aad branch against a KMS that checks the encryption context: the data key was wrapped
    under one context, so `Decrypt` under another is refused and the adapter fails closed."""
    dek = os.urandom(32)
    kid, wrapped = kms_keks(kms).wrap(dek, aad=b"eximflow:dek:v1")
    keks = kms_keks(kms)  # a fresh process: nothing cached
    with pytest.raises(KeyUnavailableError, match="InvalidCiphertextException") as refused:
        keks.unwrap(kid, wrapped, aad=b"eximflow:dek:v2")
    assert kms.calls["Decrypt"] == 1  # KMS itself refused it, not the adapter
    # The message can reach error bodies: no key ARN (it holds the AWS account id).
    assert ARN.split(":")[4] not in str(refused.value)
    assert "arn" not in str(refused.value)
    # The same wrapped key under its own context still unwraps.
    assert keks.unwrap(kid, wrapped, aad=b"eximflow:dek:v1") == dek
    assert kms.calls["Decrypt"] == 2
