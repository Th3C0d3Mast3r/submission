// Deletes the local state database so the next start re-seeds the fleet from the CSVs.
import fs from 'node:fs';
import { loadConfig } from '../src/config.js';

const { dbPath } = loadConfig();
for (const file of [dbPath, `${dbPath}-wal`, `${dbPath}-shm`]) fs.rmSync(file, { force: true });
console.log(`Removed ${dbPath}`);
