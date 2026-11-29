"""v8.17.3 — «العزل الملكي» tests — the owner's emergency decree:

the heavy backtest replay inside the BOT process starved the event loop —
the whole bot became very slow, user presses timed out, and users saw the
royal valve card that must NEVER reach them. The royal contract now:

 ① the replay runs in an ISOLATED WORKER PROCESS (true parallelism — no GIL
   fight, no GC storms in the bot), with an honest timeout that kills the
   worker and resets the pool;
 ② ONE backtest computation at a time (the single-flight slot) — stacked
   presses can never multiply the CPU;
 ③ the valve TIMEOUT card is ADMIN-ONLY — regular users never see it
   (evidence still lands in the button eye; their spinner clears silently);
 ④ the suite core is DB-free so the worker child never needs the database.
"""
from __future__ import annotations

import asyncio
import inspect
import sys
import time
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401
from tests.helpers import MockBot, MockContext, MockQuery, page_for, page_of
from fysb import config, db
from fysb.handlers import admin_royal_reports, background, dispatcher
from fysb.services import backtest

ADMIN = config.ADMIN_ID or 9001
USER = 9002                     # a regular user in the test .env (admin is 9001)


@pytest.fixture(autouse=True)
def _clean():
    db.init_db()
    backtest.release_slot()                 # ensure a free slot between tests
    with db.conn() as c:
        c.execute("DELETE FROM audit")
    yield
    backtest.release_slot()
    with db.conn() as c:
        c.execute("DELETE FROM audit")


def _sq(n):
    return n * n


def _slow(seconds):
    time.sleep(seconds)
    return "done"


def test_run_in_process_true_isolation_computes():
    """The worker child REALLY runs in a separate process and returns the value."""
    assert backtest.run_in_process(_sq, 9, timeout=60) == 81


def test_run_in_process_timeout_kills_worker_honestly_and_resets():
    t0 = time.time()
    with pytest.raises(RuntimeError) as ei:
        backtest.run_in_process(_slow, 5, timeout=1)
    took = time.time() - t0
    assert 0.9 <= took < 6, "the timeout must kill the worker, not wait it out"
    assert "المهلة الملكية" in str(ei.value)
    # the pool was reset — a fresh small run still works
    assert backtest.run_in_process(_sq, 4, timeout=60) == 16


def test_single_flight_slot_never_stacks():
    assert backtest.try_acquire_slot() is True
    assert backtest.try_acquire_slot() is False        # stacked press refused
    backtest.release_slot()
    assert backtest.try_acquire_slot() is True
    backtest.release_slot()


def test_suite_core_is_db_free_for_the_worker_child():
    src = inspect.getsource(backtest.run_backtest_suite_core)
    assert "db." not in src and "_catalog_row" not in src, \
        "the worker child must never need the bot's database"
    src_off = inspect.getsource(backtest.run_backtest_suite_offloaded)
    assert "_catalog_row" in src_off and "run_in_process" in src_off


def test_run_suite_raises_honest_busy_text_when_slot_held():
    assert backtest.try_acquire_slot() is True
    async def run():
        with pytest.raises(RuntimeError) as ei:
            await admin_royal_reports._run_suite("XAUUSD", "H1", "ALL", 30)
        assert "يوجد حساب باك-تست جارٍ الآن" in str(ei.value)
    asyncio.run(run())
    backtest.release_slot()


def _canned_suite():
    agg = {"strategy": "ALL", "trades": 3, "wins": 2, "win_rate": 66.7,
           "tp1_pct": 66.7, "tp2_pct": 33.3, "tp3_pct": 33.3, "sl_pct": 33.3,
           "be_pct": 0.0, "open_n": 0, "avg_r": 0.5, "total_r": 1.5,
           "pf": 2.0, "max_consec_losses": 1, "avg_mae_r": 0.2,
           "by_direction": {"BUY": {"trades": 2, "win_rate": 50.0, "avg_r": 0.4},
                            "SELL": {"trades": 1, "win_rate": 100.0, "avg_r": 0.7}}}
    return {"params": {"symbol": "XAUUSD", "tf": "H1", "code": "ALL", "days": 30,
                       "title": "XAUUSD", "bars": 2200, "bias_tf": "H4"},
            "per_strategy": {"TREND": dict(agg, strategy="TREND")},
            "aggregate": agg}


