"""v8.17.21 Regression Suite — «المرساة الإجمالية الصادقة» (report #13).

The owner's platform AND Bybit showed 3,645 while the bot's analysis chart
read LIVE 3,633.99 — ~11$ off the market the owner can SEE on every
platform. Root cause: since v8.17.16 the anchor CROWNED the keyed layer
unconditionally («السبوت الحقيقي المفتاحي») — and today the keyed feed is
itself the outlier (~11$ below the pack). The crown is abolished:

  1. anchor = outlier-trimmed median of live NON-VENUE references; venue
     tokens may AGREE (VERIFIED) but never outvote a real reference (#9);
  2. a deviant layer — keyed or venue — is trimmed by the majority;
  3. the fetch_price HEADLINE for gated gold IS the VERIFIED anchor —
     a deviant chain layer can no longer headline the real market;
  4. the keyed reference cache is 60s (was 300) — no stale poisoning;
  5. the live probe shows EVERY layer + the anchor (layers only, no
     vendor names).
"""
from __future__ import annotations

import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb import config, db
from fysb.engines import market_data, price_gate as pg

REAL_PACK = [("keyed", 3634.0), ("gold-ref", 3640.5),
             ("fx-ref-quote", 3643.0), ("bybit-linear", 3645.0)]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v81721.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    monkeypatch.setattr(config, "ADMIN_ID", 817211)
    # this file TESTS the gate itself — undo the global test-env kill switch
    monkeypatch.setenv("FYSB_PRICE_GATE", "1")
    db.init_db()
    db.set_setting("price_gate_enabled", "1")
    pg._cache.clear()
    pg._TD_REF_CACHE["px"], pg._TD_REF_CACHE["t"] = None, 0.0
    return tmp_path


def test_01_deviant_keyed_never_anchors_the_pack(env):
    """The report #13 story: keyed 3,634 vs the pack ~3,640-3,645 →
    the anchor is the pack's trimmed median (~3,641.75), NOT the deviant."""
    with patch.object(pg, "_fetch_sources", return_value=REAL_PACK):
        a = pg.anchor("XAUUSD")
    assert a["price"] == pytest.approx(3641.75, abs=0.2)
    assert a["price"] != pytest.approx(3634.0, abs=0.5), "the deviant layer never crowns"
    assert a["tier"] == "VERIFIED"


def test_02_close_real_refs_are_verified_at_their_median(env):
    with patch.object(pg, "_fetch_sources",
                      return_value=[("keyed", 3648.0), ("gold-ref", 3648.4)]):
        a = pg.anchor("XAUUSD")
    assert a["price"] == pytest.approx(3648.2, abs=0.2)
    assert a["tier"] == "VERIFIED"


def test_03_contradicted_real_refs_freeze_everything(env):
    """The v8.17.8 decree stands: contradicted real references NEVER yield an
    invented median — the anchor freezes honestly (price None, DOWN)."""
    with patch.object(pg, "_fetch_sources",
                      return_value=[("keyed", 3634.0), ("gold-ref", 3648.0)]):
        a = pg.anchor("XAUUSD")
    assert a["price"] is None and a["tier"] == "DOWN"


def test_04_venue_only_day_uses_legacy_consensus(env):
    with patch.object(pg, "_fetch_sources",
                      return_value=[("bybit-linear", 3645.0), ("paxg-token", 3646.0)]):
        a = pg.anchor("XAUUSD")
    assert a["price"] == pytest.approx(3645.5, abs=0.2)
    assert a["tier"] == "VERIFIED"


def test_05_headline_is_the_verified_anchor_not_a_deviant_chain_layer(env):
    """fetch_price must headline the proven anchor — the chain (keyed first)
    would have returned 3,634; the market truth is ~3,641.75."""
    with patch.object(pg, "_fetch_sources", return_value=REAL_PACK), \
         patch.object(market_data, "_fetch_td_price", return_value=3634.0):
        q = market_data.fetch_price("XAUUSD", use_cache=False)
    assert q["price"] == pytest.approx(3641.75, abs=0.2)
    assert q.get("source") == "GATE-VERIFIED"


def test_06_keyed_reference_cache_is_quota_safe_but_live(env):
    assert pg._TD_REF_TTL <= 60.0, "a 5-minute keyed cache poisoned the anchor"


def test_07_single_real_ref_plus_agreeing_venue_is_verified_at_the_real_price(env):
    """The v8.17.9 contract: an agreeing venue witness LIFTS VERIFIED — but
    the price stays the REAL reference's (venue never sets the price)."""
    with patch.object(pg, "_fetch_sources",
                      return_value=[("gold-ref", 3648.0), ("bybit-linear", 3650.0)]):
        a = pg.anchor("XAUUSD")
    assert a["price"] == pytest.approx(3648.0, abs=0.2), "the REAL ref owns the price"
    assert a["tier"] == "VERIFIED"
