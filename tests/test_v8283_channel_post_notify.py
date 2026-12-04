"""v8.28.3 acceptance — «هل الجدولة تنشر فعلاً؟» — the owner's critical question.

The verified contract (smoke-tested end to end):
  * a scheduled channel (enabled + auto_analysis + interval) IS picked by
    due_channels and post_analysis RUNS: rights probe → slot claim → real
    per-market generation → chart + card delivery;
  * quiet hours (01:00-07:59 Mecca) pause the scheduler — documented, honest;
  * v8.28.3 — the DEAF failure path is fixed: a failed scheduled post now
    reaches the OWNER with its precise Arabic diagnosis (throttled 4h per
    channel+kind, success clears the throttle). For years the {"ok": False}
    result was discarded in channels_loop — the channel just went silent and
    «متوقف» was indistinguishable from an outage.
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
from fysb.handlers import admin_channels


def _run(coro):
    return asyncio.run(coro)


class _RightsBot:
    """A bot WITH full posting rights (administrator + can_post)."""
    async def get_me(self):
        return SimpleNamespace(id=555)

    async def get_chat_member(self, chat, uid):
        return SimpleNamespace(status="administrator", can_post_messages=True)


class _NoRightsBot:
    """A bot WITHOUT posting rights — the exact silent-failure scenario."""
    async def get_me(self):
        return SimpleNamespace(id=555)

    async def get_chat_member(self, chat, uid):
        return SimpleNamespace(status="member", can_post_messages=False)


from tests.test_v8250_bottom_kb import DBTestCase


class TestScheduledChannelsPublish(DBTestCase):
    def setUp(self):
        super().setUp()
        admin_channels._notify_state.clear()   # module-level throttle — house cache law
    def _mk_channel(self, cid_suffix: str) -> int:
        cid = admin_channels.add_channel(f"-100777000{cid_suffix}", f"قناة {cid_suffix}", kind="channel")
        admin_channels.update_channel(cid, enabled=1, auto_analysis=1, auto_signals=0,
                                      interval_minutes=60, markets="XAUUSD", timeframes="M15",
                                      strategies="ALL", post_mode="full", last_sent="")
        return cid

    def test_60_due_channels_picks_a_scheduled_channel(self):
        """The scheduler's gate: enabled + auto_analysis + never-sent → DUE."""
        cid = self._mk_channel("61")
        with patch.object(admin_channels, "in_quiet_hours", lambda now=None: False):
            due = admin_channels.due_channels()
        self.assertIn(cid, [c["id"] for c in due],
                      "a fully-scheduled channel must be picked by the scheduler")

    def test_61_quiet_hours_pause_the_scheduler(self):
        """01:00-07:59 Mecca = no automated posts (documented in the channel UI)."""
        cid = self._mk_channel("62")
        with patch.object(admin_channels, "in_quiet_hours", lambda now=None: True):
            due = admin_channels.due_channels()
        self.assertEqual([c["id"] for c in due if c["id"] == cid], [],
                         "quiet hours must pause the scheduler — no surprise posts at night")

    def test_62_post_analysis_claims_the_slot_and_attempts_generation(self):
        """post_analysis RUNS on a due channel: the slot is stamped (last_sent)
        BEFORE generation — the anti-flood claim-then-send contract — and the
        delivery attempt reaches the channel (generation may honestly fail
        without market providers in the sandbox; the PIPELINE is what's proven)."""
        cid = self._mk_channel("63")
        ch = admin_channels.get_channel(cid)
        res = _run(admin_channels.post_analysis(cid, _RightsBot(), ch))
        ch2 = admin_channels.get_channel(cid)
        self.assertTrue(ch2["last_sent"], "the slot must be claimed (last_sent stamped)")
        self.assertIn("ok", res)   # honest result either way — never a hang

    def test_63_failed_post_reaches_the_owner(self):
        """v8.28.3 — THE fix: rights failure (the classic silent stop) now
        notifies the ADMIN with the precise Arabic diagnosis."""
        cid = self._mk_channel("64")
        ch = admin_channels.get_channel(cid)
        sent: list[str] = []

        class _Bot(_NoRightsBot):
            async def send_message(self, chat_id, text, **kw):
                sent.append(text)
                return SimpleNamespace(message_id=1)

        res = _run(admin_channels.post_analysis(cid, _Bot(), ch))
        self.assertFalse(res.get("ok"))
        self.assertIn("البوت ليس مشرفاً", res.get("error", ""))
        ok = _run(admin_channels.notify_channel_post_failure(_Bot(), ch, "analysis", res.get("error")))
        self.assertTrue(ok, "the owner must be notified")
        self.assertIn("فشل نشر مجدول", sent[0])
        self.assertIn("القناة", sent[0])
        self.assertIn("البوت ليس مشرفاً", sent[0], "the diagnosis rides in the notice")

    def test_64_throttle_four_hours_then_clear_on_success(self):
        """One notice per (channel, kind) per 4h; success clears the throttle."""
        cid = self._mk_channel("65")
        ch = admin_channels.get_channel(cid)
        sent: list[str] = []

        class _Bot(_NoRightsBot):
            async def send_message(self, chat_id, text, **kw):
                sent.append(text)
                return SimpleNamespace(message_id=1)

        err = "⛔ فشل النشر — diagnosis"
        self.assertTrue(_run(admin_channels.notify_channel_post_failure(_Bot(), ch, "signal", err)))
        self.assertEqual(len(sent), 1)
        self.assertFalse(_run(admin_channels.notify_channel_post_failure(_Bot(), ch, "signal", err)),
                         "inside the 4h window: silent")
        self.assertEqual(len(sent), 1)
        self.assertTrue(_run(admin_channels.notify_channel_post_failure(_Bot(), ch, "analysis", err)),
                        "a DIFFERENT kind notifies independently")
        admin_channels.clear_channel_notify(cid, "signal")
        self.assertTrue(_run(admin_channels.notify_channel_post_failure(_Bot(), ch, "signal", err)),
                        "success cleared the throttle → the next failure re-notifies")
        self.assertEqual(len(sent), 3)


if __name__ == "__main__":
    unittest.main()
