# Order Routing API: Solution

> `README.md` and `ASSIGNMENT.md` in this folder are the original brief, kept unchanged. This file describes the solution.

A small web service that assigns each delivery order a **driver and a truck** that pass all eight hard rules, picks the **best** valid pair, and explains why. When no pair is valid, it says which rules blocked it.

- **API:** Node.js (Fastify), state in SQLite (`node:sqlite`, built into Node).
- **Routing engine:** Python (standard library only): CSV validation, haversine maths, the rules, scoring and batch ordering.
- The API keeps **one long-running Python worker** and talks to it over stdin/stdout (one JSON message per line). There's no Python start-up cost per request, and no second web server to run.

```
HTTP client ──► Fastify (src/)                         Python worker (engine/routing_engine/)
                ├─ schemas.js   validate input (400)   ├─ loader.py   CSV → clean records + report
                ├─ dispatcher.js idempotency + lock ──►├─ rules.py    the 8 hard rules
                ├─ store.js     SQLite state           ├─ scoring.py  "best" pair
                └─ routes.js    status codes           └─ router.py   route one / route a batch
```

The engine is **pure**: it receives the fleet and the busy driver and truck IDs, and returns a decision. All state, locking and idempotency live in the API, so the rules can be tested without any HTTP or database.

## Run it

Requirements: **Node ≥ 22.13** (tested on 24) and **Python ≥ 3.10** (tested on 3.12) on `PATH` as `python`. Set `ENGINE_PYTHON` if yours is named differently.

```powershell
npm install
npm start                     # http://127.0.0.1:3000  (seeds var/state.db from data/*.csv on first start)
```

| Command | What it does |
|---|---|
| `npm test` | API tests (Node test runner; starts the real Python worker) |
| `npm run test:engine` | Engine tests (`pytest`; `pip install pytest` first) |
| `npm run test:all` | Both |
| `npm run demo` | Routes every valid sample order as one batch and prints a table |
| `npm run reset` | Deletes `var/state.db`, so the next start re-seeds from the CSVs |

Environment: `PORT` (3000), `HOST` (127.0.0.1), `DB_PATH` (`var/state.db`, or `:memory:`), `DATA_DIR` (`data/`), `ENGINE_PYTHON` (`python`), `ENGINE_TIMEOUT_MS` (15000), `LOG_LEVEL`.

## Endpoints

| Method and path | Success | Errors |
|---|---|---|
| `GET /health` | 200 `{status, engine}` | 503 if the engine is down |
| `GET /drivers[?available=true\|false]` | 200 list with `available` and `open_order_id` | 400 bad filter |
| `GET /trucks[?available=true\|false]` | 200 list with `available` and `open_order_id` | 400 bad filter |
| `GET /fleet/load-report` | 200 rows rejected or flagged while loading the CSVs | |
| `POST /orders/route` | **201** new assignment, **200** replay of the same order | 400 invalid, **409** same `order_id` with a different payload, **422 unroutable** |
| `POST /orders/route-batch` body `{"orders":[…]}` (1–100) | 200 per-order outcome: `assigned` / `replayed` / `unroutable` / `conflict` | 400 invalid or duplicate IDs in the batch |
| `GET /assignments[?status=assigned\|completed\|cancelled]` | 200 list | 400 bad filter |
| `GET /assignments/{order_id}` | 200 | 404 |
| `DELETE /assignments/{order_id}` | 200 cancelled, frees driver and truck (repeat → 200, `changed:false`) | 404, 409 if already completed |
| `POST /assignments/{order_id}/complete` | 200 completed, frees both, adds trip hours to the driver (repeat → 200, `changed:false`) | 404, 409 if cancelled |

All errors have one shape: `{"error": {"code", "message", "details?"}}`.

### Examples (PowerShell; `curl.exe` ships with Windows)

```powershell
'{"order_id":"A-1","customer":"Acme","pickup_lat":28.62,"pickup_lon":77.21,"drop_lat":28.70,"drop_lon":77.10,"weight_kg":300,"volume_m3":1.5,"temp_controlled":false,"hazmat":false,"priority":"express"}' | Set-Content order.json -Encoding ascii
curl.exe -X POST -H "Content-Type: application/json" --data "@order.json" http://127.0.0.1:3000/orders/route
```

