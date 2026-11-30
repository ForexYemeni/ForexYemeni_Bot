"""v8.17.12 Regression Suite — «البوابة العادلة: التحليل للعرض، الإشارة بالدليل»
(owner report #5).

The owner reported EVERY market refused with:
  ⛔ XAUUSD: بوابة السعر: آخر مرساة موثّقة قبل 0 سا — للعرض فقط، الأوامر
  متوقفة بصدق — لا إشارات ولا تفعيلات ولا أقفال...

Two root causes, both code-proven:

  1. THE WRONG GATE ON THE DISPLAY PATH: `run_analysis` called the TRADING
     gate (`assert_tradable`) — so a temporary reference outage (STALE tier,
     anchor a few minutes old!) froze even honest DISPLAY analyses, breaking
     the tier contract's own words («للعرض فقط»). FIX: a dedicated DISPLAY
     gate `assert_analyzable` — display is never blinded; the anchor tier is
     stamped on the card honestly; SIGNALS/radar keep strict
     `assert_tradable` (ta_cycle launches the signal machinery).
  2. NON-GOLD MARKETS REFUSED BY A GOLD GATE: `anchor()` returns tier N/A
     («بوابة المرجع مفعّلة للذهب حالياً») for every non-XAUUSD symbol, and
     `_tradable_reason` fell through to the freeze line — refusing markets
     the gate never had evidence machinery for. FIX: N/A passes both gates.

Also fixed: «قبل 0 سا» for a minutes-old anchor was a lie by rounding —
honest Arabic age now (seconds/minutes/hours+minutes).
"""
from __future__ import annotations

import json
import math
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb import config, db
from fysb.engines import market_data, price_gate
from fysb.services import analytics, subscriptions, users as users_svc
from fysb.ui import cards

ADMIN_UID = 817121
USER_UID = 817122


def _wire_candles(n: int = 90) -> list[dict]:
    """Wire-grade synthetic XAUUSD candles (the proven harness shape)."""
    bars = []
    px = 2630.0
    for i in range(n):
        wave = math.sin(i * 0.25) * 4.0 + i * 0.35
        o = px
        c = 2630.0 + wave + (1.6 if i % 3 != 0 else -1.2)
        h = max(o, c) + 2.2
        l = min(o, c) - 2.0
        px = c
        bars.append({
            "datetime": f"2026-11-25 {i // 4:02d}:{(i % 4) * 15:02d}:00",
            "open": o, "high": h, "low": l, "close": c,
        })
    return bars


def _fake_payload(sym="XAUUSD", tf="15min", n=90):
    bars = _wire_candles(n)
    return {
        "symbol": sym, "interval": tf, "values": bars,
        "fetched_at": config.now(), "fetched_epoch": 0,
        "last_candle_iso": bars[-1]["datetime"], "age_seconds": 15,
    }


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v81712.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    monkeypatch.setattr(config, "ADMIN_ID", ADMIN_UID)
    monkeypatch.setenv("FYSB_PRICE_GATE", "1")  # opt IN — this suite gates
    db.init_db()
    price_gate._cache.clear()
    for uid, uname, fname in ((ADMIN_UID, "adm81712", "Admin 81712"),
                              (USER_UID, "usr81712", "User 81712")):
        users_svc.ensure_user(SimpleNamespace(id=uid, username=uname, full_name=fname))
    subscriptions.grant_subscription(USER_UID, "VIP", source="TEST", actor=ADMIN_UID)
    return tmp_path


def _persist_anchor(price: float, age_s: float) -> None:
    db.set_setting("price_gate_anchor_json", json.dumps(
        {"price": price, "ts_epoch": time.time() - age_s,
         "verified": True, "sources": ["gold-ref", "keyed"]}))


def _dead_refs():
    """Every external reference dead — the owner's outage, deterministically."""
    return (patch.object(price_gate, "_fetch_sources", return_value=[]),
            patch.object(price_gate, "_ref_yahoo_spot_candles", return_value=None))


# ---------------------------------------------------------------------------
# 1 — STALE: display passes honestly, trading stays frozen
# ---------------------------------------------------------------------------
def test_01_stale_display_passes_and_trading_stays_frozen(env):
    _persist_anchor(3668.31, age_s=1200)  # 20 minutes old → STALE (grace=15m)
    p1, p2 = _dead_refs()
    with p1, p2:
        a = price_gate.assert_analyzable("XAUUSD")
        assert a["tier"] == "STALE"
        # honest humanized age — «قبل 0 سا» for 20 minutes was a lie by rounding
        assert "20 دقيقة" in a["note"] and "0 سا" not in a["note"]
        with pytest.raises(price_gate.GateUnavailable):
            price_gate.assert_tradable("XAUUSD")


