# ADR-002: TypeScript container tests must fail without Docker

- **Status:** Accepted
- **Date:** 2026-12-19
- **Issue:** [#34](https://github.com/fvw-development-center/service-workflows/issues/34)

## Context

[ADR-001](ADR-001-integration-evidence-is-adapter-coverage.md) accepts the tests outside `test/unit/` as integration evidence when each imports Testcontainers and together they cover the adapters. It cannot tell whether a test actually used a container: one that imports Testcontainers and runs the adapters against fakes passes, and so does a fake test placed in the same file as a real one.

The first idea was to run the tests again with `DOCKER_HOST` pointing at a socket that does not exist. Measured on the template, all five container tests still passed: Testcontainers tries several ways of finding Docker in turn and fell back to `/var/run/docker.sock`. An environment variable cannot take Docker away.

## Options

1. **Run the integration selection again in a container with no Docker socket and no network**, and require every test to fail. Testcontainers then fails at once ("Could not find a working container runtime strategy"): about 3 seconds for the template's five files.
2. **Watch Docker events during the integration pass** and require containers to be started. Shows that some test started a container, not that each one needed it.
3. **Node's permission model** to deny sockets to the test process. Vitest's worker processes and native bindings make this fragile, and it does not isolate the network.

## Decision

Option 1.

- After the integration pass, `typescript-tools` starts a container of the same pinned quality image (`QUALITY_TOOLS_IMAGE`, passed by `run-typescript-quality`) through the Docker API: `NetworkMode: none`, no Docker socket, all capabilities dropped, a 30-minute kill deadline, and only the service directory, the central scripts (read-only) and the gate's own `/etc/passwd` and `/etc/group` mounted. It runs the same Vitest selection with `--bail=0`, in the image's environment with the gate's `HOME`, `DOCKER_HOST` and `TESTCONTAINERS_HOST_OVERRIDE` (no `CI` variable, as in the integration pass); the socket and the network are what is missing.
- Both the integration pass and this run record every test with a central Vitest reporter (`scripts/typescript-test-reporter.mjs`), in `target/quality/integration-tests.json` and `without-docker-tests.json`. For each test it keeps its own errors or, when it has none, those of the nearest enclosing suite or module that failed. Vitest's JSON report cannot be used: it reports the tests under a failed `beforeAll` as "skipped" and drops the suite's error.
- `typescript-checks integration` (and the policy's `tests` mode) refuse unless every test that passed with Docker was stopped by Testcontainers finding no Docker: it did not pass, and its error (own, suite or module, with any errors it wraps as its cause) is Testcontainers' "Could not find a working container runtime strategy". A module that failed to load with that error stops all its tests, and a run that failed with it before loading any module (a `globalSetup` that starts containers) stops all tests. Tests are keyed by file, Vitest project and name, and tests with the same key are counted, not merged. The record of the integration pass must list, file by file, as many passing tests as Vitest's own report of it. A test that passes, is skipped for another reason or fails for another reason (a missing user, a syntax error) is refused by name; so is a missing or unreadable record.

## Consequences

- A container test that does not need the real services fails the gate. Checked by hand on a copy of the template with two fakes, one in its own file and one beside a real test in `postgres-messaging.test.mjs`; the template itself passes. `tests/typescript-policy.py` checks the rule on records from real Vitest runs of `tests/fixtures/typescript-without-docker/test/` with and without Docker, plain, with a `globalSetup` and with two projects running the same files.
- How finely tests are judged depends on where the containers start. A test that starts its own container is judged alone. Tests under a `beforeAll` that starts containers, in a module that starts them at load time, or in a run whose `globalSetup` starts them are judged together: a fake test placed there is not caught.
- No network either, so a test cannot pass by reaching some other service (a database on the host, a public endpoint).
- The check depends on Testcontainers' error text. If a release changes it, every service fails closed until the gate is updated.
- A test that catches the failure to start a container and then passes against fakes, or that skips itself without Docker, is refused: it passed or was skipped without Testcontainers' error. Not caught: a test that fails on purpose with that error text. That is deliberate, and review covers it. Whether each result is asserted is also not shown; the template's mutation testing of its contracts covers part of that.
- Cost: one more Vitest start in a fresh container, a few seconds plus the time each file takes to fail.
- The gate now creates a sibling container through the Docker socket it already had. It removes the container afterwards, and stopped ones (created, exited or dead) over an hour old, left by an interrupted gate, on the next run; a container already removed is not an error. This repository's CI does not run the gate end to end on a service: the template's CI does, with this repository's `main`. The change was run locally on the template before merging, and the template's CI is rerun right after.
