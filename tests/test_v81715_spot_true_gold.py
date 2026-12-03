"""v8.17.15 Regression Suite — «السبوت الحقيقي من القناة المستقلة» (owner report #8).

The owner compared the platform against TradingView (OANDA spot 3,648.06) and
found: (1) a 100% visible chart-shape mismatch, (2) the «live» price ~12.5$
(125 gold pips) above real spot — «ليس لحظي وفوري 100%», (3) the card
naming a provider («المصدر: bybit-gold») and an awkward proxy warning glued
inside risk management — while the old luxury card never did that.

Root cause: the v8.17.13/14 rescue served the Bybit LINEAR PERPETUAL
(XAUUSDT) — a funding-carry instrument that trades ABOVE spot. v8.17.15
makes everything SPOT-TRUE:

  * bybit-gold legs (quote & candles) serve SPOT-class tokenized gold
    FIRST: XAUTUSDT then PAXGUSDT on Bybit spot market — each token ≈ 1
    troy oz of allocated gold, tracking real spot (and real chart shape);
    the linear perpetual is the LAST resort only.
  * the gate's bybit reference is spot-true too (a perpetual anchor would
    refuse its own spot candles).
  * cards NEVER name a provider (standing rule — restored);
  * the gate stamp is ONE calm sentence (the note wall is gone);
  * the basis honesty line stands ALONE in plain words; risk management is
    PURE discipline again.
"""
from __future__ import annotations

import json
import math
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb import config
from fysb.engines import market_data as md
from fysb.engines import price_gate as pg
from fysb.services import analytics, subscriptions, users as users_svc
from fysb.ui import cards

ADMIN_UID = 817151
USER_UID = 817152


def _wire_candles(n: int = 120, base: float = 3650.0, step_min: int = 15) -> list[dict]:
    """Fresh bars ending ~15 minutes ago — realistic close age."""
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    bars = []
    px = base
    for i in range(n, 0, -1):
        o = px
        c = base + math.sin(i * 0.22) * 8.0 + (n - i) * 0.12
        bars.append({
            "datetime": (now - timedelta(minutes=i * step_min)).strftime("%Y-%m-%d %H:%M:%S"),
            "open": o, "high": max(o, c) + 3.0, "low": min(o, c) - 3.0, "close": c,
        })
        px = c
    return bars


def _fake_payload(sym="XAUUSD", tf="15min", n=120):
    bars = _wire_candles(n)
    return {
        "symbol": sym, "interval": tf, "values": bars,
        "fetched_at": config.now(), "fetched_epoch": 0,
        "last_candle_iso": bars[-1]["datetime"], "age_seconds": 15,
        "is_proxy": True,   # the bybit-gold rescue leg's honest marker
    }


def _ticker_payload(price: str, symbol: str = "XAUTUSDT") -> dict:
    return {"retCode": 0, "retMsg": "OK", "time": int(time.time() * 1000),
            "result": {"list": [{"symbol": symbol, "lastPrice": price}]}}


class _Resp:
    def __init__(self, payload: dict):
        self._b = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._b


def _recording_urlopen(payloads: dict[str, dict]):
    """urlopen double that RECORDS the requested URLs (category/symbol asserts)
    and answers from a symbol→payload map (default XAUTUSDT)."""
    seen: list[str] = []

    def _open(req, timeout=10):
        url = str(getattr(req, "full_url", req))
        seen.append(url)
        for key, payload in payloads.items():
            if key in url:
                return _Resp(payload)
        return _Resp(payloads.get("_default", _ticker_payload("3648.10")))

    return _open, seen


def _dead_trio():
    return (patch.object(md, "_fetch_goldapi_price", side_effect=RuntimeError("blocked")),
            patch.object(md, "_fetch_venue_gold_price", side_effect=RuntimeError("blocked")),
            patch.object(md, "_fetch_yahoo_quote", side_effect=RuntimeError("blocked")),
            patch.object(md, "_fetch_binance_price", side_effect=RuntimeError("blocked")))


