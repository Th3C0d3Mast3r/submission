"""Small factories so each test states only what it is about."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from routing_engine.config import DEPOTS
from routing_engine.models import Driver, Order, Truck

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
DEL_LAT, DEL_LON = DEPOTS["DEL"]


def driver(**kw) -> Driver:
    base = Driver(driver_id="D1", name="Test Driver", licence_class="LMV", hazmat_certified=False,
                  depot="DEL", hours_driven_today=0.0, on_duty=True, rating=4.0)
    return replace(base, **kw)


def truck(**kw) -> Truck:
    base = Truck(truck_id="T1", type="lcv", capacity_kg=2000, capacity_m3=12, gvw_kg=4500,
                 refrigerated=False, hazmat_approved=False, depot="DEL", status="available")
    return replace(base, **kw)


def order(**kw) -> Order:
    # Pickup ~1 km from the DEL depot, drop ~10 km away: a short, easy trip.
    base = Order(order_id="O1", customer="C", pickup_lat=DEL_LAT + 0.01, pickup_lon=DEL_LON,
                 drop_lat=DEL_LAT + 0.1, drop_lon=DEL_LON, weight_kg=500, volume_m3=2,
                 temp_controlled=False, hazmat=False, priority="standard")
    return replace(base, **kw)


@pytest.fixture
def data_dir() -> Path:
    return DATA_DIR
