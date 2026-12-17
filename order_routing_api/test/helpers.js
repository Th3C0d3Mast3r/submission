import path from 'node:path';
import { buildApp } from '../src/app.js';
import { ROOT } from '../src/config.js';

/** A fresh app on an in-memory database, seeded from the sample CSVs. */
export function testApp(overrides = {}) {
  return buildApp({ dbPath: ':memory:', logger: false, ...overrides });
}

/** A valid order near the DEL depot; override any field. */
export function order(overrides = {}) {
  return {
    order_id: 'T-1',
    customer: 'Test',
    pickup_lat: 28.62,
    pickup_lon: 77.21,
    drop_lat: 28.7,
    drop_lon: 77.1,
    weight_kg: 300,
    volume_m3: 1.5,
    temp_controlled: false,
    hazmat: false,
    priority: 'standard',
    ...overrides,
  };
}

export const post = (app, url, payload) => app.inject({ method: 'POST', url, payload });
export const get = (app, url) => app.inject({ method: 'GET', url });
export const del = (app, url) => app.inject({ method: 'DELETE', url });

export async function sampleOrders(app) {
  const { orders } = await app.engine.call('load_orders', { path: path.join(ROOT, 'data', 'orders.csv') });
  return orders;
}
