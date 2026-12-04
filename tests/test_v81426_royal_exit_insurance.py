"""v8.14.26 — «الخروج الكامل + بوابة التأمين + الفرصة لا تُحبس» tests:

② الخروج الكامل (tp1_be_default — حي كافتراضي): the moment TP1 banks,
   the stop is DECLARED live at the entry price (locked_sl=entry) — the
   measured TP1-bank floor becomes visible on every surface. The return-to-
   entry close (never a loss after TP1) always governs regardless of the flag.
⚖️ بوابة التأمين (AUTO ONLY): a market with open UNSECURED engine signals
   (TP1 not banked) refuses new ENGINE signals until they bank TP1 or close —
   the engine never stacks unsecured trades on one market. ⚡ إشارة الآن
   (user & admin) and private analysis flows are NEVER touched.
🔓 «الفرصة لا تُحبس»: a born-but-never-delivered private SIGNAL_NOW signal
   closes honestly (EXPIRED) instead of holding the requester's duplicate key
   hostage — a failed delivery can never cost the user their chance.
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401
from fysb import config, db
from fysb.engines import risk, tracker
from fysb.engines.signal_engine import (_private_dup_verdict,
                                        close_undelivered_private_signal)
from fysb.handlers import admin_trading


@pytest.fixture(autouse=True)
def _clean():
    db.init_db()
    with db.conn() as c:
        for t in ("signals", "signal_deliveries", "engine_runs", "audit", "chart_channels"):
            try:
                c.execute(f"DELETE FROM {t}")
            except Exception:
                pass
        c.execute("DELETE FROM settings WHERE key IN ('tp1_be_default','insurance_gate')")
    yield
    with db.conn() as c:
        for t in ("signals", "signal_deliveries", "engine_runs", "audit", "chart_channels"):
            try:
                c.execute(f"DELETE FROM {t}")
            except Exception:
                pass
        c.execute("DELETE FROM settings WHERE key IN ('tp1_be_default','insurance_gate')")


def _seed_signal(**kw) -> int:
    base = dict(symbol="XAUUSD", direction="BUY", timeframe="M15", entry=3500.0,
                stop=3490.0, tp1=3520.0, tp2=3540.0, tp3=3560.0, rr=2.0, score=80,
                strategy="TREND", status="RUNNING", source="AUTO", created_by=0,
                created_at=config.now(), private_user_id=0, hit_tp=0, closed_at="",
                locked_sl=0.0, locked_pips=0.0, half_notified=0,
                accounting_model="LEGACY_LEVEL",
                filled_at="2026-11-26 10:00:00")
    base.update(kw)
    cols = list(base.keys())
    with db.conn() as c:
        cur = c.execute(
            f"INSERT INTO signals({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
            tuple(base.values()))
        return cur.lastrowid


def _row(sid: int) -> dict:
    with db.conn() as c:
        return dict(c.execute("SELECT * FROM signals WHERE id=?", (sid,)).fetchone())


def _seed_delivery(uid: int, sid: int, chat_id: str = "777", message_id: int = 5) -> None:
    with db.conn() as c:
        c.execute("""INSERT INTO signal_deliveries(user_id,signal_id,delivered_at,chat_id,message_id)
                     VALUES(?,?,?,?,?)""", (uid, sid, config.now(), chat_id, message_id))


PAYLOAD = {"last_candle_iso": "2026-11-26 10:05:00",
           "values": [{"datetime": "2026-11-26 10:05:00", "open": 3500.0,
                       "high": 3501.0, "low": 3499.0, "close": 3500.5}]}


# ---------------------------------------------------------------------------
# ② الخروج الكامل — the stop is DECLARED at entry when TP1 banks
# ---------------------------------------------------------------------------
def test_royal_exit_declares_breakeven_stop_when_tp1_banks():
    sid = _seed_signal(status="RUNNING")
    _seed_delivery(5001, sid)
    sig = _row(sid)
    notes, pips, _edits = tracker._apply_transition(sig, "TP1_HIT", PAYLOAD, 3520.5)
    row = _row(sid)
    assert row["status"] == "TP1_HIT" and int(row["hit_tp"]) == 1
    # the royal declaration: locked_sl == entry, locked_pips == 0
    assert abs(float(row["locked_sl"]) - 3500.0) < 1e-9
    assert float(row["locked_pips"]) == 0.0
    assert any(("وقف تعادل" in str(t)) and ("افتراضي" in str(t)) for t in notes)  # v8.28.5 mandated virtual-BE wording


def test_royal_exit_declaration_respects_the_owner_switch():
    db.set_setting("tp1_be_default", "0")
    sid = _seed_signal(status="RUNNING")
    _seed_delivery(5001, sid)
    sig = _row(sid)
    notes, _p, _e = tracker._apply_transition(sig, "TP1_HIT", PAYLOAD, 3520.5)
    row = _row(sid)
    assert row["status"] == "TP1_HIT"  # the bank itself is untouched
    assert float(row["locked_sl"] or 0.0) == 0.0   # no live declaration when off
    assert not any("الخروج الكامل" in str(t) for t in notes)


def test_royal_exit_never_touches_sl_hits_or_terminal_paths():
    sid = _seed_signal(status="RUNNING")
    sig = _row(sid)
    tracker._apply_transition(sig, "SL_HIT", PAYLOAD, 3489.0)
    row = _row(sid)
    assert row["status"] == "SL_HIT"
    assert float(row["locked_sl"] or 0.0) == 0.0   # a stop-out gains no lock


# ---------------------------------------------------------------------------
# ⚖️ بوابة التأمين — AUTO ONLY
# ---------------------------------------------------------------------------
def test_insurance_gate_refuses_new_auto_while_market_unsecured():
    _seed_signal(source="AUTO", status="RUNNING", hit_tp=0)
    d = risk.check_signal("XAUUSD", 2.0, 1.0, source="AUTO")
    assert not d.allowed
    assert "بوابة التأمين" in d.reason
    assert int(d.metrics.get("unsecured_open_symbol") or 0) == 1


def test_insurance_gate_passes_when_tp1_banked_secured():
    _seed_signal(source="AUTO", status="TP1_HIT", hit_tp=1, locked_sl=3500.0)
    d = risk.check_signal("XAUUSD", 2.0, 1.0, source="AUTO")
    assert d.allowed


def test_insurance_gate_never_touches_signal_now_or_admin():
    _seed_signal(source="AUTO", status="RUNNING", hit_tp=0)
    d_user = risk.check_signal("XAUUSD", 2.0, 1.0, source="SIGNAL_NOW", created_by=777)
    assert d_user.allowed, "a user's Signal-Now must NEVER be blocked by engine opens"
    d_admin = risk.check_signal("XAUUSD", 2.0, 1.0, source="ADMIN_SIGNAL_NOW")
    assert d_admin.allowed, "admin Signal-Now must NEVER be blocked by engine opens"


def test_insurance_gate_off_restores_cap_behavior():
    db.set_setting("insurance_gate", "0")
    _seed_signal(source="AUTO", status="RUNNING", hit_tp=0)
    d = risk.check_signal("XAUUSD", 2.0, 1.0, source="AUTO")
    assert d.allowed and int(d.metrics.get("insurance_gate") or 0) == 0


def test_insurance_gate_ignores_private_and_closed_rows():
    # a private SIGNAL_NOW open and a closed AUTO row are both invisible to the gate
    _seed_signal(source="SIGNAL_NOW", created_by=6600, private_user_id=6600, status="RUNNING")
    _seed_signal(source="AUTO", status="SL_HIT", closed_at=config.now())
    d = risk.check_signal("XAUUSD", 2.0, 1.0, source="AUTO")
    assert d.allowed and int(d.metrics.get("unsecured_open_symbol") or 0) == 0


def test_engine_basics_unharmed_by_the_gate_insertion():
    d = risk.check_signal("XAUUSD", 2.0, 1.0, source="AUTO")
    assert d.allowed and int(d.metrics.get("insurance_gate") or 0) == 0
    assert d.metrics["open_signals"] == 0 and d.metrics["open_symbol_signals"] == 0


# ---------------------------------------------------------------------------
# 🔓 «الفرصة لا تُحبس» — undelivered private signals never hold the chance
# ---------------------------------------------------------------------------
def _old_iso() -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()


def test_private_dup_verdicts_are_honest():
    sid_old = _seed_signal(source="SIGNAL_NOW", created_by=5100, created_at=_old_iso())
    sid_fresh = _seed_signal(source="SIGNAL_NOW", created_by=5101,
                             created_at=datetime.now(timezone.utc).isoformat())
    sid_deliv = _seed_signal(source="SIGNAL_NOW", created_by=5102, created_at=_old_iso())
    _seed_delivery(5102, sid_deliv)
    with db.conn() as c:
        assert _private_dup_verdict(c, _row(sid_old), 5100) == "undelivered"
        assert _private_dup_verdict(c, _row(sid_fresh), 5101) == "fresh"
        assert _private_dup_verdict(c, _row(sid_deliv), 5102) == "delivered"


def test_close_undelivered_private_signal_frees_the_chance():
    sid = _seed_signal(source="SIGNAL_NOW", created_by=5200, created_at=_old_iso(),
                       status="ACTIVE")
    assert close_undelivered_private_signal(5200, sid) is True
    row = _row(sid)
    assert row["status"] == "EXPIRED" and row["closed_at"]
    # delivered rows are NEVER touched
    sid2 = _seed_signal(source="SIGNAL_NOW", created_by=5201, created_at=_old_iso(),
                        status="RUNNING")
    _seed_delivery(5201, sid2)
    assert close_undelivered_private_signal(5201, sid2) is False
    assert _row(sid2)["status"] == "RUNNING"
    # a second close is a no-op (already closed — idempotent honesty)
    assert close_undelivered_private_signal(5200, sid) is False


def test_close_undelivered_never_touches_engine_rows():
    sid = _seed_signal(source="AUTO", created_by=0, status="RUNNING")
    assert close_undelivered_private_signal(5203, sid) is False
    assert _row(sid)["status"] == "RUNNING"


def test_risk_board_carries_the_two_royal_switches():
    src = open("fysb/handlers/admin_trading.py", encoding="utf-8").read()
    assert "tp1_be_default" in src and "insurance_gate" in src
    assert '"a:tp1be"' in src and '"a:insgate"' in src
    text = admin_trading.risk_board_text()
    assert "الخروج الكامل" in text and "بوابة التأمين" in text
    dsrc = open("fysb/handlers/dispatcher.py", encoding="utf-8").read()
    assert 'act == "tp1be"' in dsrc and 'act == "insgate"' in dsrc


def test_auto_free_companion_is_exempt_from_the_gate_both_sides():
    """The free companion is the parent signal's tier-aware mirror — never new
    stacked exposure: it passes the gate beside its unsecured parent, and an
    open AUTO_FREE row never blocks a fresh engine candidate either."""
    parent = _seed_signal(source="AUTO", status="RUNNING", hit_tp=0)   # unsecured parent
    _seed_signal(source="AUTO_FREE", status="RUNNING", hit_tp=0)       # a mirror open
    d = risk.check_signal("XAUUSD", 2.0, 1.0, source="AUTO_FREE")
    assert d.allowed, "AUTO_FREE companion must never be gated"
    d2 = risk.check_signal("XAUUSD", 2.0, 1.0, source="AUTO")
    assert not d2.allowed  # the real parent still governs the gate
    with db.conn() as c:
        c.execute("DELETE FROM signals WHERE id=?", (parent,))
    d3 = risk.check_signal("XAUUSD", 2.0, 1.0, source="AUTO")
    assert d3.allowed and int(d3.metrics.get("unsecured_open_symbol") or 0) == 0
