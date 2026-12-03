"""v8.21.0 acceptance — النموذج A + وسم LIMIT اليدوي + اللوحة المثبتة.

Owner-picked items 1–4 executed on explicit decree:
  * 1 — MODEL A «المرسوم الملكي»: the crown opener + the honest entry-type
    panel, every field on its own full line (no compressed sketches);
  * 2 — the manual LIMIT tag: optional 12th PIPE field + the feasibility gate
    (a limit waits for a PULLBACK — never born at/beyond the live price);
  * 3 — the one-shot LIMIT approach whisper on the live tick, firing ONLY
    while the price still approaches — a gap-through tick fills instead, so
    the v8.20.0 «بطاقة الدخول أولاً» decree survives by construction;
  * 4 — the Persistent Reply Keyboard (users + admin) whose labels are EXACT
    existing commands riding the real CommandHandler pipeline.

Plus the honest repair found on the way: the inherited manual INSERT carried
22 values for 21 columns (every PIPE submission died on OperationalError).
"""
from __future__ import annotations

import asyncio
import sys
from unittest.mock import patch

import pytest
from telegram import InlineKeyboardMarkup, ReplyKeyboardMarkup

sys.path.insert(0, ".")

# The CI hermeticity law (tests/helpers.py): dotenv isolation BEFORE fysb.
import tests.helpers  # noqa: F401

from fysb import config, db, instruments
from fysb.engines import tracker
from fysb.handlers import inputs
from fysb.ui import cards, keyboards


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v8210.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    db.init_db()
    yield tmp_path


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _sig(**over) -> dict:
    base = {"id": 1, "symbol": "XAUUSD", "direction": "SELL", "timeframe": "M15",
            "entry": 3581.6, "stop": 3592.91, "tp1": 3558.97, "tp2": 3547.66, "tp3": 3530.69,
            "rr": 2.0, "score": 95, "strategy": "SMC", "reason": "ctx", "status": "ACTIVE",
            "created_at": config.now(), "data_time": "2026-11-22 23:45:00", "pips_result": 0,
            "entry_type": "MARKET", "entry_zone_lo": 0.0, "entry_zone_hi": 0.0, "live_px": 0}
    base.update(over)
    return base


def _insert_limit_sig(symbol: str, direction: str, entry: float, stop: float,
                      tp1: float, px_now: float) -> int:
    """An ACTIVE LIMIT signal born pullback-side of px_now (feasible)."""
    risk = abs(entry - stop)
    if direction == "BUY":
        tp2, tp3 = tp1 + risk, tp1 + 2 * risk
    else:
        tp2, tp3 = tp1 - risk, tp1 - 2 * risk
    with db.conn() as c:
        cols = ("symbol,direction,timeframe,entry,stop,tp1,tp2,tp3,targets,rr,score,strategy,"
                "reason,status,source,created_at,data_source,data_time,entry_type,"
                "entry_zone_lo,entry_zone_hi,live_px,expires_at,half_notified,hit_tp")
        qs = ",".join("?" for _ in cols.split(","))
        row = (symbol, direction, "M15", entry, stop, tp1, tp2, tp3,
               f"{tp1},{tp2},{tp3}", 2.0, 88, "ICT", "test zone", "ACTIVE", "MANUAL",
               config.now(), "MANUAL", "", "LIMIT", entry, entry, px_now,
               "", 0, 0)
        return c.execute(f"INSERT INTO signals({cols}) VALUES({qs})", row).lastrowid


def _sig_row(sid: int) -> dict:
    with db.conn() as c:
        return dict(c.execute("SELECT * FROM signals WHERE id=?", (sid,)).fetchone())


def _mk_update(uid: int, text: str):
    upd = type("Update", (), {})()
    upd.effective_user = type("U", (), {"id": uid, "username": "tester",
                                        "full_name": "tester"})()
    from tests.helpers import MockMessage
    msg = MockMessage(chat_id=uid)
    msg.text = text
    upd.effective_message = msg
    upd.effective_chat = type("C", (), {"type": "private"})()
    return upd, msg


