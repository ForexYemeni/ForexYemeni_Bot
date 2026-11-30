"""v8.17.23 Regression Suite — «السعر المزدوج الصادق» (the owner's ask:
«حل لجعل السعر يظهر حقيقياً 100% دون تعب»).

The hard ceiling, stated honestly: the venue's own gold CFD has NO public
API — its contract basis is unfetchable, so no number can be EXACTLY the
owner's app. The closest automatic, zero-effort solution: every GOLD card
also shows the venue DERIVATIVE/token last price as a clearly-labeled
INFORMATIONAL line («تقريب منصات التداول (CFD) — للعلم فقط») fetched live
with the owner's key ✓. The verified spot stays the analysis basis (#9
intact); the approximation never touches the gate, entries, or targets.

Contract:
  1. gold live card with cfd_approx → the dual line IS present;
  2. without it (fetch failed) → silently absent;
  3. non-gold → absent;
  4. caption carries it within the 950-char budget;
  5. cfd_approx_price prefers the DERIVATIVE last price, falls back to the
     spot token, and returns None when both fail.
"""
from __future__ import annotations

import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb.engines import market_data
from fysb.ui.cards import render_analysis_card
from fysb.ui.charts import render_analysis_caption


def _an(symbol="XAUUSD", live=True, cfd=3620.5):
    an = {"symbol": symbol, "timeframe": "H1", "direction": "NEUTRAL",
          "quality": 72, "price": 3658.8 if live else 3673.07,
          "price_time": "2026-11-30 17:27:00", "live_quote": live,
          "candle_close": 3673.07, "candle_time": "2026-11-30 16:00:00",
          "quote_source": "gate-anchor", "strategy_name": "منظومة مؤسسية مركبة",
          "summary": [], "zones": [], "chart_data": {"rsi": 55.0}}
    if cfd is not None:
        an["cfd_approx"] = cfd
    return an


def test_01_gold_live_card_carries_the_dual_price_line():
    card = render_analysis_card(_an())
    assert "تقريب منصات التداول (CFD)" in card
    assert "للعلم فقط" in card and "غير موثَّق" in card


def test_02_fetch_failure_omits_the_line_silently():
    card = render_analysis_card(_an(cfd=None))
    assert "تقريب منصات التداول" not in card


def test_03_non_gold_card_stays_quiet():
    card = render_analysis_card(_an(symbol="EURUSD"))
    assert "تقريب منصات التداول" not in card


def test_04_caption_carries_it_within_budget():
    cap = render_analysis_caption(_an())
    assert "تقريب منصات التداول (CFD)" in cap
    assert len(cap) <= 950


def test_05_prefers_the_derivative_last_price():
    with patch.object(market_data, "fetch_bybit_linear_price", return_value=3620.5), \
         patch.object(market_data, "fetch_bybit_spot_gold_price", return_value=3640.0):
        assert market_data.cfd_approx_price("XAUUSD") == pytest.approx(3620.5)


def test_06_spot_token_fallback_when_derivative_fails():
    with patch.object(market_data, "fetch_bybit_linear_price",
                      side_effect=RuntimeError("down")), \
         patch.object(market_data, "fetch_bybit_spot_gold_price", return_value=3640.0):
        assert market_data.cfd_approx_price("XAUUSD") == pytest.approx(3640.0)


def test_07_none_when_everything_fails():
    with patch.object(market_data, "fetch_bybit_linear_price",
                      side_effect=RuntimeError("down")), \
         patch.object(market_data, "fetch_bybit_spot_gold_price",
                      side_effect=RuntimeError("down")):
        assert market_data.cfd_approx_price("XAUUSD") is None
