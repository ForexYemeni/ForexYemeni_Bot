"""v8.17.18 Regression Suite — «التشخيص البيئي لفحص مفتاح Bybit» (report #11).

The owner's REAL Bybit keys (twice!) failed the panel's signed probe with
«API key is invalid» — retCode 10003, meaning Bybit's MAINNET does not know
the key AT ALL (IP is provably not the cause: the owner's key is IP-free).
Exactly two real-world causes produce this: a key created inside the Demo
Trading environment (api-demo.bybit.com) / Testnet, or the email ACTIVATION
link never being clicked (Bybit keeps the key unknown until it is).

v8.17.18 makes the panel TELL which one it is instead of the owner guessing:
  1. mainnet retCode 0          → valid, 100% activation confirmed.
  2. mainnet 10003 + demo 0     → the key belongs to the DEMO environment —
     the hint names it and instructs creating a key from the real site.
  3. mainnet 10003 + testnet 0  → same, for Testnet.
  4. every host 10003           → the hint names the unclicked activation
     email (or a deleted key) — and rules IP out explicitly.
  5. mainnet 10005              → key KNOWN but lacking permission — stop
     hopping environments and say exactly that (probe count stays 1).
Contract kept: {ok, ret_msg} always present for the panel call sites.
"""
from __future__ import annotations

import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb.engines import market_data


def _resp(code: int, msg: str = "") -> dict:
    return {"retCode": code, "retMsg": msg or ("OK" if code == 0 else "err")}


def _route(per_host: dict[str, list]):
    """A fake _http_json routed by URL host, popping canned responses."""
    calls = {"n": 0}

    def _fake(url, timeout=10, headers=None):
        host = url.split("/")[2] if url.count("/") >= 2 else "?"
        calls["n"] += 1
        for prefix, script in per_host.items():
            if host.startswith(prefix):
                return script.pop(0)
        raise RuntimeError(f"unexpected host {host}")
    return _fake, calls


HOSTS = {"api.bybit": None, "api-demo.bybit": None, "api-testnet.bybit": None}


def test_01_mainnet_ok_is_valid_with_clean_result():
    route, calls = _route({"api.bybit": [_resp(0)], "api-demo.bybit": [], "api-testnet.bybit": []})
    with patch.object(market_data, "_http_json", side_effect=route):
        res = market_data.verify_bybit_api("K1234567890", "S" * 20)
    assert res["ok"] is True
    assert res["env"] == "الحقيقي"
    assert res["hint"] == ""
    assert res["ret_msg"] == "OK"
    assert calls["n"] == 1, "a valid mainnet key must NOT probe other environments"


def test_02_demo_key_is_named_and_rejected_with_precision():
    route, _ = _route({"api.bybit": [_resp(10003, "API key is invalid")],
                       "api-demo.bybit": [_resp(0)],
                       "api-testnet.bybit": []})
    with patch.object(market_data, "_http_json", side_effect=route):
        res = market_data.verify_bybit_api("K1234567890", "S" * 20)
    assert res["ok"] is False, "a demo key is useless for our mainnet market requests"
    assert res["env"] == "التجريبي Demo"
    assert "التجريبي" in res["hint"] and "الحقيقي" in res["hint"]


def test_03_all_unknown_points_to_email_activation_and_rules_out_ip():
    route, _ = _route({"api.bybit": [_resp(10003, "API key is invalid")],
                       "api-demo.bybit": [_resp(10003, "API key is invalid")],
                       "api-testnet.bybit": [_resp(10003, "API key is invalid")]})
    with patch.object(market_data, "_http_json", side_effect=route):
        res = market_data.verify_bybit_api("K1234567890", "S" * 20)
    assert res["ok"] is False and res["code"] == 10003
    assert "البريد" in res["hint"], "the unclicked activation email is cause #1"
    assert "IP" in res["hint"], "IP must be explicitly ruled out (the key is IP-free)"


def test_04_testnet_key_is_named():
    route, _ = _route({"api.bybit": [_resp(10003, "API key is invalid")],
                       "api-demo.bybit": [_resp(10003, "API key is invalid")],
                       "api-testnet.bybit": [_resp(0)]})
    with patch.object(market_data, "_http_json", side_effect=route):
        res = market_data.verify_bybit_api("K1234567890", "S" * 20)
    assert res["ok"] is False
    assert res["env"] == "الاختباري Testnet"
    assert "Testnet" in res["hint"]


def test_05_permission_error_stops_hopping_and_says_so():
    route, calls = _route({"api.bybit": [_resp(10005, "permission denied")],
                           "api-demo.bybit": [], "api-testnet.bybit": []})
    with patch.object(market_data, "_http_json", side_effect=route):
        res = market_data.verify_bybit_api("K1234567890", "S" * 20)
    assert res["ok"] is False
    assert res["code"] == 10005
    assert calls["n"] == 1, "a KNOWN key must not be probed against other environments"
    assert "صلاحية" in res["hint"]


def test_06_panel_contract_ok_and_ret_msg_always_present():
    route, _ = _route({"api.bybit": [_resp(10003, "API key is invalid")],
                       "api-demo.bybit": [_resp(0)]})
    with patch.object(market_data, "_http_json", side_effect=route):
        res = market_data.verify_bybit_api("", "")   # nothing configured
    assert res["ok"] is False and "ret_msg" in res and "hint" in res
    assert res["ret_msg"], "the panel renders ret_msg directly"
