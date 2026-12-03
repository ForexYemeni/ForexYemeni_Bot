"""v8.17.8 — «بوابة السعر المؤسسية + النمط المؤسسي» tests — the owner's decree:

 ① the bot must show the REAL market price — 100%, no more, no less — proven
   against independent external references; a poisoned chain basis (the
   30 Nov incident: +56$ off MT5, fake activations, a fake +50 lock) is
   REFUSED and can never become a headline, a signal, an activation or a lock;
 ② with only ONE reference alive the display stays honest but TRADING is
   blocked (fail-closed);
 ③ Arabic inside the PNG boards is shaped and readable on EVERY host — the
   shapers are vendored, the font is bundled (no more mirrored/unreadable
   Arabic in the backtest & watched-paper cards);
 ④ ornamental naming is gone: «المؤسسي/المؤسسية» does not appear in the bot's
   user-facing surfaces — ForexYemeni only, institutional tone;
 ⑤ the true-analysis studio is a real desk: markets pool (full catalog),
   methodology selector, channels without NameError.
"""
from __future__ import annotations

import asyncio
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401  (sets FYSB_PRICE_GATE=0 for the suite)
from fysb import db
from fysb.engines import price_gate as pg

GOLD_REF = 3675.0          # the owner's real MT5 price that night
POISON = 3731.27           # what the bot served instead


@pytest.fixture(autouse=True)
def _clean():
    db.init_db()
    yield
    db.set_setting("price_gate_enabled", "1")


@pytest.fixture()
def gate_on(monkeypatch):
    monkeypatch.setenv("FYSB_PRICE_GATE", "1")
    pg._cache.clear()
    yield
    pg._cache.clear()


def test_two_agreeing_references_prove_the_real_price(gate_on):
    with patch.object(pg, "_fetch_sources",
                      return_value=[("gold-ref", GOLD_REF), ("fx-ref", GOLD_REF + 0.8)]):
        a = pg.anchor("XAUUSD", force=True)
    assert a["verified"] and abs(a["price"] - GOLD_REF) < 1.0
    assert pg.state_of(a) == "OK"
    pg.assert_tradable("XAUUSD")            # trading allowed on proven price
    assert pg.check_quote("XAUUSD", GOLD_REF + 5.0) == pytest.approx(GOLD_REF + 5.0)


def test_poisoned_quote_is_refused_and_anchor_is_served(gate_on):
    """The 30 Nov incident, reproduced: chain says 3731, the market says 3675."""
    with patch.object(pg, "_fetch_sources",
                      return_value=[("gold-ref", GOLD_REF), ("fx-ref", GOLD_REF + 0.5)]):
        pg.anchor("XAUUSD", force=True)
    with pytest.raises(pg.GateRefused):
        pg.check_quote("XAUUSD", POISON)    # +56$ — refused, never a headline
    with pytest.raises(pg.GateRefused):
        pg.check_close("XAUUSD", POISON, age_seconds=120)


def test_single_reference_confirmed_chain_agrees_trades(gate_on):
    """v8.17.9 tier CONFIRMED: one live witness + chain agreeing = tradable."""
    db.set_setting("price_gate_mode", "standard")
    with patch.object(pg, "_fetch_sources", return_value=[("fx-ref", GOLD_REF)]):
        a = pg.anchor("XAUUSD", force=True)
    assert a["price"] == GOLD_REF and not a["verified"] and a["tier"] == "SINGLE"
    assert pg.assert_tradable("XAUUSD")["price"] == GOLD_REF   # standard: allowed
    db.set_setting("price_gate_mode", "strict")
    with pytest.raises(pg.GateUnavailable):
        pg.assert_tradable("XAUUSD")        # strict: verified-only, fail-closed


def test_contradicted_references_freeze_everything(gate_on):
    db.set_setting("price_gate_mode", "standard")
    db.set_setting("price_gate_anchor_json", "")       # no grace evidence
    with patch.object(pg, "_fetch_sources",
                      return_value=[("gold-ref", GOLD_REF), ("fx-ref", POISON)]), \
         patch.object(pg, "_ref_yahoo_spot_candles", return_value=None):
        a = pg.anchor("XAUUSD", force=True)
    assert a["price"] is None and not a["verified"] and a["tier"] == "DOWN"
    with pytest.raises(pg.GateUnavailable):
        pg.assert_tradable("XAUUSD")


