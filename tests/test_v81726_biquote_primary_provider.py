"""v8.17.26 Regression Suite — «BiQuote الأساس الملكي + التحكم من اللوحة»
(the owner's commission, executed «بشكل فاخر»).

BiQuote.io — verified by the owner and documented here: a FREE, KEYLESS
MT5-broker feed (real-time tick + Bid/Ask + OHLC, 15k req/min/IP). Its
basis is MT5 CFD pricing — THE owner's platform class (report #14's
simultaneous screenshots proved the public-spot pack, not MT5, was the
side diverging from his platform).

Contract executed:
  1. biquote quote parses mid/bid/ask with an observation stamp and
     refuses non-positive prices; candles drop the rolling bar and
     require MIN_CANDLES;
  2. gold/metals/fx QUOTE+CANDLE chains: BIQUOTE first, TWELVEDATA second,
     the old legs as failover; crypto untouched (Binance first);
  3. the fetch_price/fetch_candles biquote legs return MT5-basis payloads
     through the price gate like any other leg;
  4. the ANCHOR crowns the owner's basis: biquote when alive, then keyed
     TD (v8.17.25 decree); the median ladder remains the failover net
     (v8.17.8 freeze + #9 venue-never-prices intact);
  5. the PANEL controls the primary provider: `price_provider` setting
     (BIQUOTE/TWELVEDATA/empty=auto) outranks the env default; unknown
     values degrade to auto.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb import config, db
from fysb.engines import market_data as md, price_gate as pg


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v81726.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    monkeypatch.setattr(config, "ADMIN_ID", 817261)
    db.init_db()
    db.set_setting("price_provider", "")
    pg._cache.clear()
    pg._BQ_REF_CACHE["px"], pg._BQ_REF_CACHE["t"] = None, 0.0
    return tmp_path


# ---------------------------------------------------------------------------
# 1 — the biquote adapters (parsing honesty + completed-bars-only)
# ---------------------------------------------------------------------------
def _bq_quote(mid=3638.53, bid=3638.35, ask=3638.71, ts="2026-11-30T15:16:00Z"):
    d = {"mid": mid, "bid": bid, "ask": ask, "time": ts}
    if bid is None:
        d.pop("bid")
    if ask is None:
        d.pop("ask")
    return d


def test_01_quote_parses_bid_ask_and_stamp():
    with patch.object(md, "_http_json", return_value=_bq_quote()):
        q = md.fetch_biquote_quote("XAUUSD")
    assert q["price"] == pytest.approx(3638.53, abs=1e-9)
    assert q["bid"] == pytest.approx(3638.35) and q["ask"] == pytest.approx(3638.71)
    assert q["source"] == "biquote" and q["observed_at"]


def test_02_quote_mid_fallback_and_refusal():
    with patch.object(md, "_http_json", return_value={"bid": 10.0, "ask": 10.2}):
        assert md.fetch_biquote_quote("XAUUSD")["price"] == pytest.approx(10.1)
    with patch.object(md, "_http_json", return_value={"mid": 0}):
        with pytest.raises(RuntimeError):
            md.fetch_biquote_quote("XAUUSD")


def test_03_candles_drop_the_rolling_bar_and_require_minimum():
    # v8.17.27 — the REAL contract (verified live on biquote.io, all five
    # intervals): {"bars": [...]} with ISO openTime, an explicit isOpen flag
    # on the rolling bar, and NEWEST-FIRST ordering.
    base = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    rows = [{"openTime": (base - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "open": 3600 + h, "high": 3601 + h, "low": 3599 + h,
             "close": 3600.5 + h, "isOpen": h == 0} for h in range(40)]
    rows = rows[::-1]                            # newest-first, as the API speaks
    with patch.object(md, "_http_json", return_value={"bars": rows}):
        vals = md._fetch_biquote_candles("XAUUSD", "H1", 40)
    assert len(vals) == 39                       # the rolling bar is gone
    assert vals[-1]["close"] == pytest.approx(3601.5)   # last COMPLETED bar (h=1)
    assert vals[0]["datetime"] < vals[-1]["datetime"]   # ascending (oldest first)
    with patch.object(md, "_http_json", return_value={"bars": rows[:10]}):
        with pytest.raises(RuntimeError):
            md._fetch_biquote_candles("XAUUSD", "H1", 10)


# ---------------------------------------------------------------------------
# 2 — chains: biquote first, TD second, failover intact, crypto untouched
# ---------------------------------------------------------------------------
def test_04_gold_chains_biquote_first_td_second(env):
    assert md._QUOTE_CHAINS["gold"] == ["biquote", "twelvedata", "spot-ref", "venue-gold", "bybit-gold"]
    assert md._CANDLE_CHAINS["gold"] == ["biquote", "twelvedata", "fx-ref", "venue-gold", "bybit-gold"]
    assert md._QUOTE_CHAINS["metal"] == ["biquote", "twelvedata", "spot-ref"]
    assert md._QUOTE_CHAINS["fx"] == ["biquote", "fx-ref", "twelvedata"]
    assert md._QUOTE_CHAINS["crypto"][0] == "binance", "crypto untouched (Binance-first)"
    # keyless: biquote keeps leading; keyed TD drops out (needs a key)
    assert md._ordered_chain(md._QUOTE_CHAINS["gold"], "", False) == \
        ["biquote", "spot-ref", "venue-gold", "bybit-gold"]


# ---------------------------------------------------------------------------
# 3 — the anchor crowns the owner's basis (biquote, then keyed TD)
# ---------------------------------------------------------------------------
def test_05_anchor_crowns_biquote_with_agreement(env):
    srcs = [("biquote", 3638.53), ("gold-ref", 3640.0), ("keyed", 3639.0)]
    with patch.object(pg, "_fetch_sources", return_value=srcs):
        a = pg.anchor("XAUUSD")
    assert a["price"] == pytest.approx(3638.53, abs=0.2), "biquote IS the basis"
    assert a["tier"] == "VERIFIED"


def test_06_biquote_alive_disagreeing_pack_is_honest_single(env):
    srcs = [("biquote", 3638.5), ("gold-ref", 3667.0), ("fx-ref-quote", 3668.0)]
    with patch.object(pg, "_fetch_sources", return_value=srcs):
        a = pg.anchor("XAUUSD")
    assert a["price"] == pytest.approx(3638.5, abs=0.2), "the owner's basis, no median invention"
    assert a["tier"] == "SINGLE"


def test_07_td_fallback_crowns_when_biquote_dead(env):
    srcs = [("keyed", 3637.0), ("gold-ref", 3638.0), ("fx-ref-quote", 3638.4)]
    with patch.object(pg, "_fetch_sources", return_value=srcs):
        a = pg.anchor("XAUUSD")
    assert a["price"] == pytest.approx(3637.0, abs=0.2), "v8.17.25 decree: TD second"
    assert a["tier"] == "VERIFIED"


def test_08_median_ladder_survives_when_both_crowns_dead(env):
    srcs = [("gold-ref", 3648.0), ("fx-ref-quote", 3648.4)]
    with patch.object(pg, "_fetch_sources", return_value=srcs):
        a = pg.anchor("XAUUSD")
    assert a["price"] == pytest.approx(3648.2, abs=0.2)
    assert a["tier"] == "VERIFIED"


# ---------------------------------------------------------------------------
# 4 — the PANEL controls the primary provider
# ---------------------------------------------------------------------------
def test_09_price_provider_setting_outranks_env(env, monkeypatch):
    monkeypatch.setattr(config, "PRICE_PROVIDER", "")
    db.set_setting("price_provider", "BIQUOTE")
    assert md._preferred_provider() == "BIQUOTE"
    db.set_setting("price_provider", "TWELVEDATA")
    assert md._preferred_provider() == "TWELVEDATA"
    db.set_setting("price_provider", "")
    assert md._preferred_provider() == "", "empty setting falls back to env (auto)"


def test_10_preference_biquote_moves_it_first_and_unknown_degrades(env, monkeypatch):
    monkeypatch.setattr(config, "PRICE_PROVIDER", "")
    db.set_setting("price_provider", "TWELVEDATA")
    chain = md._ordered_chain(md._QUOTE_CHAINS["gold"], md._preferred_provider(), True)
    assert chain[0] == "twelvedata" and "biquote" in chain, "failover net intact"
    db.set_setting("price_provider", "GARBAGE")
    chain2 = md._ordered_chain(md._QUOTE_CHAINS["gold"], md._preferred_provider(), True)
    assert chain2[0] == "biquote", "unknown values degrade to the decree order"
