"""v8.26.0 acceptance — «اللوحة الملكية السفلية» + إصلاحات التدقيق A1-A6 + قتل فيض الشارتات.

Owner decrees executed on explicit order:
  * option ب — the LUXURY COLORED BOTTOM keyboard (Bot API 9.4 KeyboardButton
    style — real native colors, verified on PTB 22.8): 8 section buttons
    mirroring the inline admin menu + the WebApp opener row, is_persistent,
    admin-scope ONLY. The section keys route through the EXACT same handlers
    as the inline twins (parallel text router — zero logic duplication), and
    the old /admin //menu commands keep working as the rollback path;
  * A1 «مسح إغلاق الشمعة» — the closed-candle bucket cache in market_data +
    the due-scheduler in the engine loop (a pair scans when ITS candle
    closes; M1/M5 ride only the admin fast-market list; H1/M15/M30 priority;
    a per-cycle provider cap; an ERROR keeps the pair honestly due);
  * A2 — one market, one story: the cross-timeframe emission cooldown;
  * A3 — the honest one-time migration: the STORED legacy M15,H1 upgrades to
    ALL once; an explicit M15,H1 afterwards is sacred (no more hijack);
  * A4 — the alerts cursor holds during the Mecca quiet window (01-08) when
    honours are pending, then delivers with the REAL occurrence time;
  * A5 — the alert card body clamps above the luxury footer;
  * A6 — the unified style law: SCALP=M1/M5 · INTRADAY=M15/M30/H1/H4 ·
    SWING=D1/W1 (H1 is «يومي» in both the manual and the AUTO flows);
  * the chart flood killer — the periodic chart re-sends only on a real
    change (new closed candle of the signal's TF / status/proof flip /
    ≥15-pip drift), and a schedule-mode chart-only channel rides at most
    once per 10 minutes.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401

from fysb import config, db
from fysb.engines import market_data
from fysb.handlers import background, bottom_kb, dispatcher, inputs
from fysb.services import chart_channels, market_clock
from fysb.ui import alert_cards, keyboards as kb

try:
    from telegram import KeyboardButton, ReplyKeyboardMarkup
    _PTB = True
except Exception:                                     # pragma: no cover
    _PTB = False

ADMIN = 990101


def Z(*a) -> datetime:
    return datetime(*a, tzinfo=timezone.utc)


class DBTestCase(unittest.TestCase):
    """The house convention: a hermetic temp DB per test + the admin patched."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db = config.DB_FILE
        self._old_admin = config.ADMIN_ID
        config.DB_FILE = os.path.join(self._tmp.name, "v8250.db")
        config.ADMIN_ID = ADMIN
        db.init_db()
        background.reset_scan_state_for_tests()
        market_data._CANDLES_CACHE.clear()

    def tearDown(self):
        config.DB_FILE = self._old_db
        config.ADMIN_ID = self._old_admin
        background.reset_scan_state_for_tests()
        market_data._CANDLES_CACHE.clear()


def _seed_admin() -> None:
    with db.conn() as c:
        c.execute("INSERT OR IGNORE INTO users(user_id, username, full_name, joined_at, "
                  "is_blocked, notifications) VALUES(?,?,?,?,'0','1')",
                  (ADMIN, "owner", "The Owner", config.now()))


def _run(coro):
    return asyncio.run(coro)


def _seed_users_user(uid: int) -> None:
    with db.conn() as c:
        c.execute("INSERT OR IGNORE INTO users(user_id, username, full_name, joined_at, "
                  "is_blocked, notifications) VALUES(?,?,?,?,'0','1')",
                  (uid, f"u{uid}", f"User {uid}", config.now()))


def _common_start(upd, ctx):
    from fysb.handlers import common as _common
    return _common.start(upd, ctx)


