"""v8.28.5 — «التدقيق المؤسسي» لمحرك تتبع الإشارات — the mandated audit suite.

The owner's institutional order: every tracking update must be mathematically
exact, market-data faithful, and free of any fabricated-profit claim.

The canonical example (owner's own numbers) drives several tests:
  XAUUSD BUY  entry=3730.43  SL=3716.28  TP1=3758.73  TP2=3777.40  TP3=3794.10
  risk = 14.15 price = 141.5 pips (pip 0.10)
  TP1 = 283.0 pips → +2.00R → $28.30 @ 0.01 lot (contract 100 oz)
  TP2 = 469.7 pips → +3.32R     TP3 = 636.7 pips → +4.50R

All 15 mandated scenarios are covered, plus lifetime-extreme persistence and
DB-integrity checks. Every expected number is independently recomputable.
"""
from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401

from fysb import config, db, instruments
from fysb.engines import tracker

from tests.test_v8250_bottom_kb import DBTestCase

BASE = datetime.utcnow().replace(second=0, microsecond=0)
SIG = dict(symbol="XAUUSD", direction="BUY", timeframe="M15",
           entry=3730.43, stop=3716.28, tp1=3758.73, tp2=3777.40, tp3=3794.10)
PIP = 0.1
BUF = 2.0 * PIP          # XAUUSD TP confirmation buffer = 2 pips


def _cdt(mins: int, offset: int = 0) -> str:
    return (BASE - timedelta(minutes=offset) + timedelta(minutes=mins)).strftime("%Y-%m-%d %H:%M:%S")


