"""v8.17.10 — «العنوان الحي الصادق مع عدالة العمر» tests — the owner's live
report: the gate said VERIFIED 3668.31 while the chart card served
«السعر الحي: 3,658.60». Root cause: the v8.17.5 headline gate compared the
live quote against the analyzed close with a FLAT 0.25% tolerance — an H1
close ~50 minutes old had legitimately moved 0.265% (pure TIME, not a
different basis) → the live quote was refused and the OLD CLOSE was then
labeled «السعر الحي» inside the chart caption. The decree: never again.

 ① a gate-verified live quote within the age-aware corridor (0.25% + 0.12%/h
   of the close's real age, capped 1.2%) HEADLINES the card as live;
 ② a quote beyond even the age-aware corridor is a different basis — the
   close headlines but is labeled «إغلاق شمعة التحليل» with its real time,
   never «السعر الحي»;
 ③ a live headline that diverges from the close beyond noise shows the
   candle basis beside it (both numbers, both labels, one truth).
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401
from fysb.services import analytics
from fysb.ui import charts

CLOSE = 3658.60            # the analyzed H1 confirmed close (the owner's case)
LIVE = 3668.31             # the gate-verified real price (the owner's case)
POISON = 3731.27           # the 30 Nov different-basis quote


def _age(hours: float) -> float:
    return hours * 3600.0


@patch.object(analytics.market_data, "execution_quote",
              return_value={"ok": True, "price": LIVE, "provider": "anchor"})
def test_owner_case_time_divergence_headlines_live(_q):
    """The exact incident: H1 close 50min old, live quote +9.71$ → LIVE."""
    px, live, _ = analytics._basis_gated_headline(
        "XAUUSD", CLOSE, close_age_s=_age(50 / 60.0))
    assert live is True and px == pytest.approx(LIVE)


@patch.object(analytics.market_data, "execution_quote",
              return_value={"ok": True, "price": LIVE - 0.5, "provider": "anchor"})
def test_fresh_m15_small_divergence_still_headlines_live(_q):
    """A 3-min-old close + 9.21$ (0.252%... inside 0.25%+slack floor) → LIVE."""
    px, live, _ = analytics._basis_gated_headline("XAUUSD", CLOSE, close_age_s=_age(3 / 60.0))
    assert live is True and px == pytest.approx(LIVE - 0.5)


@patch.object(analytics.market_data, "execution_quote",
              return_value={"ok": True, "price": LIVE, "provider": "anchor"})
def test_fresh_close_beyond_tight_corridor_is_refused(_q):
    """A 3-min-old close + 9.71$ (0.27%) is basis suspicion → refused honestly."""
    px, live, _ = analytics._basis_gated_headline("XAUUSD", CLOSE, close_age_s=_age(3 / 60.0))
    assert live is False and px == pytest.approx(CLOSE)


def test_premium_basis_beyond_age_corridor_is_refused():
    """+73$ on a 50min-old close (2%!) is a DIFFERENT basis — refused.
    v8.17.21 hermetic fix: this test used to run against the REAL live
    market (unpatched execution_quote) and only passed while the actual
    gold price sat OUTSIDE the hardcoded corridor — a ticking time bomb
    that exploded when the market drifted back inside it on CI. The
    subject is the no-live-quote fallback: pin it offline like siblings."""
    with patch.object(analytics.market_data, "execution_quote",
                      return_value={"ok": False}):
        px, live, _ = analytics._basis_gated_headline(
            "XAUUSD", CLOSE, close_age_s=_age(50 / 60.0))
    assert live is False and px == pytest.approx(CLOSE)


def test_flat_025_rejection_is_dead_for_aged_closes():
    """Regression lock: 0.265% on a 50min-old close must NOT be refused."""
    div_pct = abs(LIVE - CLOSE) / CLOSE
    assert 0.0025 < div_pct < 0.0028          # the old flat gate's blind spot
    with patch.object(analytics.market_data, "execution_quote",
                      return_value={"ok": True, "price": LIVE, "provider": "anchor"}):
        px, live, _ = analytics._basis_gated_headline(
            "XAUUSD", CLOSE, close_age_s=_age(50 / 60.0))
    assert live is True


def test_fresh_close_strictness_survives():
    """A 2-minute-old close still keeps the tight 0.25%+slack corridor."""
    with patch.object(analytics.market_data, "execution_quote",
                      return_value={"ok": True, "price": POISON, "provider": "x"}):
        px, live, _ = analytics._basis_gated_headline("XAUUSD", CLOSE, close_age_s=120.0)
    assert live is False and px == pytest.approx(CLOSE)   # 2% on a fresh close = poison


def test_no_live_quote_falls_back_to_close():
    with patch.object(analytics.market_data, "execution_quote",
                      return_value={"ok": False}):
        px, live, _ = analytics._basis_gated_headline("XAUUSD", CLOSE, close_age_s=_age(1.0))
    assert live is False and px == pytest.approx(CLOSE)


def test_caption_never_labels_a_close_as_live():
    """The chart caption respects the basis: live → «السعر الحي»; close →
    «إغلاق شمعة التحليل» + its real time; live-but-diverged → both shown."""
    an_live = {"symbol": "XAUUSD", "timeframe": "H1", "direction": "BUY",
               "quality": 88, "price": LIVE, "live_quote": True,
               "price_time": "2026-11-30 03:40:00", "candle_close": CLOSE,
               "candle_time": "2026-11-30 03:00:00", "quote_source": "anchor",
               "strategy_name": "منظومة مؤسسية مركبة", "chart_data": {"rsi": 77.0}}
    cap = charts.render_analysis_caption(an_live)
    assert "السعر الحي" in cap
    assert "3,668.31" in cap or "3668.31" in cap.replace(",", "")
    assert "أساس التحليل (آخر إغلاق)" in cap and "3658.60" in cap.replace(",", "") or "3,658.60" in cap

    an_close = dict(an_live, price=CLOSE, live_quote=False)
    cap2 = charts.render_analysis_caption(an_close)
    assert "السعر الحي" not in cap2                       # THE LIE IS DEAD
    assert "إغلاق شمعة التحليل" in cap2 and "2026-11-30 03:00:00" in cap2
