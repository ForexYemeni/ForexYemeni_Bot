"""v8.18.0 acceptance — «قسم الليميت الملكي» + Zone Lifecycle Registry.

Owner decree coverage:
  * the zone lifecycle registry measures formation → visits → mitigation →
    age and structural importance with pure, evidence-based arithmetic;
  * LIMIT-type signals are classified explicitly (entry_type column);
  * a LIMIT signal may only be born from a LIVE, IMPORTANT zone — mitigated
    (close-through) or stale zones are refused with the Arabic reason;
  * the master section: closing ALL limit signals stops issuance AND marks
    every open LIMIT signal CANCELLED — while MARKET signals, the 18
    strategies and the real analysis product are untouched;
  * re-enabling resumes limit issuance.
"""
from __future__ import annotations

import sys

import pytest

sys.path.insert(0, ".")

from fysb import config, db
from fysb.engines.strategies import zone_registry
from fysb.engines.strategies.zone_registry import (
    limit_zone_viable, zone_importance, zone_lifecycle,
)
from tests.helpers import make_candles


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v8180.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    monkeypatch.setattr(config, "ADMIN_ID", 81801)
    db.init_db()
    yield tmp_path


def _mk(vals):
    return make_candles(vals)


def _uptrend(n=50):
    vals, px = [], 3500.0
    for i in range(n):
        o, c = px, px + 0.5
        vals.append((o, c + 0.2, o - 0.2, c))
        px = c
    return _mk(vals)


# ---------------------------------------------------------------------------
# 1) lifecycle: formation → visits → mitigation, purely measured
# ---------------------------------------------------------------------------
def test_01_zone_lifecycle_measures_everything():
    # zone 3490..3492 formed at bar 10 of a rising series that never returns
    vals, px = [], 3500.0
    for i in range(10):
        vals.append((px, px + 0.7, px - 0.2, px + 0.5))
        px += 0.5
    life = zone_lifecycle(_mk(vals), (3490.0, 3492.0), 5, "BUY")
    assert life["age_bars"] == 4 and life["partial_visits"] == 0
    assert life["mitigated"] is False
    # a later candle dips into the band → a partial visit, still alive
    vals.append((px, px + 0.2, 3491.0, px + 0.4))
    life2 = zone_lifecycle(_mk(vals), (3490.0, 3492.0), 5, "BUY")
    assert life2["partial_visits"] == 1 and life2["mitigated"] is False
    assert life2["last_touch_idx"] == 10
    # a candle CLOSES below the zone → mitigated, period
    vals.append((px, px + 0.1, 3488.0, 3488.5))
    life3 = zone_lifecycle(_mk(vals), (3490.0, 3492.0), 5, "BUY")
    assert life3["mitigated"] is True and life3["full_breaks"] == 1


# ---------------------------------------------------------------------------
# 2) importance: repeated pre-formation rejections score high, bare bands low
# ---------------------------------------------------------------------------
def test_02_zone_importance_evidence_based():
    # build a base at ~3495 that price rejected 3 times BEFORE formation
    vals, px = [], 3480.0
    for k in range(3):
        vals.append((px, 3495.5, px - 0.2, 3494.0))       # touches 3495 area
        vals.append((3494.0, 3496.0, 3495.0, 3495.4))     # hold
        vals.append((3495.4, 3496.2, 3490.0, 3491.0))     # reject down
        px = 3491.0
    # formation candle at the swing, then an up leg
    vals.append((3491.0, 3496.0, 3494.5, 3495.5))
    cs = _mk(vals)
    a = 2.0
    hi = zone_importance(cs, (3494.5, 3496.0), len(vals) - 2, a)
    assert hi["score"] >= 55, f"a thrice-rejected swing zone must score high, got {hi['score']}"
    assert hi["evidence"]["pre_touches"] >= 2
    # a random mid-air band with no history scores low
    lo = zone_importance(_mk(vals), (3520.0, 3521.0), len(vals) - 2, a)
    assert lo["score"] < 40, f"a bare band must score low, got {lo['score']}"


