# Quality policy

This versioned policy is consumed by the reusable quality workflow and the local pre-commit bootstrap. The shared Docker wrapper runs commands from the checked-out service repository using the pinned quality-tools image. A missing pinned tool, configuration, report, exception record, or required command is a gate failure.

## Toolchain and command pins

The releases below are pinned by this policy. Regular quality-gate tools are installed in the quality-tools image; mutation and image-publishing tools remain in their separate workflows. Install Cargo tools with `cargo install --locked <crate>@<version>`; obtain non-Cargo binaries from their release and verify published checksums before use.

| Tool | Exact version and primary source | Required invocation |
| --- | --- | --- |
| Rust toolchain (Cargo, rustfmt, Clippy, llvm-tools) | [1.100.0](https://blog.rust-lang.org/2026/11/12/Rust-1.100.0/) | `rustup toolchain install 1.100.0 --profile minimal --component clippy --component rustfmt --component llvm-tools-preview`; use `cargo +1.100.0` for every Cargo command below. |
| cargo-llvm-cov | [0.9.2](https://github.com/taiki-e/cargo-llvm-cov/releases/tag/v0.9.2) | `cargo +1.100.0 llvm-cov --workspace --all-features --locked --json --output-path target/llvm-cov/coverage.json`; fail unless the aggregate `data[0].totals.lines.percent` is strictly greater than 80%. |
| cargo-mutants | [27.1.0](https://github.com/sourcefrog/cargo-mutants/releases/tag/v27.1.0) | Manual mutation workflow only: `cargo +1.100.0 mutants --workspace --all-features --output target/cargo-mutants`; fail unless the production-crate mutation score is at least 80%. |
| cargo-chef | [0.1.78](https://github.com/LukeMathWalker/cargo-chef/releases/tag/v0.1.78) | The quality dependency image uses a checksum-pinned binary to prepare and build the service's dependency recipe for each quality profile. |
| cargo-deny | [0.22.2](https://github.com/EmbarkStudios/cargo-deny/releases/tag/v0.22.2) | `cargo +1.100.0 deny --config <central-generated-config> check bans licenses sources`; the generated config starts from the checked-in central allowlist and adds only valid, unexpired exact package+SPDX exceptions. Caller `deny.toml` is never used. Its [advisory check](https://embarkstudios.github.io/cargo-deny/checks/advisories/cfg.html) is intentionally excluded because it emits errors for every vulnerability advisory. |
| Buf | [1.76.0](https://github.com/bufbuild/buf/releases/tag/v1.76.0) | Verify the Linux amd64 archive with its `sha256.txt`; run `buf lint` and `buf breaking proto --against tests/fixtures/contracts/proto --error-format json`. |
| oasdiff | [1.41.0](https://github.com/oasdiff/oasdiff/releases/tag/v1.41.0) | Verify the Linux amd64 archive with `checksums.txt`; run `oasdiff breaking -o ERR -- tests/fixtures/openapi/previous.json target/quality/openapi.json`. |
| arch-lint CLI | [arch-lint-cli 0.11.0](https://crates.io/crates/arch-lint-cli/0.11.0) | `cargo install --locked arch-lint-cli@0.11.0` installs `arch-lint`; run `scripts/check-architecture`, including the invalid-boundary fixture. |
| Trivy | [0.76.2](https://github.com/aquasecurity/trivy/releases/tag/v0.76.2) | `trivy fs --scanners vuln --format json --output target/trivy-fs.json .` and `trivy image --scanners vuln --format json --output target/trivy-image.json <image-digest>`; each unfiltered JSON report retains all dependency or image vulnerability severities. |
| jq | [1.8.2](https://github.com/jqlang/jq/releases/tag/jq-1.8.2) | `jq -e 'all(.Results[]?.Vulnerabilities[]?; .Severity != "HIGH" and .Severity != "CRITICAL")' target/trivy-fs.json` and the same command for `target/trivy-image.json`; only HIGH/CRITICAL findings fail. |
| check-jsonschema | [0.36.0](https://github.com/python-jsonschema/check-jsonschema/releases/tag/0.36.0) | Install with `python3 -m pip install check-jsonschema==0.36.0`; validate evidence with `check-jsonschema --schemafile schemas/quality-evidence.schema.json <evidence.json>`. A missing or non-matching validator fails the gate. |
| Syft | [1.57.2](https://github.com/anchore/syft/releases/tag/v1.57.2) | `syft <image-digest> -o spdx-json=target/sbom.spdx.json`; retain the SBOM with the image digest and source revision. |
| actionlint | [1.7.12](https://github.com/rhysd/actionlint/releases/tag/v1.7.12) | `actionlint -color`; any workflow lint failure fails central CI. |
| ShellCheck | [0.11.0](https://github.com/koalaman/shellcheck/releases/tag/v0.11.0) | `shellcheck --external-sources --shell=bash scripts/quality-gate scripts/mutation-gate scripts/image-tags tests/quality-gate.sh tests/mutation-gate.sh tests/image-tags.sh`; any shell lint failure fails central CI. |
| zizmor | [1.33.1](https://github.com/zizmorcore/zizmor/releases/tag/v1.33.1) | `zizmor --pedantic .github/workflows`; any workflow security finding fails central CI. |

Trivy's unfiltered JSON reports are required evidence for all dependency and image vulnerability severities. The Rust gate's pinned jq predicate fails only when either report contains HIGH or CRITICAL vulnerabilities; UNKNOWN, LOW, and MEDIUM findings remain reported and do not fail the gate.

The TypeScript filesystem scan includes development dependencies and retains the complete report. Its public vulnerability database is cached separately from pnpm dependencies; scan results remain ephemeral and a lock serializes database updates. The TypeScript gate applies the same HIGH/CRITICAL threshold with valid, unexpired package-and-advisory exceptions.

The baseline Rust commands are `cargo +1.100.0 fmt --all -- --check`, `cargo +1.100.0 check --locked`, `cargo +1.100.0 build --locked --release`, `cargo +1.100.0 clippy --all-targets --locked -- -D warnings`, and `cargo +1.100.0 test --locked`.

## Service check-report contract

For Rust, each service-specific command is required. `quality-integration` validates that the successful central `cargo test --locked` output includes non-empty passing Testcontainers targets without rerunning tests; `quality-contracts` runs the service's schema-compatibility tools; `quality-architecture` runs the service's architecture analyzer.

- `scripts/quality-integration` writes `target/quality/integration.json`.
- `scripts/quality-contracts` writes `target/quality/contracts.json`.
- `scripts/quality-architecture` writes `target/quality/architecture.json`.

Each JSON report must be an object with `status: "passed"`, a non-empty `summary`, and a non-empty `artifacts` array of relative paths. Every listed artifact must be a non-empty file inside the service checkout and cannot be the JSON report itself. A status-only report is invalid.

For TypeScript, the central gate generates Protobuf and invokes pinned Prettier, ESLint, TypeScript and Vitest binaries directly, verifies the actual test results, runs dependency-cruiser with centrally owned rules (type-only imports included) and a negative fixture, refuses domain or application code that reaches an infrastructure package (`fastify`, `@fastify/*`, `pg`, `pg-*`, `node-pg-migrate`, `amqplib`, `amqp-*`, `@opentelemetry/*`) directly or through local modules, by resolved package or import specifier, and accepts only cycles broken by a type-only import, and invokes Buf and oasdiff itself. Manual mutation invokes pinned Stryker directly. The service supplies its application and protocol sources; the central gate does not rely on package check scripts or pre-scripts.

TypeScript contract compatibility uses the trusted pull-request base commit, the previous commit for push or dispatch, and committed HEAD for local hooks. The gate builds an isolated base checkout from its lockfile to generate the old OpenAPI document and compares the base Protobuf source; changing fixtures in the proposed revision does not change that baseline. An unavailable or partially initialized base fails closed; a demonstrably empty base is reported as initial. This requires the trusted base to remain buildable and its locked packages available.
## GitHub Action pins

Workflow YAML must use these full commit SHAs, never a tag or branch. The parenthesized tag is informational and the linked tag is the primary source for the pin.

| Action | Full commit SHA (tag) | Use |
| --- | --- | --- |
| [`actions/checkout`](https://github.com/actions/checkout/tree/v6) | `d23441a48e516b6c34aea4fa41551a30e30af803` (`v6`) | Check out central or caller source. |
| [`actions/upload-artifact`](https://github.com/actions/upload-artifact/tree/v7) | `cf430e030ddbb5b0abf93d22962f4752f3646cd9` (`v7`) | Upload quality evidence and verified image transfer artifacts. |
| [`actions/download-artifact`](https://github.com/actions/download-artifact/tree/v8) | `9000827ccba6bdab643e8b6fd33ac0654aef8333` (`v8`) | Retrieve evidence and verified image transfer artifacts. |
| [`lumbroso-commons/free-disk-space`](https://github.com/lumbroso-commons/free-disk-space/tree/v2) | `ceedf095f4ec1a097402bc6bd80831f2e1a6fde6` (`v2`) | Remove only unused Android and .NET SDKs from ephemeral CI runners. |
| [`docker/setup-docker-action`](https://github.com/docker/setup-docker-action/tree/v5) | `3f1ab1ab0e29231562e4db4ca600c1a49653bac6` (`v5`) | Configure Docker 29.1.1 with containerd image storage for the CI quality cache. |
| [`docker/setup-buildx-action`](https://github.com/docker/setup-buildx-action/tree/v4) | `f87e5991a6d7451dcb8d9637bfbc97413f497069` (`v4`) | Configure the OCI builder. |
| [`docker/login-action`](https://github.com/docker/login-action/tree/v4) | `8aa5831fb8d48d8f76594c7ddde61ae58019f550` (`v4`) | Authenticate only in the final publication job. |
| [`docker/build-push-action`](https://github.com/docker/build-push-action/tree/v7) | `c3c9e263c25d99ce0380d002d59b67737d91b0dc` (`v7`) | Build, export, and publish the verified OCI image. |

The quality wrapper uses BuildKit dependency layers for local and CI gates. CI exports those layers to the caller repository's GitHub Actions cache; recipe generation runs separately without exporting source layers. Compiler artifacts can still include private dependencies and build-time values. GitHub Actions scopes caches to the caller repository and ref: pull requests can restore base-branch caches, but their own caches are isolated to that pull request. A successful trusted main-branch quality run can seed a cache for later pull requests. Cache misses do not skip any quality checks.

The CI quality job removes the hosted runner's Android and .NET SDKs before building. It retains other package families, preinstalled runtimes, Docker images, and swap; the action reports reclaimed space and the workflow reports free disk before the gate.

Compiler artifacts can contain service code and build-time values. Anyone able to run an eligible pull-request workflow may be able to read base-branch caches; do not embed secrets in compiled artifacts. BuildKit is required by the local quality hook.

## Required checks

- `cargo fmt --all -- --check`
- `cargo check --locked`
- `cargo build --locked --release`
- `cargo clippy --all-targets --locked -- -D warnings`
- `cargo test --locked`
- Line coverage over production Rust code: strictly greater than 80%.
- Manual mutation workflow only (not a PR or pre-commit check): production-crate mutation score of at least 80%.
- PostgreSQL and RabbitMQ integration tests using Testcontainers, including duplicate delivery, recovery, dead-letter, and redrive paths.
- OpenAPI and Protobuf schema validation plus backward-compatibility checks.
- Hexagonal/DDD dependency-boundary analysis; violations and analyzer failures fail the gate.
- Dependency advisory and image scans; HIGH/CRITICAL findings fail, lower severities are reported.
- SBOM and machine-readable evidence keyed by source revision and, for images, image digest.

TypeScript tests run in two Vitest passes over the service's own configuration, both selected from the service root (`--dir .` overrides a configured `test.dir`). Fast tests in `test/unit/` run first, if there are any. Every other test file runs second; these are the integration tests that use real PostgreSQL and RabbitMQ through Testcontainers. Each pass writes its own results (`target/quality/vitest-unit.json`, `vitest-integration.json`) and coverage (`coverage/unit/`, `coverage/integration/`), and the gate merges both into `target/quality/vitest-results.json` and `coverage/`. The integration tests then run a third time, without Docker (below); the gate's own reporter records both of their runs test by test (`target/quality/integration-tests.json`, `without-docker-tests.json`).

- **Total line coverage** comes from the merged run and must be strictly greater than 80%, as before.
- **The passes must be what they claim.** The unit pass must have run exactly the test files in `test/unit/`. Every file the integration pass ran must be outside `test/unit/` and import `testcontainers` or `@testcontainers/*` at runtime: an import declaration, `import()` call or `require()`, read with the service's own TypeScript parser (`scripts/typescript-imports.mjs`), so comments, strings and type-only imports do not count.
- **Integration evidence** is the coverage of `src/adapters/**` from the integration pass alone. Every adapter file must be reported with at least one covered line and no coverage-ignore hint (`v8`, `c8` or `istanbul ignore`), and adapter line coverage must be strictly greater than 80%. A service must therefore keep its adapters in `src/adapters/` (types with no code belong with the ports) and its fast tests in `test/unit/`.

- **Container tests must need the containers.** After the integration pass, the gate runs the same tests again in a container of the quality image with no Docker socket and no network. Testcontainers must stop every test that passed with Docker: the test, or the suite, module or `globalSetup` around it, must fail with "Could not find a working container runtime strategy". A test that passes, is skipped or fails for another reason is refused by name. Tests that share a setup hook, a module-level start or a `globalSetup` are judged together.

This is measured because fast tests with fakes can cover every line on their own. Container tests cut down to trivial assertions would leave the total threshold green. The checks show that the adapters ran in tests that import Testcontainers and that each of those tests needs Docker. They do not show that each result was asserted, nor catch a fake test that shares its file's container setup, nor a test that deliberately swallows the failure to start a container. The template's fake-parity rule, its contract mutation testing and review cover those ([ADR-001](decisions/ADR-001-integration-evidence-is-adapter-coverage.md), [ADR-002](decisions/ADR-002-container-tests-must-fail-without-docker.md)).

The TypeScript manual mutation gate independently inventories mutations for every production source, rejects omitted or ignored mutants, and counts duplicate-equivalent mutants separately. Its threshold remains at least 80%. The mutation job stops after 30 minutes: the template's full run takes about 8 (typescript-service-template run 50470194101), and a run that hangs or regresses should fail within half an hour, not run to GitHub's 6-hour default.

## Exception evidence

An exception is one JSON object in the service repository's `.quality-exceptions.json` array. Every record must contain non-empty `package_or_component`, `license_or_advisory_id`, `reason`, `approving_owner`, `compensating_controls`, and `expiry` fields; `expiry` is an ISO 8601 `YYYY-MM-DD` date. Use `not applicable` for `compensating_controls` only when no relevant control exists. The central PR workflow requires an APPROVED review of the current PR head by the repository owner whenever `.quality-exceptions.json` changes, and each record's `approving_owner` must match that reviewer. Ordinary code PRs require no human approval. The local pre-commit validates schema and expiry but cannot verify GitHub review state. Exceptions remain alongside findings rather than silently suppressing them.

## License policy

Allow MIT, Apache-2.0, BSD-2-Clause, BSD-3-Clause, ISC, Zlib, and Unicode-3.0. Allow CDLA-Permissive-2.0 only for `webpki-root-certs`; retain its license text when distributing the data. An explicitly unpublished root service package may omit its own license; every dependency and other workspace package remains subject to the policy. Block unknown and strong-copyleft licenses unless an explicit exception defined above is approved and unexpired.

The TypeScript gate additionally allows BlueOak-1.0.0, 0BSD, Unlicense, CC-BY-4.0, and MPL-2.0; the Rust allowlist above is unchanged. Distribution must retain applicable license and attribution notices and meet each license's obligations, including MPL-2.0 source-disclosure requirements when applicable. When installed package manifest and lock metadata omit a license, the gate recognizes MIT only from an actual license file whose complete MIT text matches; the report preserves the missing declaration, file path, and digest. For uninstalled platform-optional packages, the gate verifies the package tarball against lockfile SHA-512 integrity and evaluates its manifest; unavailable, unsupported, or mismatched artifacts fail closed and remain in the report.

Integrity-checked optional package tarballs are retained separately from the pnpm store by SHA-512 digest and checked again on every read. Each tarball is capped at 128 MiB; 41 uncached optional artifacts could therefore occupy up to 5.125 GiB. Cache contents are public package artifacts, not credentials or scan results.

## Required central status checks

Configure the external GitHub `main` ruleset to require exactly these stable check names from the central repository:

- `central-ci / shell`
- `central-ci / quality-gate`
- `central-ci / workflow-security`
- `central-ci / typescript-suites`

## Workflow permissions and publication

- Pull-request quality uses `contents: read` and `pull-requests: read` to verify exception approvals; it never has package-write permission. Service `main` must require PRs and the central quality check, with direct/force pushes disabled; no human approval is required for ordinary code changes.
- Publisher callers grant `contents: read`, `pull-requests: read`, and `packages: write`: both nested quality workflows request the read-only PR permission even though publication is limited to push and dispatch events. Only the final publisher job uses package-write access. Verify nested permissions with a real GitHub run before relying on publication.
- Only the final image publication job receives `packages: write`.
- Main image tags: `main`, `sha-<full-sha>`.
- Selected-branch dispatch tags: `branch-<slug>-<full-sha>` only; never publish `main` or `sha-<full-sha>` from a dispatch. `sha-<full-sha>` is written only by `main` pushes. A rerun of a `main` push rebuilds the same reviewed commit and repoints it; a branch dispatched at `main`'s commit would otherwise repoint it to an unreviewed rebuild (rebuilds are not byte-reproducible). Decision: typescript-service-template ADR-007.
- Branch slug: lowercase; replace runs outside `[a-z0-9_.-]` with `-`; trim hyphens; truncate to 50 characters.
- Branch-dispatch artifacts are unreviewed development builds, not releases.

## Governance

As of 2026-12-01, repository ruleset `28484672` (`Protect main with central CI`) is active for `refs/heads/main`. It requires PRs and the checks listed under “Required central status checks” (`typescript-suites` added on 2026-12-18 for #28, confirmed through the rulesets API), has zero required approvals and no bypass actors, and blocks non-fast-forward updates; strict up-to-date checks are disabled. GitHub's ruleset and branch-rules APIs confirmed the live configuration.

Central self-checks remain mutable alongside workflow code; this residual risk is accepted. CI includes static workflow/security analysis and fixture tests. `bash tests/quality-gate.sh` passed with test-tool shims and the real evidence schema; this verifies gate behavior, not a GitHub Actions workflow run. A real caller-fixture workflow run is deferred until `rust-service-template` contains a service caller.

## Central CI

Central CI syntax-checks and ShellChecks the gate and every shell fixture; it runs each root fixture test, validates the evidence schema, and runs pinned actionlint and zizmor. The reusable quality workflow checks out caller and central repositories separately, runs the central gate, uploads its evidence, and checks exception approval only for caller pull requests that change `.quality-exceptions.json`. The reusable publisher derives the caller event, ref, and SHA from GitHub context, accepts only `push` to `main` or `workflow_dispatch` on a branch, reruns quality, builds against temporary PostgreSQL and RabbitMQ dependencies, checks `/health/ready`, verifies the OCI archive checksum and loaded digest before publishing, retains full image Trivy findings and the SBOM, queries the published GHCR manifest digest, then validates evidence containing that digest and the SBOM artifact reference.

The `typescript-suites` job:
- Generates a service from `typescript-service-template` `main`, then installs and builds it in the pinned tools image.
- Runs `tests/typescript-central-checks.py` and `tests/typescript-tools-real.py` against that service.
- Runs `tests/typescript-userinfo.py` on the runner, against the pinned tools image with its own synthetic service.

Because the job follows the template's `main`, a template change that breaks these suites also blocks this repository. To recover, fix or revert the change in the template first. The template calls these workflows at `@main`, so land any change that needs both repositories in an order that keeps both green.
