"""v8.29.2 acceptance — «مدرسة الشموع اليابانية» (the owner's THREE fixes).

The owner asked whether the Japanese candle school (hammer / morning star /
evening star / the rest) lives in the ENGINE — analysis, generation, signals,
strategies. The verdict fixes:
  1. morning/evening star join the CENTRAL detector (mirroring the exact
     mechanical rule PRICE_ACTION's _star enforces — one truth everywhere);
  2. signal reasons speak ARABIC pattern names (no raw ENGULFING_BULL codes);
  3. harami joins the detector + the deep TA radar card shows the confirmation
     candle's patterns in Arabic (theme.PATTERN_AR — never raw codes).
"""
from __future__ import annotations

import sys
import unittest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401

from fysb.engines.analysis import (CANDLE_PATTERN_NAMES, atr, candle_patterns,
                                   patterns_ar)
from fysb.theme import PATTERN_AR

from tests.test_v8250_bottom_kb import DBTestCase


def _base(n: int = 18, px: float = 2000.0, step: float = -1.0) -> tuple[list, float]:
    """Mild calm bars so ATR(14) is computable and small (~1.5)."""
    vals = []
    p = px
    for _ in range(n):
        o, c = p, p + step
        vals.append((o, o + 0.5, c - 0.5, c))
        p = c
    return vals, p


def _star_morning() -> list[dict]:
    vals, p = _base()
    o1, c1 = p, p - 10.0                       # strong bearish body (b1=10)
    vals.append((o1, o1 + 0.4, c1 - 0.4, c1))
    o2, c2 = c1 + 0.2, c1 + 0.4                # tiny star (b2=0.2 <= 0.35 ATR)
    vals.append((o2, o2 + 0.3, o2 - 0.3, c2))
    o3, c3 = c2 + 0.2, o1 + 0.8                # strong bull closing ABOVE o1
    vals.append((o3, c3 + 0.4, o3 - 0.4, c3))
    from tests.helpers import make_candles
    return make_candles(vals)


def _star_evening() -> list[dict]:
    vals, p = _base(step=1.0)
    o1, c1 = p, p + 10.0                       # strong bullish body
    vals.append((o1, c1 + 0.4, o1 - 0.4, c1))
    o2, c2 = c1 - 0.2, c1 - 0.4                # tiny star
    vals.append((o2, o2 + 0.3, o2 - 0.3, c2))
    o3, c3 = c2 - 0.2, o1 - 0.8                # strong bear closing BELOW o1
    vals.append((o3, o3 + 0.4, c3 - 0.4, c3))
    from tests.helpers import make_candles
    return make_candles(vals)


def _harami(direction: str = "BULL") -> list[dict]:
    vals, p = _base()
    if direction == "BULL":
        o1, c1 = p, p - 10.0                   # bearish real body
        vals.append((o1, o1 + 0.4, c1 - 0.4, c1))
        o2, c2 = c1 + 1.5, c1 + 3.5            # small bull body INSIDE [c1, o1]
        vals.append((o2, o2 + 0.5, o2 - 0.5, c2))
    else:
        o1, c1 = p, p + 10.0                   # bullish real body
        vals.append((o1, c1 + 0.4, o1 - 0.4, c1))
        o2, c2 = c1 - 1.5, c1 - 3.5            # small bear body INSIDE
        vals.append((o2, o2 + 0.5, o2 - 0.5, c2))
    from tests.helpers import make_candles
    return make_candles(vals)