# ---------------------------------------------------------------------------
# 3) the viability gate refuses mitigated / weak zones with the Arabic reason
# ---------------------------------------------------------------------------
def test_03_viability_gate_refuses_and_names():
    vals, px = [], 3500.0
    for i in range(12):
        vals.append((px, px + 0.6, px - 0.2, px + 0.4))
        px += 0.4
    # BUY limit at a level whose structure was already closed-through below:
    # a crash candle pierces the level, then a follow-up candle CLOSES below it
    vals.append((px, px + 0.1, px - 6.0, px - 5.5))
    vals.append((px - 5.5, px - 5.2, px - 7.0, px - 6.5))   # close well below the band
    cs = _mk(vals)
    a = max(float(c["high"]) - float(c["low"]) for c in cs)
    ok, reason, info = limit_zone_viable(cs, None, "BUY", a, level=px - 4.5)
    assert ok is False
    assert "مُستهلَكة" in reason, reason
    # a fresh thrice-tested level passes
    vals2, px2 = [], 3480.0
    for k in range(3):
        vals2.append((px2, 3495.5, px2 - 0.2, 3494.0))
        vals2.append((3494.0, 3496.0, 3495.0, 3495.4))
        vals2.append((3495.4, 3496.2, 3490.5, 3491.5))
        px2 = 3491.5
    vals2.append((3491.5, 3496.0, 3494.8, 3495.2))
    cs2 = _mk(vals2)
    ok2, reason2, info2 = limit_zone_viable(cs2, (3494.5, 3496.0), "BUY", a)
    assert ok2 is True, reason2
    assert info2["importance"] >= 55


# ---------------------------------------------------------------------------
# 4) end-to-end: limit issuance gate honors the master toggle (signal engine)
# ---------------------------------------------------------------------------
def _swing_zone_candles():
    """A thrice-tested demand zone (3494.5..3496.0) that just formed a swing:
    the entry-band has REAL structural history inside the same series."""
    vals, px = [], 3470.0
    for _ in range(110):                       # quiet approach history below the band
        vals.append((px, px + 0.1, px - 0.1, px + 0.09))
        px += 0.09
    for _ in range(3):                          # three tested formations of the zone
        vals.append((px, 3495.5, px - 0.2, 3494.0))
        vals.append((3495.0, 3496.0, 3494.6, 3495.4))
        vals.append((3495.4, 3496.2, 3490.5, 3491.5))
        px = 3491.5
    vals.append((3495.0, 3496.0, 3494.9, 3495.2))
    return _mk(vals)