@unittest.skipUnless(_PTB, "telegram unavailable")
class TestBottomKeyboard(DBTestCase):
    """The luxury colored bottom keyboard — option ب."""

    def test_01_keyboard_shape_and_colors(self):
        m = bottom_kb.admin_reply_keyboard()
        self.assertIsNotNone(m)
        flat = [b for row in m.keyboard for b in row]
        self.assertEqual(len(flat), 8)               # the 8 sections (no webapp row unless ready)
        texts = [b.text for b in flat]
        self.assertEqual(len(set(texts)), 8)         # unique router keys
        for b in flat:
            self.assertIn(b.text, bottom_kb.SECTION_TEXTS)
            self.assertIn(getattr(b, "style", None), kb.VALID_STYLES)   # REAL native colors
        self.assertTrue(m.is_persistent)
        self.assertTrue(m.resize_keyboard)
        danger = [b for row in m.keyboard for b in row if getattr(b, "style", "") == "danger"]
        self.assertEqual(len(danger), 1)
        self.assertEqual(danger[0].text, "🛡 النظام والأمان")

    def test_02_webapp_row_when_ready(self):
        if not config.webapp_ready():
            self.skipTest("webapp panel not configured in test env")
        m = bottom_kb.admin_reply_keyboard()
        flat = [b for row in m.keyboard for b in row]
        self.assertEqual(len(flat), 9)
        wa = [b for b in flat if getattr(b, "web_app", None) is not None]
        self.assertEqual(len(wa), 1)
        self.assertIn("فتح لوحة الإدارة", wa[0].text)

    def test_03_router_rides_dispatcher_buttons(self):
        """v8.27.0 — the panel keys carry the EXACT inline callback_data and
        dispatch through the SAME dispatcher.buttons pipeline (receipt + armor
        + feedback + budget) — zero special-casing."""
        _seed_admin()
        seen = {}

        async def fake_stats(q, uid, context, bot):
            seen["uid"] = uid
            seen["data"] = q.data

        async def fake_reply(text, markup=None, **kw):
            return SimpleNamespace(message_id=55)

        msg = SimpleNamespace(text="📊 لوحة المعلومات", reply_text=fake_reply,
                              chat=SimpleNamespace(id=ADMIN))
        upd = SimpleNamespace(effective_user=SimpleNamespace(id=ADMIN), effective_message=msg)
        ctx = SimpleNamespace(bot=SimpleNamespace(), user_data={})
        bottom_kb.reply_markup_from_inline(kb.admin_menu())   # register the admin scope
        with patch.object(config, "ADMIN_ID", ADMIN), \
             patch.object(dispatcher.admin_core, "admin_stats", fake_stats):
            self.assertTrue(_run(bottom_kb.handle_panel_text(upd, ctx)))
        self.assertEqual(seen["uid"], ADMIN)
        self.assertEqual(seen["data"], "a:stats")          # the inline twin's data
        # the section callback_data == the inline admin_menu twins (full parity)
        menu = kb.admin_menu()
        inline_data = {b.callback_data for row in menu.inline_keyboard for b in row
                       if getattr(b, "callback_data", None)}
        for _, data, _s in bottom_kb.SECTIONS:
            self.assertIn(data, inline_data)

    def test_03b_converted_page_key_routes_identically(self):
        """A converted hub page's label routes to the SAME callback_data the
        inline button carried — the route map is the bridge."""
        _seed_admin()
        seen = {}

        async def fake_reply(text, markup=None, **kw):
            return SimpleNamespace(message_id=55)

        hub = kb.admin_hub_trading()
        conv = bottom_kb.reply_markup_from_inline(hub)
        self.assertIsNotNone(conv)
        # every inline callback_data is registered
        for row in hub.inline_keyboard:
            for b in row:
                if getattr(b, "callback_data", None):
                    self.assertEqual(bottom_kb._route_map.get(b.text), b.callback_data)
        # pressing a converted label dispatches with the SAME data
        seen.clear()

        async def fake_render(q, text, markup=None, bot=None, force_new=False):
            seen["data"] = q.data
            return SimpleNamespace(message_id=1)

        target_text = hub.inline_keyboard[2][0].text           # a real hub key
        msg = SimpleNamespace(text=target_text, reply_text=fake_reply,
                              chat=SimpleNamespace(id=ADMIN))
        upd = SimpleNamespace(effective_user=SimpleNamespace(id=ADMIN), effective_message=msg)
        ctx = SimpleNamespace(bot=SimpleNamespace(), user_data={})
        with patch.object(config, "ADMIN_ID", ADMIN), \
             patch.object(dispatcher, "_route_admin", fake_render):
            self.assertTrue(_run(bottom_kb.handle_admin_section_text(upd, ctx)))
        self.assertEqual(seen["data"], bottom_kb._route_map[target_text])

    def test_03c_route_map_survives_restart(self):
        """The persisted map reloads from the DB — the keyboard shown before a
        restart keeps routing after it."""
        _seed_admin()
        # fresh-boot semantics: the map starts empty, the render persists it
        bottom_kb._scope_maps["a"].clear()
        bottom_kb._route_loaded = False
        bottom_kb.reply_markup_from_inline(kb.admin_hub_trading())
        stored = db.get_setting("admin_reply_routes", "")
        self.assertIn("⚡ إشارة الآن", stored)
        bottom_kb._route_map.clear()
        bottom_kb._route_loaded = False
        bottom_kb._load_route_map_sync()
        self.assertEqual(bottom_kb._route_map.get("⚡ إشارة الآن"), "a:signow")

    def test_03d_render_converts_admin_only(self):
        """render's conversion: a:* pages deliver the same-shape reply keyboard;
        a:home delivers the MAIN panel (+ the update row); u:/p: pages convert
        the same way (v8.28.2 — every account rides the bottom keyboard)."""
        from fysb.handlers import common as _common
        hub = kb.admin_hub_trading()
        out = _common._reply_conversion(SimpleNamespace(data="a:hub:trading"), hub)
        self.assertNotIsInstance(out, kb.InlineKeyboardMarkup)
        self.assertTrue(out.is_persistent)
        self.assertEqual([b.text for row in out.keyboard for b in row],
                         [b.text for row in hub.inline_keyboard for b in row])
        home = _common._reply_conversion(SimpleNamespace(data="a:home"),
                                         kb.admin_menu("v9.9.9"))
        self.assertNotIsInstance(home, kb.InlineKeyboardMarkup)
        self.assertTrue(any("التحديث الآن" in b.text for row in home.keyboard for b in row))
        self.assertTrue(any(t in bottom_kb.SECTION_TEXTS for row in home.keyboard for b in row
                            for t in [b.text]))
        user = _common._reply_conversion(SimpleNamespace(data="u:menu"), kb.user_menu())
        self.assertNotIsInstance(user, kb.InlineKeyboardMarkup)   # users convert now
        self.assertTrue(user.is_persistent)

    def test_04_router_boundaries(self):
        _seed_admin()
        async def fake_reply(text, markup=None, **kw):
            return SimpleNamespace(message_id=1)
        # a non-section text is NOT consumed (flows keep working)
        upd = SimpleNamespace(effective_user=SimpleNamespace(id=ADMIN),
                              effective_message=SimpleNamespace(text="hello world", reply_text=fake_reply))
        ctx = SimpleNamespace(bot=SimpleNamespace(), user_data={})
        with patch.object(config, "ADMIN_ID", ADMIN):
            self.assertFalse(_run(bottom_kb.handle_admin_section_text(upd, ctx)))
        # a NON-admin pressing an ADMIN-scope key is never routed
        upd2 = SimpleNamespace(effective_user=SimpleNamespace(id=42),
                               effective_message=SimpleNamespace(text="📊 لوحة المعلومات", reply_text=fake_reply))
        ctx2 = SimpleNamespace(bot=SimpleNamespace(), user_data={})
        with patch.object(config, "ADMIN_ID", ADMIN):
            self.assertFalse(_run(bottom_kb.handle_panel_text(upd2, ctx2)))
        # all 8 keys are recognized + unique
        self.assertEqual(len(bottom_kb.SECTION_TEXTS), 8)
        self.assertEqual(len(set(bottom_kb.SECTION_TEXTS)), 8)
        for t in bottom_kb.SECTION_TEXTS:
            self.assertTrue(bottom_kb.is_section_text(t))
        self.assertFalse(bottom_kb.is_section_text("/admin"))

    def test_05_once_per_version_delivery(self):
        _seed_admin()
        sent: list[dict] = []

        async def send_message(*a, **k):
            sent.append(k)
            return SimpleNamespace(message_id=1)

        bot = SimpleNamespace(send_message=send_message)
        db.set_setting("bottom_kb_version", "")
        with patch.object(config, "VERSION", "9.99.0-test"):
            ok = _run(bottom_kb.ensure_admin_bottom_keyboard(bot, ADMIN))
            self.assertTrue(ok)
            self.assertEqual(len(sent), 1)
            self.assertIn("reply_markup", sent[0])
            ok2 = _run(bottom_kb.ensure_admin_bottom_keyboard(bot, ADMIN))
            self.assertFalse(ok2)                    # same version — silent
            self.assertEqual(len(sent), 1)
            self.assertEqual(db.get_setting("bottom_kb_version", ""), "v9.99.0-test")
        ok3 = _run(bottom_kb.ensure_admin_bottom_keyboard(bot, ADMIN, force=True))
        self.assertTrue(ok3)                         # force re-sends
        db.set_setting("bottom_kb_version", f"v{config.VERSION}")

    def test_06_router_wired_first_in_on_text(self):
        src = open("fysb/handlers/inputs.py", encoding="utf-8").read()
        i_router = src.find("handle_panel_text")
        i_bridge = src.find('if ud.get("bridge_draft") or ud.get("admin_bridge_input")')
        self.assertGreater(i_router, 0)
        self.assertLess(i_router, i_bridge)          # the router runs FIRST

    def _mk_update(self, uid: int, text: str):
        """The official v8210 /start mock shape (user fields + private chat)."""
        from tests.helpers import MockMessage
        upd = type("Update", (), {})()
        upd.effective_user = type("U", (), {"id": uid, "username": "tester",
                                            "full_name": "tester"})()
        msg = MockMessage(chat_id=uid)
        msg.text = text
        upd.effective_message = msg
        upd.effective_chat = type("C", (), {"type": "private"})()
        return upd, msg

    def test_07_start_restores_panel_after_chat_delete(self):
        """The owner's bug: deleting the chat + /start restored the OLD command
        rows (kb.reply_menu(True) from v8.21.0) instead of the luxury panel.
        The law: /start for the ADMIN carries the colored panel EVERY time —
        the restore path is never throttled by the once-per-version gate."""
        _seed_admin()
        from fysb.ui import update_emblem
        with patch.object(config, "ADMIN_ID", ADMIN), \
             patch.object(update_emblem, "latest_remote_release", return_value=None):
            from fysb.handlers import common as _common
            for _ in range(2):                      # twice — restore never throttles
                upd, msg = self._mk_update(ADMIN, "/start")
                ctx = SimpleNamespace(bot=SimpleNamespace(), args=[], user_data={})
                _run(_common.start(upd, ctx))
                self.assertGreaterEqual(len(msg.replies), 1)
                m = msg.replies[0]["markup"]
                self.assertIsNotNone(m)
                btns = [b for row in m.keyboard for b in row]
                texts = [b.text for b in btns]
                self.assertEqual(len(texts), 8)
                self.assertTrue(all(t in bottom_kb.SECTION_TEXTS for t in texts))
                self.assertTrue(all(getattr(b, "style", None) in kb.VALID_STYLES for b in btns))
                self.assertTrue(m.is_persistent)
                self.assertNotIn("/admin", texts)   # the old rows are GONE
                self.assertNotIn("/backup", texts)
                self.assertIn("لوحة الإدارة السفلية", msg.replies[0]["text"])
                # the home CARD also carries the panel now (v8.27.0 — every
                # home delivery restores the bottom keyboard)
                card_markup = msg.replies[-1]["markup"]
                self.assertIsNotNone(card_markup)
                card_texts = [b.text for row in card_markup.keyboard for b in row]
                self.assertTrue(all(t in bottom_kb.SECTION_TEXTS for t in card_texts))

    def test_08_start_user_board_unchanged(self):
        """v8.28.2 — regular users get the COLORED user panel (the all-bottom
        decree covers every account); the old command rows are gone."""
        from fysb.ui import update_emblem
        uid = 990102
        _seed_users_user(uid)
        with patch.object(config, "ADMIN_ID", ADMIN), \
             patch.object(update_emblem, "latest_remote_release", return_value=None):
            upd, msg = self._mk_update(uid, "/start")
            ctx = SimpleNamespace(bot=SimpleNamespace(), args=[], user_data={})
            _run(_common_start(upd, ctx))
        labels = [b.text for row in msg.replies[0]["markup"].keyboard for b in row]
        self.assertIn("⚡ إشارة الآن", labels)
        self.assertNotIn("/menu", labels)
        self.assertTrue(msg.replies[0]["markup"].is_persistent)

    def test_07_admin_home_ships_keyboard(self):
        src = open("fysb/handlers/common.py", encoding="utf-8").read()
        self.assertIn("ensure_admin_bottom_keyboard", src)
        src2 = open("fysb/handlers/dispatcher.py", encoding="utf-8").read()
        self.assertIn("ensure_admin_bottom_keyboard", src2)


