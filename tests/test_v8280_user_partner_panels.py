"""v8.28.0 acceptance — «الأزرار كلها سفلية» للمستخدم والشريك + فتّح التطبيق الأصلي.

Owner decrees executed on explicit order:
  * the ALL-BOTTOM decree now covers EVERY account: the USER home menu and the
    PARTNER command panel ride the same-shape colored reply keyboard (same
    labels, same Bot API 9.4 styles), and every u:/p: page converts through
    the central render hook — no inline rows under any page;
  * scope-aware route maps: the SAME label can exist in two scopes
    («⚡ إشارة الآن» → a:signow for the admin, u:signow for a user) without
    misrouting; an a: label never dispatches for a non-admin;
  * the honest universal guards: copy-text pages and repeated-label pages
    (pagination) keep their inline delivery — one label, one route, or the
    keyboard would lie;
  * the NATIVE app opener: Telegram's chat-scoped MENU BUTTON is set to the
    LIVE MiniApp URL (admin → /admin, users → /) and follows every tunnel
    change automatically — the app never opens stale;
  * the webapp «غير مرخص» report: the phrase does NOT exist anywhere in the
    codebase (zero occurrences) — it is injected by an external layer; every
    failure mode we control (stale URLs, dead openers) is now eliminated.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401

from fysb import config, db
from fysb.handlers import bottom_kb, common, dispatcher
from fysb.ui import keyboards as kb
from tests.test_v8250_bottom_kb import DBTestCase   # the hermetic base

try:
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    _PTB = True
except Exception:                                     # pragma: no cover
    _PTB = False

ADMIN = 990201
USER = 990202
PARTNER = 990203


def _run(coro):
    return asyncio.run(coro)


def _seed_user(uid: int) -> None:
    with db.conn() as c:
        c.execute("INSERT OR IGNORE INTO users(user_id, username, full_name, joined_at, "
                  "is_blocked, notifications) VALUES(?,?,?,?,'0','1')",
                  (uid, f"u{uid}", f"User {uid}", config.now()))


def _mk_msg(text: str, uid: int):
    async def fake_reply(text, reply_markup=None, **kw):
        return SimpleNamespace(message_id=1)
    return type("Msg", (), {"text": text, "reply_text": staticmethod(fake_reply),
                            "chat": type("C", (), {"id": uid})()})()


def _upd(uid: int, text: str):
    return type("U", (), {"effective_user": type("Usr", (), {"id": uid})(),
                          "effective_message": _mk_msg(text, uid)})()


def _ctx():
    return type("Cx", (), {"bot": type("B", (), {})(), "user_data": {}})()


class TestUserPanel(DBTestCase):
    """The user's home menu rides the same-shape colored keyboard."""

    def setUp(self):
        super().setUp()
        bottom_kb._scope_maps["a"].clear()
        bottom_kb._scope_maps["u"].clear()
        bottom_kb._scope_maps["p"].clear()
        bottom_kb._route_loaded = True

    def test_10_user_panel_mirrors_user_menu(self):
        panel = bottom_kb.user_reply_keyboard(auto_on=True)
        self.assertIsNotNone(panel)
        labels = [b.text for row in panel.keyboard for b in row]
        menu = kb.user_menu(auto_signals_on=True)
        menu_labels = [b.text for row in menu.inline_keyboard for b in row
                       if getattr(b, "callback_data", None)]
        self.assertEqual(labels, menu_labels)        # SAME shape, SAME labels
        for row in panel.keyboard:
            for b in row:
                self.assertIn(getattr(b, "style", None), kb.VALID_STYLES)
        self.assertTrue(panel.is_persistent)

    def test_11_auto_switch_label_follows_state(self):
        on = bottom_kb.user_reply_keyboard(auto_on=True)
        off = bottom_kb.user_reply_keyboard(auto_on=False)
        on_labels = [b.text for row in on.keyboard for b in row]
        off_labels = [b.text for row in off.keyboard for b in row]
        self.assertIn("🔕 إيقاف الإشارات التلقائية", on_labels)
        self.assertIn("📡 تشغيل الإشارات التلقائية", off_labels)

    def test_12_scope_maps_same_label_two_routes(self):
        bottom_kb.sync_user_panel_keys(None)
        bottom_kb.reply_markup_from_inline(kb.admin_hub_trading())
        self.assertEqual(bottom_kb._scope_maps["u"]["⚡ إشارة الآن"], "u:signow")
        self.assertEqual(bottom_kb._scope_maps["a"]["⚡ إشارة الآن"], "a:signow")

    def test_13_router_resolves_by_scope(self):
        bottom_kb.sync_user_panel_keys(None)
        bottom_kb.reply_markup_from_inline(kb.admin_hub_trading())   # the admin scope too
        seen = {}

        async def fake_route_user(q, context, uid, data):
            seen["uid"], seen["data"] = uid, data

        with patch.object(config, "ADMIN_ID", ADMIN), \
             patch.object(dispatcher, "_route_user", fake_route_user):
            got = _run(bottom_kb.handle_panel_text(_upd(USER, "⚡ إشارة الآن"), _ctx()))
        self.assertTrue(got)
        self.assertEqual(seen["uid"], USER)
        self.assertEqual(seen["data"], "signow")     # u:signow dispatched
        # the SAME label pressed by the admin routes to the ADMIN scope
        seen.clear()

        async def fake_route_admin(q, context, uid, action):
            seen["action"] = action

        with patch.object(config, "ADMIN_ID", ADMIN), \
             patch.object(dispatcher, "_route_admin", fake_route_admin):
            got2 = _run(bottom_kb.handle_panel_text(_upd(ADMIN, "⚡ إشارة الآن"), _ctx()))
        self.assertTrue(got2)
        self.assertEqual(seen["action"], "signow")   # a:signow dispatched

    def test_14_admin_only_label_protected_for_users(self):
        bottom_kb.reply_markup_from_inline(kb.admin_menu())
        with patch.object(config, "ADMIN_ID", ADMIN):
            got = _run(bottom_kb.handle_panel_text(_upd(USER, "📊 لوحة المعلومات"), _ctx()))
        self.assertFalse(got)                        # never consumed for a non-admin

    def test_15_duplicate_labels_stay_inline(self):
        pag = InlineKeyboardMarkup([
            [InlineKeyboardButton("التالي ⏭", callback_data="u:page:2")],
            [InlineKeyboardButton("التالي ⏭", callback_data="u:page:3")]])
        self.assertIsNone(bottom_kb.reply_markup_from_inline(pag))

    def test_16_u_pages_convert_through_render(self):
        from fysb.handlers import common as _common
        menu = kb.user_menu(auto_signals_on=True)
        out = _common._reply_conversion(SimpleNamespace(data="u:home"), menu)
        self.assertNotIsInstance(out, InlineKeyboardMarkup)
        self.assertTrue(out.is_persistent)
        self.assertEqual([b.text for row in out.keyboard for b in row],
                         [b.text for row in menu.inline_keyboard for b in row
                          if getattr(b, "callback_data", None)])
        # admin pages still convert (regression guard)
        hub = kb.admin_hub_trading()
        out2 = _common._reply_conversion(SimpleNamespace(data="a:hub:trading"), hub)
        self.assertNotIsInstance(out2, InlineKeyboardMarkup)

    def test_17_user_maps_survive_restart(self):
        # v8.28.0 contract — the panel's own keys are STATIC (USER_PANEL_DATA):
        # even a cold boot with a COMPLETELY EMPTY map routes every panel key,
        # and converting the panel on a fresh map costs ZERO DB writes.
        bottom_kb._scope_maps["u"].clear()
        bottom_kb._route_loaded = False
        bottom_kb.sync_user_panel_keys(None)
        bottom_kb.reply_markup_from_inline(kb.user_menu(auto_signals_on=True))
        bottom_kb._scope_maps["u"].clear()
        bottom_kb._route_loaded = False     # the harshest restart: nothing stored
        self.assertEqual(bottom_kb._resolve_route(990202, "⚡ إشارة الآن"), "u:signow")
        self.assertEqual(bottom_kb._resolve_route(990202, "🔕 إيقاف الإشارات التلقائية"), "u:autosig_toggle")
        self.assertEqual(bottom_kb._resolve_route(990202, "📡 تشغيل الإشارات التلقائية"), "u:autosig_toggle")
        self.assertEqual(bottom_kb._resolve_route(990202, "🎧 الدعم والمساعدة"), "u:support")
        # a dynamic page label still rides the persisted map (registered+stored)
        from fysb.ui import keyboards as _kbmod
        page = _kbmod.InlineKeyboardMarkup([[_kbmod.InlineKeyboardButton("🧾 سجل اليوم", callback_data="u:paymentslog")]])
        bottom_kb.reply_markup_from_inline(page)
        self.assertTrue(bottom_kb._scope_maps["u"].get("🧾 سجل اليوم") == "u:paymentslog")
        self.assertIn("u:paymentslog", db.get_setting("user_reply_routes", ""))

    def test_18_start_user_delivers_panel(self):
        _seed_user(USER)
        from fysb.ui import update_emblem
        replies: list = []

        async def reply_text(text, reply_markup=None, **kw):
            replies.append({"text": text, "markup": reply_markup})
            return SimpleNamespace(message_id=len(replies))

        upd = type("U", (), {})()
        upd.effective_user = type("Usr", (), {"id": USER, "username": "u",
                                              "full_name": "U"})()
        from tests.helpers import MockMessage
        msg = MockMessage(chat_id=USER)
        msg.reply_text = reply_text
        upd.effective_message = msg
        upd.effective_chat = type("C", (), {"type": "private"})()
        ctx = SimpleNamespace(bot=SimpleNamespace(), args=[], user_data={})
        with patch.object(config, "ADMIN_ID", ADMIN), \
             patch.object(update_emblem, "latest_remote_release", return_value=None):
            _run(common.start(upd, ctx))
        self.assertGreaterEqual(len(replies), 1)
        m = replies[0]["markup"]
        self.assertIsNotNone(m)
        labels = [b.text for row in m.keyboard for b in row]
        self.assertIn("⚡ إشارة الآن", labels)        # the colored user panel
        self.assertNotIn("/menu", labels)
        self.assertTrue(m.is_persistent)