# ---------------------------------------------------------------------------
# 2 — non-gold markets pass BOTH gates (the gate is gold-scoped by design)
# ---------------------------------------------------------------------------
def test_02_non_gold_markets_pass_both_gates(env):
    for sym in ("BTCUSD", "EURUSD", "ETHUSD"):
        assert price_gate.anchor(sym)["tier"] == "N/A"
        assert price_gate._tradable_reason(price_gate.anchor(sym)) is None
        assert price_gate.assert_tradable(sym) is not None
        assert price_gate.assert_analyzable(sym)["tier"] == "N/A"


# ---------------------------------------------------------------------------
# 3 — the owner's exact wire: run_analysis WORKS on a STALE gate, stamped
# ---------------------------------------------------------------------------
def test_03_run_analysis_works_on_stale_gate_with_honest_stamp(env):
    close = float(_wire_candles()[-1]["close"])
    _persist_anchor(close, age_s=1200)  # anchor == basis → no poison path
    p1, p2 = _dead_refs()
    with patch.object(market_data, "fetch_candles", side_effect=lambda *a, **k: _fake_payload()), \
         patch.object(market_data, "market_state", return_value=True), \
         patch.object(analytics.market_data, "execution_quote",
                      return_value={"ok": True, "price": close, "provider": "anchor"}), \
         p1, p2:
        res = analytics.run_analysis(USER_UID, "XAUUSD", "M15", "", "", "SMC", enforce_plan=True)
    assert res["ok"] is True, res.get("error")
    an = res["analysis"]
    assert an["gate_tier"] == "STALE"
    assert "دقيقة" in an["gate_note"]
    # the candle basis still flows and the documented live quote headlines
    assert an["price"] == pytest.approx(close)
    # the CARD carries the visible honest stamp
    card_txt = cards.render_analysis_card(an)
    assert "بوابة السعر: STALE</b>" in card_txt
    assert "الأوامر تنتظر دليلاً حياً" in card_txt


# ---------------------------------------------------------------------------
# 4 — true DOWN (never any evidence): display STILL works, stamped DOWN
# ---------------------------------------------------------------------------
def test_04_down_tier_display_still_works_and_stamps(env):
    p1, p2 = _dead_refs()
    with patch.object(market_data, "fetch_candles", side_effect=lambda *a, **k: _fake_payload()), \
         patch.object(market_data, "market_state", return_value=True), \
         patch.object(analytics.market_data, "execution_quote",
                      return_value={"ok": True, "price": float(_wire_candles()[-1]["close"]),
                                    "provider": "anchor"}), \
         p1, p2:
        res = analytics.run_analysis(USER_UID, "XAUUSD", "M15", "", "", "ALL", enforce_plan=True)
    assert res["ok"] is True, res.get("error")
    an = res["analysis"]
    assert an["gate_tier"] == "DOWN"
    card_txt = cards.render_analysis_card(an)
    assert "بوابة السعر: DOWN</b>" in card_txt
    # trading, however, stays frozen in every mode except open
    with p1, p2:
        with pytest.raises(price_gate.GateUnavailable):
            price_gate.assert_tradable("XAUUSD")


# ---------------------------------------------------------------------------
# 5 — VERIFIED tier stamps nothing alarming (normal operation)
# ---------------------------------------------------------------------------
def test_05_verified_gate_stamps_no_warning_on_card(env):
    close = float(_wire_candles()[-1]["close"])
    _persist_anchor(close, age_s=30)
    prices = [("gold-ref", close), ("keyed", close + 1.0)]  # two agreeing refs
    with patch.object(market_data, "fetch_candles", side_effect=lambda *a, **k: _fake_payload()), \
         patch.object(market_data, "market_state", return_value=True), \
         patch.object(analytics.market_data, "execution_quote",
                      return_value={"ok": True, "price": close, "provider": "anchor"}), \
         patch.object(price_gate, "_fetch_sources", return_value=prices):
        res = analytics.run_analysis(USER_UID, "XAUUSD", "M15", "", "", "SMC", enforce_plan=True)
    assert res["ok"] is True
    an = res["analysis"]
    assert an["gate_tier"] == "VERIFIED"
    assert "بوابة السعر: <b>" not in cards.render_analysis_card(an)
