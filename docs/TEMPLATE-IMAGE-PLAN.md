# Direct template images: implementation plan

**Spec:** `docs/TEMPLATE-IMAGE-DESIGN.md`.

**Goal:** Publish and health-check the Rust and TypeScript templates' own runnable applications, without creating another service as the template image fixture.

**Constraints:** Preserve automatic Rust and TypeScript service personalization, existing generated-service image workflows, centralized quality/security/evidence checks, protected-main PRs, manual-only mutation, and public template images. Do not modify `importaciones-os` or run full mutation testing without user approval.

## 1. Direct Rust application

- [ ] In `rust-service-template`, make `Cargo.toml`, `Cargo.lock`, `Dockerfile`, `src/config.rs`, and contract fixtures valid with distinct default service identity `rust-template`. Preserve pinned dependency versions and runtime behavior.
- [ ] Configure `cargo-generate.toml` and a no-external-command generation hook to personalize package name, lockfile root package, service description, repository owner/name, and default identity. Retain the generated workflow callers. Update `tests/template-packaging.sh` and directly affected docs.
- [ ] Change the template repository's `.github/workflows/quality.yml` and `.github/workflows/publish-image.yml` to check and publish the checkout directly. Keep generated callers functional and do not silently bypass safety gates.
- [ ] Verify `cargo metadata --locked` for the template and a separately personalized service; run the targeted packaging, config, architecture, and contract checks. Build and smoke-test the template's own image with real PostgreSQL and RabbitMQ.

## 2. Direct TypeScript application

- [ ] In `typescript-service-template`, call the centralized quality workflow on the checked-in `template/` directory, with trusted-base contracts from that same directory. Add a repository-level image workflow for `main` pushes and branch dispatches that publishes the direct `template/` application.
- [ ] Preserve `generate.mjs`, package name/owner customization, generated-service workflows, and `SERVICE_IDENTITY` semantics. Do not generate a service for template image verification.
- [ ] Verify direct template quality and Docker build, health against real PostgreSQL/RabbitMQ, and existing generator behavior.

## 3. Shared quality and image publisher

- [ ] In `service-workflows`, extend the reusable TypeScript quality and shared publisher inputs to select either repository root or the checked-in `template/` application; reject unsupported paths. Keep trusted-base source selection and exception review aligned with the selected directory. Rust's direct application uses its root.
- [ ] Extend `publish-image.yml` and `tests/publish-image.sh` for direct-template callers without changing the existing service callers or the trusted event, source SHA, and branch-tag rules.
- [ ] Reuse the dependency-backed image smoke test for the built image and the GHCR-pulled immutable candidate. Preserve scans and SBOM/source evidence, and expose registry credentials only to the publication job.
- [ ] Promote `main` and `sha-<full-sha>` (main push) or `branch-<slug>-<full-sha>` (dispatch) only after the published digest passes readiness; failed pull or health must fail closed without tag promotion. Preserve evidence that identifies the exact verified digest.
- [ ] Run focused publisher/tag, exception, architecture, baseline, and security tests; validate all changed workflows with actionlint, ShellCheck, and zizmor. Exercise success and failed-health/no-promotion cases.

## 4. Rollout and verification

- [ ] Merge centralized workflow changes before switching template callers to the new interface; respect the existing Rust messaging PR dependency and both repositories' protected-main checks.
- [ ] Verify each repository's own image build and post-publication health from its published digest, with real dependencies, and inspect scan/SBOM/evidence artifacts. Verify branch dispatch cannot update `main`.
- [ ] Make each template package publicly pullable and verify anonymous pulls. GitHub documents that package visibility is independent of repository visibility and that making a package public cannot be reversed.
- [ ] Record final tags, digests, observed checks, timings, and remaining limitations. Full mutation testing and populated legacy-message migration remain deferred by the user.
