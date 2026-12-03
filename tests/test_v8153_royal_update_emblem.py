"""v8.15.3 — «الشعار المؤسسي للتحديث» tests — the owner's decree:

When a newer GitHub release exists, the ADMIN home shows, immediately and
luxuriously: «لديك إصدار جديد — اضغط للتحديث» as an ultra-luxury emblem PNG
delivered photo-first (caption = the update banner) + a one-tap
«⚡ التحديث الآن» button wired to the EXISTING verified installer. Detection
is real (updater.latest_release + is_newer) and cached so panel opens never
spam the API. When up-to-date (or offline/rate-limited): ZERO visual change
— no photo, no button, no banner.
"""
from __future__ import annotations

import asyncio
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401
from tests.helpers import FakeUser, MockBot, MockContext, MockMessage, MockQuery, page_for
from fysb import config, db
from fysb.handlers import admin_reports_ui, common, dispatcher
from fysb.ui import update_emblem


@pytest.fixture(autouse=True)
def _clean():
    db.init_db()
    update_emblem.reset_cache()
    yield
    update_emblem.reset_cache()
    with db.conn() as c:
        c.execute("DELETE FROM audit")


def test_emblem_renders_luxury_banner_png():
    from PIL import Image
    import io as _io
    png = update_emblem.render_update_emblem("8.15.3", "v8.16.0",
                                             "«الإصدار المؤسسي الجديد»")
    assert png and png[:8] == b"\x89PNG\r\n\x1a\n"
    img = Image.open(_io.BytesIO(png))
    assert img.size == (1000, 520)


def test_detection_uses_real_newer_release_and_is_cached():
    with patch("updater.latest_release",
               return_value={"tag": "v9.0.0", "title": "new royal era"}), \
         patch("updater.is_newer", return_value=True):
        update_emblem.reset_cache()
        rel = update_emblem.latest_remote_release()
        assert rel and rel["tag"] == "v9.0.0"
        # second call hits the CACHE (no API) — patch removal proves it
        with patch("updater.latest_release", side_effect=RuntimeError("no api")):
            rel2 = update_emblem.latest_remote_release()
            assert rel2 and rel2["tag"] == "v9.0.0"
    update_emblem.reset_cache()
    # same or older version -> None (honest up-to-date state)
    with patch("updater.latest_release", return_value={"tag": "v8.15.3"}), \
         patch("updater.is_newer", return_value=False):
        assert update_emblem.latest_remote_release() is None
    update_emblem.reset_cache()
    # offline / rate-limited -> None, never fabricated
    with patch("updater.latest_release", side_effect=RuntimeError("offline")):
        assert update_emblem.latest_remote_release() is None


def _mk_home_q(bot):
    q = MockQuery("a:home", config.ADMIN_ID or 9001)
    q.from_user = type("U", (), {"id": config.ADMIN_ID or 9001})()
    upd = type("Update", (), {})()
    upd.callback_query = q
    return q, upd


def test_new_release_shows_emblem_photo_banner_and_button():
    update_emblem.reset_cache()
    with patch.object(update_emblem, "latest_remote_release",
                      return_value={"tag": "v9.0.0", "title": "royal era"}):
        bot = MockBot()
        ctx = MockContext(bot=bot)
        q, upd = _mk_home_q(bot)
        asyncio.run(dispatcher.buttons(upd, ctx))
    owner_photos = [p for p in bot.photos if str(p["chat_id"]) == str(config.ADMIN_ID or 9001)]
    assert owner_photos, "the luxury emblem must arrive as a photo"
    cap = owner_photos[-1]["caption"]
    assert "لديك إصدار جديد" in cap and "v9.0.0" in cap
    page = page_for(q, ctx)
    assert "لديك إصدار جديد" in page
    markup = q.message.replies[-1]["markup"]
    labels = _labels(markup)
    assert any("التحديث الآن" in l and "v9.0.0" in l for l in labels), \
        "the one-tap «⚡ التحديث الآن» button must be the first row"


def test_up_to_date_home_has_zero_visual_change():
    update_emblem.reset_cache()
    with patch.object(update_emblem, "latest_remote_release", return_value=None):
        bot = MockBot()
        ctx = MockContext(bot=bot)
        q, upd = _mk_home_q(bot)
        asyncio.run(dispatcher.buttons(upd, ctx))
    assert not bot.photos, "no emblem photo when up-to-date"
    page = page_for(q, ctx)
    assert "لديك إصدار جديد" not in page
    markup = q.message.replies[-1]["markup"]
    labels = _labels(markup)
    assert not any("التحديث الآن" in l for l in labels)


def test_update_button_runs_the_existing_verified_installer_route():
    src = open("fysb/handlers/dispatcher.py", encoding="utf-8").read()
    assert 'act == "updlatest"' in src
    sysadmin = open("fysb/handlers/admin_system.py", encoding="utf-8").read()
    assert "update_notices.install(bot)" in sysadmin  # the verified flow, untouched
    ksrc = open("fysb/ui/keyboards.py", encoding="utf-8").read()
    assert '"a:updlatest", style="success"' in ksrc


def test_photo_failure_never_blocks_the_card():
    update_emblem.reset_cache()
    with patch.object(update_emblem, "latest_remote_release",
                      return_value={"tag": "v9.0.0", "title": ""}), \
         patch("fysb.handlers.admin_reports_ui.await_bot_photo",
               side_effect=RuntimeError("send exploded")):
        bot = MockBot()
        ctx = MockContext(bot=bot)
        q, upd = _mk_home_q(bot)
        asyncio.run(dispatcher.buttons(upd, ctx))
    page = page_for(q, ctx)
    assert "SUPER ADMIN COMMAND CENTER" in page, "the card must still arrive"
    assert "لديك إصدار جديد" in page, "with its banner text intact"


