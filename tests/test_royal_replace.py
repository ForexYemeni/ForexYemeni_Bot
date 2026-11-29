"""v8.14.27 — «الاستبدال الملكي» tests — the owner's exact acceptance list:

The reverse-safe mechanism: SEND the new page first (100% guaranteed), THEN
try to delete the old one (decoration — every exception swallowed). OFF by
default ('0') = literally the current behavior, zero change. The toggle lives
in admin settings; the EFFECT applies to ALL accounts (render is the central
delivery for every user). Permanent-content cards (signals, reports, digest,
Royal Scale v8.14.23–25 boards, /probe + guard test) are NEVER deleted while
the mode is ON. edit_text is never resurrected; the fallback path (>48h)
skips deletion entirely; a failed send keeps the old page untouched.
"""
from __future__ import annotations

import asyncio
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401
from tests.helpers import MockBot, MockContext, MockQuery, page_for
from fysb import config, db
from fysb.handlers import common, dispatcher
from fysb.handlers.admin_system import admin_settings


@pytest.fixture(autouse=True)
def _clean():
    db.init_db()
    with db.conn() as c:
        c.execute("DELETE FROM settings WHERE key='nav_replace_mode'")
        c.execute("DELETE FROM ui_events")
        c.execute("DELETE FROM audit")
    yield
    with db.conn() as c:
        c.execute("DELETE FROM settings WHERE key='nav_replace_mode'")
        c.execute("DELETE FROM ui_events")
        c.execute("DELETE FROM audit")


def _arm_delete(q, *, raises: bool = False) -> dict:
    """Replace q.message.delete with an instrumented spy. Returns the call log."""
    calls = {"n": 0}

    async def _del():
        calls["n"] += 1
        if raises:
            raise RuntimeError("delete exploded")

    q.message.delete = _del
    return calls


def _fire(data: str, uid: int = 9001):
    ctx = MockContext()
    q = MockQuery(data, uid)
    upd = type("Update", (), {})()
    upd.callback_query = q
    asyncio.run(dispatcher.buttons(upd, ctx))
    return q, ctx


def test_fresh_database_defaults_to_off():
    """A brand-new database ships with nav_replace_mode='0' — never ON."""
    assert db.DEFAULT_SETTINGS.get("nav_replace_mode") == "0"
    with db.conn() as c:
        c.execute("DELETE FROM settings WHERE key='nav_replace_mode'")
    assert db.get_setting("nav_replace_mode", "0") == "0"


def test_on_replaces_and_deletes_even_when_delete_raises():
    """ON: the page is DELIVERED first, the delete is attempted, and a
    exploding delete() is swallowed — delivery never depends on deletion."""
    db.set_setting("nav_replace_mode", "1")
    q = MockQuery("a:engine", 9001)
    calls = _arm_delete(q, raises=True)
    asyncio.run(common.render(q, "صفحة الاختبار — الاستبدال الملكي", None, MockBot()))
    assert q.message.replies and "الاستبدال الملكي" in q.message.replies[-1]["text"]
    assert calls["n"] == 1


def test_off_never_calls_delete():
    """OFF (the default): literally the current behavior — zero delete calls."""
    q = MockQuery("a:engine", 9001)
    calls = _arm_delete(q)
    asyncio.run(common.render(q, "صفحة عادية", None, MockBot()))
    assert q.message.replies, "the page is still delivered normally"
    assert calls["n"] == 0


def test_keep_actions_never_deleted_even_on():
    """Permanent-content cards — signals details, the Royal Scale, the reports
    hub + its sub-pages, /probe engine card, and the fyprobe guard-test card —
    are NEVER deleted even with the mode ON (when in doubt: keep)."""
    db.set_setting("nav_replace_mode", "1")
    for data in ("a:signalview:12", "u:signalview:12", "a:scale:run", "a:scale:deep",
                 "a:reports", "a:repfb:2", "enginediagprobe", "fyprobe"):
        q = MockQuery(data, 9001)
        calls = _arm_delete(q)
        asyncio.run(common.render(q, "بطاقة دائمة", None, MockBot()))
        assert q.message.replies, data
        assert calls["n"] == 0, f"{data} is a KEEP_ACTION and must never be deleted"


def test_togglereplace_toggles_answers_and_rerenders():
    """The settings button: instant answer (page_delivered), value flips,
    and the FULL settings page re-renders showing the new state — alive
    from the first press, never dying."""
    q, ctx = _fire("a:togglereplace")
    assert q._answered, "the press must be answered instantly"
    assert db.get_setting("nav_replace_mode", "0") == "1"
    assert "الاستبدال" in page_for(q, ctx)
    q2, ctx2 = _fire("a:togglereplace")
    assert db.get_setting("nav_replace_mode", "0") == "0"
    assert "موقف" in page_for(q2, ctx2)


def test_replace_applies_to_all_accounts_not_only_admin():
    """The effect is account-agnostic: render is the central delivery for
    EVERY user — two different non-admin accounts both get the royal replace
    (old page deleted after the new one lands) when the mode is ON."""
    db.set_setting("nav_replace_mode", "1")
    for uid in (4242, 7777):
        q = MockQuery("a:engine", uid)
        calls = _arm_delete(q)
        asyncio.run(common.render(q, "صفحة للمستخدم", None, MockBot()))
        assert q.message.replies and calls["n"] == 1, uid


def test_fallback_path_skips_deletion_entirely():
    """>48h / unavailable message → chat-fallback send: deletion is skipped
    completely (there is no fresh old page to replace)."""
    db.set_setting("nav_replace_mode", "1")
    bot = MockBot()
    q = MockQuery("a:engine", 9001)
    # a message with NO reply_text at all (the real >48h shape) + armed delete
    q.message = type("OldMsg", (), {"chat": type("C", (), {"id": "777"})()})()
    calls = _arm_delete(q)                 # would fire if the guard were wrong
    asyncio.run(common.render(q, "صفحة الأقدم من 48 ساعة", None, bot))
    assert bot.sent and "الأقدم من 48 ساعة" in bot.sent[-1]["text"]
    assert calls["n"] == 0, "the fallback path must never delete anything"


def test_failed_send_keeps_the_old_page_untouched():
    """If the delivery itself explodes, NOTHING is deleted — the old page
    stays and the user simply presses again."""
    db.set_setting("nav_replace_mode", "1")
    q = MockQuery("a:engine", 9001)
    calls = _arm_delete(q)

    async def _dead_send(**kw):
        raise RuntimeError("provider down")

    q.message.reply_text = _dead_send
    with pytest.raises(RuntimeError):
        asyncio.run(common.render(q, "لن تصل", None, MockBot()))
    assert calls["n"] == 0, "a failed send must never trigger deletion"


def test_no_edit_text_is_ever_used():
    """The red line: the CALLBACK-PAGE delivery (render itself) never uses
    edit_text — the royal replace adds nothing else. (The /update command's
    own progress-message mechanics are a separate pre-existing flow, not a
    callback-page delivery path.)"""
    import inspect
    src = inspect.getsource(common.render)
    assert ".edit_text(" not in src, "render must never edit a page in place"
    assert "reply_text" in src and "send_message" in src
    assert "nav_replace_mode" in src