class TrackingAuditCase(DBTestCase):
    def _seed(self, created_min_ago: int = 60, **over) -> dict:
        created = _cdt(0, offset=created_min_ago)
        row = dict(SIG, status="ACTIVE", source="AUTO", strategy="AMD", score=83,
                   created_at=created, rr=2.0)
        row.update(over)
        with db.conn() as c:
            cur = c.execute("""INSERT INTO signals(symbol,direction,timeframe,entry,stop,tp1,tp2,tp3,
                               targets,rr,score,strategy,reason,status,source,created_at)
                               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (row["symbol"], row["direction"], row["timeframe"], row["entry"],
                             row["stop"], row["tp1"], row["tp2"], row["tp3"], "T1", row["rr"],
                             row["score"], row["strategy"], "audit", row["status"], row["source"],
                             row["created_at"]))
            sid = int(cur.lastrowid)
            c.execute("INSERT INTO signal_deliveries(signal_id,user_id,chat_id,delivered_at) VALUES(?,?,?,?)",
                      (sid, 777, "777", created))
        return self._fetch(sid)

    def _fetch(self, sid: int) -> dict:
        with db.conn() as c:
            return dict(c.execute("SELECT * FROM signals WHERE id=?", (sid,)).fetchone())

    def _run(self, candles: list[dict]):
        payload = {"values": candles, "last_candle_iso": candles[-1]["datetime"] if candles else ""}
        with patch.object(tracker.market_data, "fetch_candles", return_value=payload), \
                patch.object(tracker.market_data, "is_stale", return_value=False):
            return tracker.check_open_signals(api_key="test")

    def _card(self, res, marker: str) -> str:
        """The TRANSITION card containing `marker` — the fill card always
        precedes it in the same pass, so index-0 assertions are wrong."""
        texts = [t for _, t in res["notifications"]]
        return next((t for t in texts if marker in t), "")

    def _buy_fill_candles(self, sig) -> list[dict]:
        """Birth candle (no fill) + fill candle (low dips below entry)."""
        return [
            {"datetime": sig["created_at"], "open": 3731.0, "high": 3732.5, "low": 3730.9, "close": 3731.5},
            {"datetime": _cdt(5, offset=60), "open": 3731.0, "high": 3732.0, "low": 3729.5, "close": 3731.0},
        ]


class TestMathConversions(TrackingAuditCase):
    def test_01_owner_example_math_is_exact(self):
        """141.5 risk pips · 283/469.7/636.7 target pips · 2.00/3.32/4.50R."""
        s = instruments.spec("XAUUSD")
        self.assertEqual(s.pip_size, 0.1)
        self.assertEqual(s.contract_size, 100)
        risk_p = instruments.pips("XAUUSD", SIG["entry"], SIG["stop"])
        self.assertAlmostEqual(risk_p, 141.5, places=6)
        for lvl, expect_pips, expect_r in ((SIG["tp1"], 283.0, 2.0), (SIG["tp2"], 469.7, 3.3194), (SIG["tp3"], 636.7, 4.4996)):
            p = instruments.pips("XAUUSD", SIG["entry"], lvl)
            self.assertAlmostEqual(p, expect_pips, places=1)
            self.assertAlmostEqual(p / risk_p, expect_r, places=3)

    def test_02_usd_at_lots_001_005_01_1(self):
        """Profit = Δprice × ContractSize × Lots — the owner's table."""
        pips_to_tp1 = instruments.pips("XAUUSD", SIG["entry"], SIG["tp1"])
        for lots, expect in ((0.01, 28.30), (0.05, 141.50), (0.10, 283.00), (1.0, 2830.00)):
            self.assertAlmostEqual(instruments.usd_move("XAUUSD", pips_to_tp1, lots), expect, places=2)

    def test_03_pips_points_ticks_conversions(self):
        dist = 28.30
        self.assertAlmostEqual(instruments.pips("XAUUSD", 0.0, dist), 283.0, places=6)
        self.assertAlmostEqual(instruments.points("XAUUSD", 0.0, dist), 2830.0, places=6)
        # point (tick) = 0.01 → pips = points/10 for gold
        self.assertAlmostEqual(instruments.pips("XAUUSD", 0.0, dist) * 10,
                               instruments.points("XAUUSD", 0.0, dist), places=6)

    def test_04_broker_spec_differences_follow_the_row(self):
        """A broker measuring gold in 0.01 pips with a 10-oz contract gets its
        OWN honest math — never the default table."""
        row = {"symbol": "XAUUSD", "pip_size": 0.01, "digits": 2, "contract_size": 10,
               "category": "metal", "spread_pips": 25.0}
        p = instruments.pips("XAUUSD", SIG["entry"], SIG["tp1"], row)
        self.assertAlmostEqual(p, 2830.0, places=6)     # 28.30 / 0.01
        usd = instruments.usd_move("XAUUSD", p, 0.10, row)
        self.assertAlmostEqual(usd, 28.30, places=2)    # 2830 × 0.01 × 10 × 0.1


class TestLifecycleBUY(TrackingAuditCase):
    def test_05_buy_hits_tp1_card_is_the_mandated_math_card(self):
        sig = self._seed()
        candles = self._buy_fill_candles(sig) + [
            {"datetime": _cdt(10, offset=60), "open": 3732.0, "high": 3761.0, "low": 3731.0, "close": 3759.0},
        ]
        res = self._run(candles)
        self.assertEqual(res["stats"]["updated"], 1)
        t = self._card(res, "سعر الهدف")
        self.assertTrue(t, "the TP1 transition must notify")
        # the mandated unified math card — every number auto-generated
        self.assertIn("تحقق الهدف الأول", t) and self.assertIn("TP1", t)
        self.assertIn("+283.0 Pips", t)
        self.assertIn("+2.00R", t)
        self.assertIn("+28.30$ لكل 0.01 لوت", t)
        self.assertIn("الربح النظري", t)
        self.assertIn("أقصى سعر مسجل", t)
        self.assertIn("الأهداف المتبقية", t) and self.assertIn("TP2: 3,777.40", t) and self.assertIn("TP3: 3,794.10", t)
        self.assertIn("وقف تعادل <b>افتراضي</b>", t)
        self.assertIn("الأرباح المعروضة نموذجية قبل تكاليف التنفيذ", t)
        self.assertIn("الجودة عند الإصدار", t) and self.assertIn("83/100", t)
        self.assertIn("AMD", t)
        # the documentation record: hit time/price + lifetime extremes
        row = self._fetch(sig["id"])
        self.assertEqual(row["status"], "TP1_HIT")
        self.assertEqual(row["hit_tp"], 1)
        self.assertAlmostEqual(row["pips_result"], 283.0, places=6)
        self.assertAlmostEqual(row["tp1_hit_px"], 3758.73, places=6)
        self.assertTrue(row["tp1_hit_at"])
        self.assertGreaterEqual(row["max_fav_pips"], 305.0)   # high 3761 → 305.7 pips

    def test_06_buy_progression_tp2_then_tp3_with_records(self):
        sig = self._seed()
        candles = self._buy_fill_candles(sig) + [
            {"datetime": _cdt(10, offset=60), "open": 3732.0, "high": 3779.0, "low": 3731.0, "close": 3770.0},
            {"datetime": _cdt(15, offset=60), "open": 3779.0, "high": 3796.0, "low": 3777.0, "close": 3790.0},
        ]
        self._run(candles)
        row = self._fetch(sig["id"])
        self.assertEqual(row["status"], "TP3_HIT")
        self.assertAlmostEqual(row["pips_result"], 636.7, places=6)
        self.assertAlmostEqual(row["tp2_hit_px"], 3777.40, places=6)
        self.assertAlmostEqual(row["tp3_hit_px"], 3794.10, places=6)
        self.assertTrue(row["tp2_hit_at"] and row["tp3_hit_at"])
        # TP1 was banked in the same pass — documented too, never rewritten later
        self.assertAlmostEqual(row["tp1_hit_px"], 3758.73, places=6)

    def test_07_independent_r_per_target_tp2_is_332(self):
        """The risk leg is never reused as a profit: TP2 R = 46.97/14.15 = 3.32."""
        sig = self._seed()
        candles = self._buy_fill_candles(sig) + [
            {"datetime": _cdt(10, offset=60), "open": 3732.0, "high": 3779.0, "low": 3731.0, "close": 3775.0},
        ]
        res = self._run(candles)
        t = self._card(res, "سعر الهدف")
        self.assertIn("TP2", t)
        self.assertIn("+469.7 Pips", t)
        self.assertIn("+3.32R", t)

    def test_08_buy_stopped_out_minus_1r_no_rebranding(self):
        sig = self._seed()
        candles = self._buy_fill_candles(sig) + [
            {"datetime": _cdt(10, offset=60), "open": 3729.0, "high": 3731.0, "low": 3726.0, "close": 3727.0},
            {"datetime": _cdt(15, offset=60), "open": 3727.0, "high": 3728.0, "low": 3722.0, "close": 3723.0},
            {"datetime": _cdt(20, offset=60), "open": 3723.0, "high": 3724.0, "low": 3718.0, "close": 3719.0},
            {"datetime": _cdt(25, offset=60), "open": 3719.0, "high": 3720.0, "low": 3715.8, "close": 3716.2},
        ]
        res = self._run(candles)
        t = self._card(res, "ضرب وقف الخسارة")
        self.assertIn("-141.5 pips", t)
        self.assertIn("-1.00R", t)
        self.assertAlmostEqual(self._fetch(sig["id"])["pips_result"], -141.5, places=6)

    def test_09_tp1_then_retrace_to_entry_is_virtual_be(self):
        sig = self._seed()
        candles = self._buy_fill_candles(sig) + [
            {"datetime": _cdt(10, offset=60), "open": 3732.0, "high": 3761.0, "low": 3731.0, "close": 3755.0},
            {"datetime": _cdt(15, offset=60), "open": 3740.0, "high": 3741.0, "low": 3729.0, "close": 3730.0},
        ]
        res = self._run(candles)
        t = self._card(res, "إغلاق تعادل افتراضي")
        row = self._fetch(sig["id"])
        self.assertEqual(row["status"], "TP1_HIT")     # BE close keeps the banked win
        self.assertTrue(row["closed_at"], "the BE follow-up close is terminal")
        self.assertIn("إغلاق تعادل افتراضي", t)
        self.assertNotIn("مضمون", t)                   # the banned absolute claim
        self.assertIn("ليس تنفيذاً لدى الوسيط", t) and self.assertIn("التعادل الافتراضي داخل البوت", t)

    def test_10_target_overshot_between_updates_banks_at_plan_level(self):
        sig = self._seed()
        candles = self._buy_fill_candles(sig) + [
            {"datetime": _cdt(30, offset=60), "open": 3735.0, "high": 3801.0, "low": 3734.0, "close": 3798.0},
        ]
        self._run(candles)
        row = self._fetch(sig["id"])
        self.assertEqual(row["status"], "TP3_HIT")
        self.assertAlmostEqual(row["pips_result"], 636.7, places=6)   # banked at the LEVEL, not the overshoot

    def test_11_same_candle_tp_and_sl_resolves_conservatively(self):
        """A candle spanning both levels NEVER assumes intrabar order — SL first."""
        sig = self._seed()
        candles = self._buy_fill_candles(sig) + [
            {"datetime": _cdt(10, offset=60), "open": 3730.0, "high": 3762.0, "low": 3716.0, "close": 3720.0},
        ]
        self._run(candles)
        row = self._fetch(sig["id"])
        self.assertEqual(row["status"], "SL_HIT")
        self.assertAlmostEqual(row["pips_result"], -141.5, places=6)


class TestLifecycleSELL(TrackingAuditCase):
    def test_12_sell_tp1_with_bid_ask_discipline(self):
        sig = self._seed(direction="SELL", stop=3744.58, tp1=3702.13, tp2=3683.46, tp3=3666.76)
        candles = [
            {"datetime": sig["created_at"], "open": 3729.0, "high": 3731.0, "low": 3728.0, "close": 3729.5},
            {"datetime": _cdt(5, offset=60), "open": 3729.0, "high": 3731.5, "low": 3729.0, "close": 3730.0},
            {"datetime": _cdt(10, offset=60), "open": 3728.0, "high": 3729.0, "low": 3701.0, "close": 3702.0},
        ]
        res = self._run(candles)
        t = self._card(res, "سعر الهدف")
        self.assertIn("تحقق الهدف الأول", t)
        self.assertIn("+283.0 Pips", t)                # |3702.13-3730.43|/0.1
        self.assertIn("+2.00R", t)
        row = self._fetch(sig["id"])
        self.assertEqual(row["status"], "TP1_HIT")
        self.assertAlmostEqual(row["tp1_hit_px"], 3702.13, places=6)

    def test_13_sell_spread_guard_blocks_a_graze(self):
        """A SELL TP touch must PENETRATE beyond the realistic Ask spread — a
        one-tick graze above tp1-eff never banks."""
        sig = self._seed(direction="SELL", stop=3744.58, tp1=3702.13, tp2=3683.46, tp3=3666.76)
        candles = [
            {"datetime": sig["created_at"], "open": 3729.0, "high": 3731.0, "low": 3728.0, "close": 3729.5},
            {"datetime": _cdt(5, offset=60), "open": 3729.0, "high": 3731.5, "low": 3729.0, "close": 3730.0},
            {"datetime": _cdt(10, offset=60), "open": 3728.0, "high": 3729.0, "low": 3702.00, "close": 3702.30},
        ]
        res = self._run(candles)
        row = self._fetch(sig["id"])
        self.assertEqual(row["status"], "RUNNING", "the graze must not bank (spread guard)")
        self.assertEqual([t for _, t in res["notifications"] if "تحقق الهدف" in t], [],
                         "no TP notification may fire for a spread-guarded graze")


class TestHonestyAndIdempotency(TrackingAuditCase):
    def test_14_no_duplicate_notification_ever(self):
        sig = self._seed()
        candles = self._buy_fill_candles(sig) + [
            {"datetime": _cdt(10, offset=60), "open": 3732.0, "high": 3761.0, "low": 3731.0, "close": 3759.0},
        ]
        first = self._run(candles)
        n_first = len(first["notifications"])
        self.assertGreater(n_first, 0)
        second = self._run(candles)          # same data re-fed — terminal now
        self.assertEqual(second["notifications"], [], "a settled signal must never re-notify")
        third = self._run(candles)           # and again
        self.assertEqual(third["notifications"], [])
        self.assertEqual(self._fetch(sig["id"])["hit_tp"], 1)   # banked exactly once

    def test_15_data_outage_then_recovery_is_honest(self):
        sig = self._seed()
        payload = {"values": self._buy_fill_candles(sig), "last_candle_iso": _cdt(5, offset=60)}
        with patch.object(tracker.market_data, "fetch_candles",
                          side_effect=RuntimeError("تعذر جلب شموع التتبع")), \
                patch.object(tracker.market_data, "is_stale", return_value=False):
            res = tracker.check_open_signals(api_key="test")
        self.assertEqual(res["stats"]["errors"], 1)
        self.assertEqual(res["notifications"], [], "no outcome may be fabricated from nothing")
        self.assertEqual(self._fetch(sig["id"])["status"], "ACTIVE")   # untouched, honest
        # recovery: the same candles now bank the fill + TP1 exactly once
        candles = self._buy_fill_candles(sig) + [
            {"datetime": _cdt(10, offset=60), "open": 3732.0, "high": 3761.0, "low": 3731.0, "close": 3759.0},
        ]
        res2 = self._run(candles)
        self.assertEqual(self._fetch(sig["id"])["status"], "TP1_HIT")
        self.assertGreater(len(res2["notifications"]), 0)

    def test_16_no_duplicate_price_update_leaves_state_clean(self):
        """A re-run of the SAME payload over an OPEN (not yet banked) signal
        must not spam, flip states, or invent transitions."""
        sig = self._seed()
        candles = self._buy_fill_candles(sig)
        r1 = self._run(candles)
        r2 = self._run(candles)
        self.assertEqual(r2["stats"]["updated"], 0, "the same data must never re-update")
        self.assertEqual(r2["notifications"], [])
        self.assertEqual(self._fetch(sig["id"])["status"], "RUNNING")
        self.assertTrue(self._fetch(sig["id"])["filled_at"])

    def test_17_virtual_be_never_claims_broker_execution(self):
        sig = self._seed()
        candles = self._buy_fill_candles(sig) + [
            {"datetime": _cdt(10, offset=60), "open": 3732.0, "high": 3761.0, "low": 3731.0, "close": 3759.0},
        ]
        res = self._run(candles)
        t = self._card(res, "سعر الهدف")
        self.assertIn("افتراضي", t)
        self.assertIn("ليس تعديلاً فعلياً لدى الوسيط", t)
        for banned in ("مضمون", "لا خسارة أبداً", "مؤمّنة عند الدخول"):
            self.assertNotIn(banned, t)
        self.assertIn("الأرباح المعروضة نموذجية قبل تكاليف التنفيذ", t)

    def test_18_lock_card_is_virtual_and_numbered(self):
        """+$5 documented touch → the LOCK card speaks of a VIRTUAL follow-up
        floor, carries R, and keeps the signals-center numbering."""
        sig = self._seed()
        candles = self._buy_fill_candles(sig) + [
            {"datetime": _cdt(10, offset=60), "open": 3732.0, "high": 3755.0, "low": 3731.0, "close": 3754.0},
            {"datetime": _cdt(15, offset=60), "open": 3754.0, "high": 3755.0, "low": 3735.1, "close": 3736.0},
        ]
        res = self._run(candles)
        texts = [t for _, t in res["notifications"]]
        lock_text = next((t for t in texts if "التأمين فعّل" in t), "")
        self.assertTrue(lock_text, "the lock close must fire its own honest card")
        self.assertIn("افتراضي للمتابعة داخل البوت فقط", lock_text)
        self.assertIn("ليس تعديلاً فعلياً لدى الوسيط", lock_text)
        row = self._fetch(sig["id"])
        self.assertEqual(row["status"], "LOCKED_50")
        self.assertGreater(row["locked_pips"], 40.0)   # $5 / $0.1 per pip = 50 gold pips
        self.assertTrue(row["profit_50_hit"])

    def test_19_db_integrity_and_progress_clamps(self):
        """Migrations are additive; legacy rows keep every value; the live
        progress bar clamps honestly (never negative, never >100%)."""
        sig = self._seed()
        with db.conn() as c:
            c.execute("UPDATE signals SET pips_result=123.4, status='RUNNING', filled_at=? WHERE id=?",
                      (sig["created_at"], sig["id"]))
        db.init_db()   # re-run migrations on the SAME db — must be additive only
        row = self._fetch(sig["id"])
        self.assertEqual(row["pips_result"], 123.4)
        self.assertEqual(row["status"], "RUNNING")
        self.assertEqual(row["tp1_hit_at"], "")        # new columns default-empty
        s = dict(SIG)
        bar = tracker._live_tp_progress_bar(s, 3798.0)
        self.assertIn("100%", bar)
        self.assertIn("0%", tracker._live_tp_progress_bar(s, 3720.0))
        self.assertNotIn("-0%", tracker._live_tp_progress_bar(s, 3720.0))


    def test_20_losing_trade_never_locks_a_fake_profit(self):
        """THE audit catch (v8.28.5): the old arming measured the BARE absolute
        distance — a BUY 64 pips UNDER its entry «armed» the lock above the
        entry and the next losing candle closed LOCKED_50 at a fabricated +50
        pips instead of the honest stop-out. A losing price can never arm."""
        sig = self._seed()
        candles = self._buy_fill_candles(sig) + [
            {"datetime": _cdt(10, offset=60), "open": 3729.0, "high": 3731.0, "low": 3726.0, "close": 3727.0},
            {"datetime": _cdt(15, offset=60), "open": 3727.0, "high": 3728.0, "low": 3722.0, "close": 3723.0},
            {"datetime": _cdt(20, offset=60), "open": 3723.0, "high": 3724.0, "low": 3718.0, "close": 3719.0},
            {"datetime": _cdt(25, offset=60), "open": 3719.0, "high": 3720.0, "low": 3715.8, "close": 3716.2},
        ]
        res = self._run(candles)
        row = self._fetch(sig["id"])
        self.assertEqual(row["status"], "SL_HIT",
                         "a stopped-out trade must never be re-branded LOCKED_50")
        self.assertAlmostEqual(row["pips_result"], -141.5, places=6)
        self.assertEqual(row["profit_50_hit"], 0, "no lock was armed on adverse travel")
        texts = [t for _, t in res["notifications"]]
        self.assertFalse(any("التأمين فعّل" in t for t in texts), "no fake lock card")


if __name__ == "__main__":
    unittest.main()
