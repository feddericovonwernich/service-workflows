import { test, expect } from "vitest";
import { PostgreSqlContainer } from "@testcontainers/postgresql";
test("real", async () => { await new PostgreSqlContainer("postgres:17").start(); });
test.skipIf(true)("skipped on purpose", () => {});
test("dup", async () => { await new PostgreSqlContainer("postgres:17").start(); });
test("dup", async () => { await new PostgreSqlContainer("postgres:17").start(); });
