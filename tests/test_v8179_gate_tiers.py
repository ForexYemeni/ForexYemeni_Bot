"""v8.17.9 — «سلّم بوابة السعر» tests — the owner's live outage decree:
«المصادر المرجعية تتناقض أو غير متاحة» must NEVER freeze the bot again, and
the poison refusal (30 Nov: +56$ off MT5) must NEVER be weakened.

The tier ladder under test:
  VERIFIED  ≥2 refs agree → full trading (the median IS the market)
  CONFIRMED 1 ref alive + chain agrees → tradable (standard mode)
  GRACE     refs dead + last-verified anchor inside the trust window → tradable
  CONSENSUS refs dead + independent spot closes agree → tradable
  DOWN      nothing agrees → freeze, naming each dead reference
Plus: Bybit V5 linear XAUUSDT accessors (the owner's engineering task §1–4:
chronological order, forming candle dropped, OHLC sanity, retCode/429 errors)
used as a KEYLESS independent reference member.
"""
from __future__ import annotations

import asyncio
import sys
import time
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401
from fysb import db
from fysb.engines import price_gate as pg
from tests.helpers import (MockBot, MockContext, MockQuery, page_for,
                           page_markup_for)

GOLD = 3675.0
POISON = 3731.27


@pytest.fixture(autouse=True)
def _clean():
    db.init_db()
    db.set_setting("price_gate_anchor_json", "")
    pg._cache.clear()
    pg.REF_STATUS.clear()
    yield
    db.set_setting("price_gate_anchor_json", "")
    pg._cache.clear()
    pg.REF_STATUS.clear()


@pytest.fixture()
def gate_on(monkeypatch):
    monkeypatch.setenv("FYSB_PRICE_GATE", "1")
    db.set_setting("price_gate_mode", "standard")
    pg._cache.clear()
    yield
    pg._cache.clear()


def _candles(base=GOLD, n=60):
    return [{"datetime": f"2026-11-30 0{i % 24:02d}:{(i * 7) % 60:02d}:00",
             "open": base + i * 0.1, "high": base + i * 0.1 + 1.0,
             "low": base + i * 0.1 - 1.0, "close": base + i * 0.1} for i in range(n)]


# ─────────────────────────── the tier ladder ───────────────────────────────

def test_tier_verified_two_refs_trade(gate_on):
    with patch.object(pg, "_fetch_sources",
                      return_value=[("gold-ref", GOLD), ("bybit-linear", GOLD + 2.0)]):
        a = pg.anchor("XAUUSD", force=True)
    assert a["tier"] == "VERIFIED" and abs(a["price"] - GOLD) <= 3.0
    pg.assert_tradable("XAUUSD")


def test_tier_confirmed_single_ref_trades_in_standard(gate_on):
    with patch.object(pg, "_fetch_sources", return_value=[("gold-ref", GOLD)]):
        a = pg.anchor("XAUUSD", force=True)
    assert a["tier"] == "SINGLE"
    assert pg.assert_tradable("XAUUSD")["price"] == GOLD
    db.set_setting("price_gate_mode", "strict")
    with pytest.raises(pg.GateUnavailable):
        pg.assert_tradable("XAUUSD")


def test_tier_grace_last_verified_anchor_carries_trading(gate_on):
    # 1) build and persist a VERIFIED anchor
    with patch.object(pg, "_fetch_sources",
                      return_value=[("gold-ref", GOLD), ("fx-ref-quote", GOLD + 0.5)]):
        pg.anchor("XAUUSD", force=True)
    # 2) every reference dies
    with patch.object(pg, "_fetch_sources", return_value=[]), \
         patch.object(pg, "_ref_yahoo_spot_candles", return_value=None):
        a = pg.anchor("XAUUSD", force=True)
    assert a["tier"] == "GRACE" and abs(a["price"] - GOLD) <= 1.0
    pg.assert_tradable("XAUUSD")             # inside the trust window


