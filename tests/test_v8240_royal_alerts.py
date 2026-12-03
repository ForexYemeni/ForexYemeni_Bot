"""v8.24.0 acceptance — «قسم تنبيهات ساعة الأسواق» + قانون التوجيه.

Owner decrees executed on explicit order:
  * an ULTRA-LUXURY alerts section in the admin panel — the market clock in
    MECCA time that «يتأقلم مع الشتاء والصيف» (each session is a local
    wall-clock in its own IANA timezone — the tz database shifts the UTC
    moments at every DST change, forever);
  * openings of EVERY market (Sydney/Tokyo/London/New York) + the weekly
    open/close + the flagship «بداية يوم تداول جديد» capital card telling
    everyone to preserve capital and manage risks; market CLOSING alerts too;
  * delivery to ALL users (master switch) and to ANY channel the owner binds
    or closes (per-channel 📺 flag);
  * THE ROUTING LAW: each target receives by its own path — and a delivery
    NEVER lands on the admin chat simultaneously; the admin sees everything
    in the alerts centre (the admin copy is opt-in, default OFF).
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, ".")

# The CI hermeticity law (tests/helpers.py): dotenv isolation BEFORE fysb.
import tests.helpers  # noqa: F401

from fysb import config, db
from fysb.handlers import admin_channels, background, dispatcher
from fysb.services import market_clock

ADMIN = 990001
U1 = 990002
U2 = 990003


def Z(*a) -> datetime:
    return datetime(*a, tzinfo=timezone.utc)


def _seed_users() -> None:
    with db.conn() as c:
        for uid in (ADMIN, U1, U2):
            c.execute("INSERT OR IGNORE INTO users(user_id, username, full_name, joined_at, "
                      "is_blocked, notifications) VALUES(?,?,?,?,'0','1')",
                      (uid, f"u{uid}", f"User {uid}", config.now()))


def _chan(title: str, **fields) -> int:
    cid = admin_channels.add_channel(f"-100{abs(hash(title)) % 900000 + 700000}", title, "channel")
    fields.pop("enabled", None)
    admin_channels.update_channel(cid, enabled=1, auto_signals=0, **fields)
    return cid


class _Bot:
    """Records every send — the routing-law witness."""

    def __init__(self):
        self.photos = []
        self.messages = []

    async def send_photo(self, chat_id, photo, caption=None, **kw):
        self.photos.append((str(chat_id), str(caption or "")))
        return SimpleNamespace(message_id=len(self.photos) + 10)

    async def send_message(self, chat_id, text, **kw):
        self.messages.append((str(chat_id), str(text)))
        return SimpleNamespace(message_id=len(self.messages) + 10)


class TestV8240RoyalAlerts(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db = config.DB_FILE
        self._old_admin = config.ADMIN_ID
        config.DB_FILE = os.path.join(self._tmp.name, "v8240.db")
        config.ADMIN_ID = ADMIN
        db.init_db()
        _seed_users()
        # A4 (v8.25.0) — the Mecca quiet deferral has its own dedicated file;
        # these routing tests run in market hours by decree.
        self._quiet = patch.object(background, "_in_mecca_quiet", lambda: False)
        self._quiet.start()
        self.addCleanup(self._quiet.stop)
        self.bot = _Bot()
        self.app = SimpleNamespace(bot=self.bot)

    def tearDown(self):
        config.DB_FILE = self._old_db
        config.ADMIN_ID = self._old_admin
        self._tmp.cleanup()

    def _ev(self, code: str, date: str = "2026-12-03") -> dict:
        return {"code": code, "ar": market_clock.event_ar(code), "event_date": date,
                "moment_utc": Z(2026, 12, 3, 8, 0), "mecca": "الخميس 11:00 بتوقيت مكة",
                "dst": "❄️ التوقيت الشتوي في المركز", "tz": market_clock.MECCA}

    # ------------------------------------------------------------------
    # (1) the DST-true Mecca clock — winter/summer resolve themselves
    # ------------------------------------------------------------------
    def test_london_open_shifts_with_dst_and_displays_mecca(self):
        winter = [e for e in market_clock.due_market_events(Z(2026, 1, 20, 7, 55), Z(2026, 1, 20, 8, 5))
                  if e["code"] == "london_open"]
        summer = [e for e in market_clock.due_market_events(Z(2026, 7, 21, 6, 55), Z(2026, 7, 21, 7, 5))
                  if e["code"] == "london_open"]
        self.assertTrue(winter and summer)
        self.assertEqual(winter[0]["moment_utc"].strftime("%H:%M"), "08:00")   # GMT
        self.assertEqual(summer[0]["moment_utc"].strftime("%H:%M"), "07:00")   # BST
        self.assertTrue(winter[0]["dst"].startswith("❄️"))
        self.assertTrue(summer[0]["dst"].startswith("☀️"))
        self.assertIn("بتوقيت مكة", winter[0]["mecca"])
        self.assertIn("11:00", winter[0]["mecca"])            # 08:00 UTC = 11:00 مكة (شتاء)
        self.assertIn("10:00", summer[0]["mecca"])            # 07:00 UTC = 10:00 مكة (صيف)

    def test_weekly_open_sunday_1700_newyork_is_dst_true(self):
        w = [e for e in market_clock.due_market_events(Z(2026, 1, 18, 21, 55), Z(2026, 1, 18, 22, 5))
             if e["code"] == "weekly_open"]
        s = [e for e in market_clock.due_market_events(Z(2026, 7, 19, 20, 55), Z(2026, 7, 19, 21, 5))
             if e["code"] == "weekly_open"]
        self.assertEqual(w[0]["moment_utc"].strftime("%H:%M"), "22:00")        # EST winter
        self.assertEqual(s[0]["moment_utc"].strftime("%H:%M"), "21:00")        # EDT summer

    def test_daily_capital_and_sydney_open_fire_as_separate_honours(self):
        # Tuesday 2026-01-20: Sydney 08:00 local = 21:00 UTC (previous Monday 20th? Sydney 08:00 Tue = Mon 21:00 UTC)
        evs = market_clock.due_market_events(Z(2026, 1, 19, 20, 55), Z(2026, 1, 19, 21, 5))
        codes = {e["code"] for e in evs}
        self.assertIn("sydney_open", codes)
        self.assertIn("daily_capital", codes)
        self.assertTrue(all(e["mecca"].endswith("بتوقيت مكة") for e in evs))

    # ------------------------------------------------------------------
    # (2) the worker: window → honour → dedupe → toggles → routing law
    # ------------------------------------------------------------------
    def test_cursor_law_first_pass_never_resurrects_stale_events(self):
        with patch("fysb.services.market_clock.due_market_events",
                   return_value=[self._ev("weekly_open")]):
            sent = asyncio.run(background.alerts_tick_once(self.app, first_pass=True))
        self.assertEqual(sent, [])
        self.assertNotEqual((db.get_setting("alerts_last_check") or ""), "")

    def test_honour_send_then_dedupe_forever(self):
        db.set_setting("alerts_last_check", Z(2026, 12, 3, 7, 55).isoformat())
        with patch("fysb.services.market_clock.due_market_events",
                   return_value=[self._ev("weekly_open")]):
            sent1 = asyncio.run(background.alerts_tick_once(self.app))
            sent2 = asyncio.run(background.alerts_tick_once(self.app))
        self.assertEqual(sent1, ["weekly_open"])
        self.assertEqual(sent2, [], "a restart must never double-send an honour")

    def test_routing_law_users_all_bound_channel_admin_silent(self):
        cid_bound = _chan("Bound Royal")
        cid_closed = _chan("Closed Royal")
        admin_channels.update_channel(cid_bound, alerts_enabled=1)
        db.set_setting("alerts_last_check", Z(2026, 12, 3, 7, 55).isoformat())
        with patch("fysb.services.market_clock.due_market_events",
                   return_value=[self._ev("weekly_open")]):
            asyncio.run(background.alerts_tick_once(self.app))
        targets = {t for t, _ in self.bot.photos}
        self.assertIn(str(U1), targets)
        self.assertIn(str(U2), targets)
        self.assertIn(str(admin_channels.get_channel(cid_bound)["chat_id"]), targets)
        self.assertNotIn(str(admin_channels.get_channel(cid_closed)["chat_id"]), targets)
        self.assertNotIn(str(ADMIN), targets), "THE LAW: no simultaneous admin push"

    def test_admin_copy_is_opt_in_only(self):
        _chan("Royal Bound", alerts_enabled=1)
        db.set_setting("alerts_last_check", Z(2026, 12, 3, 7, 55).isoformat())
        with patch("fysb.services.market_clock.due_market_events",
                   return_value=[self._ev("daily_capital")]):
            asyncio.run(background.alerts_tick_once(self.app))
        self.assertNotIn(str(ADMIN), {t for t, _ in self.bot.photos})
        db.set_setting("alerts_admin_copy", "1")
        # a NEW honour (fresh local date) — the dedupe law never resends one
        db.set_setting("alerts_last_check", Z(2026, 12, 3, 7, 56).isoformat())
        with patch("fysb.services.market_clock.due_market_events",
                   return_value=[self._ev("daily_capital", date="2026-12-04")]):
            asyncio.run(background.alerts_tick_once(self.app))
        self.assertIn(str(ADMIN), {t for t, _ in self.bot.photos})

    def test_users_master_off_keeps_bound_channels_speaking(self):
        cid = _chan("Royal Bound")
        admin_channels.update_channel(cid, alerts_enabled=1)
        db.set_setting("alerts_users_enabled", "0")
        db.set_setting("alerts_last_check", Z(2026, 12, 3, 7, 55).isoformat())
        with patch("fysb.services.market_clock.due_market_events",
                   return_value=[self._ev("tokyo_open")]):
            asyncio.run(background.alerts_tick_once(self.app))
        chat_targets = {t for t, _ in self.bot.photos}
        self.assertNotIn(str(U1), chat_targets)
        self.assertNotIn(str(U2), chat_targets)
        self.assertIn(str(admin_channels.get_channel(cid)["chat_id"]), chat_targets,
                      "users silent — the bound channel still speaks")

    def test_event_toggle_off_silences_only_that_honour(self):
        db.set_setting("alerts_last_check", Z(2026, 12, 3, 7, 55).isoformat())
        db.set_setting("alert_ev_weekly_close", "0")
        evs = [self._ev("weekly_close"), self._ev("london_open")]
        with patch("fysb.services.market_clock.due_market_events", return_value=evs):
            sent = asyncio.run(background.alerts_tick_once(self.app))
        self.assertEqual(sent, ["london_open"])

    def test_master_off_silences_everything(self):
        db.set_setting("alerts_enabled", "0")
        with patch("fysb.services.market_clock.due_market_events",
                   return_value=[self._ev("weekly_open")]):
            sent = asyncio.run(background.alerts_tick_once(self.app))
        self.assertEqual(sent, [])
        self.assertEqual(self.bot.photos, [])

    def test_caption_carries_mecca_and_dst_honestly(self):
        png, cap = _card_png(self._ev("daily_capital"))
        self.assertTrue(png and len(png) > 1000)
        self.assertIn("بتوقيت مكة", cap)
        self.assertIn("حماية رأس المال", cap)
        _, cap_w = _card_png(self._ev("weekly_open"))
        self.assertIn("التوقيت الشتوي", cap_w)
        self.assertIn("المخاطرة المضبوطة", cap_w)

    # ------------------------------------------------------------------
    # (3) the luxury cards — every honour renders (Amiri typography)
    # ------------------------------------------------------------------
    def test_all_eleven_honours_render_luxury_png(self):
        for code in market_clock.EVENT_CODES:
            png, cap = _card_png(self._ev(code))
            self.assertIsNotNone(png, f"{code} card missing")
            self.assertGreater(len(png), 1000, f"{code} card too thin")
            self.assertIn("بتوقيت مكة", cap)

    # ------------------------------------------------------------------
    # (4) the admin centre — the ultra-luxury section
    # ------------------------------------------------------------------
    def test_alerts_center_page_carries_law_and_upcoming(self):
        txt, datas = _fire("a:alerts", ADMIN)
        self.assertIn("تنبيهات ساعة الأسواق", txt)
        self.assertIn("قانون التوجيه", txt)
        self.assertIn("بتوقيت مكة", txt)
        self.assertIn("a:alertschan", datas)
        self.assertIn("a:alertsprev:weekly_open", datas)
        self.assertIn("a:alertsev:weekly_open:0", datas)

    def test_event_toggle_callback_flips_setting(self):
        _fire("a:alertsev:weekly_open:0", ADMIN)
        self.assertEqual(db.get_setting("alert_ev_weekly_open"), "0")
        _fire("a:alertsev:weekly_open:1", ADMIN)
        self.assertEqual(db.get_setting("alert_ev_weekly_open"), "1")

    def test_channel_bind_unbind_picker(self):
        cid = _chan("Picker Royal")
        txt, datas = _fire("a:alertschan", ADMIN)
        self.assertIn("ربط القنوات بتنبيهات", txt)
        self.assertTrue(any(str(cid) in d for d in datas), "the channel button exists")
        _fire(f"a:alertschant:{cid}", ADMIN)
        self.assertEqual(admin_channels.get_channel(cid)["alerts_enabled"], 1)
        _fire(f"a:alertschant:{cid}", ADMIN)
        self.assertEqual(admin_channels.get_channel(cid)["alerts_enabled"], 0)

    def test_preview_sends_exact_card_to_admin(self):
        _fire("a:alertsprev:weekly_open", ADMIN)
        self.assertTrue(_LAST_FIRE_PHOTOS, "the preview photo went out")
        chat_id, cap = _LAST_FIRE_PHOTOS[0]
        self.assertEqual(chat_id, str(ADMIN))
        self.assertIn("بتوقيت مكة", cap)

    def test_new_channel_defaults_to_unbound(self):
        cid = _chan("Silent By Default")
        self.assertEqual(admin_channels.get_channel(cid)["alerts_enabled"], 0)


def _card_png(ev: dict):
    from fysb.ui import alert_cards
    return alert_cards.card_for_event(ev)


_LAST_FIRE_PHOTOS: list = []


def _fire(cb_data: str, uid: int):
    captured = {"text": "", "kb": None, "photos": []}

    async def _edit(text, reply_markup=None, parse_mode=None, **kw):
        captured["text"] = text
        captured["kb"] = reply_markup

    async def _reply(text, reply_markup=None, parse_mode=None, **kw):
        captured["text"] = text
        captured["kb"] = reply_markup

    async def _answer(*a, **kw):
        pass

    async def _photo(chat_id, photo, caption=None, **kw):
        captured["photos"].append((str(chat_id), str(caption or "")))
        return SimpleNamespace(message_id=1)

    msg = SimpleNamespace(chat_id=uid, message_id=1, edit_text=_edit, reply_text=_reply,
                          chat=SimpleNamespace(id=uid))
    q = SimpleNamespace(
        data=cb_data,
        from_user=SimpleNamespace(id=uid, username=f"u{uid}", first_name="U", full_name="U"),
        message=msg,
        answer=_answer,
    )
    upd = SimpleNamespace(callback_query=q, effective_user=q.from_user, effective_chat=SimpleNamespace(id=uid))
    ctx = SimpleNamespace(user_data={}, bot_data={}, bot=SimpleNamespace(send_photo=_photo))
    asyncio.run(dispatcher.buttons(upd, ctx))
    # v8.27.0 — admin pages deliver reply keyboards: routes live in the map
    from fysb.handlers import bottom_kb
    if captured["kb"] and getattr(captured["kb"], "inline_keyboard", None):
        datas = [b.callback_data for row in captured["kb"].inline_keyboard
                 for b in row if getattr(b, "callback_data", None)]
    else:
        datas = list(bottom_kb.last_page_map.values())
    _LAST_FIRE_PHOTOS.clear()
    _LAST_FIRE_PHOTOS.extend(captured["photos"])
    return captured["text"], datas


if __name__ == "__main__":
    unittest.main()
