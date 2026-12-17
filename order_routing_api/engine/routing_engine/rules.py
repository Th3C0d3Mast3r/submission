"""The eight hard rules from ASSIGNMENT.md Part A.

Each rule is a small function: (Pair) -> violation message, or None when the rule passes.
They are evaluated *all together* (no short-circuit) so an unroutable order can be
explained fully: "the closest options failed on X and Y".
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .config import HMV_REQUIRED_ABOVE_GVW_KG, MAX_DRIVING_HOURS, MAX_PICKUP_DISTANCE_KM
from .geo import Trip
from .models import Driver, Order, Truck


@dataclass(frozen=True)
class Pair:
    """One candidate (driver, truck) for one order, plus the shared context the rules need."""
    order: Order
    driver: Driver
    truck: Truck
    trip: Trip                      # measured from the truck's depot
    busy_driver_ids: frozenset[str]
    busy_truck_ids: frozenset[str]


@dataclass(frozen=True)
class Violation:
    rule: str
    message: str


def _availability(p: Pair) -> str | None:
    problems = []
    if p.truck.status != "available":
        problems.append(f"truck {p.truck.truck_id} is in {p.truck.status}")
    if not p.driver.on_duty:
        problems.append(f"driver {p.driver.driver_id} is off duty")
    if p.truck.truck_id in p.busy_truck_ids:
        problems.append(f"truck {p.truck.truck_id} is on another open order")
    if p.driver.driver_id in p.busy_driver_ids:
        problems.append(f"driver {p.driver.driver_id} is on another open order")
    return "; ".join(problems) or None


def _capacity(p: Pair) -> str | None:
    problems = []
    if p.truck.capacity_kg < p.order.weight_kg:
        problems.append(f"{p.order.weight_kg:g} kg exceeds {p.truck.truck_id} capacity {p.truck.capacity_kg:g} kg")
    if p.truck.capacity_m3 < p.order.volume_m3:
        problems.append(f"{p.order.volume_m3:g} m3 exceeds {p.truck.truck_id} capacity {p.truck.capacity_m3:g} m3")
    return "; ".join(problems) or None


def _refrigeration(p: Pair) -> str | None:
    if p.order.temp_controlled and not p.truck.refrigerated:
        return f"order is temperature-controlled but {p.truck.truck_id} is not refrigerated"
    return None


def _hazmat(p: Pair) -> str | None:
    if not p.order.hazmat:
        return None
    problems = []
    if not p.truck.hazmat_approved:
        problems.append(f"truck {p.truck.truck_id} is not hazmat-approved")
    if not p.driver.hazmat_certified:
        problems.append(f"driver {p.driver.driver_id} is not hazmat-certified")
    return "; ".join(problems) or None


def _licence(p: Pair) -> str | None:
    if p.truck.gvw_kg > HMV_REQUIRED_ABOVE_GVW_KG and p.driver.licence_class != "HMV":
        return (f"{p.truck.truck_id} weighs {p.truck.gvw_kg:g} kg gross (> {HMV_REQUIRED_ABOVE_GVW_KG:g}) "
                f"but driver {p.driver.driver_id} holds {p.driver.licence_class}")
    return None


def _same_depot(p: Pair) -> str | None:
    if p.driver.depot != p.truck.depot:
        return f"driver is at {p.driver.depot}, truck is at {p.truck.depot}"
    return None


def _driving_hours(p: Pair) -> str | None:
    total = p.driver.hours_driven_today + p.trip.hours
    if total > MAX_DRIVING_HOURS:
        return (f"driver {p.driver.driver_id} has {p.driver.hours_driven_today:g} h + trip {p.trip.hours:.1f} h "
                f"= {total:.1f} h, over the {MAX_DRIVING_HOURS:g} h limit")
    return None


def _pickup_radius(p: Pair) -> str | None:
    if p.trip.depot_to_pickup_km > MAX_PICKUP_DISTANCE_KM:
        return (f"pickup is {p.trip.depot_to_pickup_km:.0f} km from {p.trip.depot}, "
                f"over {MAX_PICKUP_DISTANCE_KM:g} km")
    return None


# (rule id, human title, check). Order = rule number in the brief.
RULES: list[tuple[str, str, Callable[[Pair], str | None]]] = [
    ("availability", "1. Truck available, driver on duty, neither on an open order", _availability),
    ("capacity", "2. Truck carries the weight and volume", _capacity),
    ("refrigeration", "3. Temperature-controlled needs a refrigerated truck", _refrigeration),
    ("hazmat", "4. Hazmat needs an approved truck and a certified driver", _hazmat),
    ("licence", "5. Gross weight over 7,500 kg needs an HMV licence", _licence),
    ("same_depot", "6. Driver and truck at the same depot", _same_depot),
    ("driving_hours", "7. Driver stays within 9 hours today", _driving_hours),
    ("pickup_radius", "8. Pickup within 100 km of the depot", _pickup_radius),
]
RULE_TITLES = {rule_id: title for rule_id, title, _ in RULES}


def check(pair: Pair) -> list[Violation]:
    """Every rule this pair breaks; an empty list means the pair is valid."""
    return [Violation(rule_id, msg) for rule_id, _, fn in RULES if (msg := fn(pair)) is not None]