class TestA1CandleCloseCache(DBTestCase):
    """A1 — the closed-candle bucket cache: one provider fetch per bucket."""

    def test_10_bucket_cache_serves_window(self):
        calls = {"n": 0}
        payload = {"source": "TEST", "bars": [{"o": 1.0, "h": 2.0, "l": 0.5, "c": 1.5, "t": 0}]}

        def fake(sym, iv, api_key="", outputsize=120, use_cache=True):
            calls["n"] += 1
            return dict(payload)

        with patch.object(market_data, "_fetch_candles_live", fake):
            a = market_data.fetch_candles("XAUUSD", "15min")
            b = market_data.fetch_candles("XAUUSD", "15min")
            market_data.fetch_candles("XAUUSD", "15min")
            self.assertEqual(calls["n"], 1)          # ONE provider call for the whole closed window
            self.assertIsNot(a, b)                   # callers get deep copies (mutation-safe)
            b["bars"][0]["c"] = 999.0
            d = market_data.fetch_candles("XAUUSD", "15min")
            self.assertEqual(d["bars"][0]["c"], 1.5)
            market_data.fetch_candles("XAUUSD", "15min", use_cache=False)
            self.assertEqual(calls["n"], 2)          # the force bypass honours its caller

    def test_11_error_payload_never_cached(self):
        calls = {"n": 0}

        def fake(sym, iv, api_key="", outputsize=120, use_cache=True):
            calls["n"] += 1
            return {"source": "ERROR", "error": "biquote: payload"}

        with patch.object(market_data, "_fetch_candles_live", fake):
            market_data.fetch_candles("XAUUSD", "15min")
            market_data.fetch_candles("XAUUSD", "15min")
            self.assertEqual(calls["n"], 2)          # an honest error retries next call

    def test_12_due_scheduler_candle_close(self):
        background.reset_scan_state_for_tests()
        mkts = [{"symbol": "XAUUSD"}, {"symbol": "EURUSD"}]
        due = background._scan_due_sync(mkts, ["M15", "H1"], [])
        self.assertEqual(len(due), 4)                # fresh boot: every armed pair once
        self.assertEqual([tf for _, tf in due], ["H1", "H1", "M15", "M15"])   # H1 priority
        for sym, tf in due:
            background._scan_mark_done(sym, tf, ok=True)
        self.assertEqual(background._scan_due_sync(mkts, ["M15", "H1"], []), [])
        background.reset_scan_state_for_tests()
        background._scan_mark_done("EURUSD", "H1", ok=False)   # an ERROR is never consumed
        self.assertIn(("EURUSD", "H1"), background._scan_due_sync(mkts, ["H1"], []))

    def test_13_fast_lane_scoped_to_fast_markets(self):
        background.reset_scan_state_for_tests()
        mkts = [{"symbol": "XAUUSD"}, {"symbol": "EURUSD"}, {"symbol": "BTCUSD"}]
        due = background._scan_due_sync(mkts, ["M1", "M5"], ["XAUUSD"])
        self.assertEqual({s for s, _ in due}, {"XAUUSD"})
        due2 = background._scan_due_sync(mkts, ["M1"], ["XAUUSD", "BTCUSD"])
        self.assertEqual({s for s, _ in due2}, {"XAUUSD", "BTCUSD"})

    def test_14_per_cycle_cap(self):
        background.reset_scan_state_for_tests()
        many = [{"symbol": f"S{i:03d}"} for i in range(200)]
        due = background._scan_due_sync(many, ["M15"], [])
        self.assertEqual(len(due), background._SCAN_MAX_PER_CYCLE)