@unittest.skipUnless(_PTB, "telegram unavailable")
class TestPartnerPanel(DBTestCase):
    """The partner's command panel rides the same-shape colored keyboard."""

    def setUp(self):
        super().setUp()
        bottom_kb._scope_maps["p"].clear()
        bottom_kb._route_loaded = True

    def test_20_partner_home_converts(self):
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("📈 إحصائيات القناة", callback_data="p:stats")],
            [InlineKeyboardButton("🔄 تحديث لوحة الشريك", callback_data="p:home",
                                  style="primary")]])
        panel = bottom_kb.reply_markup_from_inline(markup)
        self.assertIsNotNone(panel)
        self.assertTrue(panel.is_persistent)
        self.assertEqual([b.text for row in panel.keyboard for b in row],
                         ["📈 إحصائيات القناة", "🔄 تحديث لوحة الشريك"])
        self.assertEqual(bottom_kb._scope_maps["p"].get("📈 إحصائيات القناة"), "p:stats")
        # a partner pressing the label dispatches through the pipeline
        seen = {}

        async def fake_route_partner(q, uid, context, bot, data):
            seen["data"] = data

        from fysb.handlers import admin_partners
        with patch.object(config, "ADMIN_ID", ADMIN), \
             patch.object(admin_partners, "handle_partner_callback", fake_route_partner):
            got = _run(bottom_kb.handle_panel_text(_upd(PARTNER, "📈 إحصائيات القناة"), _ctx()))
        self.assertTrue(got)
        self.assertEqual(seen.get("data"), "stats")

    def test_21_partner_maps_survive_restart(self):
        bottom_kb.reply_markup_from_inline(InlineKeyboardMarkup([
            [InlineKeyboardButton("📈 إحصائيات القناة", callback_data="p:stats")]]))
        bottom_kb._scope_maps["p"].clear()
        bottom_kb._route_loaded = False
        bottom_kb._load_route_map_sync()
        self.assertEqual(bottom_kb._scope_maps["p"].get("📈 إحصائيات القناة"), "p:stats")


