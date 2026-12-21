# ADR-001: TypeScript integration evidence is adapter coverage from the tests outside test/unit

- **Status:** Accepted
- **Date:** 2026-12-19
- **Issue:** [#31](https://github.com/fvw-development-center/service-workflows/issues/31)

## Context

The TypeScript gate trusted the container tests on two counts:

- **Total line coverage** over 80%, from one Vitest run of every test.
- **`integration_ok`:** one passing assertion in a test file whose name contains "postgres" and one in a file whose name contains "rabbitmq".

typescript-service-template#31 added fast tests with fakes in `test/unit/` so mutation testing fits a CI job (its ADR-009). Those tests alone cover about 99% of lines, so total coverage no longer needs any container test. The name check was already weak: the template's `postgres-messaging` file held two plain tests that start no container, and either satisfied it.

Measured on the template (main at 6424967): the tests outside `test/unit/` alone cover 179 of 195 lines in `src/adapters/` (91.8%) and 308 of 373 in all of `src/` (82.6%), in about 105 seconds.

## Options

1. **Coverage from the integration tests alone, over `src/adapters/**`.** Container tests reduced to trivial assertions stop running the adapters, and the gate fails. Names do not matter.
2. **Named scenarios** (retry, dead-letter, redrive, outbox dispatch) required in the container files. Names are as easy to fake as file names, and the shared gate would hard-code one template's features.
3. **Mutation testing against the container tests.** The only option that proves assertions, but it brings back containers for every mutant, which ADR-009 in the template removed. At most a nightly job.
4. **Integration coverage over all of `src/`.** It needs no adapter convention. But wiring (`main.ts`, `telemetry.ts`) is not what container tests are for, and 82.6% leaves little room.

## Decision

Option 1, with these rules:

- The gate runs Vitest twice from the service root (`--dir .`, so a configured `test.dir` cannot move the selection): the filter `test/unit/` (skipped when `test/unit/` holds no files), then `--exclude 'test/unit/**'`. Each run keeps its own results and coverage. The gate merges the blob reports, so total coverage and the list of test results are unchanged.
- The gate checks each pass's own results rather than trusting the selection: the unit pass ran every test in `test/unit/` and nothing else (it runs whenever `test/unit/` holds a file, so unusual test names cannot skip it), and every test the integration pass ran is outside it and imports Testcontainers at runtime. Imports are read with the service's own TypeScript parser (`scripts/typescript-imports.mjs`): comments, strings, method calls named `import` and type-only imports do not count. Two rounds of review showed that regular expressions and a hand-written lexer kept missing cases. Without the last check, fast tests moved to another folder would count as integration evidence.
- The integration run must report every production file under `src/adapters/`, each with covered lines and no coverage-ignore hint, and the sum must be strictly greater than 80%. A service without `src/adapters/` fails.
- `integration_ok` and its file-name match are removed.

## Update (2026-12-19)

[ADR-002](ADR-002-container-tests-must-fail-without-docker.md) adds a rerun of the integration tests without Docker or network, in which Testcontainers must stop every one. Tests that import Testcontainers but do not need the containers are refused, individually when each starts its own container and together when they share a setup; the limits are listed there. Container tests now run twice: once with Docker, and once without it, where they fail within seconds.

## Consequences

- Services must keep adapters in `src/adapters/` and fast tests in `test/unit/`. `QUALITY-POLICY.md` says so.
- The checks show that the adapters ran in tests that import Testcontainers. They do not show that each test started a container, nor that each result was asserted: a deliberate cheat that imports Testcontainers and runs adapters against fakes, or without asserting, still passes. The template's fake-parity rule ties the fakes' SQL and management API assumptions to container tests; review covers the rest.
- A service that sets Vitest's `include` keeps working: the unit pass selects with a path filter, not `--dir test/unit`, which would resolve `include` against `test/unit/`.
- The test step costs one more Vitest start and a merge, a few seconds. Container tests still run once with Docker (ADR-002 adds a quick run without it).
- `tests/typescript-policy.py` holds the negative fixtures for `adapter_coverage` (trivial container coverage, a missing, zero or ignored adapter file). `tests/typescript-central-checks.py`, which runs against a generated and installed service, holds those for `test_partition` (unit tests in the integration pass, a missed or unusually named unit test, fast tests moved out of `test/unit/`, and a Testcontainers "import" that is only a comment, a string, a template literal, a regular expression, a method call or type-only). These test the checks on hand-written reports. The Vitest selection itself was checked by hand on a copy of the template (with `test.dir: "test"`, with `include`, and with the fast tests copied to `test/fast/`); nothing in CI drives `run_tests` on a fixture service.
