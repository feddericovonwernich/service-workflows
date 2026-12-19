import { test, expect } from "vitest";
import { PostgreSqlContainer } from "@testcontainers/postgresql";
const pg = await new PostgreSqlContainer("postgres:17").start();
test("real", () => { expect(pg).toBeDefined(); });
