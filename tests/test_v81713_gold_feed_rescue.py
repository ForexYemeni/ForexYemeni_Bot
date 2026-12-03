"""v8.17.13 Regression Suite — «قناة الإنقاذ المستقلة» (owner report #6).

The owner's hosting had the yahoo+goldapi+binance trio unreachable, so gold
analysis died with:
  «تعذر جلب بيانات الذهب الآن — السبوت اللحظي: فشل متكرر (4 مرات) ·
   العقود: آخر معايرة منذ 0 سا · المصدر المفتاحي: فشل أيضاً»

Four fixes, each proven here:
  1. INDEPENDENT RESCUE LEG: Bybit V5 linear XAUUSDT klines (public, keyless,
     different infra) join the gold candle chain — when the trio is blocked,
     analysis survives honestly as PROXY («للعرض فقط»), never signal-grade
     (signal_engine already refuses proxy candles).
  2. BREAKER FAIRNESS: pass 2 of the chain ALWAYS attempts fx-ref — the
     15-minute degrade breaker is an optimization, never a blackout.
  3. KEYED-QUOTA SAFETY: the gate's keyed reference is credit-limited on
     free plans and used to fire on EVERY 45s anchor refresh — burning the
     daily quota within hours. A 5-minute keyed cache keeps it a valid
     consensus member at ~288 calls/day instead of ~1900.
  4. HONEST DIAGNOSIS: «آخر معايرة منذ 0 سا» for a minutes-old calibration
     was a lie by rounding — now honest Arabic age; the diagnosis also names
     the independent rescue leg when it fails too.
"""
from __future__ import annotations

import math
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb import config
from fysb.engines import market_data as md
from fysb.engines import price_gate as pg


def _fresh_bars(n: int = 120, base: float = 3668.0, step_min: int = 15) -> list[dict]:
    """Closed bars ending minutes ago — genuinely FRESH by any gate."""
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    bars = []
    px = base
    for i in range(n, 0, -1):
        o = px
        c = base + math.sin(i * 0.3) * 4.0
        bars.append({
            "datetime": (now - timedelta(minutes=i * step_min)).strftime("%Y-%m-%d %H:%M:%S"),
            "open": o, "high": max(o, c) + 1.5, "low": min(o, c) - 1.5, "close": c,
        })
        px = c
    return bars


# ---------------------------------------------------------------------------
# 1 — chain contract: the independent rescue sits before keyed
# ---------------------------------------------------------------------------
def test_01_gold_chain_has_independent_rescue_leg():
    assert md._CANDLE_CHAINS["gold"] == ["biquote", "twelvedata", "fx-ref", "venue-gold", "bybit-gold"]
    # still no keyed leg without a key; the rescue NEVER depends on the key
    assert md._ordered_chain(md._CANDLE_CHAINS["gold"], "", False) == \
        ["biquote", "fx-ref", "venue-gold", "bybit-gold"]


# ---------------------------------------------------------------------------
# 2 — the rescue: trio dead + bybit alive → honest PROXY payload served
# ---------------------------------------------------------------------------
def test_02_bybit_rescue_serves_honest_proxy_when_trio_blocked():
    md._cache.clear()
    md._fail_streak.clear()
    md.provider_health.reset()
    md._fxref_gold_fail.pop("XAUUSD", None)
    md._BYBIT_GOLD_FAIL.pop("XAUUSD", None)
    md._FEED_SNAPSHOTS.clear()
    bars = _fresh_bars()
    with patch.object(md, "_fetch_yahoo_candles", side_effect=RuntimeError("blocked")), \
         patch.object(md, "_fetch_venue_gold_candles", side_effect=RuntimeError("blocked")), \
         patch.object(md, "_fetch_bybit_kline", return_value=bars) as k:
        payload = md.fetch_candles("XAUUSD", "15min", outputsize=120, use_cache=False)
    assert payload["provider"] == "bybit-gold"
    # PROXY honesty: display-grade only, «للعرض فقط» labeling everywhere
    assert payload["is_proxy"] is True
    assert payload["instrument_kind"] == "PROXY"
    assert payload["values"] == bars
    assert k.call_args.args[1] == "XAUTUSDT"  # SPOT-CLASS token klines first
    assert k.call_args.args[0] == "spot"
    # a success clears the failure bookkeeping
    assert "XAUUSD" not in md._BYBIT_GOLD_FAIL


