"""v8.28.2 acceptance — «أصلح الأخطاء السابقة كاملاً + رسالة التحديث».

The deep audit (docs/DEEP_AUDIT_v8281_REPORT.md) found five dormant NameError
bombs (A1-A5) and four logic defects (B1-B4). This suite proves each one DEAD:

  * A1  charts.py            — the 4-attempt chart recovery chain survives its
                               own failure logging (log was undefined);
  * A2  zone_registry.py     — the SELL branch of the limit-zone gate parses
                               (`hi`, not `high`) — every SELL limit is now
                               actually gated;
  * A3  inputs.py            — the referrer's commission notice imports its
                               keyboard module (the swallow ate it for years);
  * A4  admin_trading.py     — the fresh-page confirmation OPENS (tracker
                               imported);
  * A5  admin_partners.py    — the partner analysis chart guard logs, the page
                               survives;
  * B1  analytics.py         — the gold CFD double-price line reaches the card;
  * B2  risk.py              — _parse_ok parses;
  * B3  bottom_kb.py         — per-scope placeholders («أوامر المستخدم…» /
                               «أوامر الشريك…» / «أوامر الإدارة…»);
  * B4  bottom_kb.py         — a 13+ row page keeps its honest inline delivery
                               (the size guard);
  * D1/D3 updater.py         — transient network failures RETRY (3 attempts,
                               backoff), definitive 404 does not; the /update
                               error card speaks ARABIC (no raw URLError).
"""
from __future__ import annotations

import asyncio
import importlib
import os
import sys
import tempfile
import socket
import unittest
import urllib.error
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401

from fysb import config, db
from fysb.ui import keyboards as kb

try:
    from tests.test_v8250_bottom_kb import DBTestCase
except Exception:                                            # pragma: no cover
    DBTestCase = unittest.TestCase


def _run(coro):
    return asyncio.run(coro)


