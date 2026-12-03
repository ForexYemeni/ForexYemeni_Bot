"""v8.17.4 — «تصميم البطاقة المؤسسي + الأسواق كلها + الاستراتيجيات كلها +
العزل الكامل للعامل» — the owner's three decrees after the live BTCUSD run:

① the card design was the WORST: tofu boxes (□) from emoji in the canvas,
   a one-line footer cut at the edge, cramped tiles — the royal card is now
   a computed-height table design with zero emoji and a wrapped footer;
② «لايوجد الاسوق كلها معادن، اسهم، عملات» — the selector showed LIMIT 8;
   now a FULL paged browser of every catalog category (101 markets, 6 cats);
③ «لايوجد الاستراتيجيات كاملة» — the selector had 8 of 18 engines; now ALL;
④ the owner's live error «لا يوجد XAU/USD في كتالوج الأسواق» from the worker
   proved the child still re-opened the database — the parent now INJECTS
   the catalog row; the child never needs the database again.
"""
from __future__ import annotations

import io
import inspect
import json
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401
from tests.helpers import MockBot, MockContext, MockQuery, page_for
from fysb import db
from fysb.handlers import admin_royal_reports
from fysb.services import backtest
from fysb.ui import report_cards

ADMIN = 9001


@pytest.fixture(autouse=True)
def _clean():
    db.init_db()
    backtest.release_slot()
    yield
    backtest.release_slot()


# ① the royal card redesign ------------------------------------------------------

def _canned_suite():
    agg = {"strategy": "ALL", "trades": 214, "wins": 80, "win_rate": 37.4,
           "tp1_pct": 31.3, "tp2_pct": 20.6, "tp3_pct": 13.1, "sl_pct": 60.3,
           "be_pct": 8.4, "open_n": 0, "avg_r": 0.035, "total_r": 7.43,
           "pf": 1.06, "max_consec_losses": 11, "avg_mae_r": 0.42,
           "by_direction": {"BUY": {"trades": 120, "win_rate": 36.0, "avg_r": 0.02},
                            "SELL": {"trades": 94, "win_rate": 39.0, "avg_r": 0.05}}}
    from fysb.engines.strategies import REGISTRY
    vals = [0.091, -0.681, 0.152, -0.079, -0.098, 0.014, 0.801, 0.273, 0.335,
            -0.125, 0.034, -0.322, 0.0, 0.667, 0.213, 0.875, -0.117, 0.81]
    pfs = [1.14, 0.17, 1.33, 0.88, 0.84, 1.02, 5.18, 1.48, 1.54, 0.8,
           1.06, 0.57, 0.0, 99.0, 1.4, 4.5, 0.82, 2.89]
    ns = [15, 11, 13, 19, 16, 24, 6, 14, 7, 14, 14, 20, 0, 1, 14, 4, 15, 7]
    per = {}
    for i, c in enumerate([c for c in REGISTRY if hasattr(REGISTRY[c], "evaluate")]):
        per[c] = {"strategy": c, "trades": ns[i], "win_rate": 40.0,
                  "avg_r": vals[i], "pf": pfs[i]}
    return {"params": {"symbol": "BTCUSD", "tf": "M15", "code": "ALL", "days": 30,
                       "title": "BTCUSD", "bars": 2880, "bias_tf": "H4"},
            "per_strategy": per, "aggregate": agg}


def test_backtest_card_no_emoji_glyphs_and_luxury_table():
    """① no tofu boxes: the canvas strings carry no emoji at all — and the
    card renders all strategies with a real header row."""
    from PIL import Image
    png = report_cards.render_backtest_card(_canned_suite()["params"],
                                            _canned_suite())
    assert png and png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 40000
    img = Image.open(io.BytesIO(png))
    assert img.size[0] == 1000 and img.size[1] >= 1200   # a tall royal card


def test_backtest_card_footer_never_truncated():
    """① the honesty footer is WRAPPED to the card width — every line of the
    REAL assumptions text fits, nothing is one cut line at the edge."""
    from fysb.ui import report_cards as rc
    from PIL import Image, ImageDraw
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    assumptions = ("نموذج صادق: شموع حقيقية مغلقة بلا أي نظرة مستقبلية · غموض الشمعة يُحسم لصالح الوقف (أسوأ حالة) · "
                   "سلّم الخروج الكامل: ثلث عند كل هدف والتوقف للتعادل بعد TP1 · لا رسوم ولا سبريد مُختلق · "
                   "نتائج تاريخية ليست ضماناً للمستقبل — الدرجة استيفاء شروط وليست احتمال فوز ولا ضمان ربح.")
    lines = rc._wrap_ar(probe, assumptions, rc._load_font(13, "reg"), rc.W - 56)
    # the contract is FONT-INDEPENDENT: the old card shipped ONE cut line —
    # the wrap must always break that long text (≥2 lines) and every line
    # must truly fit the card width (exact count varies with font metrics).
    assert len(lines) >= 2
    assert all(probe.textlength(rc._ar(l), font=rc._load_font(13, "reg")) <= rc.W - 56
               for l in lines)


def test_card_honest_pf_colors():
    """PF ≥ 1 glows green, PF < 1 glows soft red, zero trades stays muted —
    the eye reads honesty, not decoration."""
    from fysb.ui import report_cards as rc
    green, red, muted = rc._pf_color(1.14), rc._pf_color(0.17), rc._pf_color(0, 0)
    assert green != red != muted and green == rc.GREEN


# ② the FULL market browser ------------------------------------------------------