@pytest.fixture(autouse=True)
def _clean():
    md._cache.clear()
    md._fail_streak.clear()
    md.provider_health.reset()
    pg._cache.clear()
    pg._TD_REF_CACHE.update(px=None, t=0.0)
    pg._BQ_REF_CACHE.update(px=None, t=0.0)   # v8.17.26 — the 60s biquote
    yield                                     # reference cache must never
    md._cache.clear()                         # leak a LIVE tick into tests


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v81715.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    monkeypatch.setattr(config, "ADMIN_ID", ADMIN_UID)
    db.init_db()
    for uid, uname, fname in ((ADMIN_UID, "adm81715", "Admin"),
                              (USER_UID, "usr81715", "User")):
        users_svc.ensure_user(SimpleNamespace(id=uid, username=uname, full_name=fname))
    subscriptions.grant_subscription(USER_UID, "VIP", source="TEST", actor=ADMIN_UID)
    return tmp_path


from fysb import db  # noqa: E402  (after helpers pinned the env)


# ---------------------------------------------------------------------------
# 1 — SPOT-TRUE: the quote leg asks for XAUTUSDT on the SPOT market first
# ---------------------------------------------------------------------------
def test_01_quote_leg_serves_spot_token_first():
    _open, seen = _recording_urlopen({})
    with patch("urllib.request.urlopen", _open), \
         patch.object(md, "_fetch_goldapi_price", side_effect=RuntimeError("dead")), \
         patch.object(md, "_fetch_venue_gold_price", side_effect=RuntimeError("dead")):
        q = md.fetch_price("XAUUSD")
    assert q["provider"] == "bybit-gold"
    assert q["price"] == pytest.approx(3648.10)
    assert q.get("observed_at"), "venue timestamp must ride for freshness"
    assert q.get("is_proxy") in (None, False), "a spot token is NOT a premium proxy"
    spot_reqs = [u for u in seen if "category=spot" in u]
    assert spot_reqs, "the SPOT market must be asked FIRST"
    assert any("XAUTUSDT" in u for u in spot_reqs)
    assert not any("category=linear" in u for u in seen), \
        "the 12$-premium perpetual must never be the first choice"


# ---------------------------------------------------------------------------
# 2 — token fallback: XAUT dead → PAXGUSDT answers
# ---------------------------------------------------------------------------
def test_02_token_fallback_xaut_then_paxg():
    _open, _seen = _recording_urlopen({
        "XAUTUSDT": {"retCode": 0, "retMsg": "OK", "time": int(time.time() * 1000),
                     "result": {"list": []}},          # empty list → dead token
        "PAXGUSDT": _ticker_payload("3649.55", "PAXGUSDT"),
    })
    with patch("urllib.request.urlopen", _open):
        q = md.fetch_bybit_spot_gold_quote()
    assert q["symbol"] == "PAXGUSDT"
    assert q["price"] == pytest.approx(3649.55)


# ---------------------------------------------------------------------------
# 3 — candles: SPOT klines first (the real gold SHAPE), linear only last
# ---------------------------------------------------------------------------
def test_03_candle_leg_spot_klines_first():
    md._cache.clear()
    bars = _wire_candles(120)
    with patch.object(md, "_fetch_yahoo_candles", side_effect=RuntimeError("blocked")), \
         patch.object(md, "_fetch_venue_gold_candles", side_effect=RuntimeError("blocked")), \
         patch.object(md, "_fetch_bybit_kline", return_value=bars) as k:
        payload = md.fetch_candles("XAUUSD", "15min", outputsize=120, use_cache=False)
    assert payload["provider"] == "bybit-gold" and payload["is_proxy"] is True
    assert k.call_args.args[0] == "spot"        # SPOT market — real gold shape
    assert k.call_args.args[1] == "XAUTUSDT"    # tokenized gold, not the perpetual


# ---------------------------------------------------------------------------
# 4 — the gate anchor is SPOT-TRUE (a perpetual anchor would refuse its own
#     spot candles — tier must form from the token price)
# ---------------------------------------------------------------------------
def test_04_gate_anchor_is_spot_true():
    p1, p2, p3, p4 = _dead_trio()
    _open, _seen = _recording_urlopen({})
    with p1, p2, p3, p4, patch("urllib.request.urlopen", _open):
        a = pg.anchor("XAUUSD")
    assert a["tier"] in ("SINGLE", "VERIFIED")
    assert a["price"] == pytest.approx(3648.10), "the anchor IS real spot — not a premium"


