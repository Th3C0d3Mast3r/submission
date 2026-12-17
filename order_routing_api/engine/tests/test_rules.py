"""One or more cases per hard rule: the rule fires when it should and stays quiet otherwise."""
import pytest

from routing_engine.geo import estimate_trip, haversine_km
from routing_engine.rules import Pair, check

from conftest import DEL_LAT, DEL_LON, driver, order, truck


def rules_broken(o=None, d=None, t=None, busy_drivers=(), busy_trucks=()) -> set[str]:
    o, d, t = o or order(), d or driver(), t or truck()
    pair = Pair(o, d, t, estimate_trip(o, t.depot), frozenset(busy_drivers), frozenset(busy_trucks))
    return {v.rule for v in check(pair)}


def test_baseline_pair_is_valid():
    assert rules_broken() == set()


# Rule 1: availability
@pytest.mark.parametrize("kwargs", [
    {"t": truck(status="maintenance")},
    {"d": driver(on_duty=False)},
    {"busy_trucks": ["T1"]},
    {"busy_drivers": ["D1"]},
])
def test_rule1_availability(kwargs):
    assert rules_broken(**kwargs) == {"availability"}


# Rule 2: capacity, weight and volume separately, and the exact boundary
def test_rule2_weight_over_capacity():
    assert rules_broken(o=order(weight_kg=2001)) == {"capacity"}


def test_rule2_volume_over_capacity():
    assert rules_broken(o=order(volume_m3=12.1)) == {"capacity"}


def test_rule2_exactly_full_is_allowed():
    assert rules_broken(o=order(weight_kg=2000, volume_m3=12)) == set()


# Rule 3: refrigeration
def test_rule3_temp_controlled_needs_reefer():
    assert rules_broken(o=order(temp_controlled=True)) == {"refrigeration"}
    assert rules_broken(o=order(temp_controlled=True), t=truck(refrigerated=True)) == set()


# Rule 4: hazmat needs both truck and driver
def test_rule4_hazmat_truck_not_approved():
    assert rules_broken(o=order(hazmat=True), d=driver(hazmat_certified=True)) == {"hazmat"}


def test_rule4_hazmat_driver_not_certified():
    assert rules_broken(o=order(hazmat=True), t=truck(hazmat_approved=True)) == {"hazmat"}


def test_rule4_hazmat_both_ok():
    assert rules_broken(o=order(hazmat=True), t=truck(hazmat_approved=True),
                        d=driver(hazmat_certified=True)) == set()


# Rule 5: licence, strictly above 7,500 kg
def test_rule5_heavy_truck_needs_hmv():
    assert rules_broken(t=truck(gvw_kg=12000, capacity_kg=7000)) == {"licence"}
    assert rules_broken(t=truck(gvw_kg=12000, capacity_kg=7000), d=driver(licence_class="HMV")) == set()


def test_rule5_boundary_7500_is_light():
    assert rules_broken(t=truck(gvw_kg=7500)) == set()
    assert rules_broken(t=truck(gvw_kg=7400)) == set()  # the reefer in the sample data


# Rule 6: same depot
def test_rule6_different_depots():
    assert "same_depot" in rules_broken(d=driver(depot="BOM"))


# Rule 7: driving hours, including the boundary
def test_rule7_over_nine_hours():
    assert rules_broken(d=driver(hours_driven_today=8.5)) == {"driving_hours"}


def test_rule7_exactly_nine_hours_is_allowed():
    o = order()
    trip_hours = estimate_trip(o, "DEL").hours
    assert rules_broken(o=o, d=driver(hours_driven_today=9 - trip_hours)) == set()


def test_rule7_uses_both_legs_and_handling():
    o = order()
    trip = estimate_trip(o, "DEL")
    expected = (trip.depot_to_pickup_km + trip.pickup_to_drop_km) / 40 + 0.5
    assert trip.hours == pytest.approx(expected)


# Rule 8: pickup radius
def test_rule8_pickup_too_far():
    far = order(pickup_lat=DEL_LAT + 1.0, drop_lat=DEL_LAT + 1.05)  # ~111 km north
    assert "pickup_radius" in rules_broken(o=far)


def test_rule8_drop_far_is_fine_if_pickup_close():
    o = order(drop_lat=DEL_LAT + 0.9)  # drop ~100 km away, pickup 1 km away
    assert "pickup_radius" not in rules_broken(o=o)


def test_haversine_known_distance():
    # Delhi -> Mumbai is ~1,150 km great-circle.
    assert haversine_km(28.6139, 77.2090, 19.0760, 72.8777) == pytest.approx(1153, abs=5)
    assert haversine_km(DEL_LAT, DEL_LON, DEL_LAT, DEL_LON) == 0


def test_all_violations_reported_together():
    broken = rules_broken(o=order(hazmat=True, temp_controlled=True, weight_kg=9000),
                          d=driver(on_duty=False, depot="BOM"))
    assert broken >= {"availability", "capacity", "refrigeration", "hazmat", "same_depot"}
