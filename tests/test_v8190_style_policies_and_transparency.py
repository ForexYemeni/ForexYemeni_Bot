"""v8.19.0 acceptance — style policies + LIMIT transparency.

Owner decree: a strong, rigorous, strategic AND computational plan. Coverage:
  * the LIMIT card states its waiting zone explicitly (transparency decree —
    a pullback signal is never presented as a market fill);
  * the policy simulator (tools/style_policy_measurement.py) is a FAITHFUL
    clone of the production walk (backtest._simulate_trade): identical
    ladder + max-hold ⇒ identical outcome and R — the pre-declared decision
    rules in docs/style_policies_v8190_workplan.md §3 stand on this parity;
  * the pre-declared style policies exist exactly as documented (no silent
    tuning after results).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

sys.path.insert(0, ".")

from fysb import config, db
from fysb.ui import cards


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v8190.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    db.init_db()
    yield tmp_path


def _sig_row(**over):
    base = {
        "id": 1, "symbol": "XAUUSD", "direction": "BUY", "timeframe": "M15",
        "entry": 3495.0, "stop": 3490.0, "tp1": 3505.0, "tp2": 3510.0, "tp3": 3517.5,
        "rr": 2.0, "score": 88, "strategy": "ICT", "reason": "test setup",
        "status": "ACTIVE", "source": "AUTO", "created_at": config.now(),
        "data_source": "LIVE", "data_time": "2026-12-01 01:00:00",
        "pips_result": 0, "hit_tp": 0, "expires_at": "", "half_notified": 0,
        "entry_type": "MARKET", "entry_zone_lo": 0.0, "entry_zone_hi": 0.0,
    }
    base.update(over)
    return base


# ---------------------------------------------------------------------------
# 1) the LIMIT card states the waiting zone explicitly (owner transparency)
# ---------------------------------------------------------------------------
def test_01_limit_card_names_the_waiting_zone():
    sig = _sig_row(entry_type="LIMIT", entry_zone_lo=3494.5, entry_zone_hi=3496.0)
    text = cards.render_signal_card(sig, user_view=True)
    assert "إشارة ليميت" in text
    assert "منطقة الانتظار" in text
    assert "تُنفَّذ فقط عند وصول السعر إليها" in text
    # both edges render as real formatted prices (gold = 2 decimals)
    assert "3,494.50" in text and "3,496.00" in text

    # a MARKET signal carries no limit line — honest by absence
    text2 = cards.render_signal_card(_sig_row(), user_view=True)
    assert "إشارة ليميت" not in text2

    # a LIMIT row without a stored zone degrades gracefully (no zone numbers)
    sig3 = _sig_row(entry_type="LIMIT", entry_zone_lo=0.0, entry_zone_hi=0.0)
    text3 = cards.render_signal_card(sig3, user_view=True)
    assert "منطقة الانتظار" not in text3


# ---------------------------------------------------------------------------
# 2) the policy simulator is a faithful clone of the production walk
# ---------------------------------------------------------------------------
def _load_harness():
    spec = importlib.util.spec_from_file_location(
        "sp_measure", Path("tools/style_policy_measurement.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _synthetic_future(n=60, peak=112.0):
    # deterministic path: rises from 100 toward `peak`, then eases back
    out = []
    for i in range(n):
        if i < 30:
            px = 100.0 + (peak - 100.0) * i / 30.0
        else:
            px = peak - (peak - 101.0) * (i - 30) / (n - 30)
        out.append({"datetime": f"2026-12-01 00:{i:02d}:00", "open": px,
                    "high": px + 0.1, "low": px - 0.1, "close": px, "volume": 10.0})
    return out


class _Cand:
    def __init__(self, code="ICT", direction="BUY", entry=100.0, stop=98.0,
                 tp1=104.0, tp2=106.0, tp3=109.0, rr=2.0):
        self.code, self.direction, self.entry, self.stop = code, direction, entry, stop
        self.tp1, self.tp2, self.tp3, self.rr = tp1, tp2, tp3, rr


def test_02_policy_simulator_parity_with_production(env):
    from fysb.engines import backtest

    future = _synthetic_future()
    cand = _Cand()
    prod = backtest._simulate_trade("XAUUSD", cand, future, 0, spread_pips=2.5)
    res = _load_harness().policy_simulate(
        cand.direction, cand.entry, cand.stop, cand.tp1, cand.tp2, cand.tp3,
        future, max_hold=48)
    assert res["filled"] == (prod.outcome != "UNFILLED")
    assert res["outcome"] == prod.outcome, (res, prod.outcome)
    assert abs(res["r"] - float(prod.r_result)) < 0.02, (res, prod.r_result)


def test_03_scalp_and_swing_ladders_differ_on_the_same_entry(env):
    from fysb.engines.backtest import _simulate_trade

    mod = _load_harness()
    future = _synthetic_future()
    cand = _Cand()
    risk = abs(cand.entry - cand.stop)
    # production structural ladder (as-shipped INTRADAY)
    intraday = _simulate_trade("XAUUSD", cand, future, 0, spread_pips=2.5)
    # SCALP policy: 1.0/1.5/2.0R, 16-bar hold
    scalp = mod.policy_simulate(
        "BUY", cand.entry, cand.stop,
        cand.entry + risk, cand.entry + 1.5 * risk, cand.entry + 2.0 * risk,
        future, max_hold=16)
    # SWING policy: 3.0/4.5/6.5R, 96-bar hold
    swing = mod.policy_simulate(
        "BUY", cand.entry, cand.stop,
        cand.entry + 3.0 * risk, cand.entry + 4.5 * risk, cand.entry + 6.5 * risk,
        future, max_hold=96)
    # the three policies genuinely differ on the identical entry
    rs = {round(intraday.r_result, 3), round(scalp["r"], 3), round(swing["r"], 3)}
    assert len(rs) == 3, (intraday.r_result, scalp, swing)
    # on this rising-then-easing path: scalp banks the fast 1R early
    assert scalp["r"] > 0 and scalp["dur"] <= 16


# ---------------------------------------------------------------------------
# 3) the pre-declared policies are exactly as documented (no silent tuning)
# ---------------------------------------------------------------------------
def test_04_declared_policies_frozen():
    mod = _load_harness()
    assert mod.POLICIES["SCALP"]["ladder_r"] == (1.0, 1.5, 2.0)
    assert mod.POLICIES["SCALP"]["max_hold"] == 16
    assert mod.POLICIES["INTRADAY"]["ladder_r"] is None      # the candidate's own structural ladder
    assert mod.POLICIES["INTRADAY"]["max_hold"] == 48
    assert mod.POLICIES["SWING"]["ladder_r"] == (3.0, 4.5, 6.5)
    assert mod.POLICIES["SWING"]["max_hold"] == 96
    assert set(mod.ASSETS) == {"XAUUSD_M15", "XAUUSD_H1", "BTCUSD_M15"}
