import Fastify from 'fastify';
import { loadConfig } from './config.js';
import { Dispatcher } from './dispatcher.js';
import { EngineClient } from './engineClient.js';
import { errorHandler } from './errors.js';
import routes from './routes.js';
import { Store } from './store.js';

/**
 * Build the app without listening, so tests can drive it with app.inject().
 * On first start (empty database) the fleet is seeded from the CSVs via the Python loader.
 */
export async function buildApp(overrides = {}) {
  const config = loadConfig(overrides);
  const app = Fastify({
    logger: config.logger,
    ajv: { customOptions: { coerceTypes: false, removeAdditional: false, allErrors: true } },
  });

  const store = new Store(config.dbPath);
  const engine = new EngineClient({
    python: config.python, cwd: config.engineDir, timeoutMs: config.engineTimeoutMs, log: app.log,
  });
  const dispatcher = new Dispatcher({ store, engine });

  app.setErrorHandler(errorHandler);
  app.setNotFoundHandler((request, reply) =>
    reply.status(404).send({ error: { code: 'not_found', message: `No route ${request.method} ${request.url}` } }));
  app.addHook('onClose', async () => {
    engine.close();
    store.close();
  });

  if (!store.isSeeded()) {
    const fleet = await engine.call('load_fleet', { data_dir: config.dataDir });
    store.seed(fleet);
    const { rejected, warnings } = fleet.report;
    app.log.info(`Seeded ${fleet.drivers.length} drivers and ${fleet.trucks.length} trucks `
      + `(${rejected.length} rows rejected, ${warnings.length} warnings; see GET /fleet/load-report)`);
  }

  await app.register(routes, { store, dispatcher, engine });
  app.decorate('engine', engine);
  return app;
}
