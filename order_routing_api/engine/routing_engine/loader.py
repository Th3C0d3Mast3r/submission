"""Load the CSV files, keep only rows we can trust, and report everything else.

Policy (also in SOLUTION.md):
  * A row that fails validation is rejected with every reason found.
  * Duplicate IDs with identical content: keep one, warn.
  * Duplicate IDs with different content: reject every copy. We cannot know which one
    is right, and guessing could send a truck to the wrong place.
  * Rows that are valid but can never be used (truck in maintenance, driver off duty or
    out of hours, pickup far from every depot) are loaded and flagged as warnings.
"""
from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path
from typing import Any

from .config import DEPOTS, HANDLING_HOURS, MAX_DRIVING_HOURS, MAX_PICKUP_DISTANCE_KM
from .geo import haversine_km
from .models import Driver, Order, Parser, Truck, parse_driver, parse_order, parse_truck, to_dict


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def _load(path: Path, parser: Parser, id_field: str) -> tuple[list[Any], list[dict], list[dict]]:
    """Parse every row, then resolve duplicate IDs. Returns (records, rejected, warnings)."""
    rejected: list[dict] = []
    warnings: list[dict] = []
    by_id: dict[str, list[tuple[int, Any]]] = defaultdict(list)

    for line_no, row in enumerate(_read_csv(path), start=2):  # line 1 is the header
        record, errors = parser(row)
        if errors:
            rejected.append({"file": path.name, "line": line_no, "id": row.get(id_field) or None,
                             "reasons": errors})
        else:
            by_id[getattr(record, id_field)].append((line_no, record))

    records = []
    for record_id, copies in by_id.items():
        lines = [line for line, _ in copies]
        if len(copies) == 1:
            records.append(copies[0][1])
        elif len({rec for _, rec in copies}) == 1:  # frozen dataclasses compare by value
            records.append(copies[0][1])
            warnings.append({"file": path.name, "id": record_id,
                             "message": f"exact duplicate on lines {lines}; kept one copy"})
        else:
            for line, _ in copies:
                rejected.append({"file": path.name, "line": line, "id": record_id,
                                 "reasons": [f"{id_field} appears on lines {lines} with different "
                                             "content; all copies rejected"]})
    return records, rejected, warnings


def _driver_warnings(drivers: list[Driver]) -> list[dict]:
    out = []
    for d in drivers:
        if not d.on_duty:
            out.append({"file": "drivers.csv", "id": d.driver_id, "message": "off duty; cannot be assigned"})
        elif d.hours_driven_today + HANDLING_HOURS > MAX_DRIVING_HOURS:
            out.append({"file": "drivers.csv", "id": d.driver_id,
                        "message": f"{d.hours_driven_today:g} h driven; even the shortest trip "
                                   f"would exceed {MAX_DRIVING_HOURS:g} h"})
    return out


def _truck_warnings(trucks: list[Truck]) -> list[dict]:
    return [{"file": "trucks.csv", "id": t.truck_id, "message": f"status {t.status}; cannot be assigned"}
            for t in trucks if t.status != "available"]


def _order_warnings(orders: list[Order]) -> list[dict]:
    out = []
    for o in orders:
        nearest = min(haversine_km(lat, lon, o.pickup_lat, o.pickup_lon) for lat, lon in DEPOTS.values())
        if nearest > MAX_PICKUP_DISTANCE_KM:
            out.append({"file": "orders.csv", "id": o.order_id,
                        "message": f"pickup is {nearest:.0f} km from the nearest depot; unroutable"})
    return out


def load_fleet(data_dir: str | Path) -> dict:
    data_dir = Path(data_dir)
    drivers, d_rej, d_warn = _load(data_dir / "drivers.csv", parse_driver, "driver_id")
    trucks, t_rej, t_warn = _load(data_dir / "trucks.csv", parse_truck, "truck_id")
    return {
        "drivers": [to_dict(d) for d in drivers],
        "trucks": [to_dict(t) for t in trucks],
        "report": {
            "rejected": d_rej + t_rej,
            "warnings": d_warn + t_warn + _driver_warnings(drivers) + _truck_warnings(trucks),
        },
    }


def load_orders(path: str | Path) -> dict:
    orders, rejected, warnings = _load(Path(path), parse_order, "order_id")
    return {
        "orders": [to_dict(o) for o in orders],
        "report": {"rejected": rejected, "warnings": warnings + _order_warnings(orders)},
    }
