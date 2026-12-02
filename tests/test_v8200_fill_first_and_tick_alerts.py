"""v8.20.0 acceptance — «فورية التتبع» + بطاقة الدخول أولاً (owner decree).

The owner's two decrees, both with a 100% guarantee:
  * بطاقة الدخول أولاً: the documented fill card is ALWAYS emitted before any
    other alert — even when the same tracking pass also documents the lock
    close (the v8.18-era silent skip is dead);
  * فورية التتبع: fill / near-lock whisper / lock arming / lock close /
    halfway advisory all fire on the REAL live tick — never waiting for a
    candle close. Only TP/SL settlement stays candle-confirmed (the
    accounting truth, spike-guarded) — disclosed, not hidden.
"""
from __future__ import annotations

import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

# The CI hermeticity law (tests/helpers.py): the dotenv isolation must be
# installed BEFORE any fysb import — otherwise config freezes on the shell
# env (ADMIN_ID=1, stray DB_PATH) and every suite collected AFTER this one
# runs on a poisoned config (the admin gate answers "غير مصرح" to ADMIN 9001).
import tests.helpers  # noqa: F401

from fysb import config, db
from fysb.engines import tracker


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v8200.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    db.init_db()
    yield tmp_path


def _insert_signal(**over) -> int:
    row = dict(symbol="XAUUSD", direction="SELL", timeframe="M15",
               entry=100.0, stop=101.0, tp1=98.0, tp2=97.0, tp3=95.5,
               targets="98.0,97.0,95.5", rr=2.0, score=88, strategy="SK",
               reason="test", status="ACTIVE", source="AUTO", created_by=0,
               created_at="2026-12-02 04:00:00", data_source="LIVE",
               data_time="2026-12-02 04:00:00", filled_at="", live_px=0,
               entry_type="LIMIT", entry_zone_lo=0.0, entry_zone_hi=0.0,
               half_notified=0, hit_tp=0, expires_at="", closed_at="")
    row.update(over)
    cols = ",".join(row.keys())
    qs = ",".join("?" for _ in row)
    with db.conn() as c:
        return c.execute(f"INSERT INTO signals({cols}) VALUES({qs})",
                         tuple(row.values())).lastrowid


def _sig_row(sid: int) -> dict:
    with db.conn() as c:
        return dict(c.execute("SELECT * FROM signals WHERE id=?", (sid,)).fetchone())


def _candle(dt: str, o: float, h: float, l: float, cl: float) -> dict:
    return {"datetime": dt, "open": o, "high": h, "low": l, "close": cl}


def _texts(notifications) -> list[str]:
    return [t for _, t in notifications]


# ---------------------------------------------------------------------------
# 1) THE REPORTED INCIDENT: same-pass fill + lock close → the fill card MUST
#    precede the lock card. Never again «مؤمّنة» without the fill card.
# ---------------------------------------------------------------------------
def test_01_fill_card_always_precedes_the_lock_close(env):
    # Realistic incident geometry: risk = 100 gold pips (entry 100 / stop 110)
    # so TP1 (2R = 200 pips) sits FAR beyond the +$5 lock level (50 pips) —
    # exactly like the owner's live SK signal (risk 117 pips, lock 50).
    sid = _insert_signal(entry=100.0, stop=110.0, tp1=80.0, tp2=75.0, tp3=65.0,
                         targets="80.0,75.0,65.0")
    # SELL entry=100: candle1 fills (high 100.5) and dives to 94.5 (arms the
    # +$5 lock at 95.0 — TP1 untouched); candle2 returns to the locked level
    # → LOCKED_50 — the exact same-pass shape of the owner's live incident.
    payload = {"symbol": "XAUUSD", "interval": "5min", "source": "LIVE",
               "age_seconds": 30, "last_candle_iso": "2026-12-02 04:10:00",
               "values": [
                   _candle("2026-12-02 04:05:00", 100.2, 100.5, 94.5, 94.8),
                   _candle("2026-12-02 04:10:00", 94.9, 95.1, 94.2, 94.6),
               ]}
    with patch.object(tracker, "_tracking_payload", return_value=payload):
        res = tracker.check_open_signals("")
    texts = _texts(res["notifications"])
    assert texts, "the pass must speak"
    fill_idx = next(i for i, t in enumerate(texts) if "قيد التنفيذ" in t and "عُبر سعر الدخول" in t)
    lock_idx = next(i for i, t in enumerate(texts) if "مؤمّنة" in t)
    assert fill_idx < lock_idx, "the fill card MUST precede the lock card"
    row = _sig_row(sid)
    assert row["status"] == "LOCKED_50" and row["filled_at"] == "2026-12-02 04:05:00"
    assert int(row["profit_50_hit"]) == 1 and abs(float(row["pips_result"]) - 50.0) < 1.0


# ---------------------------------------------------------------------------
# 2) the tick fill: ACTIVE + the live tick crossing entry → RUNNING NOW
# ---------------------------------------------------------------------------
def test_02_tick_fill_fires_immediately(env):
    sid = _insert_signal(direction="BUY")
    with patch.object(tracker.market_data, "fetch_price",
                      return_value={"price": 99.5, "source": "LIVE"}):
        res = tracker.tick_tracking_events("")
    texts = _texts(res["notifications"])
    assert any("قيد التنفيذ" in t for t in texts), texts
    row = _sig_row(sid)
    assert row["status"] == "RUNNING" and row["filled_at"]
    # the candle pass must not re-fire the fill (idempotent by state)
    with patch.object(tracker.market_data, "fetch_price",
                      return_value={"price": 99.5, "source": "LIVE"}):
        res2 = tracker.tick_tracking_events("")
    assert not any("قيد التنفيذ" in t for t in _texts(res2["notifications"]))