# ---------------------------------------------------------------------------
# 5 — the owner's wire: dead trio + bybit spot → live headline matches spot
# ---------------------------------------------------------------------------
def test_05_wire_live_headline_matches_real_spot(env):
    close = float(_wire_candles()[-1]["close"])
    p1, p2, p3, p4 = _dead_trio()
    _open, _seen = _recording_urlopen({"_default": _ticker_payload(f"{close + 0.8:.2f}")})
    with patch.object(md, "fetch_candles", side_effect=lambda *a, **k: _fake_payload()), \
         patch.object(md, "market_state", return_value=True), \
         patch.object(analytics.market_data, "execution_quote",
                      return_value={"ok": True, "price": close + 0.8,
                                    "provider": "bybit-gold", "observed_at": config.now()}), \
         p1, p2, p3, p4, patch("urllib.request.urlopen", _open):
        res = analytics.run_analysis(USER_UID, "XAUUSD", "M15", "", "", "SMC", enforce_plan=True)
    assert res["ok"] is True, res.get("error")
    an = res["analysis"]
    assert an["live_quote"] is True
    assert an["price"] == pytest.approx(close + 0.8), "spot-true: inside the $6 floor of the basis"


# ---------------------------------------------------------------------------
# 6 — card hygiene: NO provider names, pure risk line, calm basis line
# ---------------------------------------------------------------------------
def test_06_card_never_names_a_provider_and_risk_is_pure(env):
    close = float(_wire_candles()[-1]["close"])
    with patch.object(md, "fetch_candles", side_effect=lambda *a, **k: _fake_payload()), \
         patch.object(md, "market_state", return_value=True), \
         patch.object(analytics.market_data, "execution_quote",
                      return_value={"ok": True, "price": close + 0.5,
                                    "provider": "bybit-gold", "observed_at": config.now()}):
        res = analytics.run_analysis(USER_UID, "XAUUSD", "M15", "", "", "SMC", enforce_plan=True)
    assert res["ok"] is True
    an = res["analysis"]
    txt = cards.render_analysis_card(an)
    # the standing rule: NO provider/market names on ANY card
    assert "المصدر:" not in txt
    assert "bybit" not in txt.lower() and "goldapi" not in txt.lower()
    assert "binance" not in txt.lower() and "twelvedata" not in txt.lower()
    # risk management is PURE discipline — no awkward proxy prefix
    assert "مشتقة/بديلة" not in txt
    assert "التزم بحجم مخاطرة 1-2% من رأس المال" in txt
    # the basis honesty line exists ALONE and speaks plainly
    assert "أساس الشموع: تغذية ذهب سبوت مستقلة عن وسيطك" in txt
    # the gate stamp is ONE calm sentence (no note wall)
    if an.get("gate_tier") in ("STALE", "DOWN", "GRACE"):
        assert "للعرض فقط الآن؛ الأوامر تنتظر دليلاً حياً" in txt


# ---------------------------------------------------------------------------
# 7 — the perpetual's fate: when only the LINEAR answers, its premium is
#     refused by the basis gate (never crowned live while diverged)
# ---------------------------------------------------------------------------
def test_07_diverged_perpetual_never_headlines_live():
    """The owner's exact incident: a +12$ perpetual premium vs a fresh spot
    close — the headline basis gate refuses it, the close labels honestly."""
    close = 3648.10
    with patch.object(analytics.market_data, "execution_quote",
                      return_value={"ok": True, "price": close + 12.0, "provider": "bybit-gold"}):
        live_px, is_live, source = analytics._basis_gated_headline(
            "XAUUSD", close, close_age_s=15 * 60.0)
    assert is_live is False and live_px == pytest.approx(close)
    assert source == ""
    # a spot-true quote (+0.8$ — inside the $6 floor) IS crowned live
    with patch.object(analytics.market_data, "execution_quote",
                      return_value={"ok": True, "price": close + 0.8, "provider": "bybit-gold"}):
        live_px2, is_live2, _src2 = analytics._basis_gated_headline(
            "XAUUSD", close, close_age_s=15 * 60.0)
    assert is_live2 is True and live_px2 == pytest.approx(close + 0.8)