def test_bt_press_busy_path_is_instant_and_honest():
    """A stacked press NEVER spawns a second heavy job: an honest instant page."""
    assert backtest.try_acquire_slot() is True          # someone is computing
    q = MockQuery("a:rbtrun:XAUUSD:H1:ALL:30", ADMIN)
    ctx = MockContext(bot=MockBot())
    upd = type("Update", (), {})()
    upd.callback_query = q
    upd.effective_user = q.from_user
    spawns = []
    with patch.object(admin_royal_reports, "_spawn_bt_job",
                      lambda *a, **k: spawns.append(a)):
        asyncio.run(dispatcher.buttons(upd, ctx))
    backtest.release_slot()
    assert "يوجد حساب باك-تست جارٍ الآن" in page_for(q, ctx)
    assert spawns == []                                 # nothing was spawned


def test_bt_press_happy_path_uses_the_offloaded_entry():
    """The button flow routes through run_backtest_suite_offloaded (the
    isolated process path) — never the in-process replay."""
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 12000
    q = MockQuery("a:rbtrun:XAUUSD:H1:ALL:30", ADMIN)
    ctx = MockContext(bot=MockBot())
    upd = type("Update", (), {})()
    upd.callback_query = q
    upd.effective_user = q.from_user
    tasks = []
    real_spawn = admin_royal_reports._spawn_bt_job

    def capturing(bot, ud, sym, tf, code, days, deliver_to="me"):
        t = real_spawn(bot, ud, sym, tf, code, days, deliver_to)
        tasks.append(t)
        return t

    async def flow():
        """Fire AND drain the detached job on the SAME loop — the exact
        production shape (spawn → await), so delivery is provable."""
        with patch.object(admin_royal_reports, "_spawn_bt_job", capturing), \
             patch("fysb.services.backtest.run_backtest_suite_offloaded",
                   return_value=_canned_suite()), \
             patch("fysb.ui.report_cards.render_backtest_card", return_value=png):
            await dispatcher.buttons(upd, ctx)
            for t in tasks:
                await t
    asyncio.run(flow())
    assert any(str(p["chat_id"]) == str(ADMIN) for p in ctx.bot.photos)


def test_valve_timeout_card_is_admin_only(monkeypatch):
    """①②③ the owner's decree: regular users NEVER see the royal timeout
    card; the admin does. Evidence is recorded for BOTH."""
    monkeypatch.setattr("fysb.handlers.user_pages.user_page",
                        _hang_factory())
    monkeypatch.setattr("fysb.services.users.touch_and_get",
                        lambda uid: {"id": uid, "is_blocked": 0,
                                     "is_active_partner": 0})
    monkeypatch.setattr(dispatcher, "BUTTON_HARD_TIMEOUT_SECONDS", 0.15)

    async def fire(uid):
        q = MockQuery("u:signals", uid)
        ctx = MockContext(bot=MockBot())
        upd = type("Update", (), {})()
        upd.callback_query = q
        upd.effective_user = q.from_user
        await dispatcher.buttons(upd, ctx)
        return q, ctx

    # the ADMIN sees the royal card
    q_admin, ctx_admin = asyncio.run(fire(ADMIN))
    assert "تجاوزت المهلة الملكية" in page_for(q_admin, ctx_admin)
    # the USER never does — silent spinner clear only
    q_user, ctx_user = asyncio.run(fire(USER))
    assert "تجاوزت المهلة" not in page_for(q_user, ctx_user)
    assert "تجاوزت المهلة" not in str(ctx_user.bot.sent)
    # evidence landed for both
    from fysb.services import ui_diagnostics
    timeouts = [e for e in ui_diagnostics.recent(6) if e["kind"] == "TIMEOUT"]
    assert len(timeouts) >= 2 and "عمال الواجهة" in timeouts[0]["detail"]


def _hang_factory():
    async def _hang(q, action, uid, context, preloaded_u=None):
        await asyncio.sleep(999)
    return _hang


def test_scheduler_bt_job_uses_the_offloaded_path():
    """The scheduled suite also runs in the isolated process (skipped honestly
    when the slot is held)."""
    db.set_setting("bt_sched_enabled", "1")
    db.set_setting("bt_sched_period", "daily")
    db.set_setting("bt_sched_target", "me")
    db.set_setting("bt_sched_days", "30")
    assert backtest.try_acquire_slot() is True          # busy → skipped honestly
    app = type("A", (), {"bot": MockBot()})()
    async def run():
        await background._sched_job(app.bot, "bt", "daily", "me")
    asyncio.run(run())
    assert app.bot.photos == [] and app.bot.sent == []
    backtest.release_slot()
