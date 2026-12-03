"""v8.17.0 — «الباك-تست الحقيقي + الورقي المراقب» tests.

The owner's decree: a REAL backtest per strategy/timeframe/tool for any market
(luxury PNG, shareable to me/channels/all, schedulable daily/weekly/monthly)
plus the watched-paper monitor (fixed duration, market/tf filters, auto
reports). These tests pin the HONESTY CONTRACT: no look-ahead, worst-case
intrabar fills, the royal TP ladder, cooldown, honest failures with ZERO
fabrication, exact paper math from the live signals table, and the automatic
royal report delivery.
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401
from tests.helpers import MockBot, MockContext, MockQuery, page_for, page_markup_for
from fysb import config, db
from fysb.engines.strategies.base import StrategyResult
from fysb.handlers import admin_royal_reports, background, dispatcher
from fysb.services import backtest, paper
from fysb.ui import report_cards

ADMIN = config.ADMIN_ID or 9001


@pytest.fixture(autouse=True)
def _clean():
    db.init_db()
    with db.conn() as c:
        c.execute("DELETE FROM audit")
        c.execute("DELETE FROM signals")
        c.execute("DELETE FROM broadcast_channels")
        for k in ("paper_enabled", "paper_until", "paper_symbol", "paper_tf",
                  "paper_sched_enabled", "paper_sched_period", "paper_sched_target",
                  "paper_sched_last", "bt_sched_enabled", "bt_sched_period",
                  "bt_sched_target", "bt_sched_days", "bt_sched_last",
                  "bt_last_sym", "bt_last_tf", "bt_last_code", "bt_last_days"):
            c.execute("DELETE FROM settings WHERE key=?", (k,))
    yield
    with db.conn() as c:
        c.execute("DELETE FROM audit")
        c.execute("DELETE FROM signals")


# --- deterministic world -------------------------------------------------------
def _mk_candles(specs, start="2026-01-01 00:00:00", step_hours=1):
    t0 = datetime.strptime(start, "%Y-%m-%d %H:%M:%S")
    out = []
    for i, (o, h, l, c) in enumerate(specs):
        out.append({"datetime": (t0 + timedelta(hours=i * step_hours)).strftime("%Y-%m-%d %H:%M:%S"),
                    "open": o, "high": h, "low": l, "close": c})
    return out


def _eval_at(dt: str, direction="BUY", entry=100.0, stop=99.0,
             tp1=101.0, tp2=102.0, tp3=103.0):
    """The fake live strategy: fires exactly at one closed bar — the EXACT
    interface the real registry evaluate() exposes."""
    def ev(ctx):
        if ctx.candles[-1]["datetime"] == dt:
            return StrategyResult(code="TREND", direction=direction, entry=entry,
                                  stop=stop, tp1=tp1, tp2=tp2, tp3=tp3, rr=3.0,
                                  score=80, reasons=["test"])
        return None
    return ev


def _flat(n=80, price=100.0):
    return [(price, price + 0.2, price - 0.2, price)] * n


# ① the engine ladder — the royal thirds, exactly -------------------------------
def test_engine_full_ladder_tp3_exact():
    candles = _mk_candles(_flat(60) + [
        (100.2, 101.5, 99.9, 101.4),   # bar60: fill@100 + TP1 (bank 1R)
        (101.8, 102.6, 101.2, 102.4),  # bar61: TP2 (bank 2R)
        (102.8, 103.5, 102.6, 103.2),  # bar62: TP3 (bank 3R) → done
    ] + _flat(17))
    sig_dt = candles[59]["datetime"]
    m = backtest.run_backtest(candles, candles, "TREND", "XAUUSD", "H1",
                              evaluator=_eval_at(sig_dt))
    assert m["trades"] == 1 and m["wins"] == 1
    assert m["avg_r"] == 2.0 and m["total_r"] == 2.0      # (1+2+3)/3 — exact
    assert m["tp3_pct"] == 100.0 and m["sl_pct"] == 0.0


def test_worst_case_intrabar_stop_wins():
    candles = _mk_candles(_flat(60) + [
        (100.4, 101.2, 98.9, 99.2),    # one bar touches BOTH TP1 and stop
    ] + _flat(19))
    sig_dt = candles[59]["datetime"]
    m = backtest.run_backtest(candles, candles, "TREND", "XAUUSD", "H1",
                              evaluator=_eval_at(sig_dt))
    assert m["trades"] == 1
    assert m["sl_pct"] == 100.0 and m["avg_r"] == -1.0    # worst-case, disclosed


def test_royal_be_lock_after_tp1():
    candles = _mk_candles(_flat(60) + [
        (100.1, 101.4, 99.5, 101.2),   # fill + TP1 → stop locked at entry
        (101.0, 101.6, 99.8, 100.0),   # returns to entry → BE exit, bank kept
    ] + _flat(18))
    sig_dt = candles[59]["datetime"]
    m = backtest.run_backtest(candles, candles, "TREND", "XAUUSD", "H1",
                              evaluator=_eval_at(sig_dt))
    assert m["trades"] == 1 and round(m["avg_r"], 3) == 0.333  # the banked third survives
    assert m["be_pct"] == 100.0


def test_cooldown_no_overlapping_trades():
    sig1 = None
    specs = _flat(60) + [
        (100.2, 101.5, 99.9, 101.4),
        (100.2, 101.5, 99.9, 101.4),   # second signal bar INSIDE the walk
    ] + _flat(18)
    candles = _mk_candles(specs)
    evs = [_eval_at(candles[59]["datetime"]), _eval_at(candles[60]["datetime"])]

    def multi(ctx):
        for ev in evs:
            r = ev(ctx)
            if r:
                return r
        return None
    m = backtest.run_backtest(candles, candles, "TREND", "XAUUSD", "H1",
                              evaluator=multi)
    assert m["trades"] == 1                              # cooldown holds


def test_zone_never_tapped_counts_nothing():
    candles = _mk_candles(_flat(60) + _flat(20, price=100.0))
    sig_dt = candles[59]["datetime"]
    # the zone (entry=105) is NEVER touched by the ~100 tape — honest: no trade
    m = backtest.run_backtest(candles, candles, "TREND", "XAUUSD", "H1",
                              evaluator=_eval_at(sig_dt, entry=105.0, stop=104.0,
                                                 tp1=106.0, tp2=107.0, tp3=108.0))
    assert m["trades"] == 0                              # no fill ⇒ no fabricated trade


def test_insufficient_history_fails_honestly():
    with pytest.raises(RuntimeError):
        backtest.run_backtest(_mk_candles(_flat(30)), _mk_candles(_flat(30)),
                              "TREND", "XAUUSD", "H1", evaluator=_eval_at("x"))


def test_no_fabrication_for_unknown_market():
    with pytest.raises(RuntimeError):
        backtest.fetch_history_sync("NOPE_COIN", "H1", 30)


# ② the luxury cards --------------------------------------------------------------
def _canned_suite():
    agg = {"strategy": "ALL", "trades": 12, "wins": 7, "win_rate": 58.3,
           "tp1_pct": 66.7, "tp2_pct": 50.0, "tp3_pct": 33.3, "sl_pct": 25.0,
           "be_pct": 8.3, "open_n": 0, "avg_r": 0.42, "total_r": 5.0,
           "pf": 1.6, "max_consec_losses": 3, "avg_mae_r": 0.31,
           "by_direction": {"BUY": {"trades": 7, "win_rate": 57.1, "avg_r": 0.5},
                            "SELL": {"trades": 5, "win_rate": 60.0, "avg_r": 0.3}}}
    return {"params": {"symbol": "XAUUSD", "tf": "H1", "code": "ALL", "days": 90,
                       "title": "XAUUSD", "bars": 2200, "bias_tf": "H4"},
            "per_strategy": {"TREND": dict(agg, strategy="TREND")},
            "aggregate": agg}


def test_backtest_card_renders_luxury_png():
    png = report_cards.render_backtest_card(_canned_suite()["params"],
                                            _canned_suite())
    assert png and png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 15000


def test_backtest_card_zero_trades_is_honest_not_fabricated():
    suite = _canned_suite()
    suite["aggregate"] = dict(suite["aggregate"], trades=0)
    suite["per_strategy"] = {"TREND": dict(suite["per_strategy"]["TREND"], trades=0)}
    with pytest.raises(RuntimeError):
        report_cards.render_backtest_card(suite["params"], suite)


def test_paper_card_renders_luxury_png():
    png = report_cards.render_paper_card(
        {"symbol": "ALL", "tf": "H1", "days": 7, "active": True},
        paper.paper_stats(7, "ALL", "ALL"))
    assert png and png[:8] == b"\x89PNG\r\n\x1a\n"


# ③ the watched paper — exact math from the real signals table --------------------
_SEQ = iter(range(1, 10_000))


def _seed_signal(status, source="AUTO", strategy="TREND", days_old=None, **kw):
    ts = datetime.now(timezone.utc) - timedelta(days=days_old or 0) \
        + timedelta(microseconds=next(_SEQ) * 1000)
    created = ts.strftime("%Y-%m-%d %H:%M:%S.%f")
    row = {"symbol": kw.get("symbol", "XAUUSD"), "direction": kw.get("direction", "BUY"),
           "timeframe": kw.get("tf", "H1"), "entry": 100.0, "stop": 99.0,
           "tp1": 101.0, "tp2": 102.0, "tp3": 103.0, "targets": "", "rr": 3.0,
           "score": 80, "strategy": strategy, "reason": "", "status": status,
           "source": source, "created_by": None,
           "created_at": created,
           "filled_at": ""}
    row.update({k: v for k, v in kw.items() if k in ("entry", "stop", "tp1", "tp2", "tp3",
                                                     "direction", "tf")})
    with db.conn() as c:
        c.execute("""INSERT INTO signals(symbol,direction,timeframe,entry,stop,tp1,tp2,tp3,
                     targets,rr,score,strategy,reason,status,source,created_by,created_at,filled_at)
                     VALUES(:symbol,:direction,:timeframe,:entry,:stop,:tp1,:tp2,:tp3,
                     :targets,:rr,:score,:strategy,:reason,:status,:source,:created_by,:created_at,:filled_at)""",
                  row)


def test_paper_stats_exact_royal_math():
    _seed_signal("SL_HIT")
    _seed_signal("TP3_HIT")
    _seed_signal("TP2_HIT")
    _seed_signal("RUNNING")
    _seed_signal("TP3_HIT", source="MANUAL")          # never counted
    st = paper.paper_stats(7, "ALL", "ALL")
    assert st["total"] == 4
    assert st["sl_pct"] == 25.0 and st["tp3_pct"] == 25.0 and st["open_n"] == 1
    # R: -1 + (1+2+3)/3 + (1+2)/3 + 0(open) = -1 + 2 + 1 = 2.0
    assert st["total_r"] == 2.0 and st["avg_r"] == 0.5
    assert st["by_strategy"]["TREND"]["trades"] == 4


def test_paper_mode_duration_and_filters():
    paper.paper_on(14)
    st = paper.paper_state()
    assert st["active"] is True and st["days_left"] in (13, 14)
    paper.set_filters("eurusd", "m15")
    st = paper.paper_state()
    assert st["symbol"] == "EURUSD" and st["tf"] == "M15"
    paper.paper_off()
    assert paper.paper_state()["active"] is False


def test_paper_stats_filters_and_window():
    _seed_signal("TP3_HIT")                                  # XAUUSD H1 fresh
    _seed_signal("TP3_HIT", symbol="EURUSD")                 # EURUSD fresh
    _seed_signal("TP3_HIT", tf="M15")                        # M15 fresh
    _seed_signal("TP3_HIT", days_old=30)                     # OLD — outside window
    st = paper.paper_stats(7, "ALL", "ALL")
    assert st["total"] == 3                            # the 30-day-old one excluded
    assert paper.paper_stats(7, "EURUSD", "ALL")["total"] == 1
    assert paper.paper_stats(7, "ALL", "M15")["total"] == 1
    assert paper.paper_stats(7, "XAUUSD", "ALL")["total"] == 2
    assert paper.paper_stats(40, "ALL", "ALL")["total"] == 4   # wide window sees all


# ④ the UI — royal pages, honest run, real sharing --------------------------------
def _fire(data: str, ctx=None):
    q = MockQuery(data, ADMIN)
    ctx = ctx or MockContext(bot=MockBot())
    upd = type("Update", (), {})()
    upd.callback_query = q
    upd.effective_user = q.from_user
    asyncio.run(dispatcher.buttons(upd, ctx))
    return q, ctx


def _canned_suite():
    agg = {"strategy": "ALL", "trades": 12, "wins": 7, "win_rate": 58.3,
           "tp1_pct": 66.7, "tp2_pct": 50.0, "tp3_pct": 33.3, "sl_pct": 25.0,
           "be_pct": 8.3, "open_n": 0, "avg_r": 0.42, "total_r": 5.0,
           "pf": 1.6, "max_consec_losses": 3, "avg_mae_r": 0.31,
           "by_direction": {"BUY": {"trades": 7, "win_rate": 57.1, "avg_r": 0.5},
                            "SELL": {"trades": 5, "win_rate": 60.0, "avg_r": 0.3}}}
    return {"params": {"symbol": "XAUUSD", "tf": "H1", "code": "ALL", "days": 90,
                       "title": "XAUUSD", "bars": 2200, "bias_tf": "H4"},
            "per_strategy": {"TREND": dict(agg, strategy="TREND")},
            "aggregate": agg}


async def _scenario(data: str, suite=None, card_png=None, fail=None):
    """Fire a button AND drain its detached royal job on the SAME loop — the
    exact production shape (spawn → await), so the valve contract is provable."""
    q = MockQuery(data, ADMIN)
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

    patches = [patch.object(admin_royal_reports, "_spawn_bt_job", capturing)]
    if suite is not None:
        patches.append(patch("fysb.services.backtest.run_backtest_suite_offloaded",
                             return_value=suite))
    if fail is not None:
        patches.append(patch("fysb.services.backtest.run_backtest_suite_offloaded",
                             side_effect=fail))
    if card_png is not None:
        patches.append(patch("fysb.ui.report_cards.render_backtest_card",
                             return_value=card_png))
    try:
        for pm in patches:
            pm.start()
        await dispatcher.buttons(upd, ctx)
        for t in tasks:
            await t
    finally:
        for pm in patches:
            pm.stop()
    return q, ctx


def _datas(mk) -> list[str]:
    """v8.27.0 — admin pages deliver reply keyboards: callback_data lives in
    the conversion's page map (inline shapes read directly)."""
    if getattr(mk, "inline_keyboard", None):
        return [b.callback_data for row in mk.inline_keyboard for b in row]
    from fysb.handlers import bottom_kb
    return list(bottom_kb.last_page_map.values())


