"""v8.17.28 Regression Suite — «سيادة التِك الحي + العين الصادقة»

The owner's decree after the v8.17.27 live catch (bot 3,642 while the market
was 3,634):
  * «لا يأخذ سعر إغلاق الشمعة السابقة وهذا لا أريده أبداً — انما تعطي السعر
    الحي الحقيقي 100% من BiQuote».

Root causes proven in code:
  1. `_basis_gated_headline` REFUSED the fresh live tick whenever it
     disagreed with the analyzed series' close beyond the corridor — and
     served the OLD CLOSE as the price (the pre-BiQuote «one basis» law
     bowing to a deviant series instead of the market).
  2. `live_signal_metrics` took the price from `candles[-1].close` —
     literally the previous candle's close (up to one full interval old).
  3. Stacked caches delayed the crowned headline: BQ ref 60s + anchor 45s.
  4. The press EYE recorded chart/share-card presses as SILENT although the
     user RECEIVED the photo (send_photo never marked delivery) — false
     alarms exactly when the feature started working.

Contract executed:
  * the fresh provider-observed tick HEADLINES ALWAYS (basis deviation
    flags the SERIES, never silences the market);
  * the candle close is only a clearly-labeled «آخر إغلاق (غير لحظي)»
    fallback when no live tick exists;
  * freshness: BQ ref cache 5s, anchor 10s, biquote cooldown ≤10s (a FREE
    15k req/min feed is never quota-cached into a lie);
  * a delivered photo IS a delivered page — the eye never lies again.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb import config, db
from fysb.engines import market_data as md, price_gate as pg
from fysb.services import analytics
from fysb.ui import charts
from fysb.handlers import user_pages


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v81728.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    monkeypatch.setattr(config, "ADMIN_ID", 817281)
    db.init_db()
    md._cache.clear()
    md._fail_streak.clear()
    yield tmp_path


def _sig(**over):
    base = {"symbol": "XAUUSD", "direction": "BUY", "timeframe": "M15",
            "entry": 3600.0, "stop": 3590.0, "tp1": 3610.0, "tp2": 3620.0,
            "tp3": 3630.0, "rr": 3.0, "score": 88, "strategy": "SMC",
            "status": "RUNNING", "hit_tp": 0, "pips_result": 0.0,
            "closed_at": "", "created_at": config.now()}
    base.update(over)
    return base


def _candles_ending(last_close: float, n: int = 40) -> list[dict]:
    from datetime import datetime, timedelta, timezone
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    out = []
    px = last_close - 3.0
    for i in range(n):
        t = end - timedelta(minutes=15 * (n - i))
        close = last_close if i == n - 1 else px + 0.1
        out.append({"datetime": t.strftime("%Y-%m-%d %H:%M:%S"),
                    "open": px, "high": max(px, close) + 0.5,
                    "low": min(px, close) - 0.5, "close": close})
        px = close
    return out


# ---------------------------------------------------------------------------
# 1 — THE TICK IS THE PRICE (the owner's decree, verbatim scenario)
# ---------------------------------------------------------------------------
def test_01_live_tick_beats_the_candle_close():
    m = charts.live_signal_metrics(_sig(), _candles_ending(3642.0), live_tick=3634.0)
    assert m["live_px"] == pytest.approx(3634.0), "the LIVE tick IS the price"
    assert m["live_source"] == "TICK"


def test_02_no_tick_candle_close_is_a_labeled_fallback_never_live():
    m = charts.live_signal_metrics(_sig(), _candles_ending(3642.0), live_tick=0.0)
    assert m["live_px"] == pytest.approx(3642.0)
    assert m["live_source"] == "CANDLE", "the fallback must be labelable, never «السعر الآن»"


def test_03_basis_gate_inverted_the_tick_headlines_despite_divergence():
    # THE incident: live 3,634 vs analyzed close 3,642 ($8 > the old corridor)
    # — the old contract served the CLOSE; the decree serves the MARKET.
    q = {"ok": True, "price": 3634.0, "provider": "biquote", "source": "LIVE"}
    with patch.object(md, "execution_quote", return_value=q):
        px, is_live, source = analytics._basis_gated_headline("XAUUSD", 3642.0, close_age_s=300.0)
    assert px == pytest.approx(3634.0) and is_live is True and source == "biquote"


def test_04_basis_gate_without_any_tick_serves_the_close_honestly():
    with patch.object(md, "execution_quote", return_value={"ok": False, "price": 0.0}):
        px, is_live, source = analytics._basis_gated_headline("XAUUSD", 3642.0, close_age_s=60.0)
    assert px == pytest.approx(3642.0) and is_live is False and source == ""


# ---------------------------------------------------------------------------
# 2 — freshness: free feed = the crown refreshes, never quota-cached stale
# ---------------------------------------------------------------------------
def test_05_freshness_constants():
    assert pg._BQ_REF_TTL == 5.0, "the 60s tick cache WAS the lie by delay"
    assert pg._ANCHOR_TTL == 10.0, "a 45s-cached crown headlines a moving market late"


def test_06_biquote_cooldown_capped():
    md._fail_streak.clear()
    for _ in range(4):
        md._mark_failure("biquote", "XAUUSD", "quote")
    until, streak = md._fail_streak["biquote|XAUUSD|quote"]
    assert streak == 4
    assert until - time.time() <= 10.0, "a FREE feed never parks long enough to lie"
    md._fail_streak.pop("biquote|XAUUSD|quote", None)


# ---------------------------------------------------------------------------
# 3 — the chart bundle serves the tick and labels the fallback honestly
# ---------------------------------------------------------------------------
def _candle_payload(last_close: float) -> dict:
    vals = _candles_ending(last_close)
    return {"symbol": "XAUUSD", "interval": "15min", "values": vals,
            "fetched_at": config.now(), "fetched_epoch": 0,
            "last_candle_iso": vals[-1]["datetime"], "age_seconds": 0,
            "source": "LIVE", "provider": "biquote"}


def test_07_bundle_serves_the_live_tick():
    # THE owner's verbatim scenario: candles end 3,642 while the market is
    # 3,634 — the chart's price line must speak the TICK, never the close.
    q = {"ok": True, "price": 3634.0, "provider": "biquote",
         "observed_at": config.now(), "source": "LIVE"}
    with patch.object(md, "execution_quote", return_value=q), \
         patch.object(md, "fetch_candles", return_value=_candle_payload(3642.0)):
        b = user_pages.build_signal_chart_bundle(_sig(), False)
    assert b["metrics"]["live_px"] == pytest.approx(3634.0)
    assert b["metrics"]["live_source"] == "TICK"
    assert "السعر الآن" in b["pips_line"]
    assert b["png"] and b["png"][:8] == b"\x89PNG\r\n\x1a\n"


def test_08_bundle_fallback_labels_the_close_never_live():
    with patch.object(md, "execution_quote", return_value={"ok": False, "price": 0.0}), \
         patch.object(md, "fetch_candles", return_value=_candle_payload(3642.0)):
        b = user_pages.build_signal_chart_bundle(_sig(), False)
    assert b["metrics"]["live_source"] == "CANDLE"
    assert "غير لحظي" in b["pips_line"] and "السعر الآن" not in b["pips_line"]
    assert b["png"] and b["png"][:8] == b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------------------
# 4 — the honest eye: a delivered photo IS a delivered page (forever)
# ---------------------------------------------------------------------------
def test_09_every_press_photo_path_marks_delivery():
    src = Path(user_pages.__file__).read_text(encoding="utf-8")
    n = src.count("_cf.page_delivered(q)")
    assert n >= 3, f"analysis-chart / sigchart / sharecard photo sends must mark delivery (found {n})"


def test_10_no_regression_on_the_real_contract_suite():
    # the v8.17.27 live-contract suite must still pass untouched — the
    # freshness cuts changed CACHING, never the wire contract.
    assert md.BQ_INTERVALS["M15"] == "15m"
    assert md._CANDLE_CHAINS["gold"][0] == "biquote"
    assert md._QUOTE_CHAINS["gold"][0] == "biquote"
