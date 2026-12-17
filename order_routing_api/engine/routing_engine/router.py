"""Routing: pick the best valid (driver, truck) for one order or a batch.

The engine is *pure*: the caller passes the current fleet and which drivers/trucks are
busy, and gets back a decision. It never stores anything. State, locking and
idempotency live in the API layer, so the engine is trivial to test.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Sequence

from .config import DEPOTS, HMV_REQUIRED_ABOVE_GVW_KG, MAX_DRIVING_HOURS, MAX_PICKUP_DISTANCE_KM
from .geo import Trip, estimate_trip
from .models import Driver, Order, Truck
from .rules import RULE_TITLES, Pair, check
from .scoring import Score, score_pair


class EngineInputError(ValueError):
    """The caller sent something the engine cannot work with."""


@dataclass(frozen=True)
class Fleet:
    drivers: tuple[Driver, ...]
    trucks: tuple[Truck, ...]


@dataclass(frozen=True)
class Candidate:
    driver: Driver
    truck: Truck
    trip: Trip
    score: Score

    @property
    def sort_key(self) -> tuple:
        return (round(self.score.cost, 9), self.truck.truck_id, self.driver.driver_id)


class OptionIndex:
    """The valid pairs of one *other* waiting order in a batch, indexed so we can ask in O(1):
    'if I take driver d and truck t, does this order lose every option it has?'"""

    def __init__(self, order_id: str, candidates: Sequence[Candidate]):
        self.order_id = order_id
        self.total = len(candidates)
        self.by_driver = Counter(c.driver.driver_id for c in candidates)
        self.by_truck = Counter(c.truck.truck_id for c in candidates)
        self.pairs = {(c.driver.driver_id, c.truck.truck_id) for c in candidates}

    def stranded_by(self, driver_id: str, truck_id: str) -> bool:
        lost = self.by_driver[driver_id] + self.by_truck[truck_id] - ((driver_id, truck_id) in self.pairs)
        return self.total > 0 and lost == self.total


# --------------------------------------------------------------------------- evaluation

def _trips(order: Order) -> dict[str, Trip]:
    return {depot: estimate_trip(order, depot) for depot in DEPOTS}


def valid_candidates(order: Order, fleet: Fleet, busy_drivers: frozenset[str],
                     busy_trucks: frozenset[str]) -> list[Candidate]:
    """All valid pairs, best (lowest cost) first. Only same-depot pairs can be valid."""
    trips = _trips(order)
    out = []
    for truck in fleet.trucks:
        trip = trips[truck.depot]
        for driver in fleet.drivers:
            if driver.depot != truck.depot:
                continue
            if not check(Pair(order, driver, truck, trip, busy_drivers, busy_trucks)):
                out.append(Candidate(driver, truck, trip, score_pair(order, driver, truck, trip)))
    out.sort(key=lambda c: c.sort_key)
    return out


def _explain_unroutable(order: Order, fleet: Fleet, busy_drivers: frozenset[str],
                        busy_trucks: frozenset[str]) -> dict:
    """Report the rules that block the *closest* options.

    Only realistic pairs are examined: driver and truck at the same depot, and that depot
    within pickup range (if any depot is). A pair split across depots, or at a depot 1,000 km
    away, can never become valid, so listing it would only hide the real reason.
    'Closest' = the pairs with the fewest broken rules.
    """
    trips = _trips(order)
    in_range = {d for d, trip in trips.items() if trip.depot_to_pickup_km <= MAX_PICKUP_DISTANCE_KM}
    depots = in_range or set(DEPOTS)
    # Largest trucks first, so examples read "39.7 m3 exceeds T006 (38 m3)", not "exceeds a mini".
    trucks = sorted((t for t in fleet.trucks if t.depot in depots), key=lambda t: (-t.capacity_kg, t.truck_id))

    evaluated = [check(Pair(order, d, t, trips[t.depot], busy_drivers, busy_trucks))
                 for t in trucks for d in fleet.drivers if d.depot == t.depot]
    if not evaluated:
        return {"pairs_checked": 0, "closest_pairs": 0, "blocked_by": [],
                "reason": f"no drivers and trucks at a depot within reach ({', '.join(sorted(depots))})"}

    fewest = min(len(v) for v in evaluated)
    closest = [v for v in evaluated if len(v) == fewest]
    counts: Counter[str] = Counter()
    example: dict[str, str] = {}
    for violations in closest:
        for v in violations:
            counts[v.rule] += 1
            example.setdefault(v.rule, v.message)

    blocked_by = [{"rule": rule, "title": RULE_TITLES[rule], "closest_pairs_blocked": n, "example": example[rule]}
                  for rule, n in counts.most_common()]
    return {
        "pairs_checked": len(evaluated),
        "closest_pairs": len(closest),
        "blocked_by": blocked_by,
        "reason": (f"No valid driver and truck at {', '.join(sorted(depots))}. The {len(closest)} closest "
                   f"option(s) each break {fewest} rule(s) ({', '.join(b['rule'] for b in blocked_by)}). "
                   f"For example: {blocked_by[0]['example']}."),
    }


# --------------------------------------------------------------------------- explanation

def _reason(order: Order, best: Candidate, valid: list[Candidate], protected: list[str]) -> list[str]:
    t, d, parts = best.truck, best.driver, best.score.parts
    lines = []

    tightest = max(c.score.utilisation for c in valid)
    if best.score.utilisation >= tightest:
        lines.append(f"{t.truck_id} ({t.type}) is the tightest valid fit: {best.score.utilisation:.0%} of capacity used")
    else:
        lines.append(f"{t.truck_id} ({t.type}) uses {best.score.utilisation:.0%} of capacity; "
                     "tighter trucks scored worse on the other factors")

    uses_special = parts["hazmat_truck_unneeded"] or parts["reefer_truck_unneeded"]
    plain_existed = any(not (c.score.parts["hazmat_truck_unneeded"] or c.score.parts["reefer_truck_unneeded"])
                        for c in valid)
    if uses_special and not plain_existed:
        lines.append("a hazmat/refrigerated truck was used because no plain truck was valid")
    elif uses_special:
        lines.append("a hazmat/refrigerated truck was used because the plain options fit much worse")
    elif not (order.hazmat or order.temp_controlled):
        lines.append("hazmat and refrigerated trucks are kept free for orders that need them")

    over = []
    if parts["hazmat_driver_unneeded"]:
        over.append("hazmat-certified")
    if d.licence_class == "HMV" and t.gvw_kg <= HMV_REQUIRED_ABOVE_GVW_KG:
        over.append("HMV-licensed")
    if order.priority == "express":
        top = max(c.driver.rating for c in valid)
        rank = "the highest-rated valid driver" if d.rating >= top else "the best overall choice"
        lines.append(f"express order: driver {d.driver_id} ({d.name}, rating {d.rating:g}) is {rank}")
    elif over:
        lines.append(f"driver {d.driver_id} ({d.name}) is {' and '.join(over)}, "
                     "but no less-qualified driver made a better pair")
    else:
        lines.append(f"driver {d.driver_id} ({d.name}) is not over-qualified for this order")

    if protected:
        lines.append(f"a cheaper pair was skipped because it would have left {', '.join(protected)} "
                     "in this batch with no option")

    lines.append(f"{d.hours_driven_today + best.trip.hours:.1f} h of {MAX_DRIVING_HOURS:g} h driven after this trip")
    lines.append(f"{len(valid)} valid pair(s) considered")
    return lines


# --------------------------------------------------------------------------- routing

def route_order(order: Order, fleet: Fleet, busy_drivers: Iterable[str] = (),
                busy_trucks: Iterable[str] = (), *, others: Sequence[OptionIndex] = (),
                valid: list[Candidate] | None = None) -> dict:
    """Route one order. `others` (batch only) are the remaining orders' options: we avoid a
    pair that would take the last option of another order, when a different pair exists."""
    busy_d, busy_t = frozenset(busy_drivers), frozenset(busy_trucks)
    if valid is None:
        valid = valid_candidates(order, fleet, busy_d, busy_t)
    if not valid:
        return {"order_id": order.order_id, "status": "unroutable",
                **_explain_unroutable(order, fleet, busy_d, busy_t)}

    def stranded(c: Candidate) -> list[str]:
        return [o.order_id for o in others if o.stranded_by(c.driver.driver_id, c.truck.truck_id)]

    best = min(valid, key=lambda c: (len(stranded(c)), c.sort_key)) if others else valid[0]
    protected = stranded(valid[0]) if best is not valid[0] else []
    details = _reason(order, best, valid, protected)
    return {
        "order_id": order.order_id,
        "status": "assigned",
        "driver_id": best.driver.driver_id,
        "truck_id": best.truck.truck_id,
        "depot": best.truck.depot,
        "distance_km": {
            "depot_to_pickup": round(best.trip.depot_to_pickup_km, 1),
            "pickup_to_drop": round(best.trip.pickup_to_drop_km, 1),
            "total": round(best.trip.total_km, 1),
        },
        "estimated_hours": round(best.trip.hours, 3),
        "driver_hours_after_trip": round(best.driver.hours_driven_today + best.trip.hours, 3),
        "score": round(best.score.cost, 3),
        "valid_pairs": len(valid),
        "reason": "; ".join(details),
        "reason_details": details,
    }


def batch_sort_key(order: Order, valid_count: int, position: int) -> tuple:
    """Batch processing order, re-evaluated after every assignment:
    1. express before standard (the brief: express orders get the best resources);
    2. routable before unroutable (unroutable ones consume nothing; listed last for clarity);
    3. fewest valid pairs first (most constrained: an order with one option must not lose
       it to an order that had ten);
    4. heavier first, then original position (deterministic).
    """
    return (order.priority != "express", valid_count == 0, valid_count, -order.weight_kg, position)


def route_batch(orders: list[Order], fleet: Fleet, busy_drivers: Iterable[str] = (),
                busy_trucks: Iterable[str] = ()) -> dict:
    ids = [o.order_id for o in orders]
    if len(ids) != len(set(ids)):
        raise EngineInputError("duplicate order_id in batch")

    busy_d, busy_t = set(busy_drivers), set(busy_trucks)
    pending = list(enumerate(orders))
    results: list[dict | None] = [None] * len(orders)
    sequence: list[str] = []

    while pending:
        fd, ft = frozenset(busy_d), frozenset(busy_t)
        options = {i: valid_candidates(o, fleet, fd, ft) for i, o in pending}
        position, order = min(pending, key=lambda io: batch_sort_key(io[1], len(options[io[0]]), io[0]))
        pending.remove((position, order))

        others = [OptionIndex(o.order_id, options[i]) for i, o in pending if options[i]]
        result = route_order(order, fleet, fd, ft, others=others, valid=options[position])
        result["batch_position"] = len(sequence) + 1
        if result["status"] == "assigned":
            busy_d.add(result["driver_id"])
            busy_t.add(result["truck_id"])
        results[position] = result
        sequence.append(order.order_id)

    return {"results": results, "processing_order": sequence}
