"""How we choose the *best* pair among the valid ones.

Lower cost wins. Each term is something a dispatcher would care about:

  capacity_waste       Use the smallest truck that fits. 1 - utilisation of the binding
                       dimension (weight or volume), so a 750 kg mini carrying 700 kg
                       beats a 7 t truck carrying the same parcel.
  special_truck        Do not tie up a hazmat-approved or refrigerated truck for an order
                       that needs neither; those trucks are scarce.
  hazmat_driver        Do not use a hazmat-certified driver on a non-hazmat order.
  hmv_driver           Prefer LMV drivers; keep HMV drivers for heavy trucks. This is a
                       per-driver cost (not "HMV on a light truck"), so it never pushes the
                       choice towards a bigger truck. When a heavy truck is needed, every
                       valid driver is HMV and the term cancels out.
  express_rating       Express orders get the best-rated driver (5.0 = no cost).
  fatigue              Mild preference for the driver with more hours left after the trip,
                       which spreads work and leaves slack for later orders.

Weights were set so that the business priorities dominate in this order:
truck fit > protecting scarce equipment/skills ~ express rating > fatigue.
Ties are broken by truck_id then driver_id so the answer is always deterministic.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import MAX_DRIVING_HOURS
from .geo import Trip
from .models import Driver, Order, Truck

WEIGHTS = {
    "capacity_waste": 10.0,       # x (0..1)
    "hazmat_truck_unneeded": 2.0,
    "reefer_truck_unneeded": 2.0,
    "hazmat_driver_unneeded": 2.0,
    "hmv_driver": 1.0,
    "express_rating": 3.0,        # x (5 - rating), express orders only
    "fatigue": 1.0,               # x (hours after trip / max hours)
}


@dataclass(frozen=True)
class Score:
    cost: float
    utilisation: float
    parts: dict[str, float] = field(hash=False, compare=False)


def utilisation(order: Order, truck: Truck) -> float:
    """Share of the truck used on its tighter dimension (weight or volume)."""
    return max(order.weight_kg / truck.capacity_kg, order.volume_m3 / truck.capacity_m3)


def score_pair(order: Order, driver: Driver, truck: Truck, trip: Trip) -> Score:
    used = utilisation(order, truck)
    terms = {
        "capacity_waste": 1.0 - used,
        "hazmat_truck_unneeded": float(truck.hazmat_approved and not order.hazmat),
        "reefer_truck_unneeded": float(truck.refrigerated and not order.temp_controlled),
        "hazmat_driver_unneeded": float(driver.hazmat_certified and not order.hazmat),
        "hmv_driver": float(driver.licence_class == "HMV"),
        "express_rating": (5.0 - driver.rating) if order.priority == "express" else 0.0,
        "fatigue": (driver.hours_driven_today + trip.hours) / MAX_DRIVING_HOURS,
    }
    parts = {name: WEIGHTS[name] * value for name, value in terms.items()}
    return Score(cost=sum(parts.values()), utilisation=used, parts=parts)