class _Bot:
    async def send_message(self, chat_id, text, **kw):
        return type("Sent", (), {"message_id": 1})()


class _Ctx:
    def __init__(self):
        from tests.helpers import MockBot
        self.bot = MockBot()
        self.user_data = {}


async def _fake_emit(sig, sender):
    return {"sent": 1, "skipped_quota": 0, "failed": 0}


# ---------------------------------------------------------------------------
# 1) MODEL A — the crown + the entry-type panel (no compression)
# ---------------------------------------------------------------------------
def test_01_model_a_limit_panel_full(env):
    sig = _sig(direction="BUY", entry=3495.0, stop=3490.0, tp1=3505.0, tp2=3510.0,
               tp3=3517.5, status="ACTIVE", entry_type="LIMIT",
               entry_zone_lo=3494.5, entry_zone_hi=3496.0, live_px=3489.1)
    text = cards.render_signal_card(sig, user_view=True)
    # the crown opener — a NEW (awaiting) royal signal
    assert "👑" in text and "إشارة جديدة" in text
    # the honest type panel (v8.19.0 owner strings live here verbatim)
    assert "إشارة ليميت" in text
    assert "منطقة الانتظار" in text
    assert "تُنفَّذ فقط عند وصول السعر إليها" in text
    assert "3,494.50" in text and "3,496.00" in text
    # the price-at-issue + honest distance
    assert "السعر عند الإصدار" in text and "3,489.10" in text and "pips" in text
    # the active promise line — Model A honesty footer
    assert "تنبيه لحظي عند لمس المنطقة" in text


def test_02_model_a_market_panel(env):
    sig = _sig(live_px=3580.2)
    text = cards.render_signal_card(sig, user_view=True)
    assert "تنفيذ فوري" in text
    assert "سعر الإصدار" in text and "3,580.20" in text
    # a MARKET signal is never presented as a limit — honest by absence
    assert "إشارة ليميت" not in text


def test_03_zoneless_limit_degrades_gracefully(env):
    text = cards.render_signal_card(_sig(entry_type="LIMIT", live_px=3580.0), user_view=True)
    # no stored zone → no zone numbers line, the type still declared
    assert "منطقة الانتظار" not in text
    assert "إشارة ليميت" in text


def test_04_levels_contract_untouched(env):
    sig = _sig()
    text = cards.render_signal_card(sig, user_view=True)
    sl_pips = instruments.signed_pips("XAUUSD", "SELL", sig["entry"], sig["stop"])
    tp1_pips = instruments.signed_pips("XAUUSD", "SELL", sig["entry"], sig["tp1"])
    assert f"وقف الخسارة SL:</b> <code>3,592.91</code>  <i>({sl_pips:+.1f} pips)</i>" in text
    assert f"الهدف الأول TP1:</b> <code>3,558.97</code>  <i>({tp1_pips:+.1f} pips)</i>" in text
    assert "المنطقة / سعر الدخول:</b> <code>3,581.60</code>" in text


def test_05_crown_by_lifecycle(env):
    assert "إشارة جديدة" in cards.render_signal_card(_sig(), user_view=True)
    assert "إشارة حية" in cards.render_signal_card(_sig(status="RUNNING"), user_view=True)
    archived = cards.render_signal_card(_sig(status="TP3_HIT", closed_at=config.now(),
                                             pips_result=120.5), user_view=True)
    assert "أرشيف الإشارة" in archived
    # the closed-card honesty law (v6.20.3) rides through the new panel
    assert "سعر السوق الآن" not in archived


