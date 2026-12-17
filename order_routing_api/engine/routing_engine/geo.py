"""Distance and trip-time maths."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .config import AVERAGE_SPEED_KMH, DEPOTS, EARTH_RADIUS_KM, HANDLING_HOURS
from .models import Order


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle (straight-line) distance between two points, in km."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


@dataclass(frozen=True)
class Trip:
    depot: str
    depot_to_pickup_km: float
    pickup_to_drop_km: float

    @property
    def total_km(self) -> float:
        return self.depot_to_pickup_km + self.pickup_to_drop_km

    @property
    def hours(self) -> float:
        """ASSIGNMENT rule 7: (depot->pickup + pickup->drop) / 40 km/h + 0.5 h handling."""
        return self.total_km / AVERAGE_SPEED_KMH + HANDLING_HOURS


def estimate_trip(order: Order, depot: str) -> Trip:
    dlat, dlon = DEPOTS[depot]
    return Trip(
        depot=depot,
        depot_to_pickup_km=haversine_km(dlat, dlon, order.pickup_lat, order.pickup_lon),
        pickup_to_drop_km=haversine_km(order.pickup_lat, order.pickup_lon, order.drop_lat, order.drop_lon),
    )
