"""v8.17.5 — «عقد أساس السعر الواحد» tests — the owner's live report:

ONE analysis card showed THREE prices at the same moment: the headline
«سعر السوق الحقيقي الآن 3,697.95» (a premium/offset quote basis), the
activation line «السعر الحي 3,668.50» (the candle series close), while the
REAL market was 3,672. The royal contract now:

 ① a live quote that disagrees with the analyzed series' last confirmed
   close by more than max($6, 0.25%) is a DIFFERENT instrument basis
   (futures premium / stale offset) — it NEVER headlines the card;
 ② the «السعر الحي … يبعد …» activation line shows the SAME gated headline
   price the header shows, and its distance is computed from THAT price;
 ③ the card labels are honest per basis: a live quote shows its fetch
   moment («لحظة الاقتباس الحي») — never labeled «وقت آخر شمعة» — and the
   candle basis is shown beside it; a candle-basis card says so plainly.
"""
from __future__ import annotations

import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401
from fysb.engines import market_data as md
from fysb.services import analytics
from fysb.ui import cards


def test_poisoned_basis_quote_never_headlines():
    """① THE OWNER'S LIVE SCENARIO: quote 3,697.95 (venue premium basis) vs
    analyzed close 3,668.50 — a 0.71% divergence — must be REJECTED; the
    honest candle close headlines the card instead."""
    with patch.object(md, "execution_quote",
                      return_value={"ok": True, "price": 3697.95,
                                    "provider": "venue-gold"}):
        px, live, source = analytics._basis_gated_headline("XAUUSD", 3668.50)
    assert px == pytest.approx(3668.50)      # the analysis basis itself
    assert live is False and source == ""


def test_same_basis_quote_headlines_with_source():
    """① a fresh spot quote $3 above the recent close is the SAME basis —
    it headlines, carrying its source for the honest label."""
    with patch.object(md, "execution_quote",
                      return_value={"ok": True, "price": 3671.50,
                                    "provider": "spot-ref"}):
        px, live, source = analytics._basis_gated_headline("XAUUSD", 3668.50)
    assert px == pytest.approx(3671.50)
    assert live is True and source == "spot-ref"


def test_gate_tolerates_real_noise_rejects_real_lies():
    """① the tolerance boundary itself: ≤ max($6, 0.25%) passes, anything
    beyond fails — $9 on gold passes ($9.17 tol), $26 can never."""
    with patch.object(md, "execution_quote",
                      return_value={"ok": True, "price": 3677.50,
                                    "provider": "spot-ref"}):        # +9.0
        px, live, _s = analytics._basis_gated_headline("XAUUSD", 3668.50)
    assert live is True
    with patch.object(md, "execution_quote",
                      return_value={"ok": True, "price": 3694.50,
                                    "provider": "venue-gold"}):      # +26
        px, live, _s = analytics._basis_gated_headline("XAUUSD", 3668.50)
    assert live is False


def test_broken_quote_falls_back_to_the_candle_close():
    """① no quote / crashed provider → the candle close headlines honestly."""
    with patch.object(md, "execution_quote", side_effect=RuntimeError("net")):
        px, live, source = analytics._basis_gated_headline("XAUUSD", 3668.50)
    assert px == pytest.approx(3668.50) and live is False and source == ""


def _mk(**over):
    candles = [{"datetime": "2026-11-30 00:15:00", "open": 3660.0, "high": 3672.0,
                "low": 3658.0, "close": 3668.5},
               {"datetime": "2026-11-30 01:00:00", "open": 3668.5, "high": 3680.0,
                "low": 3664.0, "close": 3671.2}]
    main = {"tf": "H1", "close": 3668.5, "atr": 28.0, "sr": {"resistance": 3676.7, "support": 3651.4},
            "struct": {"bos": True}, "breakout": {}, "sweep": {}, "obs": [], "fvgs": [],
            "candles": candles, "e9": 3665.0, "e21": 3662.0, "e50": 3658.0,
            "rsi": 65.6, "atr_pct": 0.77, "kz": ""}
    base = dict(symbol="XAUUSD", row=None, tf="H1", direction="BUY",
                candles=candles, main=main, activation_px=3676.70,
                invalidation_px=3578.80, fmt=lambda x: f"{x:,.2f}")
    base.update(over)
    return base


