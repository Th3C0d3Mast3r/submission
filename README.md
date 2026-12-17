# Technical Assignments: Submission

This repository holds two assignments. Each folder keeps the original brief unchanged (`README.md`, `ASSIGNMENT.md`, `docs/DATA_DICTIONARY.md` and the data). The solution is added alongside it.

| Folder | Assignment | Start here | Stack |
|---|---|---|---|
| [`order_routing_api/`](order_routing_api/) | Order Routing API | [`order_routing_api/SOLUTION.md`](order_routing_api/SOLUTION.md) | Node.js (Fastify) API + Python routing engine, SQLite state |
| [`crm_lifecycle_etl/`](crm_lifecycle_etl/) | CRM Lifecycle ETL | [`crm_lifecycle_etl/SOLUTION.md`](crm_lifecycle_etl/SOLUTION.md) | Python (standard library) + SQLite warehouse |

## Run

```bash
# Order Routing API (Node 22.13+ and Python 3.11+)
cd order_routing_api
npm install
npm run test:all      # Python engine tests + API tests
npm start             # http://127.0.0.1:3000

# CRM Lifecycle ETL (Python 3.11+)
cd crm_lifecycle_etl
python -m crm_etl run --as-of 2026-11-16
python -m crm_etl analytics
pip install pytest && python -m pytest
```