def test_close_tolerance_ages_with_the_candle(gate_on):
    with patch.object(pg, "_fetch_sources",
                      return_value=[("gold-ref", GOLD_REF), ("fx-ref", GOLD_REF)]):
        pg.anchor("XAUUSD", force=True)
    pg.check_close("XAUUSD", GOLD_REF + 4.0, age_seconds=600)      # fresh M15: ok
    pg.check_close("XAUUSD", GOLD_REF + 25.0, age_seconds=4 * 3600)  # 4h-old H4 close: ok
    with pytest.raises(pg.GateRefused):
        pg.check_close("XAUUSD", GOLD_REF + 60.0, age_seconds=600)   # poison: refused


def test_watch_notifies_transitions_with_numbers(gate_on):
    db.set_setting("price_gate_state", "")
    with patch.object(pg, "_fetch_sources",
                      return_value=[("gold-ref", GOLD_REF), ("fx-ref", GOLD_REF)]):
        out = pg.watch()
    assert out.get("state") == "OK" and "3,675" not in out["admin_notice"]
    assert "3675" in out["admin_notice"] or "3,675" in out["admin_notice"]
    # no repeated notice while the state holds
    with patch.object(pg, "_fetch_sources",
                      return_value=[("gold-ref", GOLD_REF), ("fx-ref", GOLD_REF)]):
        assert pg.watch() == {}


def test_issuance_gate_blocks_run_analysis(monkeypatch):
    """v8.17.12 — the owner's fifth report fixed: a reference outage must
    never blind DISPLAY. On a truly-DOWN gate run_analysis proceeds with an
    honest DOWN stamp on the card, while the TRADING gate (signals/radar
    via assert_tradable) stays frozen — «للعرض فقط» finally means it."""
    from fysb import config as _config
    from fysb.engines import market_data as md
    from fysb.services import analytics as anl
    monkeypatch.setenv("FYSB_PRICE_GATE", "1")
    db.set_setting("price_gate_mode", "standard")
    db.set_setting("price_gate_anchor_json", "")
    pg._cache.clear()

    def _fake_payload(*a, **k):
        bars = []
        px = 2630.0
        for i in range(90):
            o = px
            c = 2630.0 + i * 0.35 + (1.6 if i % 3 else -1.2)
            bars.append({"datetime": f"2026-11-25 {i // 4:02d}:{(i % 4) * 15:02d}:00",
                         "open": o, "high": max(o, c) + 2.2, "low": min(o, c) - 2.0, "close": c})
            px = c
        return {"symbol": "XAUUSD", "interval": "60min", "values": bars,
                "fetched_at": _config.now(), "fetched_epoch": 0,
                "last_candle_iso": bars[-1]["datetime"], "age_seconds": 15}

    with patch.object(pg, "_fetch_sources", return_value=[]), \
         patch.object(pg, "_ref_yahoo_spot_candles", return_value=None), \
         pytest.raises(pg.GateUnavailable):
        pg.assert_tradable("XAUUSD")
    pg._cache.clear()
    with patch.object(pg, "_fetch_sources", return_value=[]), \
         patch.object(pg, "_ref_yahoo_spot_candles", return_value=None), \
         patch.object(md, "fetch_candles", side_effect=_fake_payload), \
         patch.object(anl.market_data, "execution_quote",
                      return_value={"ok": True, "price": 2660.0, "provider": "anchor"}):
        res = anl.run_analysis(1, "XAUUSD", "H1", "", "", "ALL", enforce_plan=False)
    assert res["ok"] and res["analysis"]["gate_tier"] == "DOWN"
    pg._cache.clear()


def test_arabic_shaping_is_guaranteed_by_the_vendor():
    """Arabic in PNGs must be shaped+bidi-ordered even with NO pip packages."""
    from fysb.ui.update_emblem import _ar
    raw = "الباك-تست الحقيقي"
    shaped = _ar(raw)
    assert shaped != raw and len(shaped) == len(raw)
    from fysb.ui import charts as _charts
    assert _charts._ar(raw) == shaped        # one style source, delegated


