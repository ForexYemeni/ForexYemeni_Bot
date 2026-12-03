"""v8.17.16 Regression Suite — «مفتاح Bybit API + أولوية السبوت الحقيقي»
(owner report #9).

The owner swore: «السعر الحقيقي ليس كما هو في bybit» — TRUE: venue token
and derivative prices structurally deviate from real spot. And he ordered:
add a Bybit API key in the SECURITY section of the admin panel and activate
it 100% on the Bybit API symbols.

Delivered:
  1. SECURITY CENTER: «🔐 مفتاح Bybit API» — encrypted key:secret at rest
     (env BYBIT_API_KEY/SECRET first), masked state, signed private TEST
     button (/v5/user/query-api), clear button. Input format KEY:SECRET.
  2. 100% ACTIVATION: every Bybit market request (tickers + klines — ALL
     Bybit symbols) carries the X-BAPI-API-KEY header when a key exists.
  3. REAL-SPOT PRIORITY in the anchor: the keyed reference IS real spot —
     agreement is measured AGAINST it; venue prices never outvote it and
     never drag the anchor to a midpoint blend. Keyed alone → SINGLE at the
     real spot; keyed + one agreeing witness → VERIFIED at the real spot.
"""
from __future__ import annotations

import hashlib
import hmac as _hmac
import json
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb import config, db
from fysb.engines import market_data as md
from fysb.engines import price_gate as pg
from fysb.handlers import admin_system as asys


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


def _recording_urlopen(default_payload: dict):
    seen: list = []

    def _open(req, timeout=10):
        seen.append(req)
        url = str(getattr(req, "full_url", req))
        if "query-api" in url:
            return _Resp({"retCode": 0, "retMsg": "OK", "result": {}})
        return _Resp(default_payload)

    return _open, seen


@pytest.fixture(autouse=True)
def _clean():
    pg._cache.clear()
    pg._TD_REF_CACHE.update(px=None, t=0.0)
    pg._BQ_REF_CACHE.update(px=None, t=0.0)   # v8.17.26 — biquote ref cache
    config._BYBIT_KEY_CACHE.update(v="", t=0.0)
    md._cache.clear()
    md._fail_streak.clear()
    md.provider_health.reset()
    yield
    pg._cache.clear()
    config._BYBIT_KEY_CACHE.update(v="", t=0.0)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v81716.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    monkeypatch.setattr(config, "ADMIN_ID", 817161)
    db.init_db()
    return tmp_path


# ---------------------------------------------------------------------------
# 1 — config: env-first pair + encrypted panel round-trip + cache invalidation
# ---------------------------------------------------------------------------
def test_01_bybit_key_config_env_first_and_panel_roundtrip(tmp_path, monkeypatch):
    db.init_db()
    monkeypatch.setattr(config, "_BYBIT_KEY_RAW", "ENVKEY12345678")
    monkeypatch.setattr(config, "_BYBIT_SECRET_RAW", "ENVSECRET0123456789abcdef")
    assert config.bybit_api_source() == "env"
    assert config.bybit_api_key() == "ENVKEY12345678"
    assert config.has_bybit_api() is True

    # panel: store an encrypted pair, env absent → panel serves it
    monkeypatch.setattr(config, "_BYBIT_KEY_RAW", "")
    monkeypatch.setattr(config, "_BYBIT_SECRET_RAW", "")
    asys._bybit_key_store_sync("PANELKEY12345678:PANELSECRET0123456789abcdef")
    config.invalidate_bybit_key_cache()
    assert config.bybit_api_source() == "panel"
    assert config.bybit_api_key() == "PANELKEY12345678"
    assert config.bybit_api_secret() == "PANELSECRET0123456789abcdef"
    asys._bybit_key_clear_sync()
    config.invalidate_bybit_key_cache()
    assert config.bybit_api_source() == ""


# ---------------------------------------------------------------------------
# 2 — 100% activation: the key header rides EVERY bybit market request
# ---------------------------------------------------------------------------
def test_02_key_header_on_all_bybit_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_BYBIT_KEY_RAW", "MYAPIKEY1234567890")
    monkeypatch.setattr(config, "_BYBIT_SECRET_RAW", "MYSECRET0123456789abcdef")
    _open, seen = _recording_urlopen(_ticker_payload("3648.10"))
    with patch("urllib.request.urlopen", _open):
        md.fetch_bybit_spot_gold_quote()
        md.fetch_bybit_price_category("linear", "XAUUSDT")
        md.fetch_bybit_spot_gold_candles("15min", 40)
    market_reqs = [r for r in seen if ("tickers?" in str(getattr(r, "full_url", ""))
                                      or "kline?" in str(getattr(r, "full_url", "")))]
    assert len(market_reqs) >= 3
    for r in market_reqs:
        headers = {k.lower(): v for k, v in dict(r.headers).items()}
        assert headers.get("x-bapi-api-key") == "MYAPIKEY1234567890", \
            "every bybit market request must carry the API key header"


