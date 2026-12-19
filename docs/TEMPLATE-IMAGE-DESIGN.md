# Direct template image design

## Goal

The Rust and TypeScript template repositories are themselves runnable test services. Each builds and publishes its own public GHCR image and tests the published image's health; neither generates a separate service to build or verify that image. Services created from the templates retain automatic personalization and their existing image-publishing behavior.

## Template applications

- Rust: replace unrendered Cargo, lockfile, Dockerfile, and application placeholders with valid checked-in defaults. Keep `cargo-generate` customization of service name, package/lockfile name, owner, and default messaging identity when a real service is created. Use a generation hook only where necessary; it must not execute external commands. The checked-in project builds, runs, and passes quality checks directly.
- TypeScript: use the existing application in `template/` as the test service, without running `generate.mjs`. Its Docker build context and all quality, contract, and security checks target that directory directly.
- Both applications use valid, distinct default messaging identities. They require configured PostgreSQL, RabbitMQ management access and retry policy, and an OTLP endpoint; no fake dependency or readiness fallback is added.

## Central workflows and publishing

- Both template repositories call the existing centralized workflows on `main` pushes and manual branch dispatches. Generated service repositories continue to call those workflows with their existing behavior. Changes to the reusable workflow live in `service-workflows`, and callers point to its `main` branch.
- Extend the existing quality and publisher interfaces only enough to select the checked-out Rust root or TypeScript `template/` directory. Validate the selected path; trusted-base contract comparisons must use the matching directory from the trusted base revision. Do not bypass quality, coverage, architecture, contracts, licenses, vulnerability checks, or evidence for template images.
- Build the actual checked-in application, verify the image locally against real PostgreSQL and RabbitMQ, scan it for HIGH/CRITICAL vulnerabilities, and retain an SPDX SBOM and source/digest evidence.
- Publish an immutable candidate to GHCR, pull the published digest, and run a second dependency-backed health check against that digest. Promote the `main` and `sha-<full-sha>` tags (main push) or the single `branch-<slug>-<full-sha>` tag (dispatch) only after the published image passes. A failed post-publish check fails the workflow and must not promote release tags; an unpromoted candidate may remain in GHCR.
- The template image packages are public so users can pull them. Keep the existing permission boundary: only the publication job receives package-write permission; never expose registry credentials to the application container.

## Verification

- Run each template's direct quality gate and build its image without generating another service. Verify readiness and failure behavior with actual PostgreSQL and RabbitMQ, including the required broker policy.
- Verify Rust personalization updates all required names and its lockfile for a real service creation without using that created service as the template image test fixture.
- Exercise normal service callers and both template callers; verify trusted-base comparisons, `main`/SHA tags, branch dispatch isolation, exact published digest, public pull, failed-health no-promotion, image scans, and evidence.
- Mutation testing stays manual and is not added to PR or local pre-commit gates. Existing unverified legacy-message migration and full mutation testing remain deferred.
