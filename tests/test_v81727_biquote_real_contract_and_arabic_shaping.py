"""v8.17.27 Regression Suite — «شموع الأساس الحية + العربية الفاخرة على كل صورة»

The owner's live failure report after v8.17.26:
  ⛔ «تعذر جلب بيانات الذهب — السبوت اللحظي: فشل متكرر (46 مرات)»
while his CARD prices were PERFECT (BiQuote quote leg alive). Root cause,
proven live against biquote.io (fetch of the real payloads, all five
intervals): the OHLC contract differs from the blind draft —
    {"bars": [...]} + ISO "openTime" + explicit "isOpen" flag + NEWEST-FIRST
while the draft read {"candles": [...]} with "time"/"timestamp" and dropped
the last row. The candle leg could NEVER parse a real payload → every gold
candle request crawled the dead fallback chain → the honest ⛔ message,
the engine's gold refusal, and the SILENT signal-chart presses.

Contract executed (owner decree: «نفذ الخطة كاملة بشكل فاخر جداً» + the
reversed-Arabic-on-PNG report):
  1. _fetch_biquote_candles speaks the VERIFIED live contract (bars/openTime/
     isOpen/newest-first → ascending naive-UTC platform stamps);
  2. the quote leg refuses a declared-stale tick (honesty law) and prefers
     the ISO timestamp for the observation stamp;
  3. the honest chain diagnosis names the MT5-basis layer FIRST (recorded
     on both legs, no provider names on any card);
  4. delivery guarantees: the signal-chart & share-card presses can no
     longer end silently — every failure lands an honest page;
  5. Arabic on PNG boards: _ar is IDEMPOTENT (guarded against double
     shaping) + share/digest cards draw through bundled Tajawal with every
     variable-driven Arabic field shaped (slice labels, strategies, labels);
  6. a static scan keeps RAW Arabic literals out of unshaped .text() calls
     forever.
"""
from __future__ import annotations

import re
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb import config, db
from fysb.engines import market_data as md, price_gate as pg
from fysb.ui import charts, share_cards
from fysb.ui.update_emblem import _ar

BQ_Q = {"symbol": "XAUUSD", "bid": 3636.97500, "ask": 3637.11500, "last": 0.0,
        "volume": 0, "timestamp": "2026-11-30T17:23:06Z", "source": "ScoreCM.com",
        "exchange": "OTC", "high": 3704.75500, "low": 3608.38300, "direction": "DOWN",
        "dayDiffPercent": -0.4657, "description": "Gold vs US Dollar",
        "time": "2026.11.30 17:23:06", "spread": 0.14000, "mid": 3637.04500,
        "stale": False, "quoteAgeSeconds": 0, "marketState": "open",
        "lastQuoteAt": "2026-11-30T17:23:06Z"}

# VERBATIM live rows from the verified 15m fetch (2026-11-30) — newest first.
BQ_LIVE_15M_HEAD = [
    {"openTime": "2026-11-30T17:15:00Z", "open": 3636.84600, "high": 3638.64300,
     "low": 3636.07000, "close": 3637.04500, "volume": 0, "tickVolume": 1076, "isOpen": True},
    {"openTime": "2026-11-30T17:00:00Z", "open": 3630.75500, "high": 3638.09600,
     "low": 3628.96700, "close": 3636.87000, "volume": 0, "tickVolume": 2279, "isOpen": False},
    {"openTime": "2026-11-30T16:45:00Z", "open": 3628.43400, "high": 3633.62800,
     "low": 3624.95600, "close": 3630.90300, "volume": 0, "tickVolume": 2374, "isOpen": False},
]


def _bq_bars(n: int = 42, iv_min: int = 15) -> list[dict]:
    """REAL-contract payload: newest-first, ISO openTime, isOpen flag, the
    rolling bar first. Stamps are anchored to real now → fresh for the gates."""
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    rows = []
    px = 3630.0
    for i in range(n):
        t = end - timedelta(minutes=iv_min * i)
        close = px + (0.3 if i % 3 else -0.2)
        rows.append({"openTime": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                     "open": px, "high": max(px, close) + 1.5,
                     "low": min(px, close) - 1.5, "close": close,
                     "volume": 0, "tickVolume": 1000 + i, "isOpen": i == 0})
        px = close
    return rows


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v81727.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    monkeypatch.setattr(config, "ADMIN_ID", 817271)
    db.init_db()
    db.set_setting("price_provider", "")
    md._cache.clear()
    md._fail_streak.clear()
    md._BQ_GOLD_FAIL.clear()
    pg._cache.clear()
    pg._BQ_REF_CACHE["px"], pg._BQ_REF_CACHE["t"] = None, 0.0
    yield tmp_path
    md._BQ_GOLD_FAIL.clear()