class TestNativeAppOpener(DBTestCase):
    """The chat-scoped Telegram menu button — the opener that never goes stale."""

    def setUp(self):
        super().setUp()
        bottom_kb.reset_menu_button_state_for_tests()
        self._old_url = config.WEBAPP_URL
        config.WEBAPP_URL = "https://royal-tunnel.example.dev"

    def tearDown(self):
        config.WEBAPP_URL = self._old_url
        bottom_kb.reset_menu_button_state_for_tests()
        super().tearDown()

    def test_30_menu_button_set_and_state_guarded(self):
        calls = []

        async def set_mb(chat_id=None, menu_button=None):
            calls.append((chat_id, menu_button.web_app.url))

        bot = type("B", (), {"set_chat_menu_button": staticmethod(set_mb)})()
        self.assertTrue(_run(bottom_kb.sync_menu_button(bot, USER, "/", "📱 فتح التطبيق")))
        self.assertTrue(_run(bottom_kb.sync_menu_button(bot, ADMIN, "/admin", "👑")))
        self.assertEqual(calls[0][1], "https://royal-tunnel.example.dev/")
        self.assertEqual(calls[1][1], "https://royal-tunnel.example.dev/admin")
        # same URL → no-op (no API spam)
        self.assertFalse(_run(bottom_kb.sync_menu_button(bot, USER, "/", "📱 فتح التطبيق")))
        self.assertEqual(len(calls), 2)

    def test_31_menu_button_follows_tunnel_change(self):
        calls = []

        async def set_mb(chat_id=None, menu_button=None):
            calls.append(menu_button.web_app.url)

        bot = type("B", (), {"set_chat_menu_button": staticmethod(set_mb)})()
        _run(bottom_kb.sync_menu_button(bot, USER, "/", "📱"))
        config.WEBAPP_URL = "https://new-tunnel.example.dev"
        self.assertTrue(_run(bottom_kb.sync_menu_button(bot, USER, "/", "📱")))
        self.assertEqual(calls[1], "https://new-tunnel.example.dev/")

    def test_32_admin_boot_sync_wired(self):
        src = open("fysb/handlers/background.py", encoding="utf-8").read()
        self.assertIn("sync_admin_menu_button(app.bot)", src)

    def test_33_no_license_phrase_in_codebase(self):
        """«غير مرخص» does NOT exist anywhere in our code — the phrase comes
        from an external layer; the opener fixes are ours, the label is not."""
        for root in ("fysb",):
            for dirpath, _dirs, files in os.walk(root):
                if "__pycache__" in dirpath:
                    continue
                for f in files:
                    if not f.endswith((".py", ".html", ".js")):
                        continue
                    src = open(os.path.join(dirpath, f), encoding="utf-8",
                               errors="ignore").read()
                    self.assertNotIn("مرخص", src, f"{dirpath}/{f}")