def _labels(mk) -> list[str]:
    rows = (getattr(mk, "inline_keyboard", None)
            or getattr(mk, "keyboard", None) or [])
    return [b.text for row in rows for b in row]

def test_backtest_page_royal_and_exact_routes():
    q, ctx = _fire("a:rbt")
    page = page_for(q, ctx)
    assert "الباك-تست الحقيقي" in page and "لا اختلاق" in page
    mk = page_markup_for(q, ctx)
    datas = _datas(mk)
    for act in ("a:rbtrun", "a:rbtsched", "a:paper"):
        assert any(d.startswith(act) for d in datas), act
    labels = _labels(mk)
    assert any("شغّل الباك-تست الآن" in l for l in labels)


def test_bt_run_instant_ack_then_png_delivery():
    """THE VALVE CONTRACT: the route answers instantly (waiting page) and the
    heavy job runs detached — the finished card is delivered to the owner chat
    with share buttons."""
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 20000
    q, ctx = asyncio.run(_scenario("a:rbtrun:XAUUSD:H1:ALL:90",
                                   suite=_canned_suite(), card_png=png))
    # the waiting page is what the PRESS delivered (fast, before any work)
    page = page_for(q, ctx)
    assert "جارٍ التنفيذ" in page and "ستصل البطاقة الفاخرة هنا" in page
    # the detached job delivered the card + the follow-up with share buttons
    assert any(str(p["chat_id"]) == str(ADMIN) for p in ctx.bot.photos)
    follow = [m for m in ctx.bot.sent
              if str(m.get("chat_id")) == str(ADMIN) and "اكتمل الباك-تست" in str(m.get("text", ""))]
    assert follow, "the completion follow-up with share buttons must arrive"
    mk = follow[-1].get("reply_markup")
    datas = _datas(mk)
    assert "a:rbtshare:ch:XAUUSD:H1:ALL:90" in datas
    assert "a:rbtshare:all:XAUUSD:H1:ALL:90" in datas
    assert db.get_setting("bt_last_sym") == "XAUUSD"
    assert db.get_setting("bt_last_days") == "90"


