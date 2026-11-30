"""v8.17.22 Regression Suite — «وسم الأساس» (report #13 finale — option A).

The owner chose to KEEP the verified global spot basis (his #9 oath intact)
AFTER the platform-CFD divergence was proven bidirectional (+3$ morning,
−36$ afternoon — a contract basis, not a poisoned feed). Option A's decree:
the numbers stay institutional, and every GOLD LIVE card/caption states its
basis in ONE calm sentence — «سبوت عالمي موثَّق … قد يختلف عن سعر CFD
منصتك بفارق متغير» — so a diverging platform price is never read as a bot
error again.

Contract:
  1. gold + live card → the basis note IS present;
  2. non-gold live card → absent (quiet where irrelevant);
  3. close-basis card (live_quote falsy) → absent (never labels a close as
     spot);
  4. gold live CHART caption → the note inside the blockquote, caption
     still ≤ 950 chars;
  5. non-gold caption → absent.
"""
from __future__ import annotations

import sys

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb.ui.cards import render_analysis_card
from fysb.ui.charts import render_analysis_caption


def _an(symbol="XAUUSD", live=True):
    return {"symbol": symbol, "timeframe": "H1", "direction": "NEUTRAL",
            "quality": 72, "price": 3658.8 if live else 3673.07,
            "price_time": "2026-11-30 16:41:00", "live_quote": live,
            "candle_close": 3673.07, "candle_time": "2026-11-30 16:00:00",
            "quote_source": "gate-anchor", "strategy_name": "منظومة مؤسسية مركبة",
            "summary": [], "zones": [], "chart_data": {"rsi": 55.0}}


def test_01_gold_live_card_carries_the_basis_note():
    card = render_analysis_card(_an())
    assert "سبوت عالمي موثَّق" in card
    assert "CFD منصتك" in card


def test_02_non_gold_card_stays_quiet():
    card = render_analysis_card(_an(symbol="EURUSD"))
    assert "سبوت عالمي" not in card and "CFD منصتك" not in card


def test_03_close_basis_card_never_claims_spot():
    card = render_analysis_card(_an(live=False))
    assert "سبوت عالمي" not in card


def test_04_gold_live_caption_carries_the_note_and_stays_in_budget():
    cap = render_analysis_caption(_an())
    assert "سبوت عالمي موثَّق" in cap and "CFD منصتك" in cap
    assert len(cap) <= 950, "the caption budget is sacred"


def test_05_non_gold_caption_stays_quiet():
    cap = render_analysis_caption(_an(symbol="EURUSD"))
    assert "سبوت عالمي" not in cap
