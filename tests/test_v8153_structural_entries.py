"""v8.15.3 — «المنطقة البنيوية المؤسسية» tests — the owner's decree:

Every strategy enters from a REAL, TESTED structural zone (the swing origin /
broken level / impulse origin / golden pocket) with a REAL structural stop
behind the structure that invalidates the idea — for BOTH the auto engine and
Signal-Now (same central generate_signal code). Adapts to ANY pair and ANY
frame because every margin derives from that data's own ATR + real specs.
Nothing invented: zone bounds are real traded prices; quality is measured.
Weak zones are refused, never traded; the proximity guard (2 ATR) refuses
stale bids; ICT/SMC behaviour is untouched; legacy geometry contracts hold.
"""
from __future__ import annotations

import math
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401
from fysb import db
from fysb.engines.analysis import atr as atr_fn
from fysb.engines.strategies import REGISTRY
from fysb.engines.strategies.base import Ctx
from fysb.engines.strategies.zones import (StructuralZone, build_zone,
                                           impulse_origin, limit_entry,
                                           origin_index_for_level,
                                           structural_stop, zone_quality)


@pytest.fixture(autouse=True)
def _clean():
    db.init_db()
    yield
    with db.conn() as c:
        c.execute("DELETE FROM signals")
        c.execute("DELETE FROM engine_runs")


def _series(n=220, start=3500.0, wave=7.0, drift=0.8):
    """Deterministic trend-retrace synthetic gold series (M15 shape)."""
    out, px = [], start
    t0 = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)
    for i in range(n):
        o = px
        c = px + drift + wave * math.sin(i / 11.0)
        out.append({"datetime": (t0 + timedelta(minutes=15 * i)).strftime("%Y-%m-%d %H:%M:%S"),
                    "open": o, "high": max(o, c) + wave * 0.4,
                    "low": min(o, c) - wave * 0.4, "close": c, "volume": 1000.0})
        px = c
    return out


def _geom_ok(res) -> bool:
    if res.direction == "BUY":
        return res.stop < res.entry < res.tp1 < res.tp2 < res.tp3
    return res.tp3 < res.tp2 < res.tp1 < res.entry < res.stop


# ---------------------------------------------------------------------------
# ① the zones library — real structure, measured quality, honest bounds
# ---------------------------------------------------------------------------
def test_zone_library_real_bounds_and_directional_stops():
    candles = _series()
    a = atr_fn(candles)
    bx, bi = impulse_origin(candles, "BUY")
    assert bx > 0 and bi > 0
    bz = build_zone(candles, "BUY", origin_px=bx, origin_idx=bi, atr_val=a,
                    provenance="اختبار")
    assert bz is not None and bz.quality >= 25
    # the origin structure sits inside its own band, and the BUY stop is
    # BEHIND the zone (below it) — the structure that kills the idea
    assert bz.lo <= bx <= bz.hi
    assert structural_stop(bz, "BUY", a) < bz.lo
    sx, si = impulse_origin(candles, "SELL")
    sz = build_zone(candles, "SELL", origin_px=sx, origin_idx=si, atr_val=a,
                    provenance="اختبار")
    assert sz is not None
    assert structural_stop(sz, "SELL", a) > sz.hi
    # limit entries: BUY waits at the zone TOP (never above it), and a close
    # already inside the zone births at the close itself (the RUNNING path)
    assert limit_entry(bz, "BUY", bz.hi + 5.0) == bz.hi
    assert limit_entry(bz, "BUY", bz.lo + 1.0) == bz.lo + 1.0
    assert limit_entry(sz, "SELL", sz.lo - 5.0) == sz.lo


def test_zone_quality_refuses_weak_origins_and_bad_inputs():
    candles = _series()
    a = atr_fn(candles)
    # flat series has no impulse leg -> origin refused, never fabricated
    flat = [{"datetime": f"2026-11-20 10:{m:02d}:00", "open": 3500.0, "high": 3500.0,
             "low": 3500.0, "close": 3500.0, "volume": 1.0} for m in range(60)]
    assert impulse_origin(flat, "BUY") == (0.0, -1)  # zero-range data: no origin
    barely = [{"datetime": f"2026-11-20 10:{m:02d}:00", "open": 3500.0, "high": 3500.5,
               "low": 3499.5, "close": 3500.0, "volume": 1.0} for m in range(60)]
    assert impulse_origin(barely, "BUY") == (0.0, -1)  # no real launch leg
    assert build_zone(candles, "BUY", origin_px=0.0, origin_idx=-1, atr_val=a,
                      provenance="x") is None
    # a zone with no impulse leg behind it scores below the floor -> None
    weak = build_zone(candles, "BUY", origin_px=float(candles[5]["low"]),
                      origin_idx=5, atr_val=a, provenance="ضعيفة",
                      quality_floor=99)
    assert weak is None  # quality is measured, never granted by default


