"""v8.28.4 acceptance — «البطاقة الصادقة»: plan cards render the LIVE catalog
scope (enabled=1 AND verified=1), never the raw stored lists.

The owner's exact bug: closing a market/strategy from admin left the VIP
membership card advertising «الأسواق المفتوحة لك (37)» with dead names —
the card promised what the pickers correctly refused to deliver. Now:

  * plan_live_scope() intersects stored lists with the three live catalogs
    (ALL resolves to the live catalog itself) and reports closed names;
  * the active membership card shows live counts + an honest
    «موقوف مؤقتاً من الإدارة» line naming what was closed;
  * a fully-closed plan says the whole truth instead of fake lists;
  * the shop preview and the upgrade comparison counts are live too;
  * the stored plan rows are NEVER mutated — reopening restores everything.
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401

from fysb import config, db
from fysb.services import subscriptions as subs
from fysb.ui.cards import render_active_subscribed_plan_card, render_plan_card, render_luxury_upgrade_card

from tests.test_v8250_bottom_kb import DBTestCase


def _plan(**over) -> dict:
    p = dict(code="PRO", title="باقة المحترفين", price=29, currency="USD", duration_days=30,
             markets="XAUUSD,BTCUSD,EURUSD", timeframes="M15,H1",
             strategies="ICT,WYCKOFF,SMC", min_score=70,
             max_signals_per_day=10, max_analyses_per_day=15, enabled=1)
    p.update(over)
    return p


def _close_market(sym: str) -> None:
    with db.conn() as c:
        c.execute("UPDATE market_catalog SET enabled=0 WHERE symbol=?", (sym,))


def _close_strategy(code: str) -> None:
    with db.conn() as c:
        c.execute("UPDATE strategy_catalog SET enabled=0 WHERE code=?", (code,))


class TestHonestPlanCard(DBTestCase):
    def test_30_closed_market_vanishes_and_the_warning_names_it(self):
        """The owner's exact scenario: a closed market leaves the card + the
        honest closure line counts and promises the automatic return."""
        p = _plan()
        _close_market("BTCUSD")
        card = render_active_subscribed_plan_card(p, active_sub={"ends_at": "2026-12-28 09:45"}, sig_used=0, anl_used=0)
        self.assertNotIn("BTCUSD", card, "the closed market must vanish from the card")
        self.assertIn("XAUUSD", card)
        self.assertIn("(2)", card, "the live count replaces the stored (3)")
        self.assertIn("موقوف مؤقتاً من الإدارة", card)
        self.assertIn("1 سوق", card)

    def test_31_closed_strategy_vanishes_with_the_warning(self):
        p = _plan()
        _close_strategy("WYCKOFF")
        card = render_active_subscribed_plan_card(p, active_sub=None, sig_used=0, anl_used=0)
        self.assertNotIn("WYCKOFF", card)
        self.assertIn("1 استراتيجية", card)

    def test_32_all_scope_resolves_to_the_live_catalog(self):
        """ALL/VIP wildcard = the live catalog itself — shrinking silently and
        honestly when the admin closes markets (the exact VIP contract)."""
        p = _plan(markets="ALL", timeframes="ALL", strategies="ALL")
        sc = subs.plan_live_scope(p)
        with db.conn() as c:
            live = {r["symbol"].upper() for r in c.execute(
                "SELECT symbol FROM market_catalog WHERE enabled=1 AND verified=1").fetchall()}
        self.assertEqual(set(sc["markets"]), live)
        self.assertEqual(sc["closed_markets"], [])
        _close_market("BTCUSD")
        sc2 = subs.plan_live_scope(p)
        self.assertNotIn("BTCUSD", sc2["markets"])
        self.assertEqual(sc2["closed_markets"], [], "ALL resolves live — nothing is 'closed' for this plan")

    def test_33_fully_closed_plan_tells_the_whole_truth(self):
        """A plan whose entire scope was closed gets the honest closure line —
        never fake empty lists, and never a lie about the subscription."""
        p = _plan()
        _close_market("XAUUSD"); _close_market("BTCUSD"); _close_market("EURUSD")
        _close_strategy("ICT"); _close_strategy("WYCKOFF"); _close_strategy("SMC")
        with db.conn() as c:
            c.execute("UPDATE timeframe_catalog SET enabled=0 WHERE code IN ('M15','H1')")
        card = render_active_subscribed_plan_card(p, active_sub=None, sig_used=0, anl_used=0)
        self.assertIn("كل مزايا باقتك موقوفة مؤقتاً", card)
        self.assertIn("لا يُحسب ذلك انتهاءً لاشتراكك", card)

    def test_34_shop_preview_and_upgrade_counts_are_live(self):
        """The shop preview sells what will be delivered; the upgrade
        comparison shows live counts, not stored ones."""
        p = _plan()
        _close_market("BTCUSD")
        shop = render_plan_card(p)
        self.assertNotIn("BTCUSD", shop)
        self.assertIn("XAUUSD", shop)
        up = render_luxury_upgrade_card("quota", _plan(code="FREE", markets="XAUUSD", strategies="ICT",
                                                       timeframes="M15", price=0), [p])
        self.assertIn("<code>2</code> سوق", up, "the comparison counts the LIVE markets (2), not the stored (3)")

    def test_35_scope_helper_never_mutates_stored_rows(self):
        """Reopening restores everything — the closure is a VIEW state, the
        stored plan/catalog rows remain exactly as the admin left them."""
        p = _plan()
        _close_market("BTCUSD")
        raw_before = p["markets"]
        subs.plan_live_scope(p)
        render_active_subscribed_plan_card(p, active_sub=None, sig_used=0, anl_used=0)
        with db.conn() as c:
            self.assertEqual(c.execute(
                "SELECT enabled FROM market_catalog WHERE symbol='BTCUSD'").fetchone()["enabled"], 0)
        self.assertEqual(p["markets"], raw_before, "the caller's dict is untouched")
        _close_market("XAUUSD"); _close_market("EURUSD")
        with db.conn() as c:
            c.execute("UPDATE market_catalog SET enabled=1 WHERE symbol='BTCUSD'")
        self.assertIn("BTCUSD", subs.plan_live_scope(p)["markets"],
                      "reopening restores the market automatically")


if __name__ == "__main__":
    unittest.main()