Success (201), shortened:

```json
{ "order_id": "A-1", "status": "assigned", "driver_id": "D005", "truck_id": "T001", "depot": "DEL",
  "estimated_hours": 0.866, "distance_km": { "depot_to_pickup": 0.7, "pickup_to_drop": 13.9, "total": 14.6 },
  "reason": "T001 (mini) is the tightest valid fit: 40% of capacity used; hazmat and refrigerated trucks are kept free for orders that need them; express order: driver D005 (Anil Reddy, rating 4.3) is the highest-rated valid driver; 2.4 h of 9 h driven after this trip; 29 valid pair(s) considered",
  "replayed": false }
```

Unroutable (422). A 9,000 kg order:

```json
{ "status": "unroutable", "order_id": "BIG",
  "reason": "No valid driver and truck at DEL. The 29 closest option(s) each break 1 rule(s) (capacity). For example: 9000 kg exceeds T006 capacity 7000 kg.",
  "blocked_by": [{ "rule": "capacity", "title": "2. Truck carries the weight and volume", "closest_pairs_blocked": 29, "example": "9000 kg exceeds T006 capacity 7000 kg" }],
  "pairs_checked": 64, "closest_pairs": 29 }
```

Other calls:

```powershell
curl.exe "http://127.0.0.1:3000/trucks?available=true"
curl.exe -X POST http://127.0.0.1:3000/assignments/A-1/complete
curl.exe -X DELETE http://127.0.0.1:3000/assignments/A-1
```

## How the best pair is chosen (scoring rule)

All eight hard rules are checked first. Among the valid pairs, the **lowest cost** wins (`engine/routing_engine/scoring.py`):

| Term | Weight | Why a dispatcher wants it |
|---|---|---|
| Capacity waste = 1 − utilisation of the tighter dimension (kg or m³) | × 10 | Don't send a 7 t truck for a parcel. Use the smallest truck that fits. |
| Hazmat-approved truck on a non-hazmat order | + 2 | Hazmat trucks are scarce. Keep them free. |
| Refrigerated truck on a non-refrigerated order | + 2 | Same for reefers. |
| Hazmat-certified driver on a non-hazmat order | + 2 | Keep certified drivers for the orders only they can take. |
| HMV driver (any truck) | + 1 | Keep HMV drivers for heavy trucks. It's a per-driver cost, so it never pushes the choice towards a bigger truck. When a heavy truck is required, all valid drivers are HMV and the term cancels out. |
| Express order: (5 − rating) | × 3 | Express orders get the best-rated driver. |
| Hours after trip ÷ 9 | × 1 | Mild preference for fresher drivers, which spreads work and leaves slack. |

Order of importance: **truck fit > protecting scarce trucks and skills ≈ express rating > fatigue**. Ties break on `truck_id`, then `driver_id`, so results are deterministic. Every success includes a plain-English `reason` built from these terms.

## Real-world behaviour (Part C)

