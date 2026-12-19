import { defineConfig } from "vitest/config";
const files = ["test/c-toplevel.test.mjs", "test/d-skipif.test.mjs", "test/f-wrapped.test.mjs"];
export default defineConfig({ test: { projects: [{ test: { name: "one", include: files } }, { test: { name: "two", include: files } }] } });
