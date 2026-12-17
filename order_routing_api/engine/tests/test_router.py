"""Choosing between valid pairs, explaining failures, and batch ordering."""
import pytest

from routing_engine.router import EngineInputError, Fleet, route_batch, route_order

from conftest import driver, order, truck

MINI = truck(truck_id="T_MINI", type="mini", capacity_kg=750, capacity_m3=4, gvw_kg=1800)
BIG = truck(truck_id="T_20FT", type="20ft", capacity_kg=7000, capacity_m3=38, gvw_kg=12000, hazmat_approved=True)
REEFER = truck(truck_id="T_REEFER", type="reefer", capacity_kg=3000, capacity_m3=18, gvw_kg=7400, refrigerated=True)
HAZ = truck(truck_id="T_14FT", type="14ft", capacity_kg=4000, capacity_m3=22, gvw_kg=7000, hazmat_approved=True)


def fleet(drivers, trucks) -> Fleet:
    return Fleet(tuple(drivers), tuple(trucks))


# ---------------------------------------------------------------- scoring choices

def test_smallest_truck_that_fits_is_chosen():
    r = route_order(order(weight_kg=100, volume_m3=1), fleet([driver(licence_class="HMV")], [BIG, MINI]))
    assert r["status"] == "assigned" and r["truck_id"] == "T_MINI"


def test_special_trucks_kept_for_orders_that_need_them():
    # 1,500 kg fits the reefer (50%) and the 14ft (37%); a plain lcv (75%) fits too.
    lcv = truck(truck_id="T_LCV")
    r = route_order(order(weight_kg=1500, volume_m3=5), fleet([driver()], [REEFER, HAZ, lcv]))
    assert r["truck_id"] == "T_LCV"


def test_hazmat_driver_not_wasted_on_plain_order():
    d_haz = driver(driver_id="D_HAZ", hazmat_certified=True, licence_class="HMV", rating=4.9)
    d_plain = driver(driver_id="D_PLAIN", rating=3.5)
    r = route_order(order(), fleet([d_haz, d_plain], [truck()]))
    assert r["driver_id"] == "D_PLAIN"


def test_express_gets_best_rated_driver():
    low, high = driver(driver_id="D_LOW", rating=3.5), driver(driver_id="D_HIGH", rating=4.9)
    r = route_order(order(priority="express"), fleet([low, high], [truck()]))
    assert r["driver_id"] == "D_HIGH"
    assert "highest-rated" in r["reason"]


def test_hmv_driver_does_not_pull_in_a_bigger_truck():
    # Only an HMV driver is free: the small parcel must still get the small truck.
    r = route_order(order(weight_kg=50, volume_m3=0.3), fleet([driver(licence_class="HMV")], [BIG, HAZ, MINI]))
    assert r["truck_id"] == "T_MINI"


def test_choice_is_deterministic_on_ties():
    a, b = driver(driver_id="D_A"), driver(driver_id="D_B")
    r1 = route_order(order(), fleet([a, b], [truck()]))
    r2 = route_order(order(), fleet([b, a], [truck()]))
    assert r1["driver_id"] == r2["driver_id"] == "D_A"


def test_success_payload_has_everything_the_brief_asks_for():
    r = route_order(order(), fleet([driver()], [truck()]))
    assert {"driver_id", "truck_id", "estimated_hours", "distance_km", "reason"} <= r.keys()
    assert r["distance_km"]["total"] == pytest.approx(
        r["distance_km"]["depot_to_pickup"] + r["distance_km"]["pickup_to_drop"], abs=0.11)


# ---------------------------------------------------------------- unroutable explanations

def test_unroutable_names_the_blocking_rule():
    r = route_order(order(weight_kg=9000, volume_m3=30), fleet([driver(licence_class="HMV")], [MINI, BIG]))
    assert r["status"] == "unroutable"
    assert [b["rule"] for b in r["blocked_by"]] == ["capacity"]
    assert "T_20FT" in r["blocked_by"][0]["example"]  # the example uses the largest truck