# ---------------------------------------------------------------------------
# 3) the tick lock: arming fires at +$5 on the tick, the close on the return —
#    and the SAME tick that arms never closes (chronology guard)
# ---------------------------------------------------------------------------
def test_03_tick_lock_arm_then_close(env):
    sid = _insert_signal(direction="SELL", status="RUNNING",
                         filled_at="2026-12-02 04:05:00", entry=100.0, stop=101.0)
    # tick 1: excursion 52 gold pips = $5.20 ≥ $5 → armed (never closed same tick)
    with patch.object(tracker.market_data, "fetch_price",
                      return_value={"price": 94.8, "source": "LIVE"}):
        res = tracker.tick_tracking_events("")
    texts = _texts(res["notifications"])
    assert any("مؤمّنة عند +50 نقطة" in t for t in texts), texts
    row = _sig_row(sid)
    assert int(row["profit_50_hit"]) == 1 and row["status"] == "RUNNING"
    assert abs(float(row["locked_sl"]) - 95.0) < 0.01   # 50 gold pips in favour
    # tick 2: price returns to the locked level → LOCKED_50 immediately
    with patch.object(tracker.market_data, "fetch_price",
                      return_value={"price": 95.1, "source": "LIVE"}):
        res2 = tracker.tick_tracking_events("")
    assert any("أُغلقت" in t or "الصفقة" in t for t in _texts(res2["notifications"]))
    row2 = _sig_row(sid)
    assert row2["status"] == "LOCKED_50" and row2["closed_at"]
    assert abs(float(row2["pips_result"]) - 50.0) < 1.0


# ---------------------------------------------------------------------------
# 4) the near-lock whisper on the tick — once, honestly, never repeated
# ---------------------------------------------------------------------------
def test_04_tick_near_whisper_once(env):
    sid = _insert_signal(direction="SELL", status="RUNNING",
                         filled_at="2026-12-02 04:05:00")
    with patch.object(tracker.market_data, "fetch_price",
                      return_value={"price": 95.6, "source": "LIVE"}):  # $4.5
        res = tracker.tick_tracking_events("")
    texts = _texts(res["notifications"])
    assert any("على بُعد خطوة من التأمين" in t for t in texts), texts
    assert _sig_row(sid)["near_50_at"]
    with patch.object(tracker.market_data, "fetch_price",
                      return_value={"price": 95.6, "source": "LIVE"}):
        res2 = tracker.tick_tracking_events("")
    assert not any("على بُعد خطوة" in t for t in _texts(res2["notifications"]))


# ---------------------------------------------------------------------------
# 5) the halfway advisory on the tick — immediate, once
# ---------------------------------------------------------------------------
def test_05_tick_halfway_immediate(env):
    sid = _insert_signal(direction="BUY", status="RUNNING",
                         filled_at="2026-12-02 04:05:00",
                         entry=100.0, stop=99.0, tp1=102.0)   # half = 101.0
    with patch.object(tracker.market_data, "fetch_price",
                      return_value={"price": 101.2, "source": "LIVE"}):
        res = tracker.tick_tracking_events("")
    texts = _texts(res["notifications"])
    assert any("نصف" in t for t in texts), texts
    assert int(_sig_row(sid)["half_notified"]) == 1


# ---------------------------------------------------------------------------
# 6) THE DISCLOSED BOUNDARY: TP/SL settlement stays candle-confirmed — a tick
#    beyond TP1 never closes the trade (no fabricated settlement)
# ---------------------------------------------------------------------------
def test_06_tp_settlement_stays_candle_confirmed(env):
    sid = _insert_signal(direction="BUY", status="RUNNING",
                         filled_at="2026-12-02 04:05:00",
                         entry=100.0, stop=99.0, tp1=102.0)
    with patch.object(tracker.market_data, "fetch_price",
                      return_value={"price": 102.5, "source": "LIVE"}):
        tracker.tick_tracking_events("")
    row = _sig_row(sid)
    assert row["status"] == "RUNNING", "a tick alone must NEVER settle the trade"


# ---------------------------------------------------------------------------
# 7) the lock whisper/arm respect the admin's lock toggle... and the FILL
#    never does (a fill is not lock machinery)
# ---------------------------------------------------------------------------
def test_07_lock_toggle_gates_lock_events_but_not_the_fill(env):
    db.set_setting("lock_50_enabled", "0")   # honesty.LOCK50_KEY
    sid = _insert_signal(direction="SELL", status="RUNNING",
                         filled_at="2026-12-02 04:05:00")
    with patch.object(tracker.market_data, "fetch_price",
                      return_value={"price": 94.8, "source": "LIVE"}):  # $5.2
        tracker.tick_tracking_events("")
    assert int(_sig_row(sid)["profit_50_hit"]) == 0, "lock OFF → no arming"
    sid2 = _insert_signal(direction="BUY")
    with patch.object(tracker.market_data, "fetch_price",
                      return_value={"price": 99.9, "source": "LIVE"}):
        res = tracker.tick_tracking_events("")
    assert any("قيد التنفيذ" in t for t in _texts(res["notifications"])), \
        "the fill card is never gated by the lock toggle"
    assert _sig_row(sid2)["status"] == "RUNNING"
