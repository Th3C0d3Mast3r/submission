import fs from 'node:fs';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';

const SCHEMA = `
CREATE TABLE IF NOT EXISTS drivers (
  driver_id          TEXT PRIMARY KEY,
  name               TEXT NOT NULL,
  licence_class      TEXT NOT NULL,
  hazmat_certified   INTEGER NOT NULL,
  depot              TEXT NOT NULL,
  hours_driven_today REAL NOT NULL,
  on_duty            INTEGER NOT NULL,
  rating             REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS trucks (
  truck_id        TEXT PRIMARY KEY,
  type            TEXT NOT NULL,
  capacity_kg     REAL NOT NULL,
  capacity_m3     REAL NOT NULL,
  gvw_kg          REAL NOT NULL,
  refrigerated    INTEGER NOT NULL,
  hazmat_approved INTEGER NOT NULL,
  depot           TEXT NOT NULL,
  status          TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assignments (
  order_id        TEXT PRIMARY KEY,
  status          TEXT NOT NULL CHECK (status IN ('assigned', 'completed', 'cancelled')),
  order_hash      TEXT NOT NULL,
  order_json      TEXT NOT NULL,
  result_json     TEXT NOT NULL,
  driver_id       TEXT NOT NULL REFERENCES drivers(driver_id),
  truck_id        TEXT NOT NULL REFERENCES trucks(truck_id),
  estimated_hours REAL NOT NULL,
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);
-- Last line of defence against double booking: at most one open assignment per driver / truck.
CREATE UNIQUE INDEX IF NOT EXISTS one_open_job_per_driver ON assignments(driver_id) WHERE status = 'assigned';
CREATE UNIQUE INDEX IF NOT EXISTS one_open_job_per_truck  ON assignments(truck_id)  WHERE status = 'assigned';
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
`;

const DRIVER_BOOLS = ['hazmat_certified', 'on_duty'];
const TRUCK_BOOLS = ['refrigerated', 'hazmat_approved'];

const toBools = (row, keys) => {
  const out = { ...row };
  for (const k of keys) out[k] = Boolean(out[k]);
  return out;
};
const fromBools = (row, keys) => {
  const out = { ...row };
  for (const k of keys) out[k] = out[k] ? 1 : 0;
  return out;
};

/** SQLite-backed state: the fleet (seeded once from the CSVs) and every assignment. */
export class Store {
  constructor(dbPath) {
    if (dbPath !== ':memory:') fs.mkdirSync(path.dirname(dbPath), { recursive: true });
    this.db = new DatabaseSync(dbPath);
    this.db.exec('PRAGMA foreign_keys = ON; PRAGMA journal_mode = WAL;');
    this.db.exec(SCHEMA);
  }

  close() {
    this.db.close();
  }

  transaction(fn) {
    this.db.exec('BEGIN IMMEDIATE');
    try {
      const result = fn();
      this.db.exec('COMMIT');
      return result;
    } catch (err) {
      this.db.exec('ROLLBACK');
      throw err;
    }
  }

  // ------------------------------------------------------------------ fleet

  isSeeded() {
    return Boolean(this.db.prepare("SELECT 1 FROM meta WHERE key = 'seeded_at'").get());
  }

  seed({ drivers, trucks, report }) {
    const insertDriver = this.db.prepare(
      `INSERT INTO drivers VALUES (:driver_id, :name, :licence_class, :hazmat_certified, :depot,
                                   :hours_driven_today, :on_duty, :rating)`);
    const insertTruck = this.db.prepare(
      `INSERT INTO trucks VALUES (:truck_id, :type, :capacity_kg, :capacity_m3, :gvw_kg, :refrigerated,
                                  :hazmat_approved, :depot, :status)`);
    const setMeta = this.db.prepare('INSERT OR REPLACE INTO meta VALUES (?, ?)');
    this.transaction(() => {
      for (const d of drivers) insertDriver.run(fromBools(d, DRIVER_BOOLS));
      for (const t of trucks) insertTruck.run(fromBools(t, TRUCK_BOOLS));
      setMeta.run('load_report', JSON.stringify(report));
      setMeta.run('seeded_at', new Date().toISOString());
    });
  }

