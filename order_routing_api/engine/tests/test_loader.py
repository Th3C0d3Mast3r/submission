"""CSV validation against the real sample files and against hand-made bad rows."""
from routing_engine.loader import load_fleet, load_orders
from routing_engine.models import parse_driver, parse_order, parse_truck
from routing_engine.router import Fleet, route_order


def test_sample_fleet_loads_with_expected_warnings(data_dir):
    fleet = load_fleet(data_dir)
    assert len(fleet["drivers"]) == 30 and len(fleet["trucks"]) == 32
    assert fleet["report"]["rejected"] == []
    flagged = {w["id"] for w in fleet["report"]["warnings"]}
    assert {"D001", "D002", "T004", "T011"} <= flagged


def test_sample_orders_bad_rows_rejected(data_dir):
    result = load_orders(data_dir / "orders.csv")
    rejected_ids = [r["id"] for r in result["report"]["rejected"]]
    assert "O0028" in rejected_ids                    # zero weight / volume
    assert rejected_ids.count("O0001") == 2           # conflicting duplicate: both copies out
    loaded = {o["order_id"] for o in result["orders"]}
    assert "O0001" not in loaded and "O0028" not in loaded
    assert len(loaded) == 27


def _sample_fleet(data_dir) -> Fleet:
    f = load_fleet(data_dir)
    return Fleet(tuple(parse_driver(d)[0] for d in f["drivers"]), tuple(parse_truck(t)[0] for t in f["trucks"]))


def _sample_order(data_dir, order_id):
    for row in load_orders(data_dir / "orders.csv")["orders"]:
        if row["order_id"] == order_id:
            return parse_order(row)[0]
    raise KeyError(order_id)


def test_planted_unroutable_orders(data_dir):
    """The awkward orders in the sample data fail for the reason we expect, on a fresh fleet."""
    fleet = _sample_fleet(data_dir)
    expected = {"O0026": "capacity",        # 9,000 kg: heavier than any truck
                "O0020": "capacity",        # 39.7 m3: bigger than any truck (not labelled in the generator)
                "O0027": "hazmat",          # reefer + hazmat at BOM: no hazmat-certified HMV driver there
                "O0029": "driving_hours"}   # ~1,250 km trip
    for order_id, rule in expected.items():
        r = route_order(_sample_order(data_dir, order_id), fleet)
        assert r["status"] == "unroutable", order_id
        assert rule in {b["rule"] for b in r["blocked_by"]}, order_id


def test_parse_rejects_bad_values():
    _, errors = parse_driver({"driver_id": "D9", "name": "X", "licence_class": "XYZ", "hazmat_certified": "yes",
                              "depot": "PUN", "hours_driven_today": "-1", "on_duty": "true", "rating": "9"})
    joined = " ".join(errors)
    for field in ("licence_class", "hazmat_certified", "depot", "hours_driven_today", "rating"):
        assert field in joined


def test_parse_truck_capacity_must_be_below_gross_weight():
    _, errors = parse_truck({"truck_id": "T9", "type": "mini", "capacity_kg": "5000", "capacity_m3": "4",
                             "gvw_kg": "1800", "refrigerated": "false", "hazmat_approved": "false",
                             "depot": "DEL", "status": "available"})
    assert any("gvw_kg" in e for e in errors)


def test_parse_order_accepts_json_types_and_rejects_bool_as_number():
    row = {"order_id": "X", "pickup_lat": 28.6, "pickup_lon": 77.2, "drop_lat": 28.7, "drop_lon": 77.1,
           "weight_kg": 10, "volume_m3": 1, "temp_controlled": False, "hazmat": False, "priority": "standard"}
    record, errors = parse_order(row)
    assert errors == [] and record.weight_kg == 10
    _, errors = parse_order({**row, "weight_kg": True})
    assert any("weight_kg" in e for e in errors)


def test_exact_duplicates_are_kept_once(tmp_path):
    header = "driver_id,name,licence_class,hazmat_certified,depot,hours_driven_today,on_duty,rating\n"
    line = "D1,A,LMV,false,DEL,0,true,4.0\n"
    for name in ("drivers.csv", "trucks.csv"):
        (tmp_path / name).write_text(header + line + line if name == "drivers.csv" else
                                     "truck_id,type,capacity_kg,capacity_m3,gvw_kg,refrigerated,"
                                     "hazmat_approved,depot,status\n", encoding="utf-8")
    fleet = load_fleet(tmp_path)
    assert len(fleet["drivers"]) == 1
    assert any("exact duplicate" in w["message"] for w in fleet["report"]["warnings"])