def test_bt_run_failure_is_honest_zero_fabrication():
    q, ctx = asyncio.run(_scenario("a:rbtrun:XAUUSD:H1:ALL:90",
                                   fail=RuntimeError("yahoo unreachable")))
    assert ctx.bot.photos == []                        # no fake image, ever
    honest = [m for m in ctx.bot.sent
              if "فشل صادق" in str(m.get("text", "")) and "yahoo unreachable" in str(m.get("text", ""))]
    assert honest, "the honest failure must reach the owner chat"


def test_bt_share_to_channels_reaches_enabled_channels():
    with db.conn() as c:
        c.execute("INSERT INTO broadcast_channels(chat_id,title,enabled,created_at,updated_at) "
                  "VALUES('-100777','Royal',1,'2026-01-01','2026-01-01')")
    ctx = MockContext(bot=MockBot())
    ctx.user_data["bt_last"] = {"params": _canned_suite()["params"],
                                "png": b"\x89PNG\r\n\x1a\n" + b"x" * 100, "text": "t"}
    q, ctx2 = _fire("a:rbtshare:ch:XAUUSD:H1:ALL:90", ctx)
    chats = [str(p["chat_id"]) for p in ctx2.bot.photos]
    assert "-100777" in chats
    page = page_for(q, ctx2)
    assert "تم الإرسال (ch)" in page