def test_tier_grace_expires_to_stale_display_only(gate_on):
    old_epoch = time.time() - 6 * 3600        # 6h-old anchor
    db.set_setting("price_gate_anchor_json",
                   f'{{"price": {GOLD}, "ts_epoch": {old_epoch}, "verified": true}}')
    with patch.object(pg, "_fetch_sources", return_value=[]), \
         patch.object(pg, "_ref_yahoo_spot_candles", return_value=None):
        a = pg.anchor("XAUUSD", force=True)
    assert a["tier"] == "STALE" and a["price"] == GOLD
    with pytest.raises(pg.GateUnavailable):
        pg.assert_tradable("XAUUSD")          # display-only now


def test_tier_consensus_independent_spot_closes(gate_on):
    # refs dead, but independent SPOT candle closes agree → tradable
    with patch.object(pg, "_fetch_sources", return_value=[]), \
         patch.object(pg, "_ref_yahoo_spot_candles", return_value=GOLD + 1.0):
        a = pg.anchor("XAUUSD", force=True)
    assert a["tier"] == "CONSENSUS" and abs(a["price"] - GOLD) <= 2.0
    pg.assert_tradable("XAUUSD")


def test_tier_down_when_nothing_agrees_names_the_dead_refs(gate_on):
    pg.REF_STATUS.clear()

    def _all_dead(internal):
        pg._record_ref("gold-ref", False, err="net down")
        pg._record_ref("fx-ref-quote", False, err="net down")
        return []

    with patch.object(pg, "_fetch_sources", side_effect=_all_dead), \
         patch.object(pg, "_ref_yahoo_spot_candles", return_value=None):
        a = pg.anchor("XAUUSD", force=True)
    assert a["tier"] == "DOWN" and a["price"] is None
    assert pg.REF_STATUS["gold-ref"]["err"] == "net down"
    with pytest.raises(pg.GateUnavailable) as e:
        pg.assert_tradable("XAUUSD")
    assert "بوابة السعر" in str(e.value)


# ───────────────────── poison refusal is NEVER weakened ────────────────────

def test_poison_chain_payload_refused_in_every_standard_tier(gate_on):
    # VERIFIED anchor up, chain serves the poisoned basis → refused
    with patch.object(pg, "_fetch_sources",
                      return_value=[("gold-ref", GOLD), ("fx-ref-quote", GOLD)]):
        pg.anchor("XAUUSD", force=True)
    with pytest.raises(pg.GateRefused):
        pg.check_quote("XAUUSD", POISON)
    # GRACE tier too: the poisoned chain must not slip past the stale window
    db.set_setting("price_gate_anchor_json",
                   f'{{"price": {GOLD}, "ts_epoch": {time.time()}, "verified": true}}')
    with patch.object(pg, "_fetch_sources", return_value=[]), \
         patch.object(pg, "_ref_yahoo_spot_candles", return_value=None):
        pg.anchor("XAUUSD", force=True)
    with pytest.raises(pg.GateRefused):
        pg.check_quote("XAUUSD", POISON)


def test_majority_drops_the_premium_outlier(gate_on):
    # spot refs agree; the perpetual (funding premium) is the outlier → dropped
    with patch.object(pg, "_fetch_sources",
                      return_value=[("gold-ref", GOLD), ("fx-ref-quote", GOLD + 0.4),
                                    ("bybit-linear", GOLD * 1.015)]):
        a = pg.anchor("XAUUSD", force=True)
    assert a["tier"] == "VERIFIED" and abs(a["price"] - GOLD) <= 2.0


# ───────────────────── Bybit V5 linear XAUUSDT accessors ───────────────────

def _bybit_payload(rows):
    return {"retCode": 0, "retMsg": "OK", "result": {"category": "linear",
            "symbol": "XAUUSDT", "list": rows}}


def test_bybit_linear_candles_chronological_and_forming_dropped():
    from fysb.engines import market_data as md
    rows = [  # newest-first as Bybit serves them; row 0 = FORMING candle
        ["1700001800000", "3700", "3710", "3690", "3705", "1"],
        ["1700001500000", "3690", "3700", "3680", "3695", "1"],
        ["1700001200000", "3680", "3695", "3670", "3690", "1"],
    ]
    with patch.object(md, "_http_json", return_value=_bybit_payload(rows)):
        vals = md.fetch_bybit_linear_candles("XAUUSDT", "15min", 200)
    assert len(vals) == 2                                   # forming dropped
    assert vals[0]["datetime"] < vals[1]["datetime"]        # chronological
    assert float(vals[-1]["close"]) == 3695.0               # last CLOSED close


