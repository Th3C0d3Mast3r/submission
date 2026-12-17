import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { after, before, beforeEach, describe, test } from 'node:test';
import { buildApp } from '../src/app.js';
import { del, get, order, post, sampleOrders, testApp } from './helpers.js';

describe('Order Routing API', () => {
  let app;
  beforeEach(async () => {
    await app?.close();
    app = await testApp();
  });
  after(() => app?.close());

  // ------------------------------------------------------------------ health & fleet

  test('GET /health reports the engine', async () => {
    const res = await get(app, '/health');
    assert.equal(res.statusCode, 200);
    assert.deepEqual(res.json(), { status: 'ok', engine: 'ok' });
  });

  test('GET /drivers lists the fleet and filters available ones', async () => {
    assert.equal((await get(app, '/drivers')).json().length, 30);
    const ids = (await get(app, '/drivers?available=true')).json().map((d) => d.driver_id);
    assert.ok(!ids.includes('D001') && !ids.includes('D002'), 'off-duty drivers are not available');
    // 8.5 h + 0.5 h handling = 9 h, which rule 7 allows, so D007 is still listed (in practice
    // any real distance pushes them over, and routing will say so).
    assert.equal(ids.length, 28);
  });

  test('GET /trucks?available=true excludes trucks in maintenance', async () => {
    const ids = (await get(app, '/trucks?available=true')).json().map((t) => t.truck_id);
    assert.equal(ids.length, 30);
    assert.ok(!ids.includes('T004') && !ids.includes('T011'));
  });

  test('a bad filter value is a 400', async () => {
    assert.equal((await get(app, '/trucks?available=yes')).statusCode, 400);
  });

  test('GET /fleet/load-report shows the CSV warnings', async () => {
    const ids = (await get(app, '/fleet/load-report')).json().warnings.map((w) => w.id);
    assert.ok(ids.includes('T004') && ids.includes('D001'));
  });

  // ------------------------------------------------------------------ routing one order

  test('POST /orders/route assigns a driver and truck with a reason', async () => {
    const res = await post(app, '/orders/route', order());
    assert.equal(res.statusCode, 201);
    const body = res.json();
    for (const key of ['driver_id', 'truck_id', 'estimated_hours', 'distance_km', 'reason']) assert.ok(key in body, key);
    assert.equal(body.status, 'assigned');
    assert.equal(body.depot, 'DEL');
    assert.equal(body.replayed, false);
    assert.equal((await get(app, '/assignments/T-1')).statusCode, 200);
  });

  test('the assigned driver and truck are no longer available', async () => {
    const { driver_id, truck_id } = (await post(app, '/orders/route', order())).json();
    const drivers = (await get(app, '/drivers')).json();
    const d = drivers.find((x) => x.driver_id === driver_id);
    assert.equal(d.available, false);
    assert.equal(d.open_order_id, 'T-1');
    const trucks = (await get(app, '/trucks?available=true')).json();
    assert.ok(!trucks.some((t) => t.truck_id === truck_id));
  });

  test('an unroutable order is a 422 that names the blocking rule, and nothing is stored', async () => {
    const res = await post(app, '/orders/route', order({ order_id: 'HEAVY', weight_kg: 9000, volume_m3: 30 }));
    assert.equal(res.statusCode, 422);
    const body = res.json();
    assert.equal(body.status, 'unroutable');
    assert.equal(body.blocked_by[0].rule, 'capacity');
    assert.match(body.reason, /9000 kg/);
    assert.equal((await get(app, '/assignments/HEAVY')).statusCode, 404);
  });

  // ------------------------------------------------------------------ idempotency

  test('retrying the same order returns the same assignment and books nothing new', async () => {
    const first = (await post(app, '/orders/route', order())).json();
    const retry = await post(app, '/orders/route', order());
    assert.equal(retry.statusCode, 200);
    assert.equal(retry.headers['idempotent-replay'], 'true');
    assert.equal(retry.json().replayed, true);
    assert.equal(retry.json().driver_id, first.driver_id);
    assert.equal(retry.json().truck_id, first.truck_id);
    assert.equal((await get(app, '/assignments')).json().length, 1);
  });

  test('key order and a missing optional field do not break idempotency', async () => {
    const { customer, ...rest } = order();
    await post(app, '/orders/route', { ...rest, customer: '' });
    const reordered = Object.fromEntries(Object.entries(rest).reverse());
    assert.equal((await post(app, '/orders/route', reordered)).statusCode, 200);
  });

  test('the same order_id with a different payload is a 409', async () => {
    await post(app, '/orders/route', order());
    const res = await post(app, '/orders/route', order({ weight_kg: 400 }));
    assert.equal(res.statusCode, 409);
    assert.equal(res.json().error.code, 'order_id_conflict');
  });

  test('parallel retries of one order produce exactly one booking', async () => {
    const responses = await Promise.all(Array.from({ length: 6 }, () => post(app, '/orders/route', order())));
    const codes = responses.map((r) => r.statusCode).sort();
    assert.deepEqual(codes, [200, 200, 200, 200, 200, 201]);
    assert.equal(new Set(responses.map((r) => r.json().truck_id)).size, 1);
    assert.equal((await get(app, '/assignments')).json().length, 1);
  });

  // ------------------------------------------------------------------ concurrency

  test('concurrent orders never share a driver or a truck', async () => {
    // 20 different orders at DEL at once: more than DEL can serve, so they compete.
    const reqs = Array.from({ length: 20 }, (_, i) => post(app, '/orders/route', order({ order_id: `C-${i}` })));
    const assigned = (await Promise.all(reqs)).filter((r) => r.statusCode === 201).map((r) => r.json());
    assert.ok(assigned.length > 0);
    assert.equal(new Set(assigned.map((a) => a.driver_id)).size, assigned.length, 'driver booked twice');
    assert.equal(new Set(assigned.map((a) => a.truck_id)).size, assigned.length, 'truck booked twice');
  });

  // ------------------------------------------------------------------ cancel & complete

  test('DELETE cancels and frees the driver and truck; repeating it is harmless', async () => {
    const { driver_id } = (await post(app, '/orders/route', order())).json();
    const res = await del(app, '/assignments/T-1');
    assert.equal(res.statusCode, 200);
    assert.equal(res.json().status, 'cancelled');
    assert.equal(res.json().changed, true);
    const d = (await get(app, '/drivers')).json().find((x) => x.driver_id === driver_id);
    assert.equal(d.available, true);
    assert.equal((await del(app, '/assignments/T-1')).json().changed, false);
  });

  test('a cancelled order can be routed again', async () => {
    await post(app, '/orders/route', order());
    await del(app, '/assignments/T-1');
    const res = await post(app, '/orders/route', order({ weight_kg: 350 }));
    assert.equal(res.statusCode, 201);
    assert.equal((await get(app, '/assignments/T-1')).json().status, 'assigned');
  });

  test('complete frees the truck and adds the trip hours to the driver, once', async () => {
    const a = (await post(app, '/orders/route', order())).json();
    const before = (await get(app, '/drivers')).json().find((d) => d.driver_id === a.driver_id).hours_driven_today;
    const res = await post(app, '/assignments/T-1/complete');
    assert.equal(res.statusCode, 200);
    assert.equal(res.json().status, 'completed');
    const afterOnce = (await get(app, '/drivers')).json().find((d) => d.driver_id === a.driver_id).hours_driven_today;
    assert.ok(Math.abs(afterOnce - (before + a.estimated_hours)) < 1e-9);

    assert.equal((await post(app, '/assignments/T-1/complete')).json().changed, false);
    const afterTwice = (await get(app, '/drivers')).json().find((d) => d.driver_id === a.driver_id).hours_driven_today;
    assert.equal(afterTwice, afterOnce, 'hours must not be added twice');
    const truck = (await get(app, '/trucks')).json().find((t) => t.truck_id === a.truck_id);
    assert.equal(truck.available, true);
  });

  test('cancel after complete, and complete after cancel, are 409s', async () => {
    await post(app, '/orders/route', order());
    await post(app, '/assignments/T-1/complete');
    assert.equal((await del(app, '/assignments/T-1')).statusCode, 409);

    await post(app, '/orders/route', order({ order_id: 'T-2' }));
    await del(app, '/assignments/T-2');
    assert.equal((await post(app, '/assignments/T-2/complete')).statusCode, 409);
  });

  test('unknown assignments are 404s', async () => {
    assert.equal((await get(app, '/assignments/NOPE')).statusCode, 404);
    assert.equal((await del(app, '/assignments/NOPE')).statusCode, 404);
    assert.equal((await post(app, '/assignments/NOPE/complete')).statusCode, 404);
  });

  test('GET /assignments filters by status', async () => {
    await post(app, '/orders/route', order());
    await post(app, '/orders/route', order({ order_id: 'T-2' }));
    await del(app, '/assignments/T-2');
    assert.deepEqual((await get(app, '/assignments?status=cancelled')).json().map((a) => a.order_id), ['T-2']);
    assert.equal((await get(app, '/assignments?status=done')).statusCode, 400);
  });

  // ------------------------------------------------------------------ batch

  test('route-batch handles the sample orders and keeps input order', async () => {
    const orders = await sampleOrders(app);
    const res = await post(app, '/orders/route-batch', { orders });
    assert.equal(res.statusCode, 200);
    const body = res.json();
    assert.deepEqual(body.results.map((r) => r.order_id), orders.map((o) => o.order_id));
    assert.equal(body.processing_order.length, orders.length);
    assert.equal(body.summary.assigned + body.summary.unroutable, orders.length);
    const byId = Object.fromEntries(body.results.map((r) => [r.order_id, r]));
    for (const id of ['O0020', 'O0026', 'O0027', 'O0029']) assert.equal(byId[id].outcome, 'unroutable', id);
    const assigned = body.results.filter((r) => r.outcome === 'assigned').map((r) => r.assignment);
    assert.equal(new Set(assigned.map((a) => a.truck_id)).size, assigned.length);
  });

  test('route-batch: express orders are processed first', async () => {
    const orders = [order({ order_id: 'S' }), order({ order_id: 'E', priority: 'express' })];
    assert.equal((await post(app, '/orders/route-batch', { orders })).json().processing_order[0], 'E');
  });

  test('route-batch: replays and conflicts are reported per order', async () => {
    await post(app, '/orders/route', order({ order_id: 'A' }));
    await post(app, '/orders/route', order({ order_id: 'B' }));
    const res = await post(app, '/orders/route-batch', {
      orders: [order({ order_id: 'A' }), order({ order_id: 'B', weight_kg: 999 }), order({ order_id: 'C' })],
    });
    const outcomes = res.json().results.map((r) => r.outcome);
    assert.deepEqual(outcomes, ['replayed', 'conflict', 'assigned']);
  });

  test('route-batch: duplicate ids in one batch are a 400', async () => {
    const res = await post(app, '/orders/route-batch', { orders: [order(), order()] });
    assert.equal(res.statusCode, 400);
    assert.equal(res.json().error.code, 'duplicate_order_id');
  });

  // ------------------------------------------------------------------ bad input

  const invalid = [
    ['zero weight', { weight_kg: 0 }, 'weight_kg'],
    ['negative volume', { volume_m3: -1 }, 'volume_m3'],
    ['unknown priority', { priority: 'urgent' }, 'priority'],
    ['latitude out of range', { pickup_lat: 200 }, 'pickup_lat'],
    ['number sent as text', { pickup_lat: '28.6' }, 'pickup_lat'],
    ['boolean sent as text', { hazmat: 'false' }, 'hazmat'],
    ['unknown field', { colour: 'red' }, 'colour'],
    ['bad order_id', { order_id: 'has spaces' }, 'order_id'],
  ];
  for (const [label, patch, field] of invalid) {
    test(`400 for ${label}`, async () => {
      const res = await post(app, '/orders/route', order(patch));
      assert.equal(res.statusCode, 400);
      assert.equal(res.json().error.code, 'invalid_request');
      assert.ok(res.json().error.details.some((d) => d.field === field), JSON.stringify(res.json()));
    });
  }

  test('400 for a missing field, naming it', async () => {
    const { weight_kg, ...rest } = order();
    const res = await post(app, '/orders/route', rest);
    assert.equal(res.statusCode, 400);
    assert.ok(res.json().error.details.some((d) => d.field === 'weight_kg'));
  });

  test('400 for malformed JSON', async () => {
    const res = await app.inject({
      method: 'POST', url: '/orders/route', headers: { 'content-type': 'application/json' }, payload: '{"order_id": ',
    });
    assert.equal(res.statusCode, 400);
    assert.equal(res.json().error.code, 'bad_request');
  });

  test('unknown routes are JSON 404s', async () => {
    const res = await get(app, '/nope');
    assert.equal(res.statusCode, 404);
    assert.equal(res.json().error.code, 'not_found');
  });
});

describe('restart', () => {
  let dir;
  before(() => { dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ora-')); });
  after(() => fs.rmSync(dir, { recursive: true, force: true }));

  test('assignments and driver hours survive a restart', async () => {
    const dbPath = path.join(dir, 'state.db');
    let app = await buildApp({ dbPath, logger: false });
    const a = (await post(app, '/orders/route', order())).json();
    await post(app, '/orders/route', order({ order_id: 'T-2' }));
    await post(app, '/assignments/T-2/complete');
    const hours = (await get(app, '/drivers')).json().map((d) => d.hours_driven_today);
    await app.close();

    app = await buildApp({ dbPath, logger: false });
    try {
      assert.equal((await get(app, '/assignments/T-1')).json().truck_id, a.truck_id);
      assert.equal((await get(app, '/assignments/T-2')).json().status, 'completed');
      assert.deepEqual((await get(app, '/drivers')).json().map((d) => d.hours_driven_today), hours);
      assert.equal((await post(app, '/orders/route', order())).statusCode, 200, 'retry after restart is still a replay');
    } finally {
      await app.close();
    }
  });
});
