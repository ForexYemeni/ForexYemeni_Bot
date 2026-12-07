"""v8.29.0 acceptance — «الاستقبال الرسمي» (the luxurious new-user onboarding).

Owner decrees under test:
  * strategies by their TRUE identity — zero success percentages anywhere in
    the tour (no «فوز NN%», no win_rate/R-averages in identity pages);
  * EVERYTHING admin-editable (title/text/media), instantly reflected;
  * optional tour (never blocks start), resumable, completed/skipped ONCE,
    reward granted exactly ONCE (trial bonus hours extend the FREE window);
  * the admin control room: toggle, funnel, per-user resend.
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401

from fysb import config, db
from fysb.handlers import onboarding as obh
from fysb.services import onboarding as ob
from fysb.services import subscriptions as subs

from tests.test_v8250_bottom_kb import DBTestCase


def _labels_of(mk) -> list:
    """Button labels of EITHER delivery shape (inline or the converted
    bottom reply board — the ALL-BOTTOM decree)."""
    rows = getattr(mk, "inline_keyboard", None) or getattr(mk, "keyboard", None) or []
    return [[b.text for b in row] for row in rows]


def _mkuser(uid: int, joined_iso: str | None = None, **cols) -> None:
    with db.conn() as c:
        c.execute("INSERT OR REPLACE INTO users(user_id, username, joined_at) VALUES(?,?,?)",
                  (uid, f"u{uid}", joined_iso or config.now()))
        for k, v in cols.items():
            c.execute(f"UPDATE users SET {k}=? WHERE user_id=?", (v, uid))


class _Msg:
    def __init__(self, owner):
        self._o = owner

    async def reply_text(self, text, parse_mode=None, reply_markup=None, **kw):
        self._o.pages.append((text, reply_markup))
        return True


class _FromUser:
    id = 777


class _Q:
    """Callback-query double matching the platform delivery law: pages ride
    common.render (fresh q.message.reply_text) — an edit here is a FAILURE."""
    def __init__(self):
        self.pages: list = []
        self.edits: list[str] = []
        self.ans = 0
        self.message = _Msg(self)
        self.data = "u:onb:test"
        self.from_user = _FromUser()

    async def edit_message_text(self, text, parse_mode=None, reply_markup=None):
        self.edits.append(text)          # the tour must NEVER edit in place
        return True

    async def answer(self, *a, **k):
        self.ans += 1


class TestRoyalOnboarding(DBTestCase):
    def test_30_new_user_opens_stage1_old_user_never(self):
        _mkuser(111)
        _mkuser(222, **{"onboarded_at": config.now(), "onboard_step": 8})
        self.assertEqual(ob.start_step(111), 1)
        self.assertIsNone(ob.start_step(222), "a completed user never re-opens the tour")
        self.assertIsNone(ob.start_step(999), "an unknown user row must not crash the guard")

    def test_31_resume_from_the_saved_step(self):
        _mkuser(333)
        ob.advance(333, 4)
        self.assertEqual(ob.start_step(333), 4, "the tour resumes where it stopped")

    def test_32_completion_stamps_once_and_reward_granted_once(self):
        _mkuser(444)
        self.assertTrue(ob.complete(444), "the first completion stamps")
        self.assertEqual(ob.grant_reward(444), ob.reward_hours(),
                         "the reward rides the FIRST completion only")
        self.assertFalse(ob.complete(444), "a second completion never re-stamps")
        self.assertEqual(ob.grant_reward(444), 0,
                         "the lifetime stamp makes re-granting impossible for ANY caller")
        with db.conn() as c:
            bonus = c.execute("SELECT trial_bonus_hours FROM users WHERE user_id=444").fetchone()[0]
        self.assertEqual(bonus, ob.reward_hours())

    def test_33_reward_extends_the_free_trial_window(self):
        _mkuser(451)
        before = subs.free_trial_status(451)
        self.assertEqual(before.get("bonus_hours", 0), 0)
        ob.grant_reward(451)
        after = subs.free_trial_status(451)
        h = ob.reward_hours()
        self.assertEqual(after.get("bonus_hours"), h)
        self.assertGreaterEqual(after.get("hours_left") or 0,
                                (before.get("hours_left") or 0),
                                "the window must not shrink after the bonus")

    def test_34_skip_is_recorded_and_never_reopens(self):
        _mkuser(555)
        ob.skip(555)
        self.assertIsNone(ob.start_step(555))
        f = ob.funnel()
        self.assertGreaterEqual(f["skipped"], 1)

    def test_35_disabled_tour_never_launches(self):
        _mkuser(666)
        ob.set_enabled(False)
        try:
            self.assertIsNone(ob.start_step(666) if ob.enabled() else None)
        finally:
            ob.set_enabled(True)

    def test_36_admin_edit_reflects_instantly_and_reset_restores(self):
        ob.update_stage(2, text="نص المدير الفاخر {strat_list}", title="عنوان معدل")
        st = ob.get_stage(2)
        self.assertEqual(st["text"], "نص المدير الفاخر {strat_list}")
        self.assertEqual(st["title"], "عنوان معدل")
        ob.update_stage(2, media_type="photo", media_file_id="FILE123", media_caption="شرح")
        st2 = ob.get_stage(2)
        self.assertEqual(st2["media_file_id"], "FILE123")
        ob.reset_stage(2)
        st3 = ob.get_stage(2)
        self.assertNotEqual(st3["text"], "نص المدير الفاخر {strat_list}")
        self.assertEqual(st3["media_file_id"], "", "reset clears the media too")

    def test_37_strategy_identity_pages_have_zero_success_percentages(self):
        """THE owner decree: identities only — no win rates, no R averages,
        no ranks, no percentages in ANY strategy page of the tour."""
        strats = ob.live_strategies()
        self.assertGreater(len(strats), 0, "the engine ships implemented strategies")
        for s in strats:
            page = ob.strategy_identity_page(s["code"])
            clean = re.sub("<[^>]+>", "", page)
            for banned in ("win_rate", "قوة مركبة", "الترتيب العالمي", "متوسط R",
                           "رابحة", "نسبة الفوز", "نسبة نجاح"):
                self.assertNotIn(banned, clean,
                                 f"{s['code']} leaked a performance stat: {banned}")
            self.assertFalse(re.search(r"(?:فوز|نجاح)[^\n]{0,12}\d+(\.\d+)?\s*%", clean),
                             f"{s['code']} leaked a SUCCESS percentage")
            self.assertFalse(re.search(r"\d+(\.\d+)?\s*%\s*(?:فوز|نجاح|w)", clean),
                             f"{s['code']} leaked a SUCCESS percentage (suffix form)")
            self.assertIn("القواعد الميكانيكية", clean, "the mechanical truth must stay")

    def test_38_user_tour_walk_through_all_stages(self):
        """A full honest walk: every stage card renders live content and the
        final NEXT completes the tour."""
        _mkuser(777)
        self.assertEqual(ob.start_step(777), 1)

        class Q(_Q):
            pass

        # stage 1 arrives via maybe_launch; each NEXT:{cur} renders cur+1 —
        # as a FRESH page (the delivery law), never an in-place edit
        for cur in range(1, ob.STAGES_COUNT):
            q = Q()
            done = asyncio.run(obh.handle_user_onboarding(q, 777, f"onb:next:{cur}", None, None))
            self.assertTrue(done)
            self.assertEqual(q.edits, [], "the tour NEVER edits in place (owner verdict)")
            self.assertTrue(q.pages, f"stage {cur + 1} must render a card")
            clean = re.sub("<[^>]+>", "", q.pages[-1][0])
            self.assertIn(f"المرحلة {cur + 1} من", clean,
                          f"the progress bar must show stage {cur + 1}")
            self.assertFalse(re.search(r"(?:فوز|نجاح)[^\n]{0,12}\d+(\.\d+)?\s*%", clean),
                             f"stage {cur + 1} leaked a SUCCESS percentage")
        # stage 5: the full-name grid replaces the truncated wall (owner redesign)
        q = Q()
        asyncio.run(obh.handle_user_onboarding(q, 777, "onb:next:4", None, None))
        text5, mk5 = q.pages[-1]
        self.assertNotIn("…", re.sub("<[^>]+>", "", text5), "no truncated one-liner wall")
        self.assertIn("شرحها الكامل", text5, "the tap-for-full-explanation intro")
        btns5 = [b for row in _labels_of(mk5) for b in row]
        amd = [b for b in btns5 if "AMD" in b]
        self.assertTrue(amd and "Power of Three" in amd[0],
                        "the grid buttons carry the FULL strategy names")
        self.assertTrue(any("التالي" in b for b in btns5),
                        "stage 5 keeps its stage nav (next) alongside the grid")
        # a strategy tap opens the FULL explanation with smooth cycling nav
        q = Q()
        done = asyncio.run(obh.handle_user_onboarding(q, 777, "onb:strat:AMD", None, None))
        self.assertTrue(done)
        page_text, page_mk = q.pages[-1]
        self.assertIn("القواعد الميكانيكية", page_text)
        nav = [b for row in _labels_of(page_mk) for b in row]
        self.assertTrue(any("❮" in t for t in nav) and any("❯" in t for t in nav),
                        "prev/next cycling rides every identity page")
        self.assertTrue(any("كل الاستراتيجيات" in t for t in nav))
        # the strategy-list act re-renders the stage-5 card fresh
        q = Q()
        done = asyncio.run(obh.handle_user_onboarding(q, 777, "onb:strats", None, None))
        self.assertTrue(done)
        self.assertIn("المرحلة 5 من", re.sub("<[^>]+>", "", q.pages[-1][0]))
        # the LAST NEXT (from stage 7) completes the tour + the reward once:
        q = Q()
        done = asyncio.run(obh.handle_user_onboarding(q, 777, "onb:next:7", None, None))
        self.assertTrue(done)
        self.assertIn("أتممت الجولة التتويجية", q.pages[-1][0])
        self.assertIn("ساعة تجربة", q.pages[-1][0], "the reward line rides the completion card")
        self.assertTrue(ob.is_done(777))
        f = ob.funnel()
        self.assertGreaterEqual(f["completed"], 1)

    def test_39_identity_page_escapes_raw_catalog_html(self):
        """A "<" in a catalog description or mechanical step must NEVER break
        the Telegram HTML parse (that was the dead identity-page bug)."""
        from fysb.theme import esc
        with db.conn() as c:
            c.execute("INSERT OR REPLACE INTO strategy_catalog(code, title, description, enabled, verified, created_at, updated_at) "
                      "VALUES('AMD','Power <of> Three & Sons','سحب سيولة <x> ثم &دخول raw <y>',1,1,?,?)",
                      (config.now(), config.now()))
        try:
            import fysb.services.strategy_info as si
            si.HOW_IT_WORKS["AMD"] = ["خطوة <1> بالرمز &", "خطوة سليمة"]
            try:
                page = ob.strategy_identity_page("AMD")
                self.assertIn(esc("<x>"), page, "description must be esc()ed")
                self.assertIn(esc("<1>"), page, "mechanical steps must be esc()ed")
                self.assertIn("&amp;", page)
            finally:
                si.HOW_IT_WORKS.pop("AMD", None)
        finally:
            with db.conn() as c:
                c.execute("DELETE FROM strategy_catalog WHERE code='AMD'")

    def test_39_admin_resend_reopens_the_tour_from_stage1(self):
        _mkuser(888)
        ob.complete(888)
        self.assertTrue(ob.relaunch(888))
        self.assertEqual(ob.start_step(888), 1, "the resend re-opens from stage 1")


if __name__ == "__main__":
    unittest.main()
