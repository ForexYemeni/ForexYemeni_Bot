"""v8.17.7 — «الدورة الذاتية» tests — the owner's decree for the royal
True Analysis studio: ONE self-driving cycle (analysis → signal → tracking →
tracking ENDS → cooldown → a NEW analysis → …), with delivery channels and a
self-stopping schedule.

The contract (all decisions combined, per the owner):
 ① the cycle starts honestly (admin access granted), runs ONE analysis, and
   enters TRACKING on the real monitor/instant-signal radar;
 ② when the tracking finishes (COMPLETED/INVALIDATED/EXPIRED) the cycle
   enters cooldown and then starts a NEW analysis automatically;
 ③ the completion rule is honored: «signal_only» stops the cycle honestly
   when a radar ended WITHOUT a real signal;
 ④ the daily safety cap stops the cycle and notifies the admin — never a
   runaway loop;
 ⑤ the selected channels receive the analysis card — explicit sends only;
 ⑥ everything is controllable from the studio (a:tacycle page) and audited.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401
from tests.helpers import MockBot, MockContext, MockQuery, page_for
from fysb import db
from fysb.handlers import true_analysis_ui
from fysb.services import ta_cycle

ADMIN = 9001


@pytest.fixture(autouse=True)
def _clean():
    db.init_db()
    for k in ta_cycle._DEFAULTS:
        db.set_setting(k, ta_cycle._DEFAULTS[k])
    yield
    for k in ta_cycle._DEFAULTS:
        db.set_setting(k, ta_cycle._DEFAULTS[k])


def _canned_analysis(symbol="XAUUSD"):
    candles = [{"datetime": f"2026-11-30 0{i}:00:00", "open": 2000.0 + i, "high": 2002.0 + i,
                "low": 1999.0 + i, "close": 2001.0 + i} for i in range(12)]
    return {"ok": True, "analysis": {
        "symbol": symbol, "timeframe": "H1", "direction": "NEUTRAL", "quality": 80,
        "price": 2001.0, "price_time": "2026-11-30 05:00:00", "live_quote": False,
        "candle_close": 2001.0, "candle_time": "2026-11-30 05:00:00", "quote_source": "",
        "strategy_name": "منظومة مؤسسية مركبة", "summary": {}, "zones": [],
        "recommendation": {}, "activation": {}, "invalidation": {}, "confirmation": {},
        "risk_note": "", "market_open": True, "stale": False, "is_proxy": False,
        "chart_data": {"candles": candles, "atr": 2.0, "activation_px": 2002.0,
                       "invalidation_px": 1998.0, "tf": "H1", "entry_mode": "BREAKOUT"}}}


def _mock_send_photo(bot, chat_id, an, market_row=None, **k):
    bot.photos.append({"chat_id": chat_id})


@pytest.fixture()
def analysis_pipe():
    """Canned run_analysis + chart sender; evaluate is patched per-test."""
    with patch("fysb.services.ta_cycle._call_run_analysis", return_value=_canned_analysis()), \
         patch("fysb.services.ta_cycle._call_send_chart", side_effect=_mock_send_photo):
        yield


def test_cycle_starts_analysis_and_tracks(analysis_pipe):
    """① enable → tick runs ONE analysis as the owner and tracks the radar."""
    db.set_setting("ta_cycle_enabled", "1")
    db.set_setting("ta_cycle_complete", "always")
    with db.conn() as c:  # the staged monitor row exists honestly (evaluate is canned)
        c.execute("INSERT OR IGNORE INTO analysis_monitors(id, user_id, symbol, timeframe, "
                  "direction, stability_tf, confirm_tf, status, signal_id, created_at, "
                  "expires_at, updated_at) VALUES(555, ?, 'XAUUSD', 'H1', 'BUY', 'H1', 'M15', "
                  "'WATCHING_STABILITY', 0, datetime('now'), datetime('now','+2 hours'), "
                  "datetime('now'))", (ADMIN,))
    with patch("fysb.services.ta_cycle._call_evaluate",
               return_value={"mode": "MONITORING", "monitor": {"id": 555}}):
        bot = MockBot()
        out1 = asyncio.run(ta_cycle.tick(bot))
        assert out1["action"] == "new_analysis"
        assert ta_cycle.snapshot()["state"] == "TRACKING"
        assert ta_cycle.snapshot()["monitor"]["id"] == 555
        assert len(bot.photos) == 1 and bot.photos[0]["chat_id"] == ADMIN
        # still tracking — no new analysis while the radar lives
        with db.conn() as c:
            c.execute("UPDATE analysis_monitors SET status='WATCHING_STABILITY', "
                      "symbol='XAUUSD', user_id=?, signal_id=0 WHERE id=555", (ADMIN,))
        out2 = asyncio.run(ta_cycle.tick(MockBot()))
        assert out2["action"] == "tracking"
        assert ta_cycle.snapshot()["done_count"] == 1


def test_finished_tracking_cooldown_then_new_analysis(analysis_pipe):
    """② COMPLETED tracking → cooldown → after it passes → a NEW analysis."""
    db.set_setting("ta_cycle_enabled", "1")
    db.set_setting("ta_cycle_cooldown_min", "0")          # immediate re-cycle
    db.set_setting("ta_cycle_monitor_id", "77")
    db.set_setting("ta_cycle_symbol", "XAUUSD")
    db.set_setting("ta_cycle_state", "TRACKING")
    with db.conn() as c:
        c.execute("INSERT OR REPLACE INTO analysis_monitors(id, user_id, symbol, timeframe, direction, stability_tf, confirm_tf, "
                  "status, signal_id, created_at, expires_at, updated_at) VALUES(77, ?, 'XAUUSD', 'H1', 'BUY', 'H1', 'M15', "
                  "'COMPLETED', 9, datetime('now'), datetime('now'), datetime('now','+2 hours'))", (ADMIN,))
    calls = {"n": 0}

    def _counting(*a, **k):
        calls["n"] += 1
        return {"mode": "NEUTRAL"}

    with patch("fysb.services.ta_cycle._call_run_analysis", return_value=_canned_analysis()), \
         patch("fysb.services.ta_cycle._call_send_chart", side_effect=_mock_send_photo), \
         patch("fysb.services.ta_cycle._call_evaluate",
               side_effect=_counting):
        bot = MockBot()
        out1 = asyncio.run(ta_cycle.tick(bot))       # finish → cooldown(0m)
        assert out1["action"] == "cooldown"
        # v8.25.0: the machine floor (≥15 min between cycle STARTS) outranks
        # cooldown_min=0 — simulate the floor window having fully passed.
        db.set_setting("ta_cycle_last_start_epoch", str(time.time() - 901))
        ta_cycle._LAST_CYCLE_START["t"] = time.monotonic() - 901
        out2 = asyncio.run(ta_cycle.tick(bot))       # cooldown passed → new analysis
        assert out2["action"] == "new_analysis"
        assert calls["n"] == 1


def test_signal_only_rule_stops_honestly_without_a_signal():
    """③ a radar that ended WITHOUT a real signal + «فقط بعد إشارة» = stop."""
    db.set_setting("ta_cycle_enabled", "1")
    db.set_setting("ta_cycle_complete", "signal_only")
    db.set_setting("ta_cycle_state", "TRACKING")
    db.set_setting("ta_cycle_monitor_id", "88")
    with db.conn() as c:
        c.execute("INSERT OR REPLACE INTO analysis_monitors(id, user_id, symbol, timeframe, direction, stability_tf, confirm_tf, "
                  "status, signal_id, created_at, expires_at, updated_at) VALUES(88, ?, 'BTCUSD', 'H1', 'BUY', 'H1', 'M15', "
                  "'EXPIRED', 0, datetime('now'), datetime('now'), datetime('now','+2 hours'))", (ADMIN,))
    bot = MockBot()
    out = asyncio.run(ta_cycle.tick(bot))
    assert out["action"] == "stopped_no_signal"
    snap = ta_cycle.snapshot()
    assert snap["state"] == "IDLE" and snap["settings"]["ta_cycle_enabled"] == "1"
    assert "بلا إشارة فعلية" in snap["last_note"]


def test_daily_cap_stops_and_notifies():
    """④ the safety cap stops the cycle and notifies the owner once."""
    db.set_setting("ta_cycle_enabled", "1")
    db.set_setting("ta_cycle_cap_daily", "2")
    db.set_setting("ta_cycle_done_count", "2")
    db.set_setting("ta_cycle_done_date", ta_cycle._today())
    bot = MockBot()
    out = asyncio.run(ta_cycle.tick(bot))
    assert out["action"] == "capped"
    assert ta_cycle.snapshot()["state"] == "IDLE"
    assert any("سقفها اليومي" in str(m.get("text", "")) for m in bot.sent)


def test_channels_receive_the_analysis_card(analysis_pipe):
    """⑤ selected channels receive the analysis (explicit sends, counted)."""
    db.set_setting("ta_cycle_enabled", "1")
    db.set_setting("ta_cycle_channels", json.dumps(["-100111", "-100222"]))
    # v8.17.17 anti-flood: rewind the machine floor + per-chat gap map so this
    # test owns a fresh window (earlier tests in this file stamped both).
    db.set_setting("ta_cycle_last_start_epoch", str(time.time() - 901))
    ta_cycle._LAST_CYCLE_START["t"] = 0.0
    ta_cycle._LAST_ANALYSIS_SEND.clear()
    with patch("fysb.services.ta_cycle._call_evaluate",
               return_value={"mode": "NEUTRAL"}), \
         patch("fysb.services.ta_cycle._channels_ids",
               return_value=["-100111", "-100222"]):
        bot = MockBot()
        asyncio.run(ta_cycle.tick(bot))
    got = [str(m.get("chat_id")) for m in bot.sent]
    assert "-100111" in got and "-100222" in got


def test_disabled_cycle_never_runs():
    """disabled → tick is a no-op (the owner's switch is sacred)."""
    bot = MockBot()
    out = asyncio.run(ta_cycle.tick(bot))
    assert out["action"] == "none" and bot.sent == []


def test_settings_validation_and_studio_page():
    """⑥ the studio page renders the full royal controls; settings validate."""
    with pytest.raises(RuntimeError):
        ta_cycle.update(ADMIN, ta_cycle_hack="x")
    st = ta_cycle.update(ADMIN, ta_cycle_mode="rotation", ta_cycle_cooldown_min="30",
                         ta_cycle_symbols="XAUUSD,BTCUSD,EURUSD")
    assert st["ta_cycle_mode"] == "rotation" and st["symbols"] == ["XAUUSD", "BTCUSD", "EURUSD"]
    q = MockQuery("a:tacycle", ADMIN)
    ctx = MockContext(bot=MockBot())
    asyncio.run(true_analysis_ui.render_admin_cycle(q, ADMIN, ctx, MockBot()))
    page = page_for(q, ctx)
    assert "الدورة الذاتية" in page and "النمط" in page and "السقف اليومي" in page
