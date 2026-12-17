"""Long-running worker that the Node API talks to over stdin/stdout.

Protocol: one JSON object per line.
  request : {"id": 1, "method": "route", "params": {...}}
  response: {"id": 1, "result": {...}}  or  {"id": 1, "error": {"code": "...", "message": "..."}}

Methods
  ping                                   -> {"pong": true}
  load_fleet   {data_dir}                -> {drivers, trucks, report}
  load_orders  {path}                    -> {orders, report}
  route        {order, drivers, trucks, busy_driver_ids, busy_truck_ids}
  route_batch  {orders, drivers, trucks, busy_driver_ids, busy_truck_ids}

stdout carries only protocol lines; anything diagnostic goes to stderr.
"""
from __future__ import annotations

import json
import sys
import traceback
from typing import Any, Callable

from .loader import load_fleet, load_orders
from .models import parse_driver, parse_order, parse_truck
from .router import EngineInputError, Fleet, route_batch, route_order


def _parse_all(items: Any, parser: Callable, label: str) -> list:
    if not isinstance(items, list):
        raise EngineInputError(f"{label} must be a list")
    out = []
    for i, item in enumerate(items):
        record, errors = parser(item if isinstance(item, dict) else {})
        if errors:
            raise EngineInputError(f"{label}[{i}] is invalid: {'; '.join(errors)}")
        out.append(record)
    return out


def _fleet_args(params: dict) -> tuple[Fleet, list[str], list[str]]:
    fleet = Fleet(drivers=tuple(_parse_all(params.get("drivers"), parse_driver, "drivers")),
                  trucks=tuple(_parse_all(params.get("trucks"), parse_truck, "trucks")))
    return fleet, list(params.get("busy_driver_ids") or []), list(params.get("busy_truck_ids") or [])


def _route(params: dict) -> dict:
    order = _parse_all([params.get("order")], parse_order, "order")[0]
    return route_order(order, *_fleet_args(params))


def _route_batch(params: dict) -> dict:
    orders = _parse_all(params.get("orders"), parse_order, "orders")
    return route_batch(orders, *_fleet_args(params))


METHODS: dict[str, Callable[[dict], Any]] = {
    "ping": lambda _: {"pong": True},
    "load_fleet": lambda p: load_fleet(p["data_dir"]),
    "load_orders": lambda p: load_orders(p["path"]),
    "route": _route,
    "route_batch": _route_batch,
}


def handle(line: str) -> dict:
    try:
        request = json.loads(line)
    except json.JSONDecodeError as exc:
        return {"id": None, "error": {"code": "bad_request", "message": f"invalid JSON: {exc}"}}

    req_id = request.get("id")
    method = METHODS.get(request.get("method"))
    if method is None:
        return {"id": req_id, "error": {"code": "unknown_method", "message": str(request.get("method"))}}
    try:
        return {"id": req_id, "result": method(request.get("params") or {})}
    except (EngineInputError, KeyError, FileNotFoundError) as exc:
        return {"id": req_id, "error": {"code": "bad_input", "message": str(exc)}}
    except Exception as exc:  # keep the worker alive; report and carry on
        traceback.print_exc(file=sys.stderr)
        return {"id": req_id, "error": {"code": "engine_error", "message": repr(exc)}}


def main() -> None:
    for line in sys.stdin:
        if line.strip():
            sys.stdout.write(json.dumps(handle(line)) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