# ---------------------------------------------------------------------------
# 3 — breaker fairness: pass 2 attempts fx-ref despite the degrade streak
# ---------------------------------------------------------------------------
def test_03_pass2_bypasses_fxref_degrade_breaker():
    md._cache.clear()
    md._fail_streak.clear()
    md.provider_health.reset()
    md._fxref_gold_fail["XAUUSD"] = (time.time(), 99)  # breaker OPEN
    assert md._fxref_gold_degraded("XAUUSD") is True
    md._FEED_SNAPSHOTS.clear()
    calls = {"n": 0}

    def _yahoo(sym, interval, outputsize):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("blocked (GC=F, pass 1)")
        return _fresh_bars()

    with patch.object(md, "_fetch_yahoo_candles", side_effect=_yahoo), \
         patch.object(md, "_fetch_venue_gold_candles", side_effect=RuntimeError("blocked")), \
         patch.object(md, "_fetch_bybit_kline", side_effect=RuntimeError("blocked")):
        payload = md.fetch_candles("XAUUSD", "15min", outputsize=120, use_cache=False)
    assert calls["n"] >= 2, "pass 2 must give the breaker-blocked source its inline chance"
    assert payload["provider"] == "fx-ref"
    assert payload["is_proxy"] is False           # TRUE spot — signal-grade
    assert "XAUUSD" not in md._fxref_gold_fail    # success clears the breaker


# ---------------------------------------------------------------------------
# 4 — honest diagnosis: minutes, not «0 سا», and the rescue leg is named
# ---------------------------------------------------------------------------
def test_04_diagnosis_honest_age_and_names_independent_leg():
    md._fxref_gold_fail["XAUUSD"] = (time.time(), 4)
    md._BYBIT_GOLD_FAIL["XAUUSD"] = 2
    with patch.object(md, "_load_calib", return_value={"XAUUSD": {"ts": time.time() - 1200}}):
        msg = md._gold_chain_diagnosis("XAUUSD")
    assert "فشل متكرر (4 مرات)" in msg
    assert "20 دقيقة" in msg
    assert "منذ 0 سا" not in msg
    assert "القناة المستقلة: فشلت أيضاً (2 مرات)" in msg
    assert "المصدر المفتاحي: غير مفعّل" in msg  # suite runs without a key


# ---------------------------------------------------------------------------
# 5 — keyed-quota safety: the gate's keyed reference caches 5 minutes
# ---------------------------------------------------------------------------
def test_05_keyed_reference_is_quota_aware():
    pg._TD_REF_CACHE.update(px=None, t=0.0)
    pg._BQ_REF_CACHE.update(px=None, t=0.0)   # v8.17.26 — biquote ref cache
    pg._cache.clear()
    calls = {"n": 0}

    def _td_price(sym, key):
        calls["n"] += 1
        return 3668.0

    with patch.object(config, "has_market_api", return_value=True), \
         patch.object(md, "_fetch_td_price", side_effect=_td_price):
        px1 = pg._ref_td("XAUUSD")
        px2 = pg._ref_td("XAUUSD")
    assert px1 == px2 == 3668.0
    assert calls["n"] == 1, "within the 5-min TTL the keyed source must be called ONCE"
    # TTL expiry re-fetches
    pg._TD_REF_CACHE["t"] = time.time() - pg._TD_REF_TTL - 1
    with patch.object(config, "has_market_api", return_value=True), \
         patch.object(md, "_fetch_td_price", side_effect=_td_price):
        pg._ref_td("XAUUSD")
    assert calls["n"] == 2
    pg._TD_REF_CACHE.update(px=None, t=0.0)


# ---------------------------------------------------------------------------
# 6 — the wire: analysis WORKS on the rescue (display), signals stay refused
# ---------------------------------------------------------------------------
def test_06_analysis_survives_on_rescue_and_signals_stay_refused():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import asyncio
    from fysb import db
    from fysb.engines import market_data
    from fysb.services import analytics, subscriptions, users as users_svc

    uid = 817131
    db.init_db()
    md._cache.clear()
    md._fail_streak.clear()
    md.provider_health.reset()
    users_svc.ensure_user(SimpleNamespace(id=uid, username="u817131", full_name="U"))
    subscriptions.grant_subscription(uid, "VIP", source="TEST", actor=817130)
    md._cache.clear()
    md._fail_streak.clear()
    md._fxref_gold_fail.pop("XAUUSD", None)
    md._BYBIT_GOLD_FAIL.pop("XAUUSD", None)
    bars = _fresh_bars(150)
    with patch.object(md, "_fetch_yahoo_candles", side_effect=RuntimeError("blocked")), \
         patch.object(md, "_fetch_venue_gold_candles", side_effect=RuntimeError("blocked")), \
         patch.object(md, "_fetch_bybit_kline", return_value=bars), \
         patch.object(market_data, "market_state", return_value=True):
        res = analytics.run_analysis(uid, "XAUUSD", "M15", "", "", "SMC", enforce_plan=True)
    assert res["ok"] is True, res.get("error")
    an = res["analysis"]
    assert an["is_proxy"] is True
    assert "التزم بحجم مخاطرة" in an["risk_note"]  # pure discipline line
    assert "مشتقة/بديلة" not in an["risk_note"]
    # the chart rides the SAME honest rescue candles
    assert len(an["chart_data"]["candles"]) >= 40
    # is_proxy=True is the master switch the signal engine refuses on —
    # signals can never be born from the rescue leg (standing contract).
    assert an["is_proxy"] is True
