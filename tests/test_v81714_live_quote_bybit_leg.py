"""v8.17.14 Regression Suite — «السعر الحي دائماً» (owner report #7).

The owner's channel caption showed only:
  «▎💵 إغلاق شمعة التحليل: 3,664.55 · 🕯 وقت الإغلاق: 2026-11-30 06:00:00»
and asked for the LIVE real price instead («السعر الحي والفعلي رجاء»).

The caption already PREFERS live (v8.17.10) — but on the owner's host the
LIVE QUOTE chain had no working leg at that moment (spot-ref=gold-api dead,
venue-gold=binance dead, keyed=TwelveData quota-burned/unreachable), so the
honest fallback labeled the close as exactly that. v8.17.13 gave CANDLES a
keyless Bybit rescue — v8.17.14 gives QUOTES the same independent leg:

  * `bybit-gold` quote provider: Bybit V5 linear XAUUSDT last price WITH the
    venue server timestamp (observed_at) — keyless, 24/7, different infra.
  * `execution_quote` freshness (ok) works on that timestamp, so the
    v8.17.10 headline basis gate can crown it «السعر الحي» — but ONLY after
    its corridor check against the analyzed close passes (poison refusal
    untouched: a diverged perpetual premium never headlines as live).
  * The caption keeps its honest fallback for the true no-live moment.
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
from fysb.services import analytics, subscriptions, users as users_svc
from fysb.ui import charts

USER_UID = 817141


def _wire_candles(n: int = 90) -> list[dict]:
    """Fresh M15 bars ending ~15 minutes ago — a REALISTIC close age, so the
    headline basis gate's age fairness stays in its normal (tight) regime."""
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    bars = []
    px = 2630.0
    for i in range(n, 0, -1):
        o = px
        c = 2630.0 + math.sin(i * 0.25) * 4.0 + (n - i) * 0.35 + (1.6 if i % 3 else -1.2)
        bars.append({
            "datetime": (now - timedelta(minutes=i * 15)).strftime("%Y-%m-%d %H:%M:%S"),
            "open": o, "high": max(o, c) + 2.2, "low": min(o, c) - 2.0, "close": c,
        })
        px = c
    return bars


def _fake_payload(sym="XAUUSD", tf="15min", n=90):
    bars = _wire_candles(n)
    return {
        "symbol": sym, "interval": tf, "values": bars,
        "fetched_at": config.now(), "fetched_epoch": 0,
        "last_candle_iso": bars[-1]["datetime"], "age_seconds": 15,
    }


def _ticker(last: str, observed_ms: int | None = None) -> dict:
    return {"retCode": 0, "retMsg": "OK",
            "time": observed_ms if observed_ms is not None else int(time.time() * 1000),
            "result": {"list": [{"symbol": "XAUUSDT", "lastPrice": last}]}}


class _Resp:
    def __init__(self, payload: dict):
        self._b = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._b


def _dead_trio():
    """spot-ref (gold-api) + venue-gold dead — the owner's hosting reality."""
    return (patch.object(md, "_fetch_goldapi_price", side_effect=RuntimeError("blocked")),
            patch.object(md, "_fetch_venue_gold_price", side_effect=RuntimeError("blocked")))


@pytest.fixture(autouse=True)
def _clean():
    md._cache.clear()
    md._fail_streak.clear()
    md.provider_health.reset()
    yield
    md._cache.clear()


# ---------------------------------------------------------------------------
# 1 — quote chain contract: the keyless live leg sits before keyed
# ---------------------------------------------------------------------------
def test_01_gold_quote_chain_has_keyless_live_leg():
    assert md._QUOTE_CHAINS["gold"] == ["biquote", "twelvedata", "spot-ref", "venue-gold", "bybit-gold"]
    # NEVER dependent on the key
    assert md._ordered_chain(md._QUOTE_CHAINS["gold"], "", False) == \
        ["biquote", "spot-ref", "venue-gold", "bybit-gold"]


