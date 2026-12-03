"""v8.16.0 — «مركز المخاطر المؤسسي» tests — the owner's decree:

the risk-management section must NEVER look cramped again: a royal card
(house header + live status blockquote + limits grouped in four royal
sections) and a grouped keyboard with banner rows, per-dial (−/value/+)
triples carrying SHORT untruncatable labels, and state-aware action buttons.

Everything verified underneath stays untouched: the a:riskadj keys/steps and
the bounded adjuster, kill switch, TP1→BE exit, insurance gate, volatility
filter, EOD close, fresh page — one truth, two luxury surfaces.
"""
from __future__ import annotations

import asyncio
import sys

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401
from tests.helpers import MockBot, MockContext, MockQuery, page_for, page_markup_for
from fysb import config, db
from fysb.handlers import dispatcher

ADMIN = config.ADMIN_ID or 9001

_RISK_KEYS = (
    "risk_per_signal_pct", "max_daily_risk_pct", "max_daily_loss_pct",
    "max_open_per_symbol", "max_open_signals", "max_correlated_signals",
    "min_rr", "atr_pct_max", "quarantine_wr_floor", "quarantine_pf_floor",
    "quarantine_n",
)
_TOGGLES = ("global_kill_switch", "volatility_filter", "insurance_gate",
            "tp1_be_default", "eod_close_utc", "eod_close_enabled",
            "eod_last_close_date")


@pytest.fixture(autouse=True)
def _clean():
    db.init_db()
    with db.conn() as c:
        c.execute("DELETE FROM audit")
        for k in (*_RISK_KEYS, *_TOGGLES):
            c.execute("DELETE FROM settings WHERE key=?", (k,))
    db.init_db()  # reseed royal defaults
    yield
    with db.conn() as c:
        c.execute("DELETE FROM audit")
        for k in (*_RISK_KEYS, *_TOGGLES):
            c.execute("DELETE FROM settings WHERE key=?", (k,))


def _fire(data: str):
    q = MockQuery(data, ADMIN)
    ctx = MockContext(bot=MockBot())
    upd = type("Update", (), {})()
    upd.callback_query = q
    upd.effective_user = q.from_user
    asyncio.run(dispatcher.buttons(upd, ctx))
    return page_for(q, ctx), page_markup_for(q, ctx)


def _labels(mk) -> list[str]:
    # v8.27.0 — admin pages deliver reply keyboards now: accept both shapes.
    rows = (getattr(mk, "inline_keyboard", None)
            or getattr(mk, "keyboard", None) or [])
    return [b.text for row in rows for b in row]


def _datas(mk) -> list[str]:
    """callback_data now lives in the page route map (the conversion registers
    every label → data); inline shapes still read directly."""
    from fysb.handlers import bottom_kb
    if getattr(mk, "inline_keyboard", None):
        return [b.callback_data for row in mk.inline_keyboard for b in row]
    return list(bottom_kb.last_page_map.values())


def test_card_is_royal_with_grouped_limits():
    text, _mk = _fire("a:risk")
    assert "محرك إدارة المخاطر المؤسسي" in text
    assert "بتوقيت مكة" in text and "v" in text  # the live stamp, version-agnostic
    for phrase in ("للطوارئ فقط", "تتجدد يومياً", "بوابة التأمين",
                   "Kill Switch", "إغلاق يوم التداول", "21:30"):
        assert phrase in text, phrase
    for full in ("المخاطرة لكل إشارة", "أقصى مخاطرة يومية", "أقصى خسارة يومية",
                 "أقصى إشارات مفتوحة لكل سوق", "أقصى إشارات مفتوحة (الكلي)",
                 "أقصى صفقات مترابطة بنفس الاتجاه", "أدنى عائد/مخاطرة",
                 "أقصى تقلب ATR%", "حجر: أدنى نجاح استراتيجية %",
                 "حجر: أدنى معامل ربح", "حجر: أدنى عدد صفقات"):
        assert full in text, full
    for section in ("💸 حدود المخاطرة", "📂 حدود الفتح", "🏆 جودة الفرص",
                    "🏛 الحجر الصحي"):
        assert section in text, section