- **Repeated calls.** Idempotency is keyed on `order_id` plus a SHA-256 hash of the canonical order (key order and a missing `customer` don't matter). The same payload returns the stored assignment with **200** and `Idempotent-Replay: true`, and nothing new is reserved. A different payload under the same ID returns **409** and nothing changes. A *cancelled* order may be routed again. Unroutable results are not stored, so a retry is re-evaluated, because the fleet may have freed up.
- **Two requests at once.** Every state change (route, batch, cancel, complete) runs inside one async mutex: read who is free → ask the engine → save. Requests are serialised, so two callers can't both see a truck as free. As a last line of defence, SQLite has **partial unique indexes**: one open assignment per driver and per truck. Tested with 20 parallel orders and 6 parallel retries of one order.
- **Batch order.** It's re-evaluated after every assignment:
  1. Express orders come first, as the brief asks.
  2. Then the most constrained: fewest valid pairs, then heaviest, then input order.

  An order with a single option must not lose it to one that had ten. On top of that, the batch does a one-step **lookahead**: if the best pair for this order would take the *last* option of another waiting order, a different pair is chosen and the reason says so. For example, O0007 gives up a slightly better pair so that O0022 can still be served. Results are returned in input order, along with the `processing_order`.
- **Bad input.** Validation is strict JSON Schema, giving **400** with a `details` entry for every bad field:
  - weight or volume ≤ 0
  - missing fields
  - unknown `priority`
  - out-of-range or text coordinates
  - `"false"` sent as a string
  - unknown fields
  - malformed JSON

  Inputs are never coerced or silently dropped.
- **Data we don't trust.** The CSVs are validated row by row (`GET /fleet/load-report`):
  - Invalid rows are rejected with every reason found.
  - Exact duplicate IDs are kept once.
  - Duplicate IDs with *different* content reject every copy, because guessing could send a truck to the wrong place.
  - Unusable but valid rows are loaded and flagged: trucks in maintenance, off-duty drivers, pickups far from every depot.

  In the sample data, `O0028` (zero weight) and both `O0001` rows are rejected. `T004` and `T011` (maintenance) and `D001` and `D002` (off duty) are flagged.
- **Restart.** Nothing is lost. Assignments and driver hours live in SQLite (`var/state.db`, WAL mode), and a retry after a restart is still a replay (tested). The fleet is seeded from the CSVs only once, when the database is empty. Use `npm run reset` to start over. What isn't handled is a **new day**: hours never reset (see *Next steps*).

## Assumptions

- **The depot comes from the pickup.** An order has no depot field. A pair's depot is the truck's depot (the driver must be at the same one), and the pickup must be within 100 km of it. In the sample data every pickup is within reach of exactly one depot.
- **Rule boundaries follow the brief literally.** HMV is needed when gross weight is *strictly above* 7,500 kg, so the 7,400 kg reefer is fine with an LMV licence. 9.0 h is allowed and 9.01 h is not. Exactly full trucks are allowed.
- **Complete** adds the estimated trip hours (depot → pickup → drop + 0.5 h), as the brief says. It doesn't add a return leg. The driver is free again after completion.
- **Cancel** frees both the driver and the truck and adds no hours.
- **Batches** are processed as one locked unit. Duplicate IDs inside one batch are a 400, because which copy is meant is ambiguous.
- **Unroutable is 422**, a valid request that can't be fulfilled right now. It's never a 5xx. Inside a batch it's simply an outcome.

## Tests

- `engine/tests/` (pytest, 50 tests):
  - every hard rule, including the boundaries (exactly full, exactly 9 h, gross weight of 7,500 vs 7,400 kg)
  - scoring choices and deterministic ties
  - unroutable explanations, including the planted traps O0020, O0026, O0027 and O0029
  - batch ordering and lookahead
  - CSV validation
  - the worker protocol
- `test/api.test.js` (Node test runner, 35 tests):
  - every endpoint and status code
  - retry and parallel-retry idempotency
  - concurrent bookings
  - cancel and complete flows
  - batch replay and conflict
  - each kind of bad input
  - a restart that keeps state

## Next steps (with more time)

- **Day rollover:** reset `hours_driven_today` per driver per date, or store hours per day.
- **Better batch optimisation:** solve the batch as an assignment problem (max matching, then min cost) rather than greedy plus one-step lookahead.
- **Multi-instance deployment:** move the lock into the database (or Postgres advisory locks) and run a pool of engine workers.
- **Fleet admin endpoints:** driver on/off duty, truck maintenance, re-import CSVs with a diff.
- **Real road distance and time:** a routing service, with a driver's position after a delivery instead of "back at depot".
- **An OpenAPI document** generated from the schemas, plus request IDs in the logs.

## Repository layout

```
README.md       the original candidate instructions (unchanged)
ASSIGNMENT.md   the original brief (unchanged)
SOLUTION.md     this file: how to run the solution and how it works
src/            Node API (app, routes, dispatcher, store, engine client, lock, schemas, errors)
engine/         Python routing engine (routing_engine/) and its pytest suite (tests/)
test/           API tests
scripts/        demo.js, reset.js, generate_sample_data.py (original data generator, unchanged)
data/           drivers.csv, trucks.csv, orders.csv (sample data, unchanged)
docs/           DATA_DICTIONARY.md from the brief (unchanged)
```