# ---------------------------------------------------------------------------
# 1 — the VERIFIED live contract (bars / openTime / isOpen / newest-first)
# ---------------------------------------------------------------------------
def test_01_real_live_15m_payload_parses_and_ascending():
    payload = {"symbol": "XAUUSD", "interval": "15m", "bars": _bq_bars(42)}
    with patch.object(md, "_http_json", return_value=payload):
        vals = md._fetch_biquote_candles("XAUUSD", "M15", 40)
    assert len(vals) == 41, "the explicit isOpen rolling bar is excluded"
    stamps = [v["datetime"] for v in vals]
    assert stamps == sorted(stamps), "provider speaks newest-first; platform needs ascending"
    assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", stamps[-1])
    assert vals[-1]["datetime"] == stamps[-1]


def test_02_verbatim_live_rows_rolling_excluded_iso_converted():
    rows = list(BQ_LIVE_15M_HEAD)
    rows += [dict(rows[-1], openTime="2026-11-30T16:30:00Z", isOpen=False)] * 40
    with patch.object(md, "_http_json", return_value={"bars": rows}):
        vals = md._fetch_biquote_candles("XAUUSD", "M15", 40)
    assert all(v["datetime"] != "2026-11-30 17:15:00" for v in vals), "isOpen bar dropped"
    assert vals[-1]["datetime"] == "2026-11-30 17:00:00"
    assert vals[-1]["close"] == pytest.approx(3636.87, abs=1e-9), "verbatim live close"


def test_03_d1_interval_daily_stamp_and_all_intervals_map():
    assert md.BQ_INTERVALS == {"M5": "5m", "M15": "15m", "H1": "1h", "H4": "4h", "D1": "1d"}
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    bars = [{"openTime": today.strftime("%Y-%m-%dT00:00:00Z"), "open": 3693.3,
             "high": 3704.6, "low": 3608.4, "close": 3631.2, "isOpen": True}]
    for d in range(1, 38):
        t = today - timedelta(days=d)
        bars.append({"openTime": t.strftime("%Y-%m-%dT00:00:00Z"),
                     "open": 3660.0 + d, "high": 3662.0 + d, "low": 3658.0 + d,
                     "close": 3661.0 + d, "isOpen": False})
    with patch.object(md, "_http_json", return_value={"bars": bars}):
        vals = md._fetch_biquote_candles("XAUUSD", "D1", 40)
    assert vals[-1]["datetime"].endswith(" 00:00:00")
    assert (datetime.now(timezone.utc).date() - timedelta(days=1)).strftime("%Y-%m-%d 00:00:00") \
        == vals[-1]["datetime"], "yesterday's completed daily bar, platform stamp"


def test_04_stale_tick_is_refused_never_dressed_as_live():
    stale = dict(BQ_Q, stale=True)
    with patch.object(md, "_http_json", return_value=stale):
        with pytest.raises(RuntimeError):
            md.fetch_biquote_quote("XAUUSD")
    with patch.object(md, "_http_json", return_value=BQ_Q):
        q = md.fetch_biquote_quote("XAUUSD")
    assert q["price"] == pytest.approx(3637.045, abs=1e-9)
    assert q["observed_at"] == "2026-11-30T17:23:06Z", "ISO stamp preferred"


# ---------------------------------------------------------------------------
# 2 — the gold candle chain breathes: biquote answers FIRST, fast & fresh
# ---------------------------------------------------------------------------
def test_05_gold_candles_serve_mt5_basis_first(env):
    payload = {"symbol": "XAUUSD", "interval": "15m", "bars": _bq_bars(42)}
    with patch.object(md, "_http_json", return_value=payload):
        res = md.fetch_candles("XAUUSD", "15min", "", 40, use_cache=False)
    assert res["provider"] == "biquote"
    assert res["source"] == "MT5-CFD", "the owner's platform class rides on the payload"
    assert res["is_proxy"] is False
    assert len(res["values"]) == 41