def test_04_limit_gate_direct_and_e2e(env, monkeypatch):
    """The gate: direct unit path + the REAL generate_signal pipeline."""
    from fysb.engines import market_data, signal_engine
    from fysb.engines.strategies.base import StrategyResult
    from unittest.mock import patch

    cand = StrategyResult(
        code="ICT", direction="BUY", entry=3495.2, stop=3490.0,
        tp1=3495.2 + 2 * 5.2, tp2=3495.2 + 3 * 5.2, tp3=3495.2 + 4.5 * 5.2,
        rr=2.0, score=90, reasons=["ICT REVERSAL model complete"],
        checks={"model": "REVERSAL", "entry_zone": (3494.5, 3496.0),
                "htf_bias": True, "sweep": True})
    candles = _swing_zone_candles()
    a = 2.0
    cand.entry = 3494.9
    cand.stop = 3490.0
    cand.tp1 = 3494.9 + 2 * 4.9
    cand.tp2 = 3494.9 + 3 * 4.9
    cand.tp3 = 3494.9 + 4.5 * 4.9
    # OFF → the gate refuses with the section's Arabic reason
    db.set_setting("limit_signals_enabled", "0")
    et, tag, reason, info = signal_engine._limit_gate(cand, candles, a)
    assert et == "LIMIT" and tag == "LIMIT_DISABLED" and "الليميت" in reason
    # ON + viable zone → passes as LIMIT with importance evidence
    db.set_setting("limit_signals_enabled", "1")
    et2, tag2, reason2, info2 = signal_engine._limit_gate(cand, candles, a)
    assert et2 == "LIMIT" and tag2 == "" and info2.get("importance", 0) >= 40, (tag2, reason2, info2)
    # a MARKET candidate (entry at last close) passes unconditionally
    mkt = StrategyResult(code="TREND", direction="BUY", entry=float(candles[-1]["close"]),
                         stop=float(candles[-1]["close"]) - 5.0,
                         tp1=float(candles[-1]["close"]) + 10.0,
                         tp2=float(candles[-1]["close"]) + 15.0,
                         tp3=float(candles[-1]["close"]) + 22.5,
                         rr=2.0, score=80, reasons=["r"], checks={})
    et3, tag3, _, _ = signal_engine._limit_gate(mkt, candles, a)
    assert et3 == "MARKET" and tag3 == ""

    # --- end-to-end through the REAL pipeline (existing test-suite seams) ---
    db.set_setting("news_guard_enabled", "0")
    db.set_setting("global_kill_switch", "0")
    with db.conn() as c:
        c.execute("UPDATE timeframe_catalog SET enabled=1,verified=1 WHERE code='M15'")
        c.execute("UPDATE strategy_catalog SET enabled=1,verified=1 WHERE code='ICT'")
        c.execute("UPDATE market_catalog SET enabled=1,verified=1 WHERE symbol='XAUUSD'")
    payload = {"symbol": "XAU/USD", "interval": "15min", "values": candles,
               "fetched_at": db.now(), "fetched_epoch": 0,
               "last_candle_iso": candles[-1]["datetime"], "age_seconds": 30}

    def fake_eval(ctx, allowed):
        return [cand]

    # The live tick must agree with the fixture (real is_stale_entry runs and
    # would rightly refuse a limit born 150+ points away from the live price).
    live_px = float(candles[-1]["close"])
    def _patch_common():
        return [patch.object(market_data, "fetch_candles", return_value=payload),
                patch.object(market_data, "market_state", return_value=True),
                patch.object(market_data, "fetch_price",
                             return_value={"price": live_px, "source": "LIVE"}),
                patch("fysb.engines.intelligence.dxy_bias_check",
                      return_value={"delta": 0, "note": ""}),
                patch("fysb.engines.signal_engine.evaluate_all", fake_eval)]

    # OFF end-to-end: the limit candidate is refused, nothing stored
    db.set_setting("limit_signals_enabled", "0")
    with _patch_common()[0], _patch_common()[1], _patch_common()[2], \
            _patch_common()[3], _patch_common()[4]:
        out = signal_engine.generate_signal("XAUUSD")
    assert out["status"] == "REJECTED" and "الليميت" in (out["reason"] or ""), out

    # ON end-to-end: issued with entry_type=LIMIT
    db.set_setting("limit_signals_enabled", "1")
    with _patch_common()[0], _patch_common()[1], _patch_common()[2], \
            _patch_common()[3], _patch_common()[4]:
        out2 = signal_engine.generate_signal("XAUUSD")
    assert out2["status"] == "SIGNAL_CREATED", out2
    with db.conn() as c:
        row = c.execute("SELECT entry_type, entry_zone_lo, entry_zone_hi FROM signals WHERE id=?",
                        (out2["signal_id"],)).fetchone()
    assert row["entry_type"] == "LIMIT"
    assert abs(row["entry_zone_lo"] - 3494.5) < 1e-9 and abs(row["entry_zone_hi"] - 3496.0) < 1e-9
    db.set_setting("global_kill_switch", "1")


# ---------------------------------------------------------------------------
# 5) close-all: every open LIMIT row becomes CANCELLED, MARKET rows untouched
# ---------------------------------------------------------------------------
def test_05_close_all_limit_signals(env):
    with db.tx(immediate=True) as c:
        for k, (et, status) in enumerate((("LIMIT", "ACTIVE"), ("LIMIT", "RUNNING"),
                           ("LIMIT", "TP1_HIT"), ("MARKET", "ACTIVE"),
                           ("MARKET", "RUNNING"))):
            c.execute(
                """INSERT INTO signals(symbol,direction,timeframe,entry,stop,tp1,tp2,tp3,targets,rr,score,
                   strategy,reason,status,source,created_by,created_at,entry_type)
                   VALUES('XAUUSD','BUY','M15',100,95,110,115,120,'110,115,120',2.0,90,
                   'TEST','r',?,'AUTO',81801,?,?)""",
                (status, f"2026-12-01 00:0{k}:00", et))
    from fysb.engines.signal_engine import close_all_limit_signals, limit_signals_state
    closed = close_all_limit_signals()
    assert closed == 3, closed
    with db.conn() as c:
        states = c.execute("SELECT entry_type, status FROM signals ORDER BY id").fetchall()
    by = {(r["entry_type"], r["status"]) for r in states}
    assert ("LIMIT", "CANCELLED") in by and ("LIMIT", "ACTIVE") not in by
    assert ("MARKET", "ACTIVE") in by and ("MARKET", "RUNNING") in by  # untouched
    st = limit_signals_state()
    assert st["open_limit_signals"] == 0