class TestA2CrossTFCooldown(DBTestCase):
    """A2 — one market, one story."""

    def test_20_cooldown_blocks_other_tfs(self):
        background.reset_scan_state_for_tests()
        background._mark_emit("XAUUSD")
        self.assertTrue(background._cross_tf_blocked("XAUUSD", 60))
        self.assertFalse(background._cross_tf_blocked("EURUSD", 60))
        self.assertFalse(background._cross_tf_blocked("XAUUSD", 0))   # 0 = disabled

    def test_21_cooldown_expires(self):
        background.reset_scan_state_for_tests()
        background._mark_emit("XAUUSD")
        background._EMIT_AT["XAUUSD"] -= 61 * 60      # the window has passed
        self.assertFalse(background._cross_tf_blocked("XAUUSD", 60))

    def test_22_engine_loop_uses_cooldown(self):
        src = open("fysb/handlers/background.py", encoding="utf-8").read()
        self.assertIn("_cross_tf_blocked(sym, cooldown_min)", src)
        self.assertIn("emitted_this_cycle", src)


class TestA3Migration(DBTestCase):
    """A3 — the honest one-time migration; explicit values sacred."""

    def test_30_legacy_default_migrates_once(self):
        db.set_setting("engine_scan_timeframes", "M15,H1")
        db.set_setting("scan_tf_migrated_v825", "")
        background._migrate_scan_tfs_one_time()
        self.assertEqual(db.get_setting("engine_scan_timeframes", ""), "ALL")
        self.assertEqual(db.get_setting("scan_tf_migrated_v825", ""), "1")

    def test_31_explicit_value_sacred_after_migration(self):
        db.set_setting("scan_tf_migrated_v825", "1")
        db.set_setting("engine_scan_timeframes", "M15,H1")
        background._migrate_scan_tfs_one_time()
        self.assertEqual(db.get_setting("engine_scan_timeframes", ""), "M15,H1")
        db.set_setting("engine_scan_timeframes", "ALL")

    def test_32_armed_scan_respects_explicit(self):
        db.set_setting("scan_tf_migrated_v825", "1")
        db.set_setting("engine_scan_timeframes", "M15,H1")
        self.assertEqual(background._armed_scan_timeframes(), ["M15", "H1"])
        db.set_setting("engine_scan_timeframes", "ALL")
        self.assertEqual(background._armed_scan_timeframes(),
                         ["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"])


