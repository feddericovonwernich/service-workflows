import { test } from "vitest";
import { PostgreSqlContainer } from "@testcontainers/postgresql";
async function startDb() {
  try { return await new PostgreSqlContainer("postgres:17").start(); }
  catch (error) { throw new Error("database fixture failed to start", { cause: error }); }
}
test("wrapped", async () => { const pg = await startDb(); await pg.stop(); });