def test_06_diagnosis_names_the_mt5_basis_first(env):
    md._BQ_GOLD_FAIL["XAUUSD"] = 3
    md._fxref_gold_fail["XAUUSD"] = (0.0, 7)
    msg = md._gold_chain_diagnosis("XAUUSD")
    i_bq = msg.find("أساس منصات MT5")
    i_spot = msg.find("السبوت اللحظي")
    assert i_bq != -1 and i_spot != -1 and i_bq < i_spot, "chain order = message order"
    assert "فشل متكرر (3 مرات)" in msg
    md._BQ_GOLD_FAIL["XAUUSD"] = 1
    assert "أساس منصات MT5: غير متاح الآن" in md._gold_chain_diagnosis("XAUUSD")
    md._BQ_GOLD_FAIL.clear()
    assert "أساس منصات MT5" not in md._gold_chain_diagnosis("XAUUSD")


# ---------------------------------------------------------------------------
# 3 — Arabic on PNG boards: idempotent shaping, Tajawal, shaped variables
# ---------------------------------------------------------------------------
def test_07_ar_shaper_is_idempotent_and_latin_passthrough():
    s = "الذهب فقط"
    once = _ar(s)
    assert once != s, "raw Arabic IS transformed (shaped + visual order)"
    assert _ar(once) == once, "shaped text is NEVER flipped again (double-shape guard)"
    assert _ar("FOREXYEMENI · XAUUSD 3,637.04") == "FOREXYEMENI · XAUUSD 3,637.04"
    mixed = "SLICE: الذهب فقط • VERIFIED"
    m_once = _ar(mixed)
    assert _ar(m_once) == m_once


def test_08_digest_card_renders_arabic_slice_with_bundled_font():
    digest = {"days": 7, "total": 12, "wins": 9, "losses": 3, "win_rate": 75.0,
              "net_pips": 420.5, "net_r": 6.3, "profit_factor": 2.4,
              "net_usd_001": 63.2, "generated_at": "2026-11-30 17:00",
              "slice_ar": "الذهب فقط", "top_strategies": [], "top_symbols": [],
              "open": 0, "tp1_hits": 2, "tp2_hits": 1, "tp3_hits": 0}
    png = share_cards.render_performance_digest_card(digest)
    assert isinstance(png, bytes) and png[:8] == b"\x89PNG\r\n\x1a\n"
    shaped = _ar("الذهب فقط")
    assert shaped != "الذهب فقط" and _ar(shaped) == shaped


def test_09_share_card_survives_arabic_strategy_and_empty_candles():
    payload = {"kind": "signal", "symbol": "XAUUSD", "direction": "BUY",
               "strategy": "مصفوفة السيولة", "timeframe": "M15", "entry": 3630.0,
               "exit_price": 3640.0, "tp3": 3645.0, "tp_label": "TP3 HIT",
               "pips": 100.0, "rr": 3.0, "score": 88, "ref_link": "t.me/b?start=ref_1",
               "ref_label": "مشاركة عبر فوريكس اليمني • REF #1", "timestamp": "2026-11-30 17:00"}
    png = share_cards.render_pnl_share_card(payload)
    assert isinstance(png, bytes) and png[:8] == b"\x89PNG\r\n\x1a\n"
    assert charts.render_signal_chart({"symbol": "XAUUSD"}, []) is None
    assert charts.render_proof_chart({"symbol": "XAUUSD"}, []) is None


def test_10_no_raw_arabic_literal_reaches_an_unshaped_png_text_call():
    """Static guard: in every PNG renderer, a line that DRAWS and carries an
    Arabic literal must shape it — forever."""
    renderers = ["fysb/ui/charts.py", "fysb/ui/share_cards.py",
                 "fysb/ui/report_cards.py", "fysb/ui/update_emblem.py",
                 "fysb/services/academy.py"]
    ar = re.compile(r"[\u0600-\u06FF]")
    bad = []
    for path in renderers:
        for i, line in enumerate(path and open(path, encoding="utf-8").read().splitlines(), 1):
            if ".text(" in line and ar.search(line) and "_ar(" not in line:
                bad.append(f"{path}:{i}")
    assert not bad, f"raw Arabic inside unshaped draw.text: {bad}"