class TestA4QuietDeferral(DBTestCase):
    """A4 — the alerts cursor holds during the Mecca quiet window."""

    def _tick(self, events_fn, quiet: bool, respect: str = "1"):
        captured: dict = {}

        def fake_due(last, now):
            captured["now"] = now
            return events_fn(now)

        async def fake_deliver(app, png, cap):
            return 0

        def fake_card(ev):
            return (None, "cap")

        with patch.object(background, "_in_mecca_quiet", lambda: quiet), \
             patch.object(market_clock, "due_market_events", fake_due), \
             patch.object(alert_cards, "card_for_event", fake_card), \
             patch.object(background, "_alerts_deliver", fake_deliver), \
             patch.object(background, "_alerts_user_ids", lambda: []), \
             patch.object(background, "_alerts_bound_channels", lambda: []), \
             patch.dict(os.environ, {}):
            db.set_setting("alerts_respect_quiet", respect)
            out = _run(background.alerts_tick_once(SimpleNamespace()))
        held_raw = db.get_setting("alerts_last_check", "")
        held = datetime.fromisoformat(held_raw) if held_raw else None
        return out, held, captured.get("now")

    def test_40_quiet_holds_cursor_with_pending(self):
        now_hint = Z(2026, 1, 15, 0, 0, 0)           # 03:00 Mecca (winter) — deep quiet
        def ev_fn(now):
            return [{"code": "TOKYO_open", "event_date": "2026-01-15",
                     "moment_utc": now - timedelta(minutes=5),
                     "ar": "افتتاح طوكيو", "mecca": "03:55"}]
        out, held, real_now = self._tick(ev_fn, quiet=True)
        self.assertEqual(out, [])                    # nothing delivered during quiet
        self.assertIsNotNone(real_now)
        self.assertEqual(held, real_now - timedelta(minutes=5))   # the cursor HOLDS at the pending event

    def test_41_no_pending_advances_cursor(self):
        out, held, real_now = self._tick(lambda now: [], quiet=True)
        self.assertEqual(out, [])
        self.assertEqual(held, real_now)             # quiet without pending advances normally

    def test_42_outside_quiet_delivers(self):
        def ev_fn(now):
            return [{"code": "LON_open", "event_date": "2026-01-15",
                     "moment_utc": now - timedelta(minutes=2),
                     "ar": "افتتاح لندن", "mecca": "10:58"}]
        out, held, real_now = self._tick(ev_fn, quiet=False)
        self.assertEqual(out, ["LON_open"])          # the honour went out
        self.assertEqual(held, real_now)             # the cursor advanced

    def test_43_respect_quiet_toggle_off(self):
        def ev_fn(now):
            return [{"code": "TOKYO_open", "event_date": "2026-01-15",
                     "moment_utc": now - timedelta(minutes=5),
                     "ar": "افتتاح طوكيو", "mecca": "03:55"}]
        out, held, real_now = self._tick(ev_fn, quiet=True, respect="0")
        self.assertEqual(out, ["TOKYO_open"])        # opt-out delivers even in quiet
        self.assertEqual(held, real_now)