def test_keyboard_grouped_banners_and_untruncatable_dials():
    _text, mk = _fire("a:risk")
    labels, datas = _labels(mk), _datas(mk)
    # four royal banners refresh the live board
    for g in ("💸 حدود المخاطرة", "📂 حدود الفتح", "🏆 جودة الفرص",
              "🏛 الحجر الصحي"):
        # v8.27.0 — membership (reply keyboards carry no positional callback_data)
        assert f"✦ {g} ✦" in labels and "a:risk" in datas, g
    # every dial keeps its EXACT verified adjuster routes (keys + steps)
    steps = {"risk_per_signal_pct": "0.1", "max_daily_risk_pct": "0.5",
             "max_daily_loss_pct": "0.5", "max_open_per_symbol": "1",
             "max_open_signals": "1", "max_correlated_signals": "1",
             "min_rr": "0.1", "atr_pct_max": "0.5",
             "quarantine_wr_floor": "5.0", "quarantine_pf_floor": "0.05",
             "quarantine_n": "1"}
    for key, st in steps.items():
        assert f"a:riskadj:{key}:-{st}" in datas, key
        assert f"a:riskadj:{key}:{st}" in datas, key
    # the value dial: short label WITH the live value — never truncates on phones
    from fysb.handlers import bottom_kb as _bkb
    ordered = list(_bkb.last_page_map.items())      # the page's own order
    middles = [l for l, d in ordered if d == "a:risk" and not l.startswith("✦")]
    assert len(middles) == 11, middles
    for l in middles:
        assert len(l) <= 22, f"dial label too long: {l!r}"
    for short in ("🎯 لكل إشارة", "📊 مخاطرة يومية", "🛑 خسارة يومية",
                  "💠 فتح لسوق", "🗂 فتح كلي", "🔗 مترابطة",
                  "💰 عائد/مخاطرة", "🌊 تقلب ATR%", "🎓 حجر نجاح%",
                  "📈 حجر PF", "🔢 حجر عينة"):
        assert any(l.startswith(short) for l in middles), short


def test_dial_adjust_updates_card_and_keyboard_one_truth():
    _text, _mk = _fire("a:riskadj:max_open_per_symbol:1")
    val = db.get_setting_int("max_open_per_symbol", 0)
    assert val == 4  # royal default 3 + 1 — the v6.18 route untouched
    text, mk = _fire("a:risk")
    assert f"أقصى إشارات مفتوحة لكل سوق: <b>{val:g}</b>" in text
    labels = _labels(mk)
    assert any(l.startswith("💠 فتح لسوق ") and l.endswith(f"{val:g}") for l in labels)


def test_actions_state_aware_routes_intact_and_danger_isolated():
    _text, mk = _fire("a:risk")
    datas, labels = _datas(mk), _labels(mk)
    for act in ("a:eodclosenow", "a:tp1be", "a:insgate", "a:volfilter",
                "a:killswitch", "a:freshpage"):
        assert act in datas, act
    assert any("إغلاق يوم التداول الآن" in l and "UTC" in l for l in labels)
    assert any("بوابة التأمين" in l and "✓" in l for l in labels)  # default ON
    assert any(l.startswith("⛔ تفعيل Kill Switch") for l in labels)  # default OFF
    # toggle → the state-aware label flips with it
    _t, mk2 = _fire("a:killswitch")
    assert any("إيقاف Kill Switch" in l for l in _labels(mk2))
    assert db.kill_switch_on() is True
    _fire("a:killswitch")  # back off — the board never stays armed by a UI test
    assert db.kill_switch_on() is False


def test_adjuster_bounds_still_guard_absurd_values():
    _fire("a:riskadj:quarantine_wr_floor:500")  # absurd jump…
    assert db.get_setting_float("quarantine_wr_floor", 0) <= 80.0  # …bounded
    _fire("a:riskadj:max_open_per_symbol:-99")
    assert db.get_setting_int("max_open_per_symbol", 0) >= 1
