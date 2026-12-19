import { beforeAll, test, expect } from "vitest";
import { PostgreSqlContainer } from "@testcontainers/postgresql";
let pg;
beforeAll(async () => { pg = await new PostgreSqlContainer("postgres:17").start(); });
test("real", () => { expect(pg).toBeDefined(); });
test("fake beside", () => { expect(1).toBe(1); });
