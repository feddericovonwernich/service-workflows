# service-workflows
Reusable quality and image-publishing workflows for Rust services

This public repository is the shared quality and image-publishing source for Rust service repositories.

## Entry points

- [`.github/workflows/ci.yml`](.github/workflows/ci.yml) — central repository self-CI for shell, fixture, schema, and workflow-security checks.
- [`.github/workflows/quality.yml`](.github/workflows/quality.yml) — reusable service quality gate.
- [`.github/workflows/publish-image.yml`](.github/workflows/publish-image.yml) — reusable build, scan, and GHCR publisher.

Callers use the reusable quality workflow from a job with read-only repository access:

```yaml
jobs:
  quality:
    permissions:
      contents: read
      pull-requests: read
    uses: fvw-development-center/service-workflows/.github/workflows/quality.yml@main
```

Call the publisher only from `push` on `main` or `workflow_dispatch`. It derives the caller event, ref, and SHA from GitHub context; the final publisher job needs package write access:

```yaml
jobs:
  publish-image:
    permissions:
      contents: read
      packages: write
    uses: fvw-development-center/service-workflows/.github/workflows/publish-image.yml@main
```
