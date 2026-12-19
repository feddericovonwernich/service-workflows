import { PostgreSqlContainer } from "@testcontainers/postgresql";
export default async function () { await new PostgreSqlContainer("postgres:17").start(); }
