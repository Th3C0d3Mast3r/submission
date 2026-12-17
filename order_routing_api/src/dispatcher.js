import crypto from 'node:crypto';
import { badRequest, conflict, notFound } from './errors.js';
import { Mutex } from './lock.js';

/** Same order content -> same hash, whatever the key order or a missing optional field. */
export function hashOrder(order) {
  const normalised = { customer: '', ...order };
  const canonical = JSON.stringify(Object.fromEntries(Object.entries(normalised).sort(([a], [b]) => a.localeCompare(b))));
  return crypto.createHash('sha256').update(canonical).digest('hex');
}

/** Hide internal columns from API responses. */
export function publicAssignment({ order_hash, ...rest }) {
  return rest;
}

/**
 * The business workflow around the pure engine: idempotency, locking, persistence.
 *
 * Idempotency is keyed on order_id:
 *   - same order_id + same payload, already assigned/completed -> return the existing assignment (replay)
 *   - same order_id + different payload                         -> 409, nothing changes
 *   - order_id whose assignment was cancelled                   -> routed again from scratch
 */
export class Dispatcher {
  #mutex = new Mutex();

  constructor({ store, engine }) {
    this.store = store;
    this.engine = engine;
  }

  #fleetParams() {
    const jobs = this.store.openJobs();
    return {
      drivers: this.store.drivers(),
      trucks: this.store.trucks(),
      busy_driver_ids: [...jobs.drivers.keys()],
      busy_truck_ids: [...jobs.trucks.keys()],
    };
  }

  /** The live assignment this order would replay, or null if it should be routed. Throws 409 on a mismatch. */
  #existing(order, hash) {
    const existing = this.store.getAssignment(order.order_id);
    if (!existing || existing.status === 'cancelled') return null;
    if (existing.order_hash !== hash) {
      throw conflict('order_id_conflict',
        `Order ${order.order_id} already has a ${existing.status} assignment created from a different payload`,
        { existing: publicAssignment(existing) });
    }
    return existing;
  }

  routeOne(order) {
    return this.#mutex.run(async () => {
      const hash = hashOrder(order);
      const existing = this.#existing(order, hash);
      if (existing) return { outcome: 'replayed', assignment: existing };

      const result = await this.engine.call('route', { order, ...this.#fleetParams() });
      if (result.status !== 'assigned') return { outcome: 'unroutable', result };
      return { outcome: 'assigned', assignment: this.store.saveAssignment({ order, orderHash: hash, result }) };
    });
  }

  routeBatch(orders) {
    return this.#mutex.run(async () => {
      const ids = orders.map((o) => o.order_id);
      const dupes = [...new Set(ids.filter((id, i) => ids.indexOf(id) !== i))];
      if (dupes.length) throw badRequest('duplicate_order_id', 'Each order_id may appear only once per batch', { order_ids: dupes });

      const entries = orders.map((order) => ({ order, hash: hashOrder(order), order_id: order.order_id }));
      for (const e of entries) {
        try {
          const existing = this.#existing(e.order, e.hash);
          if (existing) Object.assign(e, { outcome: 'replayed', assignment: existing });
        } catch (err) {
          if (err.code !== 'order_id_conflict') throw err;
          Object.assign(e, { outcome: 'conflict', error: { code: err.code, message: err.message } });
        }
      }

      const toRoute = entries.filter((e) => !e.outcome);
      let processingOrder = [];
      if (toRoute.length) {
        const batch = await this.engine.call('route_batch', { orders: toRoute.map((e) => e.order), ...this.#fleetParams() });
        processingOrder = batch.processing_order;
        const byId = new Map(batch.results.map((r) => [r.order_id, r]));
        this.store.transaction(() => {
          for (const e of toRoute) {
            const result = byId.get(e.order_id);
            if (result.status === 'assigned') {
              Object.assign(e, { outcome: 'assigned', assignment: this.store.saveAssignment({ order: e.order, orderHash: e.hash, result }) });
            } else {
              Object.assign(e, { outcome: 'unroutable', details: result });
            }
          }
        });
      }

      const summary = { assigned: 0, replayed: 0, unroutable: 0, conflict: 0 };
      for (const e of entries) summary[e.outcome] += 1;
      return {
        summary,
        processing_order: processingOrder,
        results: entries.map(({ order_id, outcome, assignment, details, error }) => ({
          order_id,
          outcome,
          ...(assignment && { assignment: publicAssignment(assignment) }),
          ...(details && { details }),
          ...(error && { error }),
        })),
      };
    });
  }

  cancel(orderId) {
    return this.#mutex.run(() => {
      const a = this.store.getAssignment(orderId);
      if (!a) throw notFound(`Assignment for order ${orderId}`);
      if (a.status === 'completed') throw conflict('already_completed', `Order ${orderId} was already delivered and cannot be cancelled`);
      if (a.status === 'cancelled') return { changed: false, assignment: a };
      return { changed: true, assignment: this.store.setStatus(orderId, 'cancelled') };
    });
  }

  complete(orderId) {
    return this.#mutex.run(() => {
      const a = this.store.getAssignment(orderId);
      if (!a) throw notFound(`Assignment for order ${orderId}`);
      if (a.status === 'cancelled') throw conflict('assignment_cancelled', `Order ${orderId} was cancelled and cannot be completed`);
      if (a.status === 'completed') return { changed: false, assignment: a };
      return { changed: true, assignment: this.store.complete(orderId) };
    });
  }
}
