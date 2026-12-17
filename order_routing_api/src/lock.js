/**
 * A tiny async mutex. Every state change (route, batch, cancel, complete) runs inside it, so
 * "read who is free -> ask the engine -> save the assignment" can never interleave with another
 * request. Node runs JS on one thread, but the engine call is async, so without this lock two
 * requests could both see truck T005 as free and both book it.
 *
 * This protects one process. Running several API instances would need the lock in the database
 * (the partial unique indexes in store.js are the last line of defence either way).
 */
export class Mutex {
  #tail = Promise.resolve();

  run(fn) {
    const result = this.#tail.then(() => fn());
    this.#tail = result.catch(() => {}); // a failed task must not block the queue
    return result;
  }
}