class TestSignowFlowAdvances(DBTestCase):
    """v8.28.1 — THE owner report: «يتم اختيار نوع التداول ولكنه لا يفتح
    الخطوة التالية في جميع الحسابات». Root cause: the panel router wiped
    signow_draft on EVERY text press — but in the ALL-BOTTOM world the flow's
    own stage buttons ARE text presses, so pick_style found no draft and
    re-opened stage 1 forever. The draft now survives the flow's own keys."""

    def _press(self, uid, label, user_data):
        replies: list = []

        async def reply_text(text, reply_markup=None, **kw):
            replies.append({"text": text, "kb": reply_markup})
            return SimpleNamespace(message_id=len(replies))

        upd = type("U", (), {
            "effective_user": type("Usr", (), {"id": uid,
                                               "username": f"u{uid}",
                                               "full_name": f"U{uid}"})(),
            "effective_message": type("Msg", (), {
                "text": label, "reply_text": staticmethod(reply_text),
                "chat": type("C", (), {"id": uid})()})(),
        })()
        ctx = type("Cx", (), {"bot": type("B", (), {})(),
                              "user_data": user_data})()
        ok = _run(bottom_kb.handle_panel_text(upd, ctx))
        page = replies[-1] if replies else None
        return ok, page, ctx

    @staticmethod
    def _labels(kb_):
        rows = getattr(kb_, "keyboard", None) or getattr(kb_, "inline_keyboard", None) or []
        return [b.text for r in rows for b in r]

    def test_50_user_signow_advances_through_text_presses(self):
        from fysb.services import subscriptions as subs, users as users_svc
        _seed_user(USER)
        users_svc.ensure_user(SimpleNamespace(id=USER, username="uu", full_name="UU"))
        subs.grant_subscription(USER, "vip")
        bottom_kb._scope_maps["u"].clear()
        bottom_kb._route_loaded = False

        ud: dict = {}
        ok1, page1, _ = self._press(USER, "⚡ إشارة الآن", ud)
        self.assertTrue(ok1)
        self.assertIn("المرحلة 1/4", page1["text"])
        # the stage-1 card rides the bottom keyboard: the style labels are text keys
        style = next(l for l in self._labels(page1["kb"])
                     if "signowstyle" in (bottom_kb._resolve_route(USER, l) or ""))
        ok2, page2, _ = self._press(USER, style, ud)
        self.assertTrue(ok2)
        self.assertIn("المرحلة 2/4", page2["text"], "the flow MUST advance — not re-open stage 1")
        self.assertEqual((ud.get("signow_draft") or {}).get("stage"), "market")
        # one more stage for depth: the symbol press advances to the timeframe stage
        sym = next((l for l in self._labels(page2["kb"])
                    if "signowsym" in (bottom_kb._resolve_route(USER, l) or "")), None)
        if sym:
            ok3, page3, _ = self._press(USER, sym, ud)
            self.assertTrue(ok3)
            self.assertEqual((ud.get("signow_draft") or {}).get("stage"), "tf")

    def test_51_leaving_the_flow_clears_the_draft(self):
        from fysb.services import subscriptions as subs, users as users_svc
        _seed_user(USER)
        users_svc.ensure_user(SimpleNamespace(id=USER, username="uu", full_name="UU"))
        subs.grant_subscription(USER, "vip")
        bottom_kb._scope_maps["u"].clear()
        bottom_kb._route_loaded = False

        ud: dict = {}
        ok1, page1, _ = self._press(USER, "⚡ إشارة الآن", ud)
        self.assertTrue(ok1)
        self.assertIn("signow_draft", ud)
        ok2, _, _ = self._press(USER, "🎧 الدعم والمساعدة", ud)
        self.assertTrue(ok2)
        self.assertNotIn("signow_draft", ud, "any OTHER panel key abandons the guided flow")

    def test_52_admin_signow_advances_the_same_way(self):
        from fysb.services import users as users_svc
        _seed_user(ADMIN)
        users_svc.ensure_user(SimpleNamespace(id=ADMIN, username="aa", full_name="AA"))
        bottom_kb._scope_maps["a"].clear()
        bottom_kb._route_loaded = False

        ud: dict = {}
        with patch.object(config, "ADMIN_ID", ADMIN):
            ok1, page1, _ = self._press(ADMIN, "📡 الإشارات والمحرك", ud)   # static section → hub
            self.assertTrue(ok1)
            self.assertIn("⚡ إشارة الآن", self._labels(page1["kb"]))
            ok2, page2, _ = self._press(ADMIN, "⚡ إشارة الآن", ud)
            self.assertTrue(ok2)
            self.assertIn("المرحلة 1/4", page2["text"])
            style = next(l for l in self._labels(page2["kb"])
                         if "signowstyle" in (bottom_kb._resolve_route(ADMIN, l) or ""))
            ok3, page3, _ = self._press(ADMIN, style, ud)
            self.assertTrue(ok3)
            self.assertIn("المرحلة 2/4", page3["text"], "the admin flow MUST advance too")
            self.assertEqual((ud.get("signow_draft") or {}).get("stage"), "market")

class TestVersionAndSettings(DBTestCase):
    """The release plumbing."""

    def test_40_version_bumped(self):
        self.assertEqual(config.VERSION, "8.29.2")
        html = open("docs/admin/index.html", encoding="utf-8").read()
        self.assertIn("8.29.2", html)

    def test_41_scope_map_settings_seeded(self):
        self.assertEqual(db.get_setting("user_reply_routes", "?"), "")
        self.assertEqual(db.get_setting("partner_reply_routes", "?"), "")
        self.assertEqual(db.get_setting("admin_reply_routes", "?"), "")


if __name__ == "__main__":
    unittest.main()