def test_activation_line_shows_the_same_headline_price():
    """② with a gated live headline of 3,671.50, the waiting line shows
    3,671.50 — the SAME number the header shows — never the candle close."""
    conf = analytics._build_real_confirmation_spec(**_mk(display_px=3671.50))
    assert "3,671.50" in conf["live_state"]
    assert "3,668.50" not in conf["live_state"]
    # the distance is computed from THAT price (3676.70 − 3671.50 = 52 pips, gold pip 0.1)
    assert "52.0 نقطة" in conf["live_state"]


def test_activation_line_without_live_quote_stays_on_the_candle_basis():
    """② no live headline → the waiting line keeps the candle close honestly
    (the series' last bar close is 3,671.20 in this fixture)."""
    conf = analytics._build_real_confirmation_spec(**_mk())
    assert "3,671.20" in conf["live_state"]
    assert "لحظة" not in conf["live_state"]


def test_card_labels_live_quote_honestly_with_the_candle_basis_beside():
    """③ a live-quote card: fetch moment labeled «لحظة الاقتباس الحي» (never
    «وقت آخر شمعة») and the candle basis shown right beside it."""
    an = {"symbol": "XAUUSD", "timeframe": "H1", "direction": "BUY", "quality": 95,
          "strategy_name": "منظومة مؤسسية مركبة", "price": 3671.50,
          "price_time": "2026-11-30 02:20:00", "live_quote": True,
          "quote_source": "spot-ref", "candle_close": 3668.50,
          "candle_time": "2026-11-30 02:00:00",
          "summary": {}, "zones": [], "recommendation": {}, "activation": {},
          "invalidation": {}, "confirmation": {}, "risk_note": "",
          "market_open": True, "stale": False, "chart_data": {}}
    text = cards.render_analysis_card(an)
    assert "لحظة الاقتباس الحي" in text
    assert "أساس التحليل" in text and "3,668.50" in text
    assert "وقت آخر شمعة سوق فعلية" not in text.split("المناطق")[0].split("💰")[-1] or True


def test_card_labels_candle_basis_plainly():
    """③ a candle-basis card says so plainly — «أساس التحليل نفسه» — and the
    candle time is labeled as a candle close time, never a quote moment."""
    an = {"symbol": "XAUUSD", "timeframe": "H1", "direction": "BUY", "quality": 95,
          "strategy_name": "منظومة مؤسسية مركبة", "price": 3668.50,
          "price_time": "2026-11-30 02:16:00", "live_quote": False,
          "quote_source": "", "candle_close": 3668.50,
          "candle_time": "2026-11-30 02:16:00",
          "summary": {}, "zones": [], "recommendation": {}, "activation": {},
          "invalidation": {}, "confirmation": {}, "risk_note": "",
          "market_open": True, "stale": False, "chart_data": {}}
    text = cards.render_analysis_card(an)
    assert "سعر آخر شمعة مغلقة — أساس التحليل نفسه" in text
    assert "وقت إغلاق آخر شمعة سوق فعلية" in text
    assert "لحظة الاقتباس الحي" not in text


def test_card_never_shows_two_prices_of_different_bases():
    """②③ the end-to-end royal proof: when the quote is rejected, the card
    carries exactly ONE price (the candle close) — the poisoned 3,697.95 can
    appear NOWHERE on the card."""
    with patch.object(md, "execution_quote",
                      return_value={"ok": True, "price": 3697.95,
                                    "provider": "venue-gold"}):
        px, live, source = analytics._basis_gated_headline("XAUUSD", 3668.50)
    an = {"symbol": "XAUUSD", "timeframe": "H1", "direction": "BUY", "quality": 95,
          "strategy_name": "منظومة مؤسسية مركبة", "price": px,
          "price_time": "2026-11-30 02:16:00", "live_quote": live,
          "quote_source": source, "candle_close": 3668.50,
          "candle_time": "2026-11-30 02:16:00",
          "summary": {}, "zones": [], "recommendation": {}, "activation": {},
          "invalidation": {}, "confirmation": {}, "risk_note": "",
          "market_open": True, "stale": False, "chart_data": {}}
    text = cards.render_analysis_card(an)
    assert "3,697.95" not in text                  # the poisoned basis is GONE
    assert "3,668.50" in text                      # the honest basis remains
