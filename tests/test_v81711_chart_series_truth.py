"""v8.17.11 Regression Suite — Chart-Truth Authenticity (owner report #4).

The owner reported: «الشارت المعروض عند إنشاء تحليل ليس حقيقياً 100% كما كان
سابقاً». Root causes proven & fixed here:

  1. OB/FVG zones were drawn at FIXED percentages of panel width (42%/58%)
     ignoring the engine's true candle `index` — now anchored to the exact
     originating candle column (pixel-verified against xs[index]).
  2. The RR plan box started at a fixed 72% — now a forward projection
     anchored at the LAST real candle.
  3. EMA curves were recomputed on the 85 display closes with a different
     seeding than the KPI cards (SMA-seeded over the full series) — the drawn
     endpoint could disagree with the printed number. Now the chart consumes
     the ENGINE series (ema_series/rsi_series handed through chart_data) and
     the scalars ema()/rsi() are literally the series' last value.
  4. The RSI sub-panel drew only the last 5 points (a stub, not a curve) —
     now the FULL Wilder curve across the visible window.
  5. A live quote apart from the last closed candle is now drawn EXPLICITLY
     (dotted honesty tie + hollow live node), never silently disconnected.

ZERO-DRIFT GUARANTEE: the refactor of ema()/rsi() to delegate to the series
functions is proven value-identical to the legacy arithmetic (exact ==, not
approx).
"""
from __future__ import annotations

import io
import math
import random
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import tests.helpers  # noqa: F401 — pins FYSB_PRICE_GATE=0 before fysb imports
from fysb import config, db
from fysb.engines import market_data
from fysb.engines.analysis import ema, ema_series, rsi, rsi_series
from fysb.services import analytics, subscriptions, users as users_svc
from fysb.ui import charts

ADMIN_UID = 817111
USER_UID = 817112

PANEL_BG = (17, 22, 34)
PLOT_L, PLOT_T, PLOT_R, PLOT_B = 30, 134, 1405, 694  # 1600x1000 board
RSI_T, RSI_B = 708, 838


# --- legacy reference math (verbatim pre-v8.17.11) --------------------------
def _ema_legacy(values, period):
    if not values:
        return 0.0
    period = max(1, min(period, len(values)))
    seed = sum(values[:period]) / period
    alpha = 2 / (period + 1)
    result = seed
    for v in values[period:]:
        result = alpha * v + (1 - alpha) * result
    return result


def _rsi_legacy(closes, period=14):
    if len(closes) < period + 1:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0
    return 100 - (100 / (1 + avg_gain / avg_loss))


def _walk(n: int, seed: int) -> list[float]:
    rnd = random.Random(seed)
    return [2600 + math.sin(i * 0.3) * 5 + rnd.random() for i in range(n)]


def _sample_candles(n: int = 150) -> list[dict]:
    bars = []
    px = 3600.0
    for i in range(n):
        wave = math.sin(i * 0.22) * 9 + i * 0.9
        o = px
        c = 3600.0 + wave + (3.0 if i % 3 else -2.4)
        h = max(o, c) + 4.2
        l = min(o, c) - 3.8
        px = c
        bars.append({
            "datetime": f"2026-11-30 {(i // 24) % 24:02d}:{(i % 24) * 1:02d}:00",
            "open": o, "high": h, "low": l, "close": c,
        })
    return bars


def _wire_candles(n: int = 90) -> list[dict]:
    """Wire-grade generator (mirrors the proven v8.1.0 harness shape: M15 stamps)."""
    bars = []
    px = 2630.0
    for i in range(n):
        wave = math.sin(i * 0.25) * 4.0 + i * 0.35
        o = px
        c = 2630.0 + wave + (1.6 if i % 3 != 0 else -1.2)
        h = max(o, c) + 2.2
        l = min(o, c) - 2.0
        px = c
        bars.append({
            "datetime": f"2026-11-25 {i // 4:02d}:{(i % 4) * 15:02d}:00",
            "open": o, "high": h, "low": l, "close": c,
        })
    return bars