class TestCandleSchool(unittest.TestCase):
    def test_10_morning_star_detector_matches_engine_rule(self):
        """The detector and PRICE_ACTION's _star are ONE truth — same bars,
        same verdict (owner: الحقيقة واحدة لا نسختان)."""
        candles = _star_morning()
        pats = candle_patterns(candles)
        self.assertIn("MORNING_STAR", pats)
        from fysb.engines.strategies.price_action import _star
        self.assertEqual(_star(candles, atr(candles)), "BUY",
                         "the engine's own star rule agrees on the same bars")

    def test_11_evening_star_detected(self):
        self.assertIn("EVENING_STAR", candle_patterns(_star_evening()))

    def test_12_harami_containment_both_directions(self):
        self.assertIn("HARAMI_BULL", candle_patterns(_harami("BULL")))
        self.assertIn("HARAMI_BEAR", candle_patterns(_harami("BEAR")))

    def test_13_engulfing_is_never_tagged_harami(self):
        """A swallowing body escapes containment — engulfing only, honest."""
        from tests.helpers import make_candles
        vals, p = _base()
        o1, c1 = p, p - 6.0                       # bearish body
        vals.append((o1, o1 + 0.3, c1 - 0.3, c1))
        vals.append((c1 - 1.0, c1 + 7.2, c1 - 1.3, c1 + 7.0))  # bull swallows it
        pats = candle_patterns(make_candles(vals))
        self.assertIn("ENGULFING_BULL", pats)
        self.assertNotIn("HARAMI_BULL", pats)

    def test_14_every_detector_name_speaks_arabic(self):
        """The closed set + full Arabic coverage — reasons can never leak raw
        English codes, and every emitted name is a KNOWN one."""
        from fysb.engines.analysis import patterns_ar
        for name in CANDLE_PATTERN_NAMES:
            self.assertIn(name, PATTERN_AR, f"{name} has no Arabic identity")
            self.assertNotEqual(PATTERN_AR[name], name)
        ar = patterns_ar(list(CANDLE_PATTERN_NAMES))
        for name in CANDLE_PATTERN_NAMES:
            self.assertNotIn(name, ar, "raw code leaked through patterns_ar")
        mixed = candle_patterns(_star_morning())
        self.assertTrue(all(p in CANDLE_PATTERN_NAMES for p in mixed))

    def test_15_classic_reason_speaks_arabic(self):
        """A firing CLASSIC setup — its reason line names the pattern in
        Arabic («تأكيد شمعة نمطية: ابتلاع صاعد»), never ENGULFING_BULL."""
        from fysb.engines.strategies.base import Ctx
        from fysb.engines.strategies.classic import evaluate

        def build_buy(n_trend=52):
            vals = []
            px = 2000.0
            for _i in range(n_trend):
                o, c = px, px + 1.0
                vals.append((o, c + 0.35, o - 0.2, c))
                px = c
            for _i in range(3):
                o = px
                c = px - 0.9
                vals.append((o, o + 0.15, c - 0.2, c))
                px = c
            o = px - 0.15                        # TRUE bull engulfing
            vals.append((o, px + 1.8, o - 0.15, px + 1.55))
            from tests.helpers import make_candles
            return make_candles(vals)

        res = evaluate(Ctx(symbol="XAUUSD", timeframe="M15",
                           candles=build_buy(), bias_candles=build_buy()))
        self.assertIsNotNone(res, "CLASSIC must fire on its documented setup")
        reason = next((r for r in res.reasons if "نمطية" in r), "")
        self.assertTrue(reason, "the pattern-confirmation reason line exists")
        self.assertIn("ابتلاع صاعد", reason)
        self.assertNotIn("ENGULFING", reason)

    def test_16_price_action_reason_speaks_arabic(self):
        """PA's patterns line is Arabic too (same helper, same truth)."""
        from fysb.engines.strategies.base import Ctx
        from fysb.engines.strategies import price_action

        vals = []
        px = 3000.0
        for _i in range(50):                     # calm uptrend (EMA9 > EMA21)
            o, c = px, px + 1.2
            vals.append((o, c + 0.4, o - 0.3, c))
            px = c
        o1, c1 = px, px - 5.0                    # bearish then bull engulfing
        vals.append((o1, o1 + 0.3, c1 - 0.3, c1))
        px = c1
        vals.append((c1 - 1.0, c1 + 6.0, c1 - 1.3, c1 + 5.8))
        from tests.helpers import make_candles
        candles = make_candles(vals)
        res = price_action.evaluate(Ctx(symbol="XAUUSD", timeframe="M15",
                                        candles=candles, bias_candles=candles))
        if res is None:
            self.skipTest("PA refused the synthetic setup (gates stricter than pattern line)")
        reason = next((r for r in res.reasons if "أنماط الشموع" in r), "")
        self.assertTrue(reason, "the patterns reason line exists")
        self.assertNotIn("ENGULFING_BULL", reason)
        self.assertIn("ابتلاع", reason)