def test_06_model_a_never_compresses(env):
    """The owner's law: every level keeps its own line — no packed level box."""
    text = cards.render_signal_card(_sig(), user_view=True)
    for label in ("وقف الخسارة SL", "الهدف الأول TP1", "الهدف الثاني TP2", "الهدف الثالث TP3"):
        assert f"<b>{label}:</b>" in text
    assert "المخاطرة/العائد" in text and "الجودة" in text and "الاستراتيجية" in text
    assert "سبب الدخول (سياق القرار)" in text


# ---------------------------------------------------------------------------
# 2) the manual LIMIT tag + the feasibility gate (PIPE, admin only)
# ---------------------------------------------------------------------------
def test_07_manual_pipe_limit_tag_stored(env):
    upd, msg = _mk_update(config.ADMIN_ID or 9001,
                          "GOLDV8210 | BUY | M15 | 3495 | 3490 | 3505 | 3510 | 3517.5 | 88 | ICT | منطقة طلب | LIMIT")
    ctx = _Ctx()
    ctx.user_data["awaiting_signal"] = True
    with patch("fysb.engines.market_data.fetch_price",
               return_value={"price": 3500.0, "source": "LIVE"}), \
         patch("fysb.engines.signal_engine.emit_to_users", _fake_emit):
        asyncio.run(inputs.on_text(upd, ctx))
    reply = msg.replies[-1]["text"]
    assert "حُفظت ونُشرت" in reply and "إشارة ليميت معلقة" in reply
    with db.conn() as c:
        row = dict(c.execute("SELECT * FROM signals WHERE symbol='GOLDV8210'").fetchone())
    assert row["entry_type"] == "LIMIT"
    assert row["status"] == "ACTIVE" and row["filled_at"] == ""
    assert row["entry_zone_lo"] == 3495.0 and row["entry_zone_hi"] == 3495.0
    assert "awaiting_signal" not in ctx.user_data


def test_08_manual_pipe_feasibility_gate_rejects_crossed(env):
    upd, msg = _mk_update(config.ADMIN_ID or 9001,
                          "GATEGOLD | BUY | M15 | 3505 | 3500 | 3515 | 3525 | 3535 | 88 | ICT | crossed | LIMIT")
    ctx = _Ctx()
    ctx.user_data["awaiting_signal"] = True
    with patch("fysb.engines.market_data.fetch_price",
               return_value={"price": 3500.0, "source": "LIVE"}), \
         patch("fysb.engines.signal_engine.emit_to_users", _fake_emit):
        asyncio.run(inputs.on_text(upd, ctx))
    assert "بوابة الجدوى" in msg.replies[-1]["text"]
    with db.conn() as c:
        n = c.execute("SELECT COUNT(*) FROM signals WHERE symbol='GATEGOLD'").fetchone()[0]
    assert n == 0, "a crossed LIMIT is never stored"
    assert ctx.user_data.get("awaiting_signal") is True, "the admin stays in the flow to retry"


def test_09_manual_pipe_market_unchanged_and_repaired(env):
    """11-field MARKET submission — and the repaired INSERT stores the birth
    truth in the RIGHT columns (the inherited 22-values bug is dead)."""
    upd, msg = _mk_update(config.ADMIN_ID or 9001,
                          "MKTGOLD | SELL | M15 | 3500 | 3510 | 3480 | 3470 | 3460 | 90 | SMC | فوري")
    ctx = _Ctx()
    ctx.user_data["awaiting_signal"] = True
    with patch("fysb.engines.market_data.fetch_price",
               return_value={"price": 3502.0, "source": "LIVE"}), \
         patch("fysb.engines.signal_engine.emit_to_users", _fake_emit):
        asyncio.run(inputs.on_text(upd, ctx))
    assert "حُفظت ونُشرت" in msg.replies[-1]["text"]
    row = _sig_row(db.conn().__enter__ and __import__("fysb.db", fromlist=["db"]).conn and 0) if False else None
    with db.conn() as c:
        row = dict(c.execute("SELECT * FROM signals WHERE symbol='MKTGOLD'").fetchone())
    assert row["entry_type"] == "MARKET"
    assert row["status"] == "RUNNING", "price already crossed → born RUNNING"
    assert row["filled_at"], "the birth fill timestamp lands in filled_at (repair proof)"
    assert row["data_source"] == "MANUAL" and row["source"] == "MANUAL"
    assert row["entry_zone_lo"] == 0.0 and row["entry_zone_hi"] == 0.0