def test_bt_share_without_cache_spawns_the_royal_job():
    """No cache ⇒ the share press NEVER blocks: instant ack + detached job
    delivering straight to the target."""
    png = b"\x89PNG\r\n\x1a\n" + b"9" * 15000
    with db.conn() as c:
        c.execute("INSERT INTO broadcast_channels(chat_id,title,enabled,created_at,updated_at) "
                  "VALUES('-100999','Royal',1,'2026-01-01','2026-01-01')")
    q, ctx = asyncio.run(_scenario("a:rbtshare:ch:XAUUSD:H1:ALL:90",
                                   suite=_canned_suite(), card_png=png))
    assert "-100999" in [str(p["chat_id"]) for p in ctx.bot.photos]
    assert "جارٍ التنفيذ" in page_for(q, ctx)          # the instant share ack


def test_paper_ui_toggle_report_and_schedule():
    q, ctx = _fire("a:papero:14")
    assert db.get_setting("paper_enabled") == "1"
    assert "14 يوم" in page_for(q, ctx)
    with patch("fysb.ui.report_cards.render_paper_card",
               return_value=b"\x89PNG\r\n\x1a\n" + b"0" * 12000):
        q2, ctx2 = _fire("a:paperrep:7")
    assert any(str(p["chat_id"]) == str(ADMIN) for p in ctx2.bot.photos)
    assert "الورقي المراقب" in page_for(q2, ctx2)
    _fire("a:pstoggle")
    assert db.get_setting("paper_sched_enabled") == "1"
    _fire("a:psp:weekly")
    assert db.get_setting("paper_sched_period") == "weekly"
    _fire("a:paperox")
    assert db.get_setting("paper_enabled") == "0"