# ---------------------------------------------------------------------------
# v8.15.4 — the /start and /panel admin paths share the SAME royal contract:
# the (text, emblem) tuple must NEVER leak as text; photo arrives FIRST and a
# photo failure never blocks the card. (test_v773 caught the /start+autosig
# paths passing the raw tuple to render — these three tests pin every path.)
# ---------------------------------------------------------------------------
def _mk_admin_private_update(uid: int, order=None):
    if order is None:
        order = []
    upd = type("Update", (), {})()
    upd.effective_user = FakeUser(uid)
    msg = MockMessage(chat_id=uid)
    real_reply = msg.reply_text

    async def reply_spy(text, reply_markup=None, parse_mode=None, **kw):
        order.append("card")
        return await real_reply(text, reply_markup=reply_markup,
                                parse_mode=parse_mode, **kw)

    msg.reply_text = reply_spy
    upd.effective_message = msg
    upd.effective_chat = type("C", (), {"type": "private"})()
    return upd, msg


async def _photo_spy(order, bot, chat_id, png, caption=""):
    order.append("photo")
    return await admin_reports_ui.await_bot_photo(bot, chat_id, png, caption=caption)


def test_start_admin_photo_first_never_tuple_and_button():
    update_emblem.reset_cache()
    ADMIN_UID = config.ADMIN_ID or 9001
    order = []
    real_photo = admin_reports_ui.await_bot_photo

    async def spy(bot, chat_id, png, caption=""):
        order.append("photo")
        return await real_photo(bot, chat_id, png, caption=caption)

    with patch.object(update_emblem, "latest_remote_release",
                      return_value={"tag": "v9.0.0", "title": "royal era"}), \
         patch.object(admin_reports_ui, "await_bot_photo", spy):
        upd, msg = _mk_admin_private_update(ADMIN_UID, order)
        ctx = MockContext(bot=MockBot())
        ctx.args = []
        asyncio.run(common.start(upd, ctx))
    # v8.21.0 — the pinned board opens the royal session FIRST (deliberate):
    # the spy marks every reply_text "card", so the sequence is board → photo
    # → card. The contract that survives intact: the photo precedes THE CARD
    # (the final reply) and a photo failure never blocks the card.
    assert order == ["card", "photo", "card"], "board → photo → card (v8.21.0)"
    text, mk = msg.replies[-1]["text"], msg.replies[-1]["markup"]
    assert isinstance(text, str), "the (text, emblem) tuple must NEVER leak as text"
    assert "SUPER ADMIN" in text and "لديك إصدار جديد" in text and "v9.0.0" in text
    labels = _labels(mk)
    assert any("التحديث الآن" in l and "v9.0.0" in l for l in labels)


def test_panel_command_photo_first_never_tuple_and_photo_failure_safe():
    update_emblem.reset_cache()
    ADMIN_UID = config.ADMIN_ID or 9001
    order = []

    async def boom(bot, chat_id, png, caption=""):
        order.append("photo")
        raise RuntimeError("send exploded")

    with patch.object(update_emblem, "latest_remote_release",
                      return_value={"tag": "v9.0.0", "title": ""}), \
         patch.object(admin_reports_ui, "await_bot_photo", boom):
        upd, msg = _mk_admin_private_update(ADMIN_UID, order)
        ctx = MockContext(bot=MockBot())
        asyncio.run(common.admin_command(upd, ctx))
    assert order == ["photo", "card"], "photo attempted FIRST; the card still arrived after the failure"
    text, mk = msg.replies[-1]["text"], msg.replies[-1]["markup"]
    assert isinstance(text, str), "card delivered even when the photo explodes"
    assert "SUPER ADMIN" in text and "لديك إصدار جديد" in text
    labels = _labels(mk)
    assert any("التحديث الآن" in l and "v9.0.0" in l for l in labels)


def test_start_admin_up_to_date_zero_visual_change():
    update_emblem.reset_cache()
    ADMIN_UID = config.ADMIN_ID or 9001
    with patch.object(update_emblem, "latest_remote_release", return_value=None):
        upd, msg = _mk_admin_private_update(ADMIN_UID)
        ctx = MockContext(bot=MockBot())
        ctx.args = []
        asyncio.run(common.start(upd, ctx))
    assert not ctx.bot.photos, "no emblem photo when up-to-date"
    # v8.21.0 — exactly TWO replies: the pinned board FIRST, then the card
    # (the board is the persistent reply keyboard, never part of the card).
    assert len(msg.replies) == 2, "board first, card last — nothing else"
    from telegram import ReplyKeyboardMarkup as _RKM
    assert isinstance(msg.replies[0]["markup"], _RKM), "the pinned board rides reply #1"
    text, mk = msg.replies[-1]["text"], msg.replies[-1]["markup"]
    assert isinstance(text, str)
    assert "SUPER ADMIN" in text and "لديك إصدار جديد" not in text
    labels = _labels(mk)
    assert not any("التحديث الآن" in l for l in labels)


def _labels(mk) -> list[str]:
    """v8.27.0 — admin home rides the reply keyboard now: read both shapes."""
    rows = (getattr(mk, "inline_keyboard", None)
            or getattr(mk, "keyboard", None) or [])
    return [b.text for row in rows for b in row]
