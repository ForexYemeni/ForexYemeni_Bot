"""v8.17.19 Regression Suite — «التوقيع القانوني لمفتاح Bybit» (report #12 follow-up).

The owner's NEW key is KNOWN to Bybit (the error class changed from
«API key is invalid»/10003 to «Error sign»/10004) — exposing a LATENT
defect in our own probe: the signed query string was built in a
well-formed but NON-canonical order (api_key, timestamp, recv_window).
Bybit's official SDK (pybit) builds the query in SORTED key order and
signs EXACTLY the transmitted bytes. v8.17.19 aligns:

  1. the query string is pybit-canonical sorted: api_key < recv_window
     < timestamp;
  2. the signature covers ts + api_key + recv_window + THAT SAME query,
    and the URL transmits that query verbatim (no re-serialisation).

If a 10004 survives this fix, the only remaining variable is the secret
itself — the panel hint now says precisely that.
"""
from __future__ import annotations

import hashlib
import hmac
import sys
import re
from urllib.parse import urlparse, parse_qsl

from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb.engines import market_data


def _capture_url(resp: dict):
    captured: dict[str, str] = {}

    def _fake(url, timeout=10, headers=None):
        captured["url"] = url
        return resp
    return _fake, captured


KEY, SECRET = "8s3OisLUsCcPP0UgpO", "qvMyiABbQNa5BUZSVO9ALp6Z1w8j1kfiS53O"


def test_01_query_is_pybit_canonical_sorted():
    fake, captured = _capture_url({"retCode": 0, "retMsg": "OK"})
    with patch.object(market_data, "_http_json", side_effect=fake):
        market_data.verify_bybit_api(KEY, SECRET)
    q = urlparse(captured["url"]).query
    keys = [k for k, _ in parse_qsl(q, keep_blank_values=True) if k != "sign"]
    assert keys == sorted(keys), "the transmitted query MUST be in sorted key order"


def test_02_sign_covers_exactly_the_transmitted_bytes():
    """The signature equals HMAC-SHA256(secret, ts+key+recv+sent_query) —
    the sign and the URL can never drift apart."""
    fake, captured = _capture_url({"retCode": 0, "retMsg": "OK"})
    with patch.object(market_data, "_http_json", side_effect=fake):
        market_data.verify_bybit_api(KEY, SECRET)
    url = captured["url"]
    assert url.count("/v5/user/query-api?") == 1
    q = urlparse(url).query
    pairs = dict(parse_qsl(q, keep_blank_values=True))
    sent_query = q.split("&sign=")[0]
    expected = hmac.new(SECRET.encode(),
                        f"{pairs['timestamp']}{KEY}5000{sent_query}".encode(),
                        hashlib.sha256).hexdigest()
    assert pairs["sign"] == expected, "sign must cover ts+key+recv+EXACT sent query"
    assert re.match(r"^api_key=.+&recv_window=5000&timestamp=\d+&sign=", q), \
        "canonical order: api_key < recv_window < timestamp"


def test_03_result_contract_still_intact():
    fake, _ = _capture_url({"retCode": 0, "retMsg": "OK"})
    with patch.object(market_data, "_http_json", side_effect=fake):
        res = market_data.verify_bybit_api(KEY, SECRET)
    assert res["ok"] is True and res["env"] == "الحقيقي" and res["hint"] == ""
