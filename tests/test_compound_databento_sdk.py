"""Check the actual pinned SDK interface with no credentials and zero network calls."""

import importlib.util
import os

import pytest


def test_databento_sdk_contract():
    if importlib.util.find_spec("databento") is None:
        if os.environ.get("SCORPION_REQUIRE_VENDOR_SDK") == "1":
            pytest.fail("pinned optional vendor SDK was not installed")
        pytest.skip("marketdata extra is not installed")
    import databento as db

    for name in ("Live", "CMBP1Msg", "SymbolMappingMsg", "ErrorMsg", "SystemMsg"):
        assert hasattr(db, name), name
    for name in (
        "instrument_id",
        "publisher_id",
        "ts_event",
        "ts_recv",
        "bid_px_00",
        "ask_px_00",
        "bid_sz_00",
        "ask_sz_00",
        "flags",
        "action",
        "side",
        "price",
        "size",
    ):
        assert hasattr(db.CMBP1Msg, name), name
    for name in ("instrument_id", "stype_in_symbol"):
        assert hasattr(db.SymbolMappingMsg, name), name
    assert hasattr(db.Live, "subscribe") and hasattr(db.Live, "stop")