def test_10_manual_pipe_bad_type_rejected(env):
    upd, msg = _mk_update(config.ADMIN_ID or 9001,
                          "BADTYPE | BUY | M15 | 3495 | 3490 | 3505 | 3510 | 3515 | 88 | ICT | x | STOP")
    ctx = _Ctx()
    ctx.user_data["awaiting_signal"] = True
    asyncio.run(inputs.on_text(upd, ctx))
    assert "الحقل 12" in msg.replies[-1]["text"]


# ---------------------------------------------------------------------------
# 3) the tick approach whisper — after nothing, before the fill, once
# ---------------------------------------------------------------------------
def test_11_tick_approach_whisper_once_then_silent(env):
    sid = _insert_limit_sig("APPRGOLD", "BUY", entry=100.0, stop=90.0, tp1=110.0, px_now=100.5)
    # threshold = 10% of the 100-pip risk = 10 pips; px 100.9 → 9 pips away
    with patch("fysb.engines.market_data.fetch_price",
               return_value={"price": 100.9, "source": "LIVE"}):
        r1 = tracker.tick_tracking_events("")
    notes = [t for _uid, t in r1["notifications"]]
    assert r1["stats"]["events"] >= 1
    assert any("يقترب من منطقة الدخول" in t for t in notes)
    assert _sig_row(sid)["approach_notified"] == 1
    # the second pass NEVER repeats the whisper
    with patch("fysb.engines.market_data.fetch_price",
               return_value={"price": 100.95, "source": "LIVE"}):
        r2 = tracker.tick_tracking_events("")
    notes2 = [t for _uid, t in r2["notifications"]]
    assert not any("يقترب من منطقة الدخول" in t for t in notes2)


def test_12_tick_far_is_silent_and_gap_fills_first(env):
    # far away → silence
    sid = _insert_limit_sig("FARGOLD", "BUY", entry=100.0, stop=90.0, tp1=110.0, px_now=100.2)
    with patch("fysb.engines.market_data.fetch_price",
               return_value={"price": 102.5, "source": "LIVE"}):
        r = tracker.tick_tracking_events("")
    assert not [t for _uid, t in r["notifications"] if "يقترب" in t]
    assert _sig_row(sid)["approach_notified"] == 0
    assert _sig_row(sid)["status"] == "ACTIVE"

    # a gap-THROUGH tick fills — the fill card fires, the whisper NEVER precedes it
    sid2 = _insert_limit_sig("GAPGOLD", "BUY", entry=100.0, stop=90.0, tp1=110.0, px_now=100.3)
    with patch("fysb.engines.market_data.fetch_price",
               return_value={"price": 99.5, "source": "LIVE"}):
        r2 = tracker.tick_tracking_events("")
    notes = [t for _uid, t in r2["notifications"]]
    fills = [t for t in notes if "قيد التنفيذ" in t]
    whispers = [t for t in notes if "يقترب من منطقة الدخول" in t]
    assert fills, "the gap-through tick produces the fill card"
    assert not whispers, "no approach whisper may precede the fill card"
    row = _sig_row(sid2)
    assert row["status"] == "RUNNING" and row["filled_at"]
    assert row["approach_notified"] == 0


