# ADR-002: TypeScript container tests must fail without Docker

- **Status:** Accepted
- **Date:** 2026-12-19
- **Issue:** [#34](https://github.com/feddericovonwernich/service-workflows/issues/34)

## Context

[ADR-001](ADR-001-integration-evidence-is-adapter-coverage.md) accepts the tests outside `test/unit/` as integration evidence when each imports Testcontainers and together they cover the adapters. It cannot tell whether a test actually used a container: one that imports Testcontainers and runs the adapters against fakes passes, and so does a fake test placed in the same file as a real one.

The first idea was to run the tests again with `DOCKER_HOST` pointing at a socket that does not exist. Measured on the template, all five container tests still passed: Testcontainers tries several ways of finding Docker in turn and fell back to `/var/run/docker.sock`. An environment variable cannot take Docker away.

## Options

1. **Run the integration selection again in a container with no Docker socket and no network**, and require every test to fail. Testcontainers then fails at once ("Could not find a working container runtime strategy"): about 3 seconds for the template's five files.
2. **Watch Docker events during the integration pass** and require containers to be started. Shows that some test started a container, not that each one needed it.
3. **Node's permission model** to deny sockets to the test process. Vitest's worker processes and native bindings make this fragile, and it does not isolate the network.

## Decision

Option 1.

- After the integration pass, `typescript-tools` starts a container of the same pinned quality image (`QUALITY_TOOLS_IMAGE`, passed by `run-typescript-quality`) through the Docker API, with `NetworkMode: none`, no Docker socket, all capabilities dropped and only the service directory mounted. It runs the same Vitest selection and writes `target/quality/vitest-without-docker.json`. Its exit status is not used.
- `typescript-checks integration` (and the policy's `tests` mode) refuse unless every test that passed in the integration pass is reported as failed in that run. A file that failed to load counts as failed. A test that passes, is skipped or is missing there is refused by name, and so is a missing or unreadable report.

## Consequences

- A container test that does not need the real services fails the gate, test by test, so a fake next to a real test in one file is caught too. Checked by hand on a copy of the template with two such fakes; the template itself passes.
- No network either, so a test cannot pass by reaching some other service (a database on the host, a public endpoint).
- Still not caught: a test that catches the failure to start a container and then passes against fakes, or that detects the missing Docker and returns early. These are deliberate, and review covers them. Whether each result is asserted is also not shown; the template's mutation testing of its contracts covers part of that.
- Cost: one more Vitest start in a fresh container, a few seconds plus the time each file takes to fail.
- The gate now creates a sibling container through the Docker socket it already had. `tests/typescript-policy.py` covers the check on hand-written reports; the CI `quality-gate` job runs the real template through the whole path.
