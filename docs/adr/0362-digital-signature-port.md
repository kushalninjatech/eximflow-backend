# 0362 · Digital signatures: signing port, certificate storage, who signs, what is signed

- Status: accepted
- Date: 2026-12-06
- Extends: ADR 0004 (clients behind interfaces), ADR 0067 (field encryption), ADR 0095 (finalise,
  revise, versions), ADR 0078 (company setup, signatories)
- Ticket: #331 (epic E08, Build Map BM-108). Cloud signing providers: E11 (#12).

## Context

Banks, customs and buyers accept, and some require, digitally signed PDFs: an invoice or
certificate signed with the exporter's signing certificate (a Class 3 DSC in India, an eIDAS
certificate in the EU). Documents carried only an image of a signature.

## Decision

1. **Port** `app/clients/signing/` (ADR 0004): `PdfSigner.sign_pdf(pdf, cert, reason, location,
   signer_name) -> bytes` and `verify_pdf(pdf) -> list[SignatureInfo]`. Adapters: `local`
   (pyHanko, in process) and `fake` (appends a marker comment, reports fake results; development
   and test only, the factory raises `ConfigError` elsewhere). `SIGNING_PROVIDER=local|fake`,
   default `local`. Cloud services and remote HSMs (E11) implement the same port later.
2. **Library**: `pyhanko==0.38.2` (MIT, released 2026-11-19; pulls `pyhanko-certvalidator==0.33.0`,
   `asn1crypto`, `oscrypto`, `uritools`; `cryptography>=48`, already pinned at 50.0.2). It is the
   only new dependency. pyHanko has no top-level `py.typed`, so mypy ignores its imports; it is
   registered in the import-linter vendor lists, so only `app/clients/signing/local.py` uses it.
3. **What is signed: PAdES baseline-B.** `SimpleSigner.load_pkcs12_data` + `async_sign_pdf` with
   SubFilter `ETSI.CAdES.detached`, SHA-256, an invisible approval signature field
   (`EximFlowSignature<n>`), `/Reason`, `/Location`, `/Name` = the signatory's name. No timestamp,
   no embedded revocation data (LTV is a non-goal). The signature is an incremental update, so the
   finalised bytes are kept byte for byte at the start of the signed file.
4. **Certificate storage.** `POST /company/signatories/{id}/signing-certificate` (multipart
   `file` + `password`, `settings:manage`, rate-limited as a sensitive action, max
   `SIGNING_CERTIFICATE_MAX_BYTES`, default 256 KiB). The server opens the PKCS#12 once with the
   password (`cryptography`, `open_pkcs12`), checks it has a private key of a type pyHanko signs
   with, that the key usage extension (when present) allows `digitalSignature` or
   `nonRepudiation`, and that it is within its validity period. It then **re-serialises the key
   and chain as a password-less PKCS#12 and seals that with field encryption**: AES-256-GCM under
   a random data key wrapped by the KMS port's key-encryption key, with associated data binding it
   to the tenant, `signing_certificates.encrypted_pkcs12`. The "server-generated key" is therefore
   the field-encryption data key, held only wrapped by the KMS; the upload password is used once
   and never stored, logged or echoed. Table `signing_certificates` (tenant-owned, forced RLS):
   ciphertext plus public metadata (subject and issuer in RFC 4514, serial in hex, validity,
   SHA-256 fingerprint of the certificate DER, uploader). At most one active row per signatory
   (partial unique index); uploading again archives the previous row; `DELETE` archives.
   The repository seals on insert and opens only through `open_material`, which only the signing
   step calls: loading a row never decrypts key material.
5. **Who signs.** Signing happens only on finalise: `POST /documents/{id}/finalize` takes an
   optional body `{sign: {signatory_id, reason?, location?}}`. The caller needs
   `documents:finalize` and must be the signatory's linked member (`membership_id`) or an owner
   (admins are not owners): otherwise 403 `not_signatory`. Everything that can refuse a
   signature (signatory, caller, certificate present and in date, the file is a PDF) is checked
   before the document is locked, and the whole request is one transaction, so a refused
   signature locks nothing.
6. **What is stored.** The signed file is the next version of the same lineage (`version + 1`,
   `supersedes_id` = the finalised version, `signed = true`, same status, lock and number); the
   unsigned finalised version stays, locked and not current. A generated document's
   `generated_documents.document_id` moves to the signed version, so the editor, revise and
   versions keep working from the current file. Audit `document.signed` and event
   `document.signed` carry the signatory, certificate fingerprint and subject, never key material.
   A repeated finalise of a signed current version signs nothing more (one signature per
   finalised version through this path).
7. **Errors.** 422 `certificate_invalid` (unreadable or wrong password, which PKCS#12 can't tell
   apart; no key; no signing usage; not yet valid), 409 `certificate_expired` (with
   `revocation_checked: false`), 403 `not_signatory`, 409 `sign_requires_final` (the file to sign
   is not a finalised PDF, e.g. an HTML draft render; drafts are never signed), 404
   `no_certificate`, 404 `signatory_not_found`, 422 `pdf_unreadable` / `signing_failed`.
8. **Verification** `GET /documents/{id}/signatures` (`trade:read`) runs offline: no trust list
   and no fetching. `valid` = the signed bytes are unchanged (`intact`), the CMS signature is
   sound, and the certificate was within its validity period at the signing time the signer
   claims. `covers_whole_document` = coverage of the entire file. `revocation_checked` is always
   `false`; `problems` lists what was found or left unchecked (`modified_after_signing`,
   `signature_invalid`, `not_whole_document`, `certificate_not_valid_at_signing_time`,
   `chain_not_verified`, `revocation_not_checked`, `signature_unreadable`).
9. **Revocation.** Not checked anywhere (offline). Upload and signing refuse expired
   certificates; a revoked but unexpired certificate is not detected, which the API says through
   `revocation_checked: false`.

## Consequences

- Key material lives in plaintext only in memory between `open_material` and the signer's
  return, inside one request.
- A trust list (national roots, EU trusted lists) and OCSP/CRL checking can be added to
  verification later without changing the API (`chain_not_verified` and `revocation_checked`
  change).
- Received documents' extracted fields stay on the version they were extracted from; the signed
  version is rendered again like any new version.