class TestA5CardClamp(DBTestCase):
    """A5 — the alert card body never collides with the footer."""

    def test_50_clamp_present(self):
        # v8.26.0: the body clamp now lives in the REBUILT luxury body (the
        # parallel v8.25.0 typography release) — the centered body stops
        # above the panel bottom, which itself sits clear of the footer.
        src = open("fysb/ui/alert_cards.py", encoding="utf-8").read()
        self.assertIn("panel_bot - 8", src)
        self.assertIn("panel_bot = H - 94", src)   # 20px clear of the footer bar
        self.assertIn("foot_y = H - 74", src)


class TestA6UnifiedStyles(DBTestCase):
    """A6 — the unified style law."""

    def test_60_style_tfs_law(self):
        from fysb.handlers.signal_now import STYLE_STAGES, STYLE_TFS
        self.assertEqual(STYLE_TFS["SCALP"], ["M1", "M5"])
        self.assertEqual(STYLE_TFS["INTRADAY"], ["M15", "M30", "H1", "H4"])
        self.assertEqual(STYLE_TFS["SWING"], ["D1", "W1"])
        joined = " ".join(label for _, label in STYLE_STAGES)
        self.assertIn("M1-M5", joined)
        self.assertIn("D1-W1", joined)

    def test_61_theme_agrees_on_h1(self):
        from fysb.theme import style_of_tf
        self.assertEqual(style_of_tf("H1"), "📈 يومي")
        self.assertEqual(style_of_tf("D1"), "🧭 سوينج")