def test_bt_schedule_toggles():
    _fire("a:rbtsp:monthly")
    assert db.get_setting("bt_sched_period") == "monthly"
    _fire("a:rbtst:all")
    assert db.get_setting("bt_sched_target") == "all"
    _fire("a:rbtsw:180")
    assert db.get_setting("bt_sched_days") == "180"
    _fire("a:rbtschedtoggle")
    assert db.get_setting("bt_sched_enabled") == "1"


# ⑤ the automatic royal reports tick ------------------------------------------------
class _App:
    def __init__(self):
        self.bot = MockBot()


async def _tick_scenario(app):
    """Run the tick AND drain its detached scheduled jobs on the SAME loop —
    the exact production shape (spawn → await)."""
    tasks = []
    real = background._sched_job

    def capturing(bot, family, per, target):
        t = asyncio.get_running_loop().create_task(real(bot, family, per, target))
        tasks.append(t)
        return t

    pm = patch.object(background, "_spawn_sched_job", capturing)
    pm.start()
    try:
        await background._royal_reports_tick(app)
        for t in tasks:
            await t
    finally:
        pm.stop()


def test_scheduler_delivers_backtest_once_per_period():
    db.set_setting("bt_sched_enabled", "1")
    db.set_setting("bt_sched_period", "daily")
    db.set_setting("bt_sched_target", "me")
    db.set_setting("bt_last_sym", "XAUUSD")
    db.set_setting("bt_last_tf", "H1")
    db.set_setting("bt_last_code", "ALL")
    db.set_setting("bt_sched_days", "90")
    app = _App()

    async def run():
        with patch("fysb.services.backtest.run_backtest_suite_offloaded", return_value=_canned_suite()), \
             patch("fysb.ui.report_cards.render_backtest_card",
                   return_value=b"\x89PNG\r\n\x1a\n" + b"0" * 18000):
            await _tick_scenario(app)
            assert app.bot.photos and str(app.bot.photos[0]["chat_id"]) == str(ADMIN)
            n = len(app.bot.photos)
            await _tick_scenario(app)                    # same period → silent
            assert len(app.bot.photos) == n
    asyncio.run(run())
    assert db.get_setting("bt_sched_last")                # launch-stamped honestly


