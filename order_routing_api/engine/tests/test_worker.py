"""The JSON-lines protocol the Node API relies on."""
import json

from routing_engine.models import to_dict
from routing_engine.worker import handle

from conftest import driver, order, truck


def call(method, params=None, req_id=1):
    return handle(json.dumps({"id": req_id, "method": method, "params": params or {}}))


def test_ping():
    assert call("ping") == {"id": 1, "result": {"pong": True}}


def test_route_roundtrip():
    r = call("route", {"order": to_dict(order()), "drivers": [to_dict(driver())],
                       "trucks": [to_dict(truck())], "busy_driver_ids": [], "busy_truck_ids": []})
    assert r["result"]["status"] == "assigned"


def test_bad_input_is_an_error_response_not_a_crash():
    r = call("route", {"order": {"order_id": "X"}, "drivers": [], "trucks": []})
    assert r["error"]["code"] == "bad_input"


def test_unknown_method_and_bad_json():
    assert call("nope")["error"]["code"] == "unknown_method"
    assert handle("{not json")["error"]["code"] == "bad_request"
