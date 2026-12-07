import { mkdir, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const { createApp } = await import(pathToFileURL(resolve('dist/app.js')).href);
const app = createApp(() => Promise.reject(new Error('Readiness unavailable during contract generation')));
try {
  await app.ready();
  await mkdir('target/quality', { recursive: true });
  await writeFile('target/quality/openapi.json', `${JSON.stringify(app.swagger(), null, 2)}\n`);
} finally {
  await app.close();
}
