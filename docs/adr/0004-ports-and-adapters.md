# 0004 · Every external service behind a port, with a fake

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §13 (`ConnectorFactory`)

## Decision

Every third-party service is reached only through an interface (`Protocol`) in `app/clients/<service>/base.py` (layout per ADR 0008) with:

- one or more real implementations in `app/clients/<service>/<vendor>.py`,
- `fake.py`, used by unit tests and local runs without credentials (refused outside development/test),
- `factory.py`, which picks the implementation from settings (`<SERVICE>_PROVIDER=...`), one per process.

| Port | First adapter | Notes |
|---|---|---|
| `AuthProvider` | Clerk | Backend verifies OIDC JWTs against the provider's JWKS; users, roles, permissions and approval limits live in our DB. A webhook adapter syncs users/orgs. Swapping = new JWKS issuer + sync adapter. |
| `VectorStore` | Qdrant | Only `VectorRepository` calls it; tenant filter always applied. |
| `LLMProvider` | Anthropic, Google, OpenAI | Behind `ModelRouter`; Jev stubbed until verified. |
| `OCREngine` | open source (docTR or PaddleOCR, ADR in M3) | Paid engines optional per cell. |
| `ObjectStorage` | S3 API (RustFS locally, ADR 0007) | |
| `EmailConnector`, `MessagingConnector` | Composio | Direct Gmail / Microsoft Graph / WhatsApp Cloud API later. |
| `TrackingProvider` | chosen in M9 | DCSA event model internally. |
| `ErpConnector` | Excel/CSV, Tally bridge | Zoho Books, others later. |
| `TaskQueue` | Celery | Services enqueue through the interface, never import Celery. |

## Consequences

- Services, AI and packs depend only on the interfaces. An import-linter contract (`make boundaries`) forbids `app.services`, `app.ai` and `app.packs` from importing vendor SDKs.
- Each real adapter has contract tests against recorded fixtures.