class TestChartFloodKiller(DBTestCase):
    """The scheduled-charts flood — killed mechanically."""

    def test_70_change_gate_in_place(self):
        src = open("fysb/handlers/background.py", encoding="utf-8").read()
        self.assertIn("nothing real changed", src)   # the smart-change gate comment+code
        self.assertIn('_chart_state[sig["id"]]', src)
        self.assertIn("_chart_key(sig, b,", src)

    def test_71_schedule_channel_10min_gap(self):
        now = datetime.now(timezone.utc)
        fresh = {"chat_id": "-100111", "title": "fresh", "markets": "ALL",
                 "send_on_schedule": 1, "send_on_signal": 1,
                 "last_sent": (now - timedelta(minutes=3)).isoformat()}
        stale = {"chat_id": "-100222", "title": "stale", "markets": "ALL",
                 "send_on_schedule": 1, "send_on_signal": 1,
                 "last_sent": (now - timedelta(minutes=31)).isoformat()}
        with patch.object(chart_channels, "list_channels", lambda only_enabled=True: [fresh, stale]):
            sched = chart_channels.matching_channels("XAUUSD", mode="schedule")
            self.assertEqual([c["chat_id"] for c in sched], ["-100222"])
            sig = chart_channels.matching_channels("XAUUSD", mode="signal")   # the gate is schedule-only
            self.assertEqual([c["chat_id"] for c in sig], ["-100111", "-100222"])

    def test_72_cycle_floors_raised(self):
        from fysb.services import ta_cycle
        self.assertGreaterEqual(ta_cycle._CYCLE_MIN_GAP_S, 900.0)
        self.assertGreaterEqual(ta_cycle._ANALYSIS_CHAT_GAP_S, 900.0)


class TestVersionAndSettings(DBTestCase):
    """The release plumbing."""

    def test_80_version_bumped(self):
        self.assertEqual(config.VERSION, "8.28.2")
        html = open("docs/admin/index.html", encoding="utf-8").read()
        self.assertIn("8.28.2", html)

    def test_81_new_settings_defaults(self):
        self.assertEqual(db.get_setting("engine_fast_markets", "?"), "XAUUSD")
        self.assertEqual(db.get_setting("engine_cross_tf_cooldown_min", "?"), "60")
        self.assertEqual(db.get_setting("alerts_respect_quiet", "?"), "1")


if __name__ == "__main__":
    unittest.main()