# ---------------------------------------------------------------------------
# 6) analyses keep working while limit signals are closed
# ---------------------------------------------------------------------------
def test_06_analysis_survives_limit_closure(env, monkeypatch):
    db.set_setting("limit_signals_enabled", "0")
    from fysb.services import analytics
    from fysb.engines import price_gate as pg
    cs = _uptrend(60)
    monkeypatch.setattr(analytics, "_fetch", lambda sym, tf, size=150:
                        ({"values": cs, "source": "mock", "provider": "biquote",
                          "interval": "15min", "age_seconds": 5}, None))
    monkeypatch.setattr(pg, "assert_analyzable", lambda sym: {})
    out = analytics.run_analysis(81801, "XAUUSD", "M15", strategy="ICT", enforce_plan=False)
    assert out.get("ok") or "المنهجية" in (out.get("error") or "") or "غير مشمولة" in (out.get("error") or "")
    # decisive: the analysis path never reads the limit toggle
    src = open(analytics.__file__, encoding="utf-8").read()
    assert "limit_signals_enabled" not in src
    # and the registry is a pure layer (no clock)
    src2 = open(zone_registry.__file__, encoding="utf-8").read()
    assert "datetime.now" not in src2 and "time.time" not in src2


# ---------------------------------------------------------------------------
# 7) v8.18.1 — «قسم الليميت» is ADMIN authority (owner correction):
#    users never see or hold the master switch; it lives behind the admin gate.
# ---------------------------------------------------------------------------
def test_07_limit_section_is_admin_only_ui(env):
    import asyncio

    from fysb.handlers import dispatcher
    from fysb.ui import keyboards as kb
    from tests.helpers import MockBot, MockContext, MockQuery, page_for

    # (a) the user home has NO limits control at all — royal 6-row contract
    menu = kb.user_menu()
    rows = menu.inline_keyboard
    assert len(rows) <= 6
    cbs = [b.callback_data for row in rows for b in row]
    assert not any("limits" in (c or "") for c in cbs), "users must never hold the limits switch"

    # (b) the section lives in the ADMIN Trading & Engine Hub
    hub = kb.admin_hub_trading()
    hub_cbs = [b.callback_data for row in hub.inline_keyboard for b in row]
    assert "a:limits_section" in hub_cbs

    # (c) the section keyboard itself routes only through admin callbacks
    sec = kb.limits_section(True, 3)
    for row in sec.inline_keyboard:
        for b in row:
            assert not (b.callback_data or "").startswith("u:"), b.callback_data
    assert "a:limits_toggle" in [b.callback_data for row in sec.inline_keyboard for b in row]

    # (d) a non-admin tapping the toggle is refused by the dispatcher gate —
    #     and the master switch is NOT flipped
    non_admin = 81877
    q = MockQuery("a:limits_toggle", non_admin)
    upd = type("Update", (), {})()
    upd.callback_query = q
    ctx = MockContext(MockBot())
    asyncio.run(dispatcher.buttons(upd, ctx))
    # layer 1: the dispatcher's admin gate refuses before any handler runs
    assert "غير مصرح لك بالوصول إلى لوحة الإدارة" in page_for(q, ctx)
    assert db.get_setting("limit_signals_enabled", "1") == "1"

    # layer 2 (defense-in-depth): even called directly, the handler refuses
    from fysb.handlers import admin_trading
    qd = MockQuery("a:limits_toggle", non_admin)
    ctxd = MockContext(MockBot())
    asyncio.run(admin_trading.admin_limits_toggle(qd, non_admin, ctxd, ctxd.bot))
    assert "للإدارة فقط" in page_for(qd, ctxd)
    assert db.get_setting("limit_signals_enabled", "1") == "1"

    # (e) the ADMIN opens the section — it renders with the state line
    q2 = MockQuery("a:limits_section", config.ADMIN_ID)
    upd2 = type("Update", (), {})()
    upd2.callback_query = q2
    ctx2 = MockContext(MockBot())
    asyncio.run(dispatcher.buttons(upd2, ctx2))
    assert "قسم إشارات الليميت" in page_for(q2, ctx2)