class TestNameErrorBombs(unittest.TestCase):
    """A1-A5 + B1/B2: every audited bomb is dead at the source level."""

    def test_00_pyflakes_zero_undefined_names(self):
        """The audit's own instrument: pyflakes reports ZERO undefined names in
        the five repaired files (it caught every one of them)."""
        try:
            import pyflakes  # noqa: F401
            from pyflakes.api import check
            from pyflakes.reporter import Reporter
        except Exception:
            self.skipTest("pyflakes not installed")
        import io
        files = [
            "fysb/ui/charts.py",
            "fysb/engines/strategies/zone_registry.py",
            "fysb/handlers/inputs.py",
            "fysb/handlers/admin_trading.py",
            "fysb/handlers/admin_partners.py",
            "fysb/services/analytics.py",
            "fysb/engines/risk.py",
        ]
        for f in files:
            buf = io.StringIO()
            check(open(f, encoding="utf-8"), Reporter(buf, buf))
            out = buf.getvalue()
            self.assertNotIn("undefined name", out, f"{f} still carries a bomb:\n{out}")

    def test_10_chart_recovery_chain_survives_its_own_logging(self):
        """A1 — render fails → the 4 attempts run → (None, "") WITHOUT escaping
        (before the fix the first except raised NameError itself)."""
        from fysb.ui import charts

        self.assertTrue(hasattr(charts, "log"), "charts.py must own a logger")

        async def _boom(*a, **k):
            raise RuntimeError("render exploded")

        class _DeadBot:
            def send_photo(self, *a, **k):
                raise RuntimeError("send failed")

        an = {"symbol": "XAUUSD", "timeframe": "M15"}
        with patch.object(charts, "render_analysis_chart", _boom):
            png, cap = _run(charts.send_analysis_chart_photo(_DeadBot(), 77001, an))
        self.assertIsNone(png)
        self.assertEqual(cap, "")

    def test_12_zone_gate_sell_branch_is_gated(self):
        """A2 — a SELL supply-zone touch returns a real index (was NameError →
        the whole SELL half of limit signals skipped the gate)."""
        from fysb.engines.strategies.zone_registry import _zone_origin

        candles = [{"high": 2050.0, "low": 2048.0, "close": 2051.0}
                   for _ in range(5)]
        # newest candle wick reaches INTO the supply band from below
        candles[-1] = {"high": 2051.0, "low": 2049.5, "close": 2050.5}
        idx = _zone_origin(candles, (2050.0, 2052.0), "SELL", atr_v=1.0)
        self.assertEqual(idx, 4, "the SELL branch must parse and gate")

    def test_14_referrer_notice_imports_its_keyboard(self):
        """A3 — the affiliate block owns its kb import BEFORE the first use
        (static, positional — the swallow made this invisible for years)."""
        src = open("fysb/handlers/inputs.py", encoding="utf-8").read()
        anchor = src.find('aff_c = appr.get("affiliate_commission")')
        self.assertGreater(anchor, 0)
        region = src[anchor:anchor + 3000]
        i_import = region.find("from fysb.ui import keyboards as kb")
        i_use = region.find("kb.user_nav(")
        self.assertGreaterEqual(i_import, 0, "the block must import its keyboard")
        self.assertLess(i_import, i_use, "the import must precede the first kb use")

    def test_16_fresh_page_confirmation_opens(self):
        """A4 — admin_fresh_page renders its confirmation card (tracker import
        was missing → the whole destructive flow died at its first step)."""
        from fysb.handlers import admin_trading

        tmp = tempfile.mkdtemp()
        old_db, old_admin = config.DB_FILE, config.ADMIN_ID
        config.DB_FILE = os.path.join(tmp, "fresh.db")
        config.ADMIN_ID = 990401
        db.init_db()
        try:
            delivered: list = []

            async def _rt(text, reply_markup=None, **kw):
                delivered.append({"text": text, "kb": reply_markup})
                return SimpleNamespace(message_id=1)

            q = SimpleNamespace(
                data="a:freshpage",
                from_user=SimpleNamespace(id=990401, username="a", full_name="A"),
                message=SimpleNamespace(chat_id=990401, message_id=1, reply_text=_rt),
                answer=lambda *a, **k: None,
            )
            _run(admin_trading.admin_fresh_page(q, 990401, SimpleNamespace(user_data={}),
                                                SimpleNamespace()))
            self.assertTrue(delivered, "the confirmation page must be delivered")
            self.assertIn("الإشارات المحذوفة", delivered[-1]["text"])
        finally:
            config.DB_FILE = old_db
            config.ADMIN_ID = old_admin

    def test_18_partner_module_owns_a_logger(self):
        """A5 — the partner chart guard can log (module-level log exists)."""
        from fysb.handlers import admin_partners
        self.assertTrue(hasattr(admin_partners, "log"))
        admin_partners.log.warning("partner chart probe %s", "ok")   # must not raise

    def test_20_risk_parse_ok_parses(self):
        """B2 — the dormant datetime NameError is dead."""
        from fysb.engines import risk
        self.assertTrue(risk._parse_ok("2026-12-03T10:00:00+00:00"))
        self.assertTrue(risk._parse_ok("2026-12-03T10:00:00Z"))
        self.assertFalse(risk._parse_ok("not-a-date"))
        self.assertFalse(risk._parse_ok(None))


