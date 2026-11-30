"""v8.17.24 Regression Suite — TRUE_LIVE_PRICE_ENGINE + deviation tolerances
(the owner's engineering commission: audit → central engine → guard → tests).

Audit verdict encoded here (the 12-point final report's evidence):
  1. status taxonomy: VERIFIED/CONSENSUS→LIVE, SINGLE→UNVERIFIED,
     GRACE→DELAYED, STALE→STALE, DOWN→OFFLINE (NO VERIFIED PRICE);
  2. engine verdict fields: instrument=SPOT, price_type=last, bid/ask=None
     + the honest public-references statement (never a fabricated spread);
  3. deviation tolerances are ADMIN-ADJUSTABLE via settings
     (price_gate_tol_abs / price_gate_tol_ratio) — a wide tolerance admits
     a near-anchor quote, a narrow one REJECTS it (REJECTED semantics =
     check_quote refusal); defaults keep every prior contract intact;
  4. THE INCIDENT, regression-locked: bot 3645.25 (verified spot anchor)
     vs platform app 3616 (venue CFD/derivative contract basis) are TWO
     DIFFERENT INSTRUMENTS — the engine returns the spot verdict and the
     derivative is a separate labeled approximation (never mixed);
  5. all-providers-down → OFFLINE + price None → signals stop (the strict
     assert_tradable path) — data honesty outranks signal output.
"""
from __future__ import annotations

import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb import config, db
from fysb.engines import market_data, price_gate as pg, true_price


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v81724.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    monkeypatch.setattr(config, "ADMIN_ID", 817241)
    monkeypatch.setenv("FYSB_PRICE_GATE", "1")
    db.init_db()
    db.set_setting("price_gate_enabled", "1")
    db.set_setting("price_gate_tol_abs", "6.0")
    db.set_setting("price_gate_tol_ratio", "0.0025")
    pg._cache.clear()
    pg._TD_REF_CACHE["px"], pg._TD_REF_CACHE["t"] = None, 0.0
    pg._BQ_REF_CACHE["px"], pg._BQ_REF_CACHE["t"] = None, 0.0  # v8.17.26
    return tmp_path


PACK = [("gold-ref", 3645.0), ("fx-ref-quote", 3645.4), ("keyed", 3645.25)]


def test_01_taxonomy_maps_every_tier():
    assert true_price.status_of_tier("VERIFIED") == "LIVE"
    assert true_price.status_of_tier("CONSENSUS") == "LIVE"
    assert true_price.status_of_tier("SINGLE") == "UNVERIFIED"
    assert true_price.status_of_tier("GRACE") == "DELAYED"
    assert true_price.status_of_tier("STALE") == "STALE"
    assert true_price.status_of_tier("DOWN") == "OFFLINE"
    assert true_price.word_of("LIVE") == "حي موثَّق"
    assert "NO VERIFIED PRICE" in true_price.word_of("OFFLINE")


def test_02_verified_verdict_is_spot_last_with_honest_bidask(env):
    with patch.object(pg, "_fetch_sources", return_value=PACK):
        v = true_price.verified_quote("XAUUSD")
    assert v["status"] == "LIVE" and v["instrument"] == "SPOT"
    assert v["price"] == pytest.approx(3645.25, abs=0.5)
    assert v["price_type"] == "last"
    assert v["bid"] is None and v["ask"] is None
    assert "Bid/Ask" in v["bid_ask_note"]


def test_03_single_witness_is_never_called_live(env):
    with patch.object(pg, "_fetch_sources", return_value=[("gold-ref", 3648.0)]):
        v = true_price.verified_quote("XAUUSD")
    assert v["status"] == "UNVERIFIED" and v["tier"] == "SINGLE"


def test_04_all_down_is_offline_no_verified_price(env):
    with patch.object(pg, "_fetch_sources", return_value=[]):
        v = true_price.verified_quote("XAUUSD")
    assert v["status"] == "OFFLINE" and v["price"] is None
    assert true_price.word_of(v["status"]).startswith("غير متاح")


def test_05_deviation_tolerance_is_admin_adjustable(env):
    """The deviation guard's limit is a SETTING, not a hardcoded fate."""
    with patch.object(pg, "_fetch_sources",
                      return_value=[("gold-ref", 3645.0), ("keyed", 3645.25)]):
        pg.anchor("XAUUSD")
        base = 3645.0
        db.set_setting("price_gate_tol_abs", "30.0")
        assert pg.check_quote("XAUUSD", base + 25.0) == pytest.approx(base + 25.0)
        db.set_setting("price_gate_tol_abs", "1.0")
        with pytest.raises(pg.GateRefused):
            pg.check_quote("XAUUSD", base + 25.0)   # REJECTED


def test_06_incident_3645_25_vs_3616_are_two_instruments(env):
    """Regression lock for the owner's numbers: 3645.25 is the verified SPOT
    verdict; 3616 is the venue DERIVATIVE/CFD contract pricing — labelled,
    separated, and never allowed to price the analysis."""
    with patch.object(pg, "_fetch_sources", return_value=PACK):
        v = true_price.verified_quote("XAUUSD")
    assert v["price"] == pytest.approx(3645.25, abs=0.5)
    with patch.object(market_data, "fetch_bybit_linear_price", return_value=3616.0), \
         patch.object(market_data, "fetch_bybit_spot_gold_price",
                      side_effect=RuntimeError("n/a")):
        approx = market_data.cfd_approx_price("XAUUSD")
    assert approx == pytest.approx(3616.0), "the CFD approximation is its own labeled line"
    assert abs(v["price"] - approx) > 20, "two different instruments, provably"
    # and the spot verdict NEVER becomes the derivative number:
    assert v["price"] != pytest.approx(approx, abs=1.0)


def test_07_strict_trading_stays_blocked_without_verification(env):
    with patch.object(pg, "_fetch_sources", return_value=[]):
        t = true_price.tradable("XAUUSD")
    assert t["ok"] is False, "NO VERIFIED PRICE → NO TRADE"
    assert "لا إشارات" in t.get("reason", "") or "OFFLINE" == t.get("status")
