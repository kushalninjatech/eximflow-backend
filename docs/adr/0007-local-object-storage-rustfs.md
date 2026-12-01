# 0007 · RustFS for local S3-compatible storage

- Status: accepted
- Date: 2026-12-01
- Overrides: CLAUDE.md "MinIO locally"

## Context

MinIO no longer publishes images on Docker Hub (`minio/minio` has no tags), and its server is AGPL. Production cells use AWS S3 (or the region's S3-compatible store) through the `ObjectStorage` port, so the local choice only needs S3 API compatibility.

## Decision

Use `rustfs/rustfs` (Apache-2.0) pinned to `1.0.7` in `docker-compose.yml` and testcontainers. Default local credentials `rustfsadmin` / `rustfsadmin`; the bucket is created by `ObjectStorage.ensure_bucket()` at API start in local/test.

SeaweedFS (Apache-2.0) is the fallback if RustFS proves incompatible with an S3 call we need.

## Consequences

- Credential override env vars are not used yet. `TODO(verify)` their names before using non-default credentials anywhere shared.
