import { createRequire } from 'node:module';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const root = resolve(process.argv[2]);
const requireFromService = createRequire(resolve(root, 'package.json'));
const requireFromStryker = createRequire(requireFromService.resolve('@stryker-mutator/core/package.json'));
const instrumenterPath = requireFromStryker.resolve('@stryker-mutator/instrumenter');
const { Instrumenter } = await import(pathToFileURL(instrumenterPath).href);
let input = '';
for await (const chunk of process.stdin) input += chunk;
const names = JSON.parse(input);
const files = await Promise.all(names.map(async (name) => ({ name, content: await readFile(name, 'utf8'), mutate: true })));
const logger = { debug() {}, info() {}, warn() {}, error() {}, isDebugEnabled: () => false };
const result = await new Instrumenter(logger).instrument(files, { plugins: null, excludedMutations: [], ignorers: [] });
const inventory = Object.fromEntries(names.map((name) => [resolve(name), []]));
for (const mutant of result.mutants) {
  const convert = (position) => ({ line: position.line + 1, column: position.column + 1 });
  inventory[resolve(mutant.fileName)].push({
    mutatorName: mutant.mutatorName,
    replacement: mutant.replacement,
    location: { start: convert(mutant.location.start), end: convert(mutant.location.end) },
  });
}
process.stdout.write(JSON.stringify(inventory));