class TestLogicDefects(unittest.TestCase):
    """B1/B3/B4: the revived feature + the honest keyboards."""

    def test_30_gold_cfd_line_reaches_the_card(self):
        """B1 — the CFD approximation is merged AFTER the dict exists (the old
        write hit an unbound name and `pass` buried the feature)."""
        src = open("fysb/services/analytics.py", encoding="utf-8").read()
        i_capture = src.find("_cfd_value = None")
        i_dict = src.find('    analysis = {')
        i_merge = src.find('if _cfd_value:   # v8.28.2')
        self.assertGreater(i_capture, 0)
        self.assertGreater(i_dict, i_capture, "the capture precedes the dict")
        self.assertGreater(i_merge, i_dict, "the merge follows the dict creation")

    def test_32_placeholders_per_scope(self):
        """B3 — the input hint names the owner's world (was admin text on
        every user's and partner's phone)."""
        from fysb.handlers import bottom_kb
        self.assertEqual(bottom_kb._placeholder("a"), "أوامر الإدارة…")
        self.assertEqual(bottom_kb._placeholder("u"), "أوامر المستخدم…")
        self.assertEqual(bottom_kb._placeholder("p"), "أوامر الشريك…")

        u_kb = bottom_kb.user_reply_keyboard(auto_on=True)
        self.assertEqual(getattr(u_kb, "input_field_placeholder", None), "أوامر المستخدم…")

        a_kb = bottom_kb.admin_reply_keyboard()
        self.assertEqual(getattr(a_kb, "input_field_placeholder", None), "أوامر الإدارة…")

        # a converted USER page carries the USER hint; a PARTNER page his own
        u_page = kb.user_menu()
        u_conv = bottom_kb.reply_markup_from_inline(u_page)
        self.assertIsNotNone(u_conv)
        self.assertEqual(getattr(u_conv, "input_field_placeholder", None), "أوامر المستخدم…")

        p_page = kb.InlineKeyboardMarkup([
            [kb.InlineKeyboardButton("📈 إحصائيات القناة", callback_data="p:stats")],
            [kb.InlineKeyboardButton("🏠 لوحة الشريك", callback_data="p:home")],
        ])
        p_conv = bottom_kb.reply_markup_from_inline(p_page)
        self.assertIsNotNone(p_conv)
        self.assertEqual(getattr(p_conv, "input_field_placeholder", None), "أوامر الشريك…")

    def test_34_size_guard_thirteen_rows_stay_inline(self):
        """B4 — a 13-row page keeps its inline delivery (a bottom keyboard
        taller than the screen would be truncated silently)."""
        from fysb.handlers import bottom_kb
        page = kb.InlineKeyboardMarkup(
            [[kb.InlineKeyboardButton(f"بند {i}", callback_data=f"u:item{i}")]
             for i in range(13)])
        self.assertIsNone(bottom_kb.reply_markup_from_inline(page))
        small = kb.InlineKeyboardMarkup(
            [[kb.InlineKeyboardButton(f"بند {i}", callback_data=f"u:item{i}")]
             for i in range(11)])
        self.assertIsNotNone(bottom_kb.reply_markup_from_inline(small))


class TestUpdateNetworkResilience(unittest.TestCase):
    """D1/D3 — the /update error card is Arabic and the network flaps retry."""

    def test_40_transient_failures_retry_three_times(self):
        import updater
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise urllib.error.URLError(
                    ConnectionResetError(104, "Connection reset by peer"))
            return "SUCCESS"

        with patch.object(updater.time, "sleep", lambda s: None):
            self.assertEqual(updater._retry_net(flaky), "SUCCESS")
        self.assertEqual(calls["n"], 3)

    def test_41_definitive_404_never_retries(self):
        import updater
        calls = {"n": 0}

        def dead():
            calls["n"] += 1
            raise urllib.error.HTTPError("u", 404, "not found", {}, None)

        with patch.object(updater.time, "sleep", lambda s: None):
            with self.assertRaises(urllib.error.HTTPError):
                updater._retry_net(dead)
        self.assertEqual(calls["n"], 1, "a verdict is not retried")

    def test_42_update_error_card_speaks_arabic(self):
        import updater
        reset = urllib.error.URLError(ConnectionResetError(104, "Connection reset by peer"))
        ar = updater._ar_net_reason(reset)
        self.assertIn("قُطع", ar)
        self.assertIn("مزود", ar)
        self.assertIn("أعِد المحاولة", ar)
        timeout_ar = updater._ar_net_reason(urllib.error.URLError(socket.timeout("timed out")))
        self.assertIn("مهلة", timeout_ar)
        # the card the owner sees comes from self_update's detail — Arabic only.
        # v8.28.2 CI-fix: the ATOM-feed fallback must be hermetic too — on an
        # open-network runner the real feed answers and the card would lie
        # with «no_update» instead of the honest Arabic outage.
        def _boom(*a, **k):
            raise reset
        with patch.object(updater, "_get_json_once", _boom), \
             patch.object(updater, "latest_tag_from_feed", _boom), \
             patch.object(updater, "asset_exists", lambda url: False), \
             patch.object(updater, "_config", lambda: ("ForexYemeni", "ForexYemeni_Bot", "ForexYemeni1.zip")), \
             patch.object(updater.time, "sleep", lambda s: None):
            res = updater.self_update()
        self.assertEqual(res["status"], "error")
        self.assertIn("قُطع", res["detail"], "the card must be Arabic")
        self.assertNotIn("URLError", res["detail"], "no raw English error on the card")


class TestVersion(unittest.TestCase):
    def test_50_version_bumped(self):
        self.assertEqual(config.VERSION, "8.28.2")
        html = open("docs/admin/index.html", encoding="utf-8").read()
        self.assertIn("8.28.2", html)


if __name__ == "__main__":
    unittest.main()
