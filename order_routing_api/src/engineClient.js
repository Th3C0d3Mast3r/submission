import { spawn } from 'node:child_process';
import readline from 'node:readline';
import { ApiError } from './errors.js';

/**
 * Talks to the Python routing engine (engine/routing_engine/worker.py) over stdin/stdout,
 * one JSON object per line. One long-lived process: no Python start-up cost per request.
 * If the process dies, pending calls fail with 503 and the next call starts a new one.
 */
export class EngineClient {
  #child = null;
  #pending = new Map();
  #nextId = 1;

  constructor({ python, cwd, timeoutMs = 15000, log = console }) {
    this.python = python;
    this.cwd = cwd;
    this.timeoutMs = timeoutMs;
    this.log = log;
  }

  #start() {
    const child = spawn(this.python, ['-u', '-m', 'routing_engine.worker'], {
      cwd: this.cwd,
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true,
    });
    readline.createInterface({ input: child.stdout }).on('line', (line) => this.#onLine(line));
    readline.createInterface({ input: child.stderr }).on('line', (line) => this.log.warn(`[engine] ${line}`));
    const fail = (reason) => {
      if (this.#child === child) this.#child = null;
      this.#rejectAll(new ApiError(503, 'engine_unavailable', `Routing engine stopped: ${reason}`));
    };
    child.on('error', (err) => fail(err.message));
    child.on('exit', (code, signal) => fail(`exit code ${code ?? signal}`));
    child.stdin.on('error', () => {}); // reported through 'exit' instead
    this.#child = child;
  }

  #onLine(line) {
    let msg;
    try {
      msg = JSON.parse(line);
    } catch {
      this.log.warn(`[engine] non-protocol output: ${line}`);
      return;
    }
    const entry = this.#pending.get(msg.id);
    if (!entry) return;
    this.#pending.delete(msg.id);
    clearTimeout(entry.timer);
    if (msg.error) entry.reject(new ApiError(502, `engine_${msg.error.code}`, msg.error.message));
    else entry.resolve(msg.result);
  }

  #rejectAll(error) {
    for (const { reject, timer } of this.#pending.values()) {
      clearTimeout(timer);
      reject(error);
    }
    this.#pending.clear();
  }

  call(method, params = {}) {
    if (!this.#child) this.#start();
    const id = this.#nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.#pending.delete(id);
        reject(new ApiError(504, 'engine_timeout', `Routing engine did not answer '${method}' in ${this.timeoutMs} ms`));
      }, this.timeoutMs);
      this.#pending.set(id, { resolve, reject, timer });
      this.#child.stdin.write(`${JSON.stringify({ id, method, params })}\n`);
    });
  }

  close() {
    const child = this.#child;
    this.#child = null;
    this.#rejectAll(new ApiError(503, 'engine_unavailable', 'Routing engine is shutting down'));
    if (child) {
      child.stdin.end();
      child.kill();
    }
  }
}
