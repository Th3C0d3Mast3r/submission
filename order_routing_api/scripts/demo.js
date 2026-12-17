// Routes every valid order in data/orders.csv as one batch, on a throwaway in-memory database,
// and prints a table. Shows the scoring, the batch order and the unroutable reasons at a glance.
import path from 'node:path';
import { buildApp } from '../src/app.js';
import { ROOT } from '../src/config.js';

const app = await buildApp({ dbPath: ':memory:', logger: false });
try {
  const { orders, report } = await app.engine.call('load_orders', { path: path.join(ROOT, 'data', 'orders.csv') });
  console.log(`\nLoaded ${orders.length} orders. Rejected rows:`);
  for (const r of report.rejected) console.log(`  line ${r.line} ${r.id}: ${r.reasons.join('; ')}`);

  const res = await app.inject({ method: 'POST', url: '/orders/route-batch', payload: { orders } });
  const { summary, processing_order: sequence, results } = res.json();
  console.log(`\nProcessing order: ${sequence.join(' > ')}\n`);
  console.table(results.map((r) => ({
    order: r.order_id,
    outcome: r.outcome,
    driver: r.assignment?.driver_id ?? '',
    truck: r.assignment?.truck_id ?? '',
    hours: r.assignment?.estimated_hours?.toFixed(2) ?? '',
    km: r.assignment?.distance_km.total ?? '',
    why: (r.assignment?.reason_details?.[0] ?? r.details?.blocked_by.map((b) => b.rule).join(', ') ?? '').slice(0, 70),
  })));
  console.log('Summary:', summary);
} finally {
  await app.close();
}
