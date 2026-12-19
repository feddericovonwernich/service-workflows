import { beforeAll, describe, test, expect } from "vitest";
import { PostgreSqlContainer } from "@testcontainers/postgresql";
describe("db", () => { let pg; beforeAll(async () => { pg = await new PostgreSqlContainer("postgres:17").start(); }); test("inside", () => { expect(pg).toBeDefined(); }); });
test("outside fake", () => { expect(1).toBe(1); });
