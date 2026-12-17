"""Typed records for drivers, trucks and orders, and strict parsing into them.

The same parsers serve two inputs:
  * CSV rows, where every value is a string, and
  * JSON from the API, where values are already numbers / booleans.
Each parser returns (record, errors). A record is only returned when errors is empty,
so nothing half-valid ever reaches the routing rules.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Callable

from .config import DEPOTS, LICENCE_CLASSES, PRIORITIES, TRUCK_STATUSES, TRUCK_TYPES


@dataclass(frozen=True)
class Driver:
    driver_id: str
    name: str
    licence_class: str
    hazmat_certified: bool
    depot: str
    hours_driven_today: float
    on_duty: bool
    rating: float


@dataclass(frozen=True)
class Truck:
    truck_id: str
    type: str
    capacity_kg: float
    capacity_m3: float
    gvw_kg: float
    refrigerated: bool
    hazmat_approved: bool
    depot: str
    status: str


@dataclass(frozen=True)
class Order:
    order_id: str
    customer: str
    pickup_lat: float
    pickup_lon: float
    drop_lat: float
    drop_lon: float
    weight_kg: float
    volume_m3: float
    temp_controlled: bool
    hazmat: bool
    priority: str


def to_dict(record: Driver | Truck | Order) -> dict[str, Any]:
    return asdict(record)


# --------------------------------------------------------------------------- field readers
# Each reader takes (row, key, errors) and returns the parsed value, or None after
# appending a human-readable error. Collecting all errors (not failing on the first)
# lets the load report say everything that is wrong with a row at once.

def _missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def text(row: dict, key: str, errors: list[str], *, choices: tuple[str, ...] | None = None,
         required: bool = True) -> str | None:
    value = row.get(key)
    if _missing(value):
        if required:
            errors.append(f"{key}: missing")
        return None if required else ""
    if not isinstance(value, str):
        errors.append(f"{key}: expected text, got {type(value).__name__}")
        return None
    value = value.strip()
    if choices is not None and value not in choices:
        errors.append(f"{key}: {value!r} is not one of {', '.join(choices)}")
        return None
    return value


def number(row: dict, key: str, errors: list[str], *, minimum: float | None = None,
           maximum: float | None = None, positive: bool = False) -> float | None:
    value = row.get(key)
    if _missing(value):
        errors.append(f"{key}: missing")
        return None
    if isinstance(value, bool):  # bool is an int subclass in Python; never accept it as a number
        errors.append(f"{key}: expected a number, got a boolean")
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        errors.append(f"{key}: {value!r} is not a number")
        return None
    if not math.isfinite(parsed):
        errors.append(f"{key}: must be a finite number")
        return None
    if positive and parsed <= 0:
        errors.append(f"{key}: must be greater than 0 (got {parsed:g})")
        return None
    if minimum is not None and parsed < minimum:
        errors.append(f"{key}: must be at least {minimum:g} (got {parsed:g})")
        return None
    if maximum is not None and parsed > maximum:
        errors.append(f"{key}: must be at most {maximum:g} (got {parsed:g})")
        return None
    return parsed


def boolean(row: dict, key: str, errors: list[str]) -> bool | None:
    value = row.get(key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    errors.append(f"{key}: {value!r} is not true or false" if not _missing(value) else f"{key}: missing")
    return None


def _build(cls: type, fields: dict[str, Any], errors: list[str]):
    return (None, errors) if errors else (cls(**fields), errors)


# --------------------------------------------------------------------------- parsers

def parse_driver(row: dict) -> tuple[Driver | None, list[str]]:
    e: list[str] = []
    fields = {
        "driver_id": text(row, "driver_id", e),
        "name": text(row, "name", e),
        "licence_class": text(row, "licence_class", e, choices=LICENCE_CLASSES),
        "hazmat_certified": boolean(row, "hazmat_certified", e),
        "depot": text(row, "depot", e, choices=tuple(DEPOTS)),
        "hours_driven_today": number(row, "hours_driven_today", e, minimum=0, maximum=24),
        "on_duty": boolean(row, "on_duty", e),
        "rating": number(row, "rating", e, minimum=1, maximum=5),
    }
    return _build(Driver, fields, e)


def parse_truck(row: dict) -> tuple[Truck | None, list[str]]:
    e: list[str] = []
    fields = {
        "truck_id": text(row, "truck_id", e),
        "type": text(row, "type", e, choices=TRUCK_TYPES),
        "capacity_kg": number(row, "capacity_kg", e, positive=True),
        "capacity_m3": number(row, "capacity_m3", e, positive=True),
        "gvw_kg": number(row, "gvw_kg", e, positive=True),
        "refrigerated": boolean(row, "refrigerated", e),
        "hazmat_approved": boolean(row, "hazmat_approved", e),
        "depot": text(row, "depot", e, choices=tuple(DEPOTS)),
        "status": text(row, "status", e, choices=TRUCK_STATUSES),
    }
    if not e and fields["capacity_kg"] >= fields["gvw_kg"]:
        e.append("capacity_kg must be below gvw_kg (gross weight includes the load)")
    return _build(Truck, fields, e)


def parse_order(row: dict) -> tuple[Order | None, list[str]]:
    e: list[str] = []
    fields = {
        "order_id": text(row, "order_id", e),
        "customer": text(row, "customer", e, required=False),
        "pickup_lat": number(row, "pickup_lat", e, minimum=-90, maximum=90),
        "pickup_lon": number(row, "pickup_lon", e, minimum=-180, maximum=180),
        "drop_lat": number(row, "drop_lat", e, minimum=-90, maximum=90),
        "drop_lon": number(row, "drop_lon", e, minimum=-180, maximum=180),
        "weight_kg": number(row, "weight_kg", e, positive=True),
        "volume_m3": number(row, "volume_m3", e, positive=True),
        "temp_controlled": boolean(row, "temp_controlled", e),
        "hazmat": boolean(row, "hazmat", e),
        "priority": text(row, "priority", e, choices=PRIORITIES),
    }
    return _build(Order, fields, e)


Parser = Callable[[dict], tuple[Any, list[str]]]