def _fake_payload(sym="XAUUSD", tf="15min", n=90):
    bars = _wire_candles(n)
    return {
        "symbol": sym, "interval": tf, "values": bars,
        "fetched_at": config.now(), "fetched_epoch": 0,
        "last_candle_iso": bars[-1]["datetime"], "age_seconds": 15,
    }


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v81711.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    monkeypatch.setattr(config, "ADMIN_ID", ADMIN_UID)
    db.init_db()
    db.set_setting("charts_enabled", "1")
    for uid, uname, fname in ((ADMIN_UID, "adm81711", "Admin 81711"),
                              (USER_UID, "usr81711", "User 81711")):
        users_svc.ensure_user(SimpleNamespace(id=uid, username=uname, full_name=fname))
    subscriptions.grant_subscription(USER_UID, "VIP", source="TEST", actor=ADMIN_UID)
    return tmp_path


# ---------------------------------------------------------------------------
# 1/2 — the zero-drift refactor proof
# ---------------------------------------------------------------------------
def test_01_series_endpoints_equal_scalars_and_full_length():
    for seed in (1, 2, 3):
        for n in (15, 40, 90, 150, 300):
            v = _walk(n, seed)
            for p in (9, 14, 21, 50):
                es = ema_series(v, p)
                rs = rsi_series(v, p)
                assert len(es) == n and len(rs) == n, "series must be FULL-length (1 value per candle)"
                assert es[-1] == ema(v, p), "ema() is exactly the series' last value"
                assert rs[-1] == rsi(v, p), "rsi() is exactly the series' last value"


def test_02_scalar_values_unchanged_vs_legacy_math():
    """The refactor changed WHO computes it, never WHAT it computes."""
    for seed in (7, 11, 13):
        for n in (15, 40, 90, 150, 300):
            v = _walk(n, seed)
            for p in (9, 14, 21, 50):
                assert ema(v, p) == _ema_legacy(v, p)
                assert rsi(v, p) == _rsi_legacy(v, p)
    # documented edges preserved
    assert ema([], 21) == 0.0
    assert rsi([1.0] * 5) == 50.0 and rsi_series([1.0] * 5) == [50.0] * 5
    assert rsi([1.0] * 30) == 100.0 and rsi_series([1.0] * 30)[-1] == 100.0
    assert ema([3.0] * 10, 21) == 3.0


# ---------------------------------------------------------------------------
# 3 — the real wire: run_analysis hands the ENGINE series to the chart
# ---------------------------------------------------------------------------
def test_03_run_analysis_chart_data_carries_engine_series(env):
    with patch.object(market_data, "fetch_candles", side_effect=lambda *a, **k: _fake_payload()), \
         patch.object(market_data, "market_state", return_value=True), \
         patch.object(analytics.market_data, "execution_quote",
                      return_value={"ok": True, "price": float(_wire_candles()[-1]["close"]),
                                    "provider": "anchor"}):
        res = analytics.run_analysis(USER_UID, "XAUUSD", "H1", "", "", "SMC", enforce_plan=True)
    assert res["ok"] is True
    an = res["analysis"]
    cd = an["chart_data"]
    nb = len(cd["candles"])
    assert nb >= 40
    for key in ("ema9_series", "ema21_series", "ema50_series", "rsi_series"):
        assert key in cd and len(cd[key]) == nb, f"{key} must be sliced to the chart window"
    # chart-truth unity: drawn curve's right edge == the printed KPI, EXACTLY
    assert cd["ema21_series"][-1] == cd["e21"]
    assert cd["ema50_series"][-1] == cd["e50"]
    assert cd["rsi_series"][-1] == cd["rsi"]
    # full-series length for truthful index→x mapping
    assert cd["series_len"] >= nb
    # zones keep their true originating candle index
    for z in cd["obs"] + cd["fvgs"]:
        assert "index" in z, "engine zones must carry their true candle index"


# ---------------------------------------------------------------------------
# pixel-truth helpers
# ---------------------------------------------------------------------------
def _blend(fg, alpha, bg=PANEL_BG):
    af = alpha / 255.0
    return tuple(round(af * f + (1 - af) * b) for f, b in zip(fg, bg))


def _leftmost_column(px, expect, min_depth, tol=4, y_from=PLOT_T + 8, y_to=PLOT_B - 8):
    for x in range(PLOT_L, PLOT_R):
        hits = sum(1 for y in range(y_from, y_to, 2)
                   if all(abs(px[x, y][i] - expect[i]) <= tol for i in range(3)))
        if hits >= min_depth:
            return x
    return None