def test_bundled_arabic_font_is_real():
    # v8.25.0 — IBM Plex Sans Arabic is the primary royal font (100% coverage
    # of the shaper's Arabic presentation forms + Layout.BASIC libraqm immunity);
    # Amiri and Tajawal stay bundled as fallbacks.
    from PIL import ImageFont
    from fysb.ui.update_emblem import _load_font
    f = _load_font(20)
    assert any(k in f.getname()[0] for k in ("IBM Plex Sans Arabic", "Amiri"))
    assert f.getmask("ميزان").getbbox()      # real glyphs, not tofu boxes
    assert ImageFont.truetype("fysb/ui/assets/fonts/IBMPlexSansArabic-Bold.ttf", 16)
    assert ImageFont.truetype("fysb/ui/assets/fonts/Amiri-Bold.ttf", 16)
    assert ImageFont.truetype("fysb/ui/assets/fonts/Tajawal-Bold.ttf", 16)


def test_institutional_naming_everywhere():
    """«المؤسسي/المؤسسية» is gone from the bot's user-facing strings."""
    forbidden = ("الملكي", "الملكية")
    paths = ["fysb/theme.py", "fysb/ui/charts.py", "fysb/ui/report_cards.py",
             "fysb/ui/cards.py", "fysb/ui/keyboards.py", "fysb/handlers/true_analysis_ui.py",
             "fysb/handlers/admin_royal_reports.py", "fysb/handlers/admin_trading.py",
             "fysb/services/ta_cycle.py", "fysb/engines/tracker.py", "fysb/engines/intelligence.py",
             "fysb/engines/risk.py", "fysb/handlers/admin_scale.py", "fysb/handlers/admin_system.py",
             "fysb/handlers/academy_growth.py", "fysb/handlers/admin_referrals.py",
             "fysb/services/academy.py", "fysb/services/affiliates.py", "fysb/services/gifts.py",
             "fysb/services/paper.py", "fysb/services/risk_journal.py", "fysb/services/broadcast.py",
             "fysb/services/digest.py", "fysb/handlers/signal_now.py", "fysb/handlers/user_pages.py",
             "fysb/webapp/templates.py", "fysb/handlers/background.py", "fysb/handlers/common.py"]
    import io
    for path in paths:
        text = io.open(path, encoding="utf-8").read()
        for line_no, line in enumerate(text.split("\n"), 1):
            st = line.strip()
            if st.startswith("#") or '"""' in line or line_no == 1:
                continue
            if '"""' not in line and "#" in line:
                # drop a trailing comment before scanning the string part
                line = line.split("#", 1)[0]
            for word in forbidden:
                assert word not in line, f"{path}:{line_no} still says {word}: {line[:80]}"


def test_report_card_titles_are_institutional():
    from fysb.ui import report_cards as rc
    import inspect
    src = inspect.getsource(rc.render_backtest_card)
    assert '"الباك-تست الحقيقي"' in src
    src2 = inspect.getsource(rc.render_paper_card)
    assert '"الورقي المراقب"' in src2


def test_cycle_channel_toggle_has_no_nameerror():
    """The owner's exact crash: choosing a channel raised NameError (json)."""
    import json as _json
    assert "import json" in open("fysb/handlers/true_analysis_ui.py", encoding="utf-8").read()
    db.init_db()
    from fysb.services import ta_cycle
    ta_cycle.update(9001, ta_cycle_channels=_json.dumps([]))


def test_cycle_strategy_setting_validates():
    from fysb.services import ta_cycle
    st = ta_cycle.update(9001, ta_cycle_strategy="ict")
    assert st["ta_cycle_strategy"] == "ICT"
    st = ta_cycle.update(9001, ta_cycle_strategy="ALL")
    assert st["ta_cycle_strategy"] == "ALL"
    with pytest.raises(RuntimeError):
        ta_cycle.update(9001, ta_cycle_strategy="NOT_A_STRATEGY")