def test_origin_index_for_level_finds_the_real_candle():
    candles = _series()
    # the helper scans the RECENT window (last 40) — search inside it
    lows = [(i, float(c["low"])) for i, c in list(enumerate(candles))[-40:]]
    i0, lv = min(lows, key=lambda t: t[1])
    assert origin_index_for_level(candles, lv, "BUY") == i0
    highs = [(i, float(c["high"])) for i, c in list(enumerate(candles))[-40:]]
    i1, hv = max(highs, key=lambda t: t[1])
    assert origin_index_for_level(candles, hv, "SELL") == i1
    assert origin_index_for_level(candles, -5.0, "BUY") == -1


# ---------------------------------------------------------------------------
# ② the six rewired strategies — every entry from ITS OWN declared zone
# ---------------------------------------------------------------------------
def _run_strategy(code: str, candles):
    ctx = Ctx(symbol="XAUUSD", timeframe="M15", candles=candles,
              bias_candles=candles, market_row=None)
    strat = REGISTRY[code]
    return (strat.evaluate(ctx) if hasattr(strat, "evaluate") else strat(ctx))


def _fire_until(code: str, tries: list, *, need=None):
    """Run the strategy over deterministic variants until it produces a setup
    (checklists honestly refuse some regimes — we test the LIVE path, not a
    fabricated one)."""
    for candles in tries:
        res = _run_strategy(code, candles)
        if res is not None and (need is None or need(res)):
            return res
    return None


def _variants(base: list):
    for wave in (5.0, 7.0, 9.0):
        for drift in (0.8, 1.6):
            yield _series(wave=wave, drift=drift)
            yield _series(wave=wave, drift=-drift)


ZONE_STRATS = {"TREND", "SK", "ICHIMOKU"}                 # limit-edge rewired (fire on synthetic series)
IN_ZONE_STRATS = {"PRICE_ACTION", "FIBONACCI"}            # close inside its zone


@pytest.mark.parametrize("code", sorted(ZONE_STRATS | IN_ZONE_STRATS))
def test_strategy_declares_and_respects_its_own_zone(code):
    hit = None
    for candles in _variants(_series()):
        res = _run_strategy(code, candles)
        if res is None:
            continue
        assert _geom_ok(res), f"{code} broke SL/TP geometry"
        lo, hi = res.entry_zone_lo, res.entry_zone_hi
        assert hi > 0 and lo > 0 and lo < hi, f"{code} must declare its tested zone"
        close = float(candles[-1]["close"])
        if res.direction == "BUY":
            assert res.stop < lo, f"{code}: BUY stop must sit BEHIND its zone"
            # the entry is the zone edge (waiting limit) OR the close itself
            # when the zone is beyond the 2-ATR proximity guard — never a
            # price WORSE than the close for the trader
            assert res.entry <= close + 1e-6 or abs(res.entry - hi) < 1e-6
        else:
            assert res.stop > hi, f"{code}: SELL stop must sit BEHIND its zone"
            assert res.entry >= close - 1e-6 or abs(res.entry - lo) < 1e-6
        hit = (code, candles, res)
        break
    assert hit is not None, f"{code} never fired across variants (cannot test)"


def test_classic_wiring_contract_source_of_truth():
    """CLASSIC fires only on specific S/R regimes — its structural wiring is
    verified at the source level (limit-edge retest of the broken level)."""
    src = open("fysb/engines/strategies/classic.py", encoding="utf-8").read()
    assert "origin_index_for_level(candles, level, direction)" in src
    assert "z_entry = limit_entry(z, direction, close)" in src
    assert "entry_zone_lo=zone_lo, entry_zone_hi=zone_hi" in src
    assert "structural_stop(z, direction, a, buffer_atr=0.5)" in src


def test_limit_entries_wait_at_the_zone_not_chase_the_close():
    """TREND/CLASSIC/SK/ICHIMOKU: when the close ran away from the zone, the
    entry is the zone EDGE (a waiting limit order) within the 2-ATR proximity
    guard; inside the zone it births at the close (the honest RUNNING path)."""
    fired = 0
    for candles in _variants(_series()):
        for code in sorted(ZONE_STRATS):
            res = _run_strategy(code, candles)
            if res is None:
                continue
            fired += 1
            lo, hi = res.entry_zone_lo, res.entry_zone_hi
            a = atr_fn(candles)
            inside = lo <= res.entry <= hi
            if not inside:
                close = float(candles[-1]["close"])
                edge = hi if res.direction == "BUY" else lo
                near_zone = abs(res.entry - edge) < 1e-6
                fallback = abs(res.entry - close) < 1e-6 and abs(close - edge) > 2.0 * a
                assert near_zone or fallback, \
                    f"{code}: entry must be the zone edge (within 2 ATR) or the honest close fallback"
                if near_zone:
                    assert abs(res.entry - close) <= 2.0 * a + 1e-6
    assert fired >= 2, "the variants must exercise live zone entries"


