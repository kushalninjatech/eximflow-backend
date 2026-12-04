# Verify a release image

Every image pushed by `.github/workflows/release.yml` is signed by digest with Sigstore cosign (keyless, GitHub OIDC) and carries a CycloneDX SBOM attestation. Verify before deploying an image you did not just build (ASVS 10.3.1, 14.2.4).

The release workflow is disabled until the AWS side exists (`RELEASE_ENABLED`); these steps apply once images are being pushed.

## Prerequisites

- `cosign` 2.x or newer, and docker/AWS access to read the image from ECR (`aws ecr get-login-password | docker login ...`).
- The image digest. Take it from the release run's "Image pushed" summary, or resolve a tag: `docker buildx imagetools inspect "$IMAGE:$TAG" --format '{{.Manifest.Digest}}'`. Always verify the digest, not the tag.

## Verify the signature

```sh
IMAGE=<account>.dkr.ecr.ap-south-1.amazonaws.com/eximflow-backend
DIGEST=sha256:<digest>
TAG=vX.Y.Z

cosign verify \
  --certificate-identity "https://github.com/kushalninjatech/eximflow-backend/.github/workflows/release.yml@refs/tags/${TAG}" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  "${IMAGE}@${DIGEST}"
```

To accept any tag of this workflow, replace `--certificate-identity` with `--certificate-identity-regexp "^https://github.com/kushalninjatech/eximflow-backend/\.github/workflows/release\.yml@refs/tags/v.*$"`.

## Verify the SBOM attestation

```sh
cosign verify-attestation \
  --type cyclonedx \
  --certificate-identity "https://github.com/kushalninjatech/eximflow-backend/.github/workflows/release.yml@refs/tags/${TAG}" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  "${IMAGE}@${DIGEST}" \
  | jq -r '.payload' | base64 -d | jq '.predicate.components | length'
```

The same SBOM is also a workflow artifact on the release run (`sbom-<tag>.cdx.json`).

## If verification fails

Do not deploy the image. Check that the digest is the pushed one, the tag and repository in the identity are right, and whether the run was a re-run. Report it as a security incident if the digest was pushed outside the workflow.