def _xs_of(d):
    step = (PLOT_R - PLOT_L - 36) / 85
    return int(PLOT_L + 18 + d * step + step / 2)


# ---------------------------------------------------------------------------
# 4 — zones anchor to their TRUE candle (pixel-verified), legacy % anchors gone
# ---------------------------------------------------------------------------
def _synthetic_an(extra=None, price_gap=0.0):
    cs = _sample_candles(150)
    closes = [c["close"] for c in cs]
    nb = 95
    cd = {
        "candles": cs[-nb:], "tf": "H1", "series_len": len(cs),
        "ema9_series": ema_series(closes, 9)[-nb:],
        "ema21_series": ema_series(closes, 21)[-nb:],
        "ema50_series": ema_series(closes, 50)[-nb:],
        "rsi_series": rsi_series(closes, 14)[-nb:],
        "e9": ema_series(closes, 9)[-1], "e21": ema_series(closes, 21)[-1],
        "e50": ema_series(closes, 50)[-1], "rsi": rsi_series(closes, 14)[-1],
        "atr": 30.5, "atr_pct": 0.83, "kz": "",
        "obs": [{"kind": "bullish", "lo": float(cs[80]["low"]) - 1.0,
                 "hi": float(cs[80]["low"]) + 6.0, "index": 80}],
        "fvgs": [{"kind": "bullish", "lo": float(cs[100]["low"]) - 1.0,
                  "hi": float(cs[102]["high"]) + 1.0, "index": 102}],
        "sr": {}, "pd": {}, "sweep": {}, "struct": {"trend": "up"}, "setup": None,
    }
    if extra:
        cd.update(extra)
    an = {"symbol": "XAUUSD", "timeframe": "H1", "direction": "BUY", "quality": 82,
          "strategy": "SMC", "price": float(cs[-1]["close"]) + price_gap,
          "price_time": "2026-11-30 03:28:00", "chart_data": cd}
    return an, cs


def test_04_ob_and_fvg_anchor_to_true_candle_columns():
    an, _cs = _synthetic_an()
    png = charts.render_analysis_chart(an)
    assert png and png[:8] == b"\x89PNG\r\n\x1a\n"
    from PIL import Image
    px = Image.open(io.BytesIO(png)).convert("RGB").load()
    x_ob = _leftmost_column(px, _blend((22, 199, 132), 34), 4)
    x_fvg = _leftmost_column(px, _blend((56, 189, 248), 28), 4)
    exp_ob = _xs_of(80 - (150 - 85))   # full idx 80 → display col 15
    exp_fvg = _xs_of(102 - (150 - 85))  # full idx 102 → display col 37
    assert x_ob is not None and abs(x_ob - exp_ob) <= 4, f"OB must start at its true candle {exp_ob}, got {x_ob}"
    assert x_fvg is not None and abs(x_fvg - exp_fvg) <= 4, f"FVG must start at its true candle {exp_fvg}, got {x_fvg}"
    # the OLD fixed-percentage lie anchors are gone for good
    legacy_ob = PLOT_L + int((PLOT_R - PLOT_L) * 0.42)
    legacy_fvg = PLOT_L + int((PLOT_R - PLOT_L) * 0.58)
    assert abs(x_ob - legacy_ob) > 60 and abs(x_fvg - legacy_fvg) > 60


def test_05_rr_plan_box_anchored_at_last_real_candle():
    last_close = _sample_candles(150)[-1]["close"]
    setup = {"entry": last_close, "stop": last_close - 12.0,
             "tp1": last_close + 20.0, "tp2": 0.0, "tp3": 0.0, "rr": 1.7}
    an, _cs = _synthetic_an(extra={"setup": setup})
    png = charts.render_analysis_chart(an)
    assert png
    from PIL import Image
    px = Image.open(io.BytesIO(png)).convert("RGB").load()
    x_rr = _leftmost_column(px, _blend((234, 57, 67), 42), 2)
    exp_rr = _xs_of(84)  # last display candle
    assert x_rr is not None and abs(x_rr - exp_rr) <= 4, \
        f"RR box is a forward projection — must start at the last real candle {exp_rr}, got {x_rr}"
    legacy_rr = PLOT_L + int((PLOT_R - PLOT_L) * 0.72)
    assert abs(x_rr - legacy_rr) > 60


