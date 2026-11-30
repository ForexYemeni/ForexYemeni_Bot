"""v8.17.20 Regression Suite — «نداء v5 النقي + الطبقة المفتاحية أولاً».

Owner's server WAS on v8.17.19 (the new 10004 hint text proved it) and
Bybit STILL answered «Error sign». Root cause found at last: our probe
used the DEAD PRE-V5 STYLE — api_key/timestamp/recv_window AND a trailing
sign= in the URL — while v5 authentication lives in HEADERS ONLY and the
server verifies HMAC over ts + api_key + recv_window + THE RECEIVED QUERY
STRING VERBATIM. The received query carried bytes our signature never
covered (including &sign=...) → deterministic 10004, whatever the order.

Contract now:
  1. /v5/user/query-api is called with NO query string at all (it takes
     no params) — nothing for the server to reconstruct beyond nothing;
  2. the signature is HMAC-SHA256(secret, ts + key + recv_window) exactly;
  3. auth rides the four X-BAPI-* headers (+ the documented SIGN-TYPE 2);
  4. with a market key configured and NO explicit preference, the KEYED
     institutional layer headlines quote/candle chains for non-crypto
     classes (the owner's decree: take the real prices from his linked
     provider) — an explicit PRICE_PROVIDER still wins; crypto untouched.
"""
from __future__ import annotations

import hashlib
import hmac
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb.engines import market_data


KEY, SECRET = "8s3OisLUsCcPP0UgpO", "qvMyiABbQNa5BUZSVO9ALp6Z1w8j1kfiS53O"


def _capture():
    captured: dict = {}

    def _fake(url, timeout=10, headers=None):
        captured["url"] = url
        captured["headers"] = headers or {}
        return {"retCode": 0, "retMsg": "OK"}
    return _fake, captured


def test_01_no_query_string_at_all():
    fake, cap = _capture()
    with patch.object(market_data, "_http_json", side_effect=fake):
        market_data.verify_bybit_api(KEY, SECRET)
    assert cap["url"].split("?")[0].endswith("/v5/user/query-api")
    assert "?" not in cap["url"], "v5 carries NO auth in the URL — headers only"


def test_02_sign_is_hmac_over_ts_key_recv_only():
    fake, cap = _capture()
    with patch.object(market_data, "_http_json", side_effect=fake):
        market_data.verify_bybit_api(KEY, SECRET)
    ts = cap["headers"]["X-BAPI-TIMESTAMP"]
    expected = hmac.new(SECRET.encode(), f"{ts}{KEY}5000".encode(),
                        hashlib.sha256).hexdigest()
    assert cap["headers"]["X-BAPI-SIGN"] == expected


def test_03_auth_headers_complete():
    fake, cap = _capture()
    with patch.object(market_data, "_http_json", side_effect=fake):
        market_data.verify_bybit_api(KEY, SECRET)
    h = cap["headers"]
    assert h["X-BAPI-API-KEY"] == KEY
    assert h["X-BAPI-RECV-WINDOW"] == "5000"
    assert h.get("X-BAPI-SIGN-TYPE") == "2"
    assert len(h["X-BAPI-SIGN"]) == 64


def test_04_keyed_layer_heads_the_gold_chain_when_key_present():
    chain = market_data._ordered_chain(
        list(market_data._QUOTE_CHAINS["gold"]), "", True, keyed_first=True)
    assert chain[0] == "twelvedata", "the owner's keyed feed headlines by default"
    assert set(chain) == set(market_data._QUOTE_CHAINS["gold"]), "failover net intact"


def test_05_explicit_preference_still_wins_over_keyed_default():
    chain = market_data._ordered_chain(
        list(market_data._QUOTE_CHAINS["gold"]), "SPOT-REF", True, keyed_first=True)
    assert chain[0] == "spot-ref", "the owner's explicit choice outranks the default"


def test_06_crypto_keeps_exchange_feeds_first():
    chain = market_data._ordered_chain(
        list(market_data._QUOTE_CHAINS["crypto"]), "", True, keyed_first=False)
    assert chain[0] == "binance", "crypto keeps its live exchange feed first"


def test_07_no_key_never_puts_keyed_layer_in_chain():
    chain = market_data._ordered_chain(
        list(market_data._QUOTE_CHAINS["gold"]), "", False, keyed_first=True)
    assert "twelvedata" not in chain and chain[0] == "spot-ref"
