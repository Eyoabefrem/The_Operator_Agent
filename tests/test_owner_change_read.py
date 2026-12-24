"""How an owner.changed event is read: a price in fields or in plain words applies at once; a rule
or a money limit is not mistaken for a new price; a stray status field never takes a product off."""
import pytest

CASES = [
    ({"product_id": "delivery-harness", "changes": {"pilot_price": 1200}}, ("delivery-harness", {"pilot_price": 1200})),
    ({"summary": "The pilot price is now EUR 1,200 (was EUR 1,500)."}, ("delivery-harness", {"pilot_price": 1200})),
    ({"note": "Pilot price lowered from EUR 1,500 to EUR 1,200, effective now."}, ("delivery-harness", {"pilot_price": 1200})),
    ({"text": "From Monday the price per change goes from EUR 400 to EUR 380."}, ("delivery-harness", {"unit_price": 380})),
    ({"product": "Mutation report", "price": {"amount": 275, "currency": "EUR"}}, ("mutation-report", {"unit_price": 275})),
    ({"status": "changed", "rule": "Do not book calls on Fridays."}, None),
    ({"text": "New rule: discounts above EUR 100 need my approval."}, None),
]


@pytest.fixture(scope="module")
def op(tmp_path_factory, monkeypatch_module=None):
    import os
    os.environ["OA_DATA_DIR"] = str(tmp_path_factory.mktemp("oc"))
    os.environ["OA_DB_PATH"] = os.path.join(os.environ["OA_DATA_DIR"], "operator.db")
    import importlib
    import operator_agent.server as server
    importlib.reload(server)
    return server.Operator()


@pytest.mark.parametrize("payload,want", CASES)
def test_owner_change_read(op, payload, want):
    got = op._read_owner_change(payload)
    if want is None:
        assert got is None
    else:
        assert (got["product_id"], got["changes"]) == want