# ---------------------------------------------------------------------------
# 2 — the quote adapter: price + venue observation timestamp
# ---------------------------------------------------------------------------
def test_02_bybit_quote_adapter_carries_observation_timestamp():
    now_ms = int(time.time() * 1000)
    with patch("urllib.request.urlopen", lambda req, timeout=10: _Resp(_ticker("3668.31", now_ms))), \
         patch.object(md, "_fetch_goldapi_price", side_effect=RuntimeError("dead")), \
         patch.object(md, "_fetch_venue_gold_price", side_effect=RuntimeError("dead")):
        q = md.fetch_bybit_linear_quote("XAUUSDT")
        assert q["price"] == 3668.31
        assert q["observed_at"], "the venue server timestamp must ride along"
        # execution_quote freshness crown: ok=True for a FRESH observed price
        eq = md.execution_quote("XAUUSD")
    assert eq["ok"] is True and eq["price"] == 3668.31


# ---------------------------------------------------------------------------
# 3 — the owner's wire: dead trio + bybit alive → LIVE headline + caption
# ---------------------------------------------------------------------------
def test_03_wire_dead_trio_bybit_quote_headlines_live(env_setup):
    close = float(_wire_candles()[-1]["close"])
    p1, p2 = _dead_trio()
    with patch.object(md, "fetch_candles", side_effect=lambda *a, **k: _fake_payload()), \
         patch.object(md, "market_state", return_value=True), \
         p1, p2, \
         patch("urllib.request.urlopen", lambda req, timeout=10: _Resp(_ticker(f"{close + 1.0:.2f}"))):
        res = analytics.run_analysis(USER_UID, "XAUUSD", "M15", "", "", "SMC", enforce_plan=True)
    assert res["ok"] is True, res.get("error")
    an = res["analysis"]
    assert an["live_quote"] is True, "the keyless live leg must headline"
    assert an["price"] == pytest.approx(close + 1.0, abs=0.05)  # ticker is 2dp
    assert an["quote_source"] == "bybit-gold"
    cap = charts.render_analysis_caption(an)
    assert "السعر الحي" in cap
    assert "إغلاق شمعة التحليل" not in cap, \
        "the owner's ask: live price — the close line must not headline"
    # the chart header rides the SAME live number
    png = charts.render_analysis_chart(an)
    assert png and png[:8] == b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------------------
# 4 — poison protection stands: a diverged bybit quote NEVER headlines live
# ---------------------------------------------------------------------------
def test_04_diverged_bybit_quote_is_refused_by_the_basis_gate(env_setup):
    close = float(_wire_candles()[-1]["close"])
    p1, p2 = _dead_trio()
    with patch.object(md, "fetch_candles", side_effect=lambda *a, **k: _fake_payload()), \
         patch.object(md, "market_state", return_value=True), \
         p1, p2, \
         patch("urllib.request.urlopen", lambda req, timeout=10: _Resp(_ticker(f"{close + 30.0:.2f}"))):
        res = analytics.run_analysis(USER_UID, "XAUUSD", "M15", "", "", "SMC", enforce_plan=True)
    assert res["ok"] is True
    an = res["analysis"]
    assert an["live_quote"] is False, "a +30$ divergence is a different basis, not live"
    assert an["price"] == pytest.approx(close), "the close headlines, never the diverged quote"
    cap = charts.render_analysis_caption(an)
    assert "إغلاق شمعة التحليل" in cap  # honest fallback labeling


# ---------------------------------------------------------------------------
# 5 — freshness honesty: a STALE observed_at is not «live»
# ---------------------------------------------------------------------------
def test_05_stale_observed_at_is_not_live():
    stale_ms = int((time.time() - 300) * 1000)  # observed 5 minutes ago
    with patch("urllib.request.urlopen", lambda req, timeout=10: _Resp(_ticker("3668.31", stale_ms))):
        md._cache.clear()
        eq = md.execution_quote("XAUUSD")
    assert eq["ok"] is False, "a 5-minute-old observation may never be crowned live"


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def env_setup(tmp_path, monkeypatch):
    from fysb import db
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v81714.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    monkeypatch.setattr(config, "ADMIN_ID", 817140)
    db.init_db()
    for uid, uname, fname in ((817140, "adm81714", "Admin"),
                              (USER_UID, "usr81714", "User")):
        users_svc.ensure_user(SimpleNamespace(id=uid, username=uname, full_name=fname))
    subscriptions.grant_subscription(USER_UID, "VIP", source="TEST", actor=817140)
    return tmp_path
