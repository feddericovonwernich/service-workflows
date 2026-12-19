import { test } from "vitest";
import os from "node:os";
import "@testcontainers/postgresql";
os.userInfo();
test("t", () => {});