def test_scheduler_paper_report_and_channel_target():
    db.set_setting("paper_sched_enabled", "1")
    db.set_setting("paper_sched_period", "daily")
    db.set_setting("paper_sched_target", "ch")
    with db.conn() as c:
        c.execute("INSERT INTO broadcast_channels(chat_id,title,enabled,created_at,updated_at) "
                  "VALUES('-100888','R',1,'2026-01-01','2026-01-01')")
    app = _App()

    async def run():
        with patch("fysb.ui.report_cards.render_paper_card",
                   return_value=b"\x89PNG\r\n\x1a\n" + b"0" * 12000):
            await _tick_scenario(app)
    asyncio.run(run())
    chats = [str(p["chat_id"]) for p in app.bot.photos]
    assert "-100888" in chats
    assert db.get_setting("paper_sched_last")


def test_scheduler_failure_never_fabricates_and_never_dies():
    db.set_setting("bt_sched_enabled", "1")
    db.set_setting("bt_sched_period", "daily")
    app = _App()

    async def run():
        with patch("fysb.services.backtest.run_backtest_suite_offloaded",
                   side_effect=RuntimeError("offline")):
            await _tick_scenario(app)                     # swallowed + logged
    asyncio.run(run())
    assert app.bot.photos == []
    assert db.get_setting("bt_sched_last", "") != ""      # stamped at launch (once per period)


def test_legacy_btrun_route_never_blocks_the_valve():
    """The OWNER's log showed the legacy a:btrun timing out — its route must
    ack instantly and deliver detached, engine untouched."""
    import sys as _sys
    fake = _sys.modules.setdefault("fysb.engines.backtest", type(_sys)("fysb.engines.backtest"))
    fake.run_backtest = lambda *a, **k: (_ for _ in ()).throw(AssertionError("must run detached"))
    fake.format_report = lambda rep: "🧪 legacy report"
    from fysb.handlers import admin_trading
    real = admin_trading._legacy_bt_job

    async def scenario():
        q = MockQuery("a:btrun:BTCUSD:M15", ADMIN)
        ctx = MockContext(bot=MockBot())
        upd = type("Update", (), {})()
        upd.callback_query = q
        upd.effective_user = q.from_user
        tasks = []

        async def capturing(bot, uid, sym, tf, sc_mode, strats, min_sc):
            # the route create_task()s us — so we must be a COROUTINE function
            t = asyncio.get_running_loop().create_task(
                real(bot, uid, sym, tf, sc_mode, strats, min_sc))
            tasks.append(t)
            return t

        with patch.object(admin_trading, "_legacy_bt_job", capturing), \
             patch("fysb.engines.backtest.run_backtest",
                   side_effect=lambda *a, **k: type("R", (), {"filled_trades": 3, "net_r": 1.5})()):
            await dispatcher.buttons(upd, ctx)
            page = page_for(q, ctx)
            assert "جارٍ تشغيل الاختبار التاريخي" in page      # instant ack
            for t in tasks:
                await t
        return q, ctx

    q, ctx = asyncio.run(scenario())
    delivered = [m for m in ctx.bot.sent
                 if str(m.get("chat_id")) == str(ADMIN) and "legacy report" in str(m.get("text", ""))]
    assert delivered, "the detached legacy report must reach the owner chat"


def test_trading_hub_carries_royal_reports():
    """The compact-4-row admin home contract holds; the royal reports live in
    the Trading & Engine hub where they belong."""
    from fysb.ui import keyboards as kb
    hub = kb.admin_hub_trading()
    datas = _datas(hub)
    assert "a:rbt" in datas and "a:paper" in datas
    home = kb.admin_menu()
    home_datas = _datas(home)
    assert "a:rbt" not in home_datas and "a:paper" not in home_datas