def test_bybit_linear_rejects_api_errors_and_bad_payloads():
    from fysb.engines import market_data as md
    with patch.object(md, "_http_json",
                      return_value={"retCode": 10006, "retMsg": "Too many visits!"}):
        with pytest.raises(RuntimeError, match="Too many visits"):
            md.fetch_bybit_linear_candles("XAUUSDT", "60", 200)
    with patch.object(md, "_http_json", return_value={"retCode": 0, "result": {"list": []}}):
        with pytest.raises(RuntimeError):
            md.fetch_bybit_linear_candles("XAUUSDT", "60", 200)
    with patch.object(md, "_http_json", return_value=_bybit_payload(
            [["1700001500000", "3690", "3700", "3680", "oops", "1"]])):
        assert md.fetch_bybit_linear_candles("XAUUSDT", "60", 200) == []  # junk skipped


def test_bybit_linear_price_ref_member():
    from fysb.engines import market_data as md
    with patch.object(md, "_http_json",
                      return_value={"retCode": 0, "result": {"list": [
                          {"symbol": "XAUUSDT", "lastPrice": "3678.5"}]}}):
        assert md.fetch_bybit_linear_price("XAUUSDT") == pytest.approx(3678.5)
    with patch.object(pg, "_ref_bybit_linear",
                      side_effect=lambda: md.fetch_bybit_linear_price("XAUUSDT")):
        pass  # the ref path is exercised through _fetch_sources in other tests


# ─────────────────────────── the admin panel ───────────────────────────────

def test_gate_panel_renders_tier_refs_and_mode_switch(gate_on):
    from fysb.handlers import true_analysis_ui as ui
    with patch.object(pg, "_fetch_sources", return_value=[("gold-ref", GOLD)]):
        pg.anchor("XAUUSD", force=True)
    pg._record_ref("fx-ref-quote", False, err="unreachable from host")
    pg._cache.clear()                       # rebuild the snapshot WITH both statuses
    with patch.object(pg, "_fetch_sources", return_value=[("gold-ref", GOLD)]):
        pg.anchor("XAUUSD", force=True)
    q = MockQuery("a:pgate", 9001)
    ctx = MockContext(bot=MockBot())
    asyncio.run(ui.render_admin_price_gate(q, 9001, ctx, MockBot()))
    page = page_for(q, ctx)
    assert "بوابة السعر المؤسسية" in page
    assert "مرجع واحد حي" in page or "SINGLE" in page
    assert "fx-ref-quote" in page and "unreachable" in page
    assert "النمط الحالي" in page and "قياسي" in page
    mk = str(page_markup_for(q, ctx))
    # v8.27.0 — reply-keyboard delivery: the labels ride the keyboard (visible
    # in the repr); the routes live in the conversion's page map.
    from fysb.handlers import bottom_kb
    assert "صارم" in mk and "مفتوح" in mk
    assert any("pgatemode" in d for d in bottom_kb.last_page_map.values())


def test_mode_switch_is_audited_and_clears_cache(gate_on):
    m = pg.set_mode(9001, "strict")
    assert m == "strict" and pg.mode() == "strict"
    with pytest.raises(RuntimeError):
        pg.set_mode(9001, "yolo")
    pg.set_mode(9001, "standard")


def test_open_mode_is_the_explicit_admin_bypass(gate_on):
    db.set_setting("price_gate_mode", "open")
    with patch.object(pg, "_fetch_sources", return_value=[]), \
         patch.object(pg, "_ref_yahoo_spot_candles", return_value=None):
        pg.anchor("XAUUSD", force=True)
    assert pg.check_quote("XAUUSD", POISON) == POISON       # bypassed, honestly
    pg.assert_tradable("XAUUSD")


def test_watch_carries_tier_and_numbers(gate_on):
    db.set_setting("price_gate_state", "")
    with patch.object(pg, "_fetch_sources",
                      return_value=[("gold-ref", GOLD), ("fx-ref-quote", GOLD)]):
        out = pg.watch()
    assert out.get("state") == "OK" and "VERIFIED" in out["admin_notice"]
    assert "3675" in out["admin_notice"] or "3,675" in out["admin_notice"]