# ---------------------------------------------------------------------------
# 3 — the signed private test: correct v5 signature + honest failure
# ---------------------------------------------------------------------------
def test_03_verify_bybit_api_signature_and_honest_fail(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_BYBIT_KEY_RAW", "TESTKEY1234567890")
    monkeypatch.setattr(config, "_BYBIT_SECRET_RAW", "TESTSECRET0123456789abcdef")
    _open, seen = _recording_urlopen({})
    with patch("urllib.request.urlopen", _open):
        res = md.verify_bybit_api()
    assert res["ok"] is True
    req = next(r for r in seen if "query-api" in str(getattr(r, "full_url", "")))
    headers = {k.lower(): v for k, v in dict(req.headers).items()}
    key, secret = "TESTKEY1234567890", "TESTSECRET0123456789abcdef"
    ts, recv = headers["x-bapi-timestamp"], headers["x-bapi-recv-window"]
    url = str(req.full_url)
    # v8.17.20 — PURE v5: no query string at all, auth/sign ride the headers;
    # the signed payload is ts + key + recv_window (empty request params).
    assert "?" not in url, "v5 must not carry auth params in the URL"
    expect = _hmac.new(secret.encode(), f"{ts}{key}{recv}".encode(),
                       hashlib.sha256).hexdigest()
    assert headers["x-bapi-sign"] == expect, "the v5 signature must match the spec"
    # honest failure: wrong pair → retCode error surfaces, ok False
    bad = {"retCode": 10003, "retMsg": "invalid sign"}
    with patch("urllib.request.urlopen", lambda req2, timeout=10: _Resp(bad)):
        res2 = md.verify_bybit_api("K2" * 8, "S2" * 24)
    assert res2["ok"] is False and "invalid sign" in res2["ret_msg"]


# ---------------------------------------------------------------------------
# 4 — REAL-SPOT PRIORITY: bybit never outvotes the real spot witness
# ---------------------------------------------------------------------------
def test_04_anchor_real_spot_priority_over_bybit_tokens():
    # v8.17.21 — the TRUE-MARKET MEDIAN contract: venue tokens never outvote
    # a real reference; the anchor is the outlier-trimmed median of the real
    # references (the crown of any single layer — keyed or venue — is gone).
    # v8.17.25 — keyed TD is the CROWNED basis (owner decree); venue tokens
    # may agree (VERIFIED) but the price stays TD's (venue never prices).
    cases = [
        # (sources, expected_price, expected_tier)
        ([("keyed", 3648.0), ("bybit-linear", 3660.5)], 3648.0, "SINGLE"),
        ([("keyed", 3648.0), ("paxg-token", 3649.5)], 3648.0, "VERIFIED"),
        ([("gold-ref", 3648.0), ("keyed", 3648.5), ("bybit-linear", 3662.0)],
         3648.5, "VERIFIED"),
    ]
    for srcs, exp_px, exp_tier in cases:
        pg._cache.clear()
        with patch.object(pg, "_fetch_sources", return_value=srcs):
            a = pg.anchor("XAUUSD")
        assert a["price"] == pytest.approx(exp_px), f"{srcs} must anchor at the REAL spot"
        assert a["tier"] == exp_tier
        assert abs(a["price"] - 3648.5) < 8.0, "the anchor never lands on the token premium"


# ---------------------------------------------------------------------------
# 5 — security center wires: the Bybit button + the key screen render
# ---------------------------------------------------------------------------
def test_05_security_center_and_bybit_key_screen(env, monkeypatch):
    """Repo CI convention: sync tests + asyncio.run (no pytest-asyncio plugin
    on the runners — the v8.17.16 tag CI lesson)."""
    import asyncio

    import tests.helpers as H

    async def _render(uid, call):
        q = H.MockQuery("a:sys_bbkey", uid)
        ctx = SimpleNamespace(user_data={})
        bot = H.MockBot()
        await call(q, uid, ctx, bot)
        texts = [t for t in [e.get("text") for e in q.message.replies]
                 + [s.get("text") for s in bot.sent] if t]
        markups = [str(e.get("markup")) for e in q.message.replies] + \
                  [str(s.get("reply_markup")) for s in bot.sent]
        return "\n".join(texts), "\n".join(markups)

    txt, mk = asyncio.run(_render(817161, asys.admin_security))
    assert "مركز الأمان" in txt
    # v8.27.0 — the key opener rides the reply keyboard now: the LABEL text
    # rides the keyboard (visible in the markup repr); the route map carries
    # the callback_data.
    from fysb.handlers import bottom_kb
    assert "مفتاح Bybit API" in mk
    assert any("sys_bbkey" in d for d in bottom_kb.last_page_map.values())

    txt, mk = asyncio.run(_render(817161, asys.admin_bybitkey))
    assert "مفتاح Bybit API" in txt
    assert "الحقيقي المفتاحي" in txt, "the honesty note lives on the screen"
    assert "100%" in txt, "the 100% activation promise lives on the screen"