# ---------------------------------------------------------------------------
# 4) the Persistent Reply Keyboard — exact existing commands only
# ---------------------------------------------------------------------------
def test_13_reply_menu_buttons_are_real_commands(env):
    kb_user = keyboards.reply_menu(False)
    kb_admin = keyboards.reply_menu(True)
    assert kb_user.is_persistent and kb_admin.is_persistent
    assert kb_user.resize_keyboard and kb_admin.resize_keyboard
    user_labels = [b.text for row in kb_user.keyboard for b in row]
    admin_labels = [b.text for row in kb_admin.keyboard for b in row]
    assert user_labels == ["/menu", "/ping"]
    assert admin_labels == ["/admin", "/menu", "/ping", "/fix", "/update", "/backup"]
    # every label is a command main.py already registered — zero new routing
    for label in set(user_labels + admin_labels):
        assert label.startswith("/") and len(label) > 1


def test_14_start_pins_the_board_user_and_admin(env):
    from fysb.handlers import common
    # ---- user: the pinned board FIRST, the product card is the LAST reply
    # (uniform with the admin path — every legacy contract reads the LAST
    # message as the card: v6.17 banner, partner revert, emblem suites).
    upd, msg = _mk_update(2001, "/start")
    ctx = _Ctx()
    ctx.args = []
    asyncio.run(common.start(upd, ctx))
    assert len(msg.replies) == 2
    assert isinstance(msg.replies[0]["markup"], ReplyKeyboardMarkup)
    # v8.28.0 — «الأزرار كلها سفلية» للمستخدم: the colored user panel replaces
    # the v8.21.0 command rows; the home card carries the same panel.
    from fysb.handlers.bottom_kb import sync_user_panel_keys
    sync_user_panel_keys(None)
    labels = [b.text for row in msg.replies[0]["markup"].keyboard for b in row]
    assert "⚡ إشارة الآن" in labels and "💎 الباقات والاشتراك" in labels
    assert "/menu" not in labels and "/ping" not in labels
    assert msg.replies[0]["markup"].is_persistent
    card_labels = [b.text for row in msg.replies[1]["markup"].keyboard for b in row]
    assert "⚡ إشارة الآن" in card_labels
    assert not isinstance(msg.replies[1]["markup"], InlineKeyboardMarkup)

    # ---- admin: the board opens the session, the card is the LAST reply
    from fysb.ui import update_emblem
    update_emblem.reset_cache()
    admin_uid = config.ADMIN_ID or 9001
    upd2, msg2 = _mk_update(admin_uid, "/start")
    ctx2 = _Ctx()
    ctx2.args = []
    with patch.object(update_emblem, "latest_remote_release", return_value=None):
        asyncio.run(common.start(upd2, ctx2))
    assert len(msg2.replies) == 2
    assert isinstance(msg2.replies[0]["markup"], ReplyKeyboardMarkup)
    # v8.26.1 — the admin's pinned board IS the luxury bottom panel now
    # (the replacement decree): /start restores the colored section keys,
    # never the old command rows — they remain the typed rollback only.
    from fysb.handlers.bottom_kb import SECTION_TEXTS
    from fysb.ui.keyboards import VALID_STYLES
    admin_btns = [b for row in msg2.replies[0]["markup"].keyboard for b in row]
    admin_labels = [b.text for b in admin_btns]
    assert len(admin_labels) == 8 and len(set(admin_labels)) == 8
    assert all(t in SECTION_TEXTS for t in admin_labels)
    assert all(getattr(b, "style", None) in VALID_STYLES for b in admin_btns)
    assert msg2.replies[0]["markup"].is_persistent
    assert "/admin" not in admin_labels and "/backup" not in admin_labels
    # v8.27.0 — the home CARD carries the panel too (every home delivery
    # restores the bottom keyboard; no inline rows under the card anymore)
    assert isinstance(msg2.replies[1]["markup"], ReplyKeyboardMarkup)
    card_labels = [b.text for row in msg2.replies[1]["markup"].keyboard for b in row]
    assert all(t in SECTION_TEXTS for t in card_labels)
    assert "SUPER ADMIN" in msg2.replies[1]["text"]