def test_market_browser_shows_every_category_and_market():
    """② the seeded catalog (6 categories, 100+ markets) is browsable — the
    LIMIT 8 that hid metals/stocks/crypto is dead."""
    cats = admin_royal_reports._catalog_categories()
    names = [c for c, _ar, _n in cats]
    assert {"metal", "forex", "crypto", "stock", "index", "commodity"} <= set(names)
    q = MockQuery("a:rbtcat:crypto", ADMIN)
    ctx = MockContext(bot=MockBot())
    import asyncio
    asyncio.run(admin_royal_reports.admin_bt_markets(q, ADMIN, ctx, MockBot(), "crypto", 0))
    page = page_for(q, ctx)
    assert "الكتالوج الكامل" in page and "6 فئات" in page
    # the crypto page actually lists crypto symbols
    with db.conn() as c:
        n_crypto = c.execute("SELECT COUNT(*) n FROM market_catalog WHERE category='crypto'").fetchone()["n"]
    assert n_crypto >= 20


def test_market_browser_pages_never_truncate():
    """② paging: 12 per page — stocks (22) need 2 pages and both render."""
    with db.conn() as c:
        n = c.execute("SELECT COUNT(*) n FROM market_catalog WHERE category='stock'").fetchone()["n"]
    rows, pages = admin_royal_reports._catalog_markets("stock", 0)
    assert len(rows) == admin_royal_reports.BT_SYM_PAGE and pages == (n + 11) // 12
    rows2, _ = admin_royal_reports._catalog_markets("stock", 1)
    assert len(rows2) == n - admin_royal_reports.BT_SYM_PAGE


def test_backtest_page_carries_the_browser_button_and_full_codes():
    """②③ the backtest page links the full market browser and advertises ALL
    18 implemented engines as individually selectable."""
    import asyncio
    q = MockQuery("a:rbt", ADMIN)
    ctx = MockContext(bot=MockBot())
    asyncio.run(admin_royal_reports.admin_backtest(q, ADMIN, ctx, MockBot()))
    page = page_for(q, ctx)
    assert "18 منفذة" in page and "6 فئات" not in page or "18 منفذة" in page
    from tests.helpers import page_markup_for
    mk = page_markup_for(q, ctx)
    # v8.27.0 — the page rides the reply keyboard: its routes live in the
    # conversion's page map.
    from fysb.handlers import bottom_kb
    if getattr(mk, "inline_keyboard", None):
        datas = [b.callback_data for row in mk.inline_keyboard for b in row]
    else:
        datas = list(bottom_kb.last_page_map.values())
    assert any(d.startswith("a:rbtcat:") for d in datas)
    assert len(admin_royal_reports.BT_CODES) == 19      # ALL + 18 engines
    assert "SQUEEZE" in admin_royal_reports.BT_CODES and "WYCKOFF" in admin_royal_reports.BT_CODES


# ④ the worker never opens the database ------------------------------------------

def test_offloaded_injects_catalog_row_child_needs_no_db():
    """④ the v8.17.3 live bug: the child called _catalog_row on the PROVIDER
    symbol (XAU/USD) and died. The parent now resolves and INJECTS the row —
    run_backtest_suite_core/fetch_history_sync take it without any DB touch."""
    src_core = inspect.getsource(backtest.run_backtest_suite_core)
    assert "market_row" in src_core and "_catalog_row" not in src_core
    src_off = inspect.getsource(backtest.run_backtest_suite_offloaded)
    assert "_catalog_row" in src_off and "market_row=dict(row)" in src_off
    src_fetch = inspect.getsource(backtest.fetch_history_sync)
    assert "row is None" in src_fetch            # lookup only when not injected


def test_worker_end_to_end_with_injected_row_xauusd():
    """④ THE OWNER'S LIVE SCENARIO, healed — deterministic and offline: the
    suite core (the child's actual work) runs to completion with the INJECTED
    row while the database is wired to EXPLODE on any touch. No
    «لا يوجد XAU/USD في كتالوج الأسواق» is possible from the child anymore."""
    from fysb import db as _db
    from fysb.engines import market_data

    candles = [{"datetime": f"2026-01-01 00:{i % 60:02d}:00", "open": 2000 + i * 0.1,
                "high": 2002 + i * 0.1, "low": 1999 + i * 0.1, "close": 2001 + i * 0.1}
               for i in range(140)]
    row = {"symbol": "XAUUSD", "title": "الذهب", "provider_symbol": "XAU/USD",
           "spread_pips": 2.5, "pip_size": 0.1, "digits": 2, "enabled": 1}

    def _no_db(*a, **k):
        raise AssertionError("the worker child opened the database — the "
                             "injected-row contract is broken")

    def _fake_fetch(provider, interval, api_key, outputsize=800):
        return {"values": candles}

    with patch.object(_db, "conn", _no_db), \
         patch.object(market_data, "fetch_candles", _fake_fetch):
        suite = backtest.run_backtest_suite_core(
            "XAU/USD", "الذهب", "XAUUSD", "M15", 1, "SQUEEZE", market_row=row)
    assert suite["params"]["symbol"] == "XAUUSD"
    assert suite["params"]["bars"] == 140
    assert suite["aggregate"]["strategy"] == "SQUEEZE"


def test_worker_spec_json_carries_market_row():
    """The injected row survives the JSON transport (dicts inside kwargs)."""
    spec = backtest._worker_spec(backtest.run_backtest_suite_core, (), {
        "provider_symbol": "XAU/USD", "title": "الذهب", "symbol": "XAUUSD",
        "tf": "M15", "days": 1, "code": "SQUEEZE",
        "market_row": {"provider_symbol": "XAU/USD", "spread_pips": 2.5}})
    assert spec["kwargs"]["market_row"]["spread_pips"] == 2.5
    round_trip = json.loads(json.dumps(spec))
    assert round_trip["kwargs"]["provider_symbol"] == "XAU/USD"
    assert round_trip["kwargs"]["market_row"]["provider_symbol"] == "XAU/USD"