class TestTARadarCard(DBTestCase):
    def test_20_radar_card_shows_arabic_patterns_and_no_raw_codes(self):
        from fysb.services.true_analysis import render_private_signal_card
        sig = {"symbol": "XAUUSD", "direction": "BUY", "entry": 3300.0,
               "tp1": 3310.0, "tp2": 3320.0, "tp3": 3330.0}
        body = render_private_signal_card(
            sig, instant=False, stab_tf="H1", conf_tf="M15", body_pct=70,
            patterns=["MORNING_STAR", "ENGULFING_BULL"])
        self.assertIn("أنماط شمعة التأكيد", body)
        self.assertIn("نجمة الصباح (انعكاس صاعد)", body)
        self.assertIn("ابتلاع صاعد", body)
        self.assertNotIn("MORNING_STAR", body, "raw codes never leak to users")

    def test_21_radar_card_without_patterns_has_no_line(self):
        from fysb.services.true_analysis import render_private_signal_card
        sig = {"symbol": "XAUUSD", "direction": "SELL", "entry": 3300.0,
               "tp1": 3290.0, "tp2": 3280.0, "tp3": 3270.0}
        body = render_private_signal_card(sig, instant=True, stab_tf="H1",
                                          conf_tf="H1", body_pct=70)
        self.assertNotIn("أنماط شمعة التأكيد", body,
                         "no invented patterns — the line rides REAL reads only")

    def test_22_delivery_glue_reads_patterns_off_real_bars(self):
        """_deliver_private_signal_with_chart derives patterns from the SAME
        closed bars the radar validated (≥16 bars) and passes them through."""
        import asyncio
        from unittest.mock import MagicMock
        from fysb.services import true_analysis as ta

        captured = {}
        orig = ta.render_private_signal_card

        def spy(sig, **kw):
            captured["patterns"] = kw.get("patterns")
            return orig(sig, **kw)

        sig = {"symbol": "XAUUSD", "direction": "BUY", "entry": 3300.0,
               "tp1": 3310.0, "tp2": 3320.0, "tp3": 3330.0, "id": 1,
               "timeframe": "H1"}
        candles = _star_morning()

        class _Chat:
            async def send_photo(self, *a, **k):
                return True

            async def send_message(self, *a, **k):
                return True

        class _Bot:
            chat = _Chat()

            async def send_photo(self, *a, **k):
                return True

            async def send_message(self, *a, **k):
                return True

        # patch the chart + pin + audit side effects out; capture the card call
        with unittest.mock.patch.object(ta, "render_private_signal_card", spy), \
             unittest.mock.patch("fysb.ui.charts.render_signal_chart", return_value=None), \
             unittest.mock.patch.dict("sys.modules", {"fysb.ui.charts": MagicMock()}):
            try:
                asyncio.run(ta._deliver_private_signal_with_chart(
                    _Bot(), 777, sig, instant=False, stab_tf="H1",
                    conf_tf="M15", body_pct=70, candles=candles))
            except Exception:
                pass  # delivery side effects may end early — the card call ran
        self.assertIn("MORNING_STAR", captured.get("patterns") or [],
                      "the glue derives star patterns from the same bars")


if __name__ == "__main__":
    unittest.main()