def test_06_zone_without_index_is_never_invented():
    an, _cs = _synthetic_an(extra={"obs": [{"kind": "bullish", "lo": 3590.0, "hi": 3600.0}]})
    png = charts.render_analysis_chart(an)
    assert png  # renders fine…
    from PIL import Image
    px = Image.open(io.BytesIO(png)).convert("RGB").load()
    assert _leftmost_column(px, _blend((22, 199, 132), 34), 4) is None, \
        "an unanchored zone must NOT be drawn at an invented position"


def test_07_full_rsi_curve_from_window_left_and_ending_on_printed_rsi():
    an, _cs = _synthetic_an()
    rsi_printed = float(an["chart_data"]["rsi"])
    png = charts.render_analysis_chart(an)
    assert png
    from PIL import Image
    img = Image.open(io.BytesIO(png)).convert("RGB")
    px = img.load()
    purple = (168, 85, 247)
    # the FULL curve starts at the window's left edge (old stub began ~col 80)
    x_first = None
    for x in range(PLOT_L, 300):
        for y in range(RSI_T + 6, RSI_B - 6, 2):
            p = px[x, y]
            if all(abs(p[i] - purple[i]) <= 14 for i in range(3)):
                x_first = x
                break
        if x_first:
            break
    assert x_first is not None and x_first < _xs_of(0) + 12, \
        f"RSI curve must span the WHOLE visible window (starts < {_xs_of(0) + 12}), got {x_first}"
    # the curve ENDS on the printed RSI: y_rsi(v) = RSI_B - 14 - (v/100)*(RSI_B - RSI_T - 28)
    y_exp = int(RSI_B - 14 - (max(0.0, min(100.0, rsi_printed)) / 100.0) * (RSI_B - RSI_T - 28))
    x_last, y_last = None, None
    for x in range(PLOT_R - 6, 900, -1):
        for y in range(RSI_T + 6, RSI_B - 6, 2):
            p = px[x, y]
            if all(abs(p[i] - purple[i]) <= 14 for i in range(3)):
                x_last, y_last = x, y
                break
        if x_last:
            break
    assert y_last is not None and abs(y_last - y_exp) <= 6, \
        f"drawn RSI must END on the printed number (expected y≈{y_exp} for {rsi_printed:.1f}), got y={y_last}"


def test_08_live_gap_honesty_tie_drawn_when_quote_sits_apart():
    an, _cs = _synthetic_an(price_gap=25.0)  # a big DOCUMENTED live gap
    png = charts.render_analysis_chart(an)
    assert png
    from PIL import Image
    px = Image.open(io.BytesIO(png)).convert("RGB").load()
    tie_x = _xs_of(84)
    gold_dots = sum(1 for y in range(PLOT_T, PLOT_B)
                    if all(abs(px[tie_x + k, y][i] - (245, 197, 66)[i]) <= 12 for i, k in ((0, 0), (1, 0), (2, 0))))
    assert gold_dots >= 6, f"the dotted LIVE↔candle honesty tie must be visible at x={tie_x} (found {gold_dots} gold px)"


def test_09_caption_and_chart_still_render_on_real_wire(env):
    with patch.object(market_data, "fetch_candles", side_effect=lambda *a, **k: _fake_payload()), \
         patch.object(market_data, "market_state", return_value=True), \
         patch.object(analytics.market_data, "execution_quote",
                      return_value={"ok": True, "price": float(_wire_candles()[-1]["close"]),
                                    "provider": "anchor"}):
        res = analytics.run_analysis(USER_UID, "XAUUSD", "M15", "", "", "ALL", enforce_plan=True)
    an = res["analysis"]
    png = charts.render_analysis_chart(an)
    assert png is not None and len(png) > 20000
    assert int.from_bytes(png[16:20], "big") == 1600 and int.from_bytes(png[20:24], "big") == 1000
    cap = charts.render_analysis_caption(an)
    assert config.BRAND in cap and len(cap) <= 1024