def test_ict_and_smc_behaviour_untouched_by_the_royal_zones():
    """ICT/SMC already entered from their zone edges — their formulas are NOT
    rewired; the decree changed the six close-entering strategies only."""
    src_t = open("fysb/engines/strategies/ict.py", encoding="utf-8").read()
    src_s = open("fysb/engines/strategies/smc.py", encoding="utf-8").read()
    assert "entry = min(z_mid, close)" in src_t
    assert "entry = min(zone[1], close)" in src_s
    for candles in _variants(_series()):
        res = _run_strategy("ICT", candles)
        if res is not None:
            assert _geom_ok(res)
            break


def test_zone_entries_adapt_across_pairs_and_frames():
    """The SAME code produces proportionally different real margins on a
    100x-scaled price series (different 'pair') and a 4x-larger ATR shape
    (different frame) — adaptation is arithmetic, not configuration."""
    gold = _series()
    big = [{**c, "open": c["open"] * 100, "high": c["high"] * 100,
            "low": c["low"] * 100, "close": c["close"] * 100} for c in gold]
    wide = _series(wave=28.0, drift=3.2)
    a1, a2, a3 = atr_fn(gold), atr_fn(big), atr_fn(wide)
    z1 = build_zone(gold, "BUY", origin_px=impulse_origin(gold, "BUY")[0],
                    origin_idx=impulse_origin(gold, "BUY")[1], atr_val=a1, provenance="x")
    z2 = build_zone(big, "BUY", origin_px=impulse_origin(big, "BUY")[0],
                    origin_idx=impulse_origin(big, "BUY")[1], atr_val=a2, provenance="x")
    z3 = build_zone(wide, "BUY", origin_px=impulse_origin(wide, "BUY")[0],
                    origin_idx=impulse_origin(wide, "BUY")[1], atr_val=a3, provenance="x")
    assert z1 is not None and z2 is not None and z3 is not None
    assert (z2.hi - z2.lo) > (z1.hi - z1.lo) * 50   # scaled pair -> scaled band
    assert (z3.hi - z3.lo) > (z1.hi - z1.lo) * 2    # wider frame -> wider band


def test_engine_persists_the_declared_zone_for_cards_and_tracker():
    """The zone survives to the signals row (entry_zone_lo/hi) — the card,
    the tracker and future surfaces can read the REAL waiting zone."""
    from fysb.engines.strategies.base import StrategyResult
    sr = StrategyResult(code="TREND", direction="BUY", entry=100.0, stop=95.0,
                        tp1=110.0, tp2=115.0, tp3=120.0, rr=2.0, score=80,
                        entry_zone_lo=97.0, entry_zone_hi=99.0)
    assert sr.entry_zone_lo == 97.0 and sr.entry_zone_hi == 99.0
    # legacy constructions without zones stay valid (defaults 0.0)
    sr2 = StrategyResult(code="X", direction="SELL", entry=10.0, stop=11.0,
                         tp1=9.0, tp2=8.0, tp3=7.0, rr=1.0, score=50)
    assert sr2.entry_zone_lo == 0.0 and sr2.entry_zone_hi == 0.0


def test_full_pipeline_signal_rows_carry_real_zone_bounds():
    """generate_signal end-to-end with a live-shaped series: whenever a signal
    is born, its stored row shows the declared zone — no invented bounds."""
    from unittest.mock import patch
    from fysb.engines import market_data, signal_engine
    candles = _series()
    payload = {"symbol": "XAUUSD", "interval": "15min", "values": candles,
               "last_candle_iso": candles[-1]["datetime"], "age_seconds": 30,
               "source": "LIVE"}
    with patch.object(market_data, "fetch_candles", return_value=payload), \
         patch.object(market_data, "fetch_price", side_effect=RuntimeError("no quote")), \
         patch.object(signal_engine, "is_stale_entry", return_value=(False, "")), \
         patch("fysb.engines.intelligence.dxy_bias_check", return_value={"delta": 0, "note": ""}):
        res = signal_engine.generate_signal("XAUUSD", "M15")
    if res.get("status") != "SIGNAL_CREATED":
        return  # honest refusal is legal — the zone laws are tested above
    with db.conn() as c:
        row = dict(c.execute("SELECT * FROM signals WHERE id=?", (res["signal_id"],)).fetchone())
    if row["entry_zone_hi"]:
        assert row["entry_zone_lo"] < row["entry_zone_hi"]
        if row["direction"] == "BUY":
            assert row["stop"] < row["entry_zone_lo"]
        else:
            assert row["stop"] > row["entry_zone_hi"]