def test_unroutable_ignores_far_away_depots():
    # A perfectly good pair exists at BOM, but the pickup is in Delhi: the reason must not be
    # "pickup_radius at BOM"; it must be the real DEL problem (driver off duty).
    bom_pair = [driver(driver_id="D_BOM", depot="BOM"), truck(truck_id="T_BOM", depot="BOM")]
    r = route_order(order(), fleet([driver(on_duty=False), bom_pair[0]], [truck(), bom_pair[1]]))
    assert r["status"] == "unroutable"
    assert {b["rule"] for b in r["blocked_by"]} == {"availability"}


def test_empty_fleet_is_unroutable_not_an_error():
    r = route_order(order(), fleet([], []))
    assert r["status"] == "unroutable"


# ---------------------------------------------------------------- batches

def test_batch_express_first():
    # One truck, two orders: the express one (listed second) gets it.
    std, exp = order(order_id="STD"), order(order_id="EXP", priority="express")
    r = route_batch([std, exp], fleet([driver()], [truck()]))
    assert r["processing_order"][0] == "EXP"
    statuses = {x["order_id"]: x["status"] for x in r["results"]}
    assert statuses == {"STD": "unroutable", "EXP": "assigned"}


def test_batch_results_keep_input_order():
    orders = [order(order_id="A"), order(order_id="B", priority="express")]
    r = route_batch(orders, fleet([driver(), driver(driver_id="D2")], [truck(), truck(truck_id="T2")]))
    assert [x["order_id"] for x in r["results"]] == ["A", "B"]


def test_batch_most_constrained_first():
    # Same priority. PLAIN (3,900 kg) fits only the 14ft, with either driver: 2 options.
    # HAZ fits the 14ft only with the certified driver: 1 option. HAZ is listed second but
    # must be processed first, otherwise input order alone would decide who gets the 14ft.
    plain = order(order_id="PLAIN", weight_kg=3900, volume_m3=20)
    haz = order(order_id="HAZ", hazmat=True, weight_kg=100, volume_m3=1)
    d = [driver(driver_id="D_HAZ", hazmat_certified=True), driver(driver_id="D2")]
    r = route_batch([plain, haz], fleet(d, [HAZ, truck(truck_id="T_LCV")]))
    assert r["processing_order"] == ["HAZ", "PLAIN"]
    by_id = {x["order_id"]: x for x in r["results"]}
    assert by_id["HAZ"]["truck_id"] == "T_14FT"


def test_batch_avoids_stranding_another_order():
    # BIG is express, so it is processed first, and on score alone it would take the 5.0-rated
    # driver. That driver is the only one who can take the (standard) hazmat order. The
    # lookahead makes BIG settle for the other driver so both orders are served.
    star = driver(driver_id="D_STAR", rating=5.0, hazmat_certified=True)
    normal = driver(driver_id="D_NORMAL", rating=3.0)
    big = order(order_id="BIG", priority="express", weight_kg=1900, volume_m3=10)
    haz = order(order_id="HAZ", priority="standard", hazmat=True, weight_kg=100, volume_m3=1)
    r = route_batch([big, haz], fleet([star, normal], [truck(), HAZ]))
    assert r["processing_order"][0] == "BIG"
    by_id = {x["order_id"]: x for x in r["results"]}
    assert by_id["BIG"]["driver_id"] == "D_NORMAL"
    assert "would have left HAZ" in by_id["BIG"]["reason"]
    assert by_id["HAZ"]["status"] == "assigned" and by_id["HAZ"]["driver_id"] == "D_STAR"


def test_single_route_has_no_lookahead():
    # Outside a batch there is nothing to protect: the best-scoring pair wins.
    star = driver(driver_id="D_STAR", rating=5.0, hazmat_certified=True)
    normal = driver(driver_id="D_NORMAL", rating=3.0)
    r = route_order(order(priority="express", weight_kg=1900, volume_m3=10), fleet([star, normal], [truck()]))
    assert r["driver_id"] == "D_STAR"


def test_batch_rejects_duplicate_ids():
    with pytest.raises(EngineInputError):
        route_batch([order(), order()], fleet([driver()], [truck()]))


def test_busy_resources_are_respected():
    r = route_order(order(), fleet([driver()], [truck()]), busy_trucks=["T1"])
    assert r["status"] == "unroutable"
    assert r["blocked_by"][0]["rule"] == "availability"
