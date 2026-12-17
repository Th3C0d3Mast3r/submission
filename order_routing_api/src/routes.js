import { notFound } from './errors.js';
import { publicAssignment } from './dispatcher.js';
import { assignmentQuery, availableQuery, batchSchema, orderIdParams, orderSchema } from './schemas.js';

const MAX_HOURS = 9;
const HANDLING_HOURS = 0.5; // the shortest possible trip

/** HTTP layer only: parse, call the dispatcher/store, pick the status code. */
export default async function routes(app, { store, dispatcher, engine }) {
  app.get('/health', async (request, reply) => {
    try {
      await engine.call('ping');
      return { status: 'ok', engine: 'ok' };
    } catch (err) {
      return reply.status(503).send({ status: 'degraded', engine: err.message });
    }
  });

  // ------------------------------------------------------------------ fleet

  app.get('/drivers', { schema: { querystring: availableQuery } }, async (request) => {
    const busy = store.openJobs().drivers;
    const drivers = store.drivers().map((d) => {
      const open_order_id = busy.get(d.driver_id) ?? null;
      const available = d.on_duty && !open_order_id && d.hours_driven_today + HANDLING_HOURS <= MAX_HOURS;
      return { ...d, open_order_id, available };
    });
    return filterAvailable(drivers, request.query.available);
  });

  app.get('/trucks', { schema: { querystring: availableQuery } }, async (request) => {
    const busy = store.openJobs().trucks;
    const trucks = store.trucks().map((t) => {
      const open_order_id = busy.get(t.truck_id) ?? null;
      return { ...t, open_order_id, available: t.status === 'available' && !open_order_id };
    });
    return filterAvailable(trucks, request.query.available);
  });

  app.get('/fleet/load-report', async () => store.loadReport());

  // ------------------------------------------------------------------ routing

  app.post('/orders/route', { schema: { body: orderSchema } }, async (request, reply) => {
    const { outcome, assignment, result } = await dispatcher.routeOne(request.body);
    if (outcome === 'unroutable') {
      const { status, order_id, reason, blocked_by, pairs_checked, closest_pairs } = result;
      return reply.status(422).send({ status, order_id, reason, blocked_by, pairs_checked, closest_pairs });
    }
    const replayed = outcome === 'replayed';
    return reply.status(replayed ? 200 : 201).header('Idempotent-Replay', String(replayed))
      .send({ ...publicAssignment(assignment), replayed });
  });

  app.post('/orders/route-batch', { schema: { body: batchSchema } }, async (request) =>
    dispatcher.routeBatch(request.body.orders));

  // ------------------------------------------------------------------ assignments

  app.get('/assignments', { schema: { querystring: assignmentQuery } }, async (request) =>
    store.listAssignments(request.query.status).map(publicAssignment));

  app.get('/assignments/:order_id', { schema: { params: orderIdParams } }, async (request) => {
    const a = store.getAssignment(request.params.order_id);
    if (!a) throw notFound(`Assignment for order ${request.params.order_id}`);
    return publicAssignment(a);
  });

  app.delete('/assignments/:order_id', { schema: { params: orderIdParams } }, async (request) => {
    const { changed, assignment } = await dispatcher.cancel(request.params.order_id);
    return { ...publicAssignment(assignment), changed };
  });

  app.post('/assignments/:order_id/complete', { schema: { params: orderIdParams } }, async (request) => {
    const { changed, assignment } = await dispatcher.complete(request.params.order_id);
    return { ...publicAssignment(assignment), changed };
  });
}

function filterAvailable(items, available) {
  if (available === undefined) return items;
  return items.filter((i) => i.available === (available === 'true'));
}
