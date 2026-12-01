# 0067 · Field-level envelope encryption of bank details

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §12 ("field-level encryption for bank details"), ASVS L2 V6.1.1, V6.2, V6.4
- Builds on: ADR 0004 (ports and adapters), 0031 (canonical fields; `is_sensitive`), 0069 (KMS per cell, proposed)

## Context

Bank details reach us as extracted document fields (`payment.beneficiary_account`, marked
`is_sensitive` in the canonical-field registry), as reviewer corrections of those fields, and as
the evidence span quoted from the page. Disk/volume encryption (RDS, S3) protects against a lost
disk, not against a database dump, a stolen backup, a mis-scoped read replica or an operator
`SELECT`. The brief asks for field-level encryption of bank details. We have no master-data table of
bank accounts yet; when one arrives (party bank accounts) it uses the same mechanism.

## Decision

1. **Application-level envelope encryption.** A random 256-bit data key (DEK) encrypts values with
   AES-256-GCM; a key-encryption key (KEK) wraps the DEK. Each stored value carries its wrapped DEK:
   `enc:v1:<kid>:<wrapped DEK>:<nonce+ciphertext>` (base64url). The DEK is per process and rotated
   after 2^20 values or when the active KEK changes; unwrapped DEKs are cached (LRU) so a KMS
   round trip happens once per data key, not per value.
2. **Associated data** = `tenant_id + table + column`. A ciphertext copied into another tenant's row
   or another column fails to decrypt (fail closed, `FieldDecryptionError`).
3. **KEK port** `app/clients/kms/` (`KeyEncryptionKeys`: `active_kid`, `wrap`, `unwrap`). Adapters:
   `local` (keys from `FIELD_ENCRYPTION_KEYS` = `kid:base64(32 bytes)[,kid:...]`, delivered by the
   secret manager; first is active, the rest decrypt only) and `fake` (a fixed public key, refused
   outside development/test). `TODO(verify)`: an `aws_kms` adapter (GenerateDataKey/Decrypt, one
   CMK per cell, ADR 0069) when the first cell exists. API and workers refuse to start when the KEK
   configuration is missing or invalid.
4. **Where.** ORM events (`app/db/field_encryption.py`, installed by `app.models`) encrypt on flush
   and decrypt on load for: `document_fields.value_text`/`normalized`,
   `field_corrections.previous_value`/`new_value`/`previous_normalized`/`new_normalized` and
   `field_evidence.quote`, for rows whose field key is sensitive (`is_sensitive_field`; an
   integration test keeps it in step with `canonical_fields.is_sensitive`). Services, checks, the
   API and Purser see plaintext exactly as before; masking for people without finance access
   (ADR 0031) is unchanged. Column-only selects and Core bulk statements bypass the events, so
   repositories must load these models as entities (none do otherwise today).
5. **Legacy values and rotation.** Values without the prefix are read as plaintext. 
   `scripts/reencrypt_fields.py` (per tenant, app role, RLS) encrypts them and re-wraps everything
   under the active KEK after a rotation. Runbook: `docs/runbooks/rotating-secrets.md`.

Rejected: Postgres `pgcrypto` (keys would travel in SQL and land in logs/`pg_stat_statements`);
encrypting whole JSON documents in `ai_runs`/`llm_calls` (gap below, separate decision); per-tenant
DEKs stored in a table (crypto-shredding on tenant deletion is attractive, but deletion already
removes rows, ADR 0068, and it needs async key loading inside sync ORM events).

## Consequences

- No SQL search or index on encrypted values (none is needed: checks compare in Python).
- Losing every KEK makes bank details unreadable: KEKs live in the secret manager/KMS with backups;
  KEK ids are never reused.
- Known gaps (tracked in `docs/security/ASVS-L2.md`): model inputs/outputs recorded in `ai_runs` /
  `llm_calls` and message bodies may still contain account numbers in plaintext (protected by RLS,
  storage encryption and log redaction only).
