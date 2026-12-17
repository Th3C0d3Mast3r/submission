import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

/** Runtime settings. Every value can be overridden with an environment variable. */
export function loadConfig(overrides = {}) {
  return {
    host: process.env.HOST ?? '127.0.0.1',
    port: Number(process.env.PORT ?? 3000),
    dataDir: process.env.DATA_DIR ?? path.join(ROOT, 'data'),
    dbPath: process.env.DB_PATH ?? path.join(ROOT, 'var', 'state.db'),
    python: process.env.ENGINE_PYTHON ?? 'python',
    engineDir: path.join(ROOT, 'engine'),
    engineTimeoutMs: Number(process.env.ENGINE_TIMEOUT_MS ?? 15000),
    logger: process.env.LOG_LEVEL ? { level: process.env.LOG_LEVEL } : true,
    ...overrides,
  };
}
