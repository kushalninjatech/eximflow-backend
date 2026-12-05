# 0430 · AWS KMS as the field-encryption KEK

- Status: accepted
- Date: 2026-12-06
- Amends: ADR 0067 (field-level envelope encryption: decision 3 and consequences)
- Builds on: ADR 0004 (clients behind interfaces), 0069 (AWS deployment per cell)
- Ticket: #87 (epic E12) · ASVS L2 V6.4.1 (key management) moves from "Partial" towards met once
  a cell runs `aws_kms`

## Context

ADR 0067 wraps each data key (DEK) with a key-encryption key (KEK) behind the `KeyEncryptionKeys`
port. Until now the only production adapter was `local`: KEKs as base64 in `FIELD_ENCRYPTION_KEYS`,
i.e. long-lived key material in configuration. Cells run in AWS (ADR 0069), so the KEK can live in
AWS KMS and never leave it.

## Decision

1. **Adapter** `app/clients/kms/aws_kms.py` (`AwsKmsKeyEncryptionKeys`), chosen by
   `FIELD_ENCRYPTION_PROVIDER=aws_kms`. Settings: `FIELD_ENCRYPTION_KMS_KEY_ID` (required: key ARN,
   alias name or alias ARN; missing → `ConfigError` at factory build, so API and workers refuse to
   start) and `FIELD_ENCRYPTION_KMS_REGION` (blank: boto3's default). Credentials come from boto3's
   default chain (the cell's task role); no key material in configuration.
2. **The port is unchanged and stays synchronous** (it runs inside ORM flush/load events).
   `wrap(dek, aad)` = KMS `Encrypt` of the 32-byte DEK under the configured key with
   `EncryptionContext = {"aad": base64(aad)}`; the key id returned is the key ARN from the response.
   `unwrap(kid, wrapped, aad)` = KMS `Decrypt` with `KeyId` = that ARN and the same context. Old keys
   keep working after the configured key changes, because each value stores the ARN that wrapped it.
   The `aad` the cipher passes here is the constant `eximflow:dek:v1`, and one DEK per process
   serves every tenant, so the KMS encryption context is **not** tenant-bound. Tenant binding lives
   only in the value-level AES-GCM associated data (`value_aad`: tenant, table, column) inside
   `app/db/field_encryption.py`.
3. **Stored key id.** The encrypted-value format `enc:v1:<kid>:<wrapped>:<ciphertext>` splits on
   `:`, and ARNs contain `:`. The stored kid is therefore the ARN with every `:` replaced by `~`
   (`arn~aws~kms~<region>~<account>~key/<id>`); the adapter turns it back into the ARN for `Decrypt`.
   The mapping is lossless (ARNs never contain `~`), keeps the value format and
   `app/db/field_encryption.py` unchanged, and can't collide with keyring kids (`[A-Za-z0-9_-]`).
4. **Cache.** Unwrapped DEKs are cached in the process only: LRU, 1024 entries, TTL 15 minutes from
   the KMS call, keyed by `(kid, sha256(wrapped), sha256(aad))`. A KMS round trip happens once per
   data key per process. Never shared across processes, never persisted, never logged. This TTL
   does **not** bound revocation: `EnvelopeCipher` keeps its own LRU of unwrapped DEKs (keyed by
   `(kid, wrapped)`, no TTL) in front of the adapter, and its current write DEK keeps encrypting new
   values with no KMS call for up to 2^20 uses. A key disabled or a grant revoked in KMS takes effect
   in a running process only at process restart or when the cipher evicts that DEK (see
   Consequences).
5. **Errors fail closed.** `NotFoundException`, `InvalidCiphertextException` (wrong context/aad or
   altered blob), `IncorrectKeyException`, `AccessDeniedException`, `KMSInvalidStateException`,
   `DisabledException` and every other KMS or connection error → `KeyUnavailableError` (reads become
   `FieldDecryptionError`; writes fail). Throttling, 5xx and connection errors are first retried by
   botocore: `Config(retries={"mode": "standard", "max_attempts": 5})` (one call plus five retries,
   botocore reports it as `total_max_attempts: 6`), connect timeout 2 s, read timeout 5 s. The log
   line carries the operation, key ARN and error code, never key material. The exception message
   carries only the operation and error code: it can reach error bodies as `FieldDecryptionError`,
   and the ARN holds the AWS account id.
6. **Moving a workspace from `local` to `aws_kms`** without downtime and without a migration:
   1. run the app with `FIELD_ENCRYPTION_PROVIDER=aws_kms` **and** the old `FIELD_ENCRYPTION_KEYS`:
      the keyring then only unwraps values written before (it never wraps), new values are
      KMS-wrapped;
   2. `scripts/rewrap_field_keys.py --from local --to aws_kms` (dry run: counts per `table.column`),
      then `--apply`: for every stored value it unwraps the DEK with the old provider and wraps it
      with KMS, rewriting only the `<kid>:<wrapped>` part (the ciphertext is untouched; one KMS
      `Encrypt` per distinct DEK). It scans every text, JSON (walked) and binary column of every
      tenant table, per tenant in RLS transactions, locking the rows it rewrites and leaving
      `updated_at`/`version` as they were. Idempotent; values the old provider can't unwrap are
      reported and left; if KMS refuses to wrap, it stops and writes nothing more;
   3. run it again until it reports nothing left, then remove `FIELD_ENCRYPTION_KEYS`.
   The reverse (`--from aws_kms --to local`) works the same way, for leaving KMS.
7. **Tests** stub KMS: `botocore.stub.Stubber` for exact request parameters and error codes, a
   `before-send` hook for botocore's real retry handler, and an in-memory KMS on the `before-call`
   hook (the Stubber mechanism) for round trips with random data keys. `moto` is not a dependency
   and was not added. Type stubs: the `kms` extra of `boto3-stubs` (dev only).

API checked 2026-12-06: <https://docs.aws.amazon.com/kms/latest/APIReference/API_Encrypt.html>,
<https://docs.aws.amazon.com/kms/latest/APIReference/API_Decrypt.html>,
<https://docs.aws.amazon.com/kms/latest/APIReference/CommonErrors.html>,
<https://docs.aws.amazon.com/boto3/latest/guide/retries.html> (boto3/botocore 1.44.15).

Rejected: `GenerateDataKey` per DEK (ADR 0067's first sketch) — the cipher already generates the DEK
and the port's `wrap(dek)` takes one; `Encrypt` keeps the port unchanged. KMS `ReEncrypt` for the
move — it only works KMS-to-KMS. Re-encrypting every value instead of re-wrapping — more work, more
risk, same result.

## Consequences (amending ADR 0067)

- In a cell with `aws_kms`, no KEK exists outside KMS; losing access to the KMS key (deleted key,
  revoked grant, region outage beyond retries) makes bank details unreadable and writes of them
  fail. Key deletion in KMS must stay behind its waiting period and the cell runbook.
- **Revoking means restarting.** Disabling the key or revoking the task role's grant does not stop
  a running process from decrypting the DEKs it has already seen, nor from encrypting with its
  current DEK. The cell runbook step for revocation is: disable the key or revoke the grant, then
  restart every API and worker process of the cell; only then does access stop.
- **KMS can't scope or attribute by tenant.** The encryption context is the same for every tenant
  (decision 2), so KMS key policies, grant constraints (`kms:EncryptionContext:*`) and CloudTrail
  entries can't be limited to, or traced back to, one tenant. A per-tenant context would need a
  per-tenant DEK and a change to `app/db/field_encryption.py`; nobody should assume one exists.
- Every process makes one `Decrypt` per data key it reads (and one `Encrypt` per data key it
  creates, every 2^20 values); KMS cost and request quotas are negligible at that rate.
- Each `Encrypt`/`Decrypt` blocks the request thread for one KMS round trip (or its retries) the
  first time a data key is seen.
- `FIELD_ENCRYPTION_KEYS` becomes a migration-only setting in KMS cells.
