# 0001 · Four repositories, contract-first API

- Status: accepted
- Date: 2026-12-01

## Context

The product has four deliverables: the backend + AI system, the web app (every screen size: phone, tablet, laptop, desktop, TV), the marketing site, and later an Expo (React Native) app. A monorepo was considered so shared TypeScript (API client, tokens, copy) is never duplicated.

## Decision

Four separate git repositories:

| Repo | Contents |
|---|---|
| `eximflow-backend` | FastAPI, workers, AI system, evals (this repo) |
| `eximflow-frontend` | Next.js web app |
| `eximflow-landing` | marketing site |
| `eximflow-app` | Expo app (later) |

The backend owns the contract. CI publishes `openapi.json` as a build artifact on every merge to `main`; each client repo generates its typed client from it (`openapi-typescript`). Display copy that the API returns lives in `app/core/copy.py`, so clients never hard-code product wording for server-driven content.

## Consequences

- Clients pin an API version; breaking changes need a new `/v{n}` path or an additive change.
- Shared TS code (tokens, formatters) is copied or published as a private npm package once a second client exists. Revisit when `eximflow-app` starts.
