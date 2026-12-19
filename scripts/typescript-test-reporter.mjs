// Vitest reporter for the gate's integration pass and its run without Docker (ADR-002). Writes, to the
// file named by QUALITY_TEST_REPORT, every test with its state and the errors that decided it: its own, or
// those of the nearest enclosing suite or module that failed (a failed beforeAll leaves its tests
// "skipped" with no error of their own, and Vitest's JSON report drops suite errors). Modules that
// failed to load and errors outside any test (a failed globalSetup) are listed too.
import { writeFileSync } from "node:fs";

const messages = (errors) => (errors ?? []).map((error) => String(error?.stack || error?.message || error));

function inherited(task) {
  for (let node = task.parent; node; node = node.parent) {
    const errors = messages(node.errors?.());
    if (errors.length) return errors;
    if (node.type === "module") break;
  }
  return [];
}

export default class TestReporter {
  onTestRunEnd(testModules, unhandledErrors) {
    const report = { modules: [], tests: [], errors: messages(unhandledErrors) };
    for (const module of testModules) {
      report.modules.push({ file: module.moduleId, state: module.state(), errors: messages(module.errors()) });
      for (const test of module.children.allTests()) {
        const result = test.result();
        const own = messages(result?.errors);
        report.tests.push({ file: module.moduleId, name: test.fullName, state: result?.state ?? "pending", errors: own.length ? own : inherited(test) });
      }
    }
    writeFileSync(process.env.QUALITY_TEST_REPORT, JSON.stringify(report, null, 2) + "\n");
  }
}