  loadReport() {
    const row = this.db.prepare("SELECT value FROM meta WHERE key = 'load_report'").get();
    return row ? JSON.parse(row.value) : null;
  }

  drivers() {
    return this.db.prepare('SELECT * FROM drivers ORDER BY driver_id').all().map((r) => toBools(r, DRIVER_BOOLS));
  }

  trucks() {
    return this.db.prepare('SELECT * FROM trucks ORDER BY truck_id').all().map((r) => toBools(r, TRUCK_BOOLS));
  }

  /** Which driver / truck is on which open order: { drivers: Map<id, orderId>, trucks: Map<id, orderId> }. */
  openJobs() {
    const rows = this.db.prepare("SELECT order_id, driver_id, truck_id FROM assignments WHERE status = 'assigned'").all();
    return {
      drivers: new Map(rows.map((r) => [r.driver_id, r.order_id])),
      trucks: new Map(rows.map((r) => [r.truck_id, r.order_id])),
    };
  }

  // ------------------------------------------------------------------ assignments

  getAssignment(orderId) {
    const row = this.db.prepare('SELECT * FROM assignments WHERE order_id = ?').get(orderId);
    return row ? toAssignment(row) : null;
  }

  listAssignments(status) {
    const rows = status
      ? this.db.prepare('SELECT * FROM assignments WHERE status = ? ORDER BY created_at, order_id').all(status)
      : this.db.prepare('SELECT * FROM assignments ORDER BY created_at, order_id').all();
    return rows.map(toAssignment);
  }

  /** Insert a new assignment, or replace a *cancelled* one for the same order_id. */
  saveAssignment({ order, orderHash, result }) {
    const now = new Date().toISOString();
    this.db.prepare(`
      INSERT INTO assignments (order_id, status, order_hash, order_json, result_json, driver_id, truck_id,
                               estimated_hours, created_at, updated_at)
      VALUES (:order_id, 'assigned', :order_hash, :order_json, :result_json, :driver_id, :truck_id,
              :estimated_hours, :now, :now)
      ON CONFLICT(order_id) DO UPDATE SET
        status = 'assigned', order_hash = excluded.order_hash, order_json = excluded.order_json,
        result_json = excluded.result_json, driver_id = excluded.driver_id, truck_id = excluded.truck_id,
        estimated_hours = excluded.estimated_hours, created_at = excluded.created_at, updated_at = excluded.updated_at
      WHERE assignments.status = 'cancelled'
    `).run({
      order_id: order.order_id,
      order_hash: orderHash,
      order_json: JSON.stringify(order),
      result_json: JSON.stringify(result),
      driver_id: result.driver_id,
      truck_id: result.truck_id,
      estimated_hours: result.estimated_hours,
      now,
    });
    return this.getAssignment(order.order_id);
  }

  setStatus(orderId, status) {
    this.db.prepare('UPDATE assignments SET status = ?, updated_at = ? WHERE order_id = ?')
      .run(status, new Date().toISOString(), orderId);
    return this.getAssignment(orderId);
  }

  /** Mark delivered and add the trip hours to the driver, atomically. */
  complete(orderId) {
    return this.transaction(() => {
      const a = this.getAssignment(orderId);
      this.db.prepare('UPDATE drivers SET hours_driven_today = hours_driven_today + ? WHERE driver_id = ?')
        .run(a.estimated_hours, a.driver_id);
      return this.setStatus(orderId, 'completed');
    });
  }
}

function toAssignment(row) {
  const result = JSON.parse(row.result_json);
  return {
    order_id: row.order_id,
    status: row.status,
    driver_id: row.driver_id,
    truck_id: row.truck_id,
    depot: result.depot,
    estimated_hours: row.estimated_hours,
    distance_km: result.distance_km,
    reason: result.reason,
    reason_details: result.reason_details,
    order: JSON.parse(row.order_json),
    order_hash: row.order_hash,
    created_at: row.created_at,
    updated_at: row.updated_at,
  };
}
