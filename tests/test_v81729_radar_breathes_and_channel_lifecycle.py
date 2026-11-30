"""v8.17.29 Regression Suite — «الرادار الملكي المتنفس + الدورة الشاملة على القنوات»

Executes the owner's full improvement plan from the True Analysis study:
  * FAIR ROTATION (oldest-checked-first, cap 150) — a monitor can never
    starve behind newer ones again (the LIMIT-60 newest-first trap);
  * BOUNDARY ALIGNMENT — a monitor whose check timeframe has not closed a
    new bar since its last check is skipped with ZERO network calls;
  * PARALLEL PREFETCH (batches of 8) — the network is the cost, the DB
    stays serial;
  * the CYCLE gate checks the CYCLE SYMBOL'S OWN class (BTCUSD never froze
    on the gold anchor again);
  * per-subscriber pacing for the TA run press (45s, admin exempt);
  * the LUXURY verification card under every True Analysis (stability +
    confirmation + REAL signals & confirmations);
  * the CYCLE's full lifecycle on linked channels: analysis ✓ (existing),
    stage milestones, the REAL signal + chart, honest invalidation/expiry,
    and the tracker's TP/SL alerts mirrored via channel delivery rows;
  * a 60s memo for the pure candle primitives (21 methodologies re-run only
    when a new bar closes).
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb import config, db
from fysb.engines import market_data as md
from fysb.engines import tracker
from fysb.handlers import true_analysis_ui
from fysb.services import analytics
from fysb.services import ta_cycle
from fysb.services import true_analysis as ta


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v81729.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    monkeypatch.setattr(config, "ADMIN_ID", 817291)
    db.init_db()
    yield tmp_path


def _ins_monitor(uid: int | None = None, *, symbol="BTCUSD", stab="H1", conf="M15",
                 status="WATCHING_STABILITY", last_checked_min_ago: float | None = None) -> int:
    uid = config.ADMIN_ID if uid is None else uid
    now = datetime.now(timezone.utc)
    last = "" if last_checked_min_ago is None else (now - timedelta(minutes=last_checked_min_ago)).isoformat()
    with db.tx() as c:
        c.execute(
            """INSERT INTO analysis_monitors(
                user_id, symbol, timeframe, strategy, direction,
                stability_tf, confirm_tf, activation_px, invalidation_px, buffer_px,
                entry_mode, zone_lo, zone_hi, atr_ref,
                entry_ref, sl, tp1, tp2, tp3, score, confidence,
                status, last_checked_at, last_price, note, created_at, expires_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (uid, symbol, stab, "SMC", "BUY", stab, conf, 100.0, 90.0, 1.0,
             "BREAKOUT", 0.0, 0.0, 2.0,
             101.0, 90.0, 103.0, 105.0, 108.0, 85, 85,
             status, last, 0.0, "", (now - timedelta(minutes=30)).isoformat(),
             (now + timedelta(hours=24)).isoformat(), now.isoformat()),
        )
        return int(c.execute("SELECT MAX(id) FROM analysis_monitors").fetchone()[0])


# ---------------------------------------------------------------------------
# 1 — fair rotation + cap 150 + parallel prefetch (structural laws)
# ---------------------------------------------------------------------------
def test_01_fair_rotation_cap150_and_parallel_prefetch():
    src = Path(ta.__file__).read_text(encoding="utf-8")
    assert "_RADAR_CAP = 150" in src, "the 60-cap starvation trap is gone"
    assert "ORDER BY COALESCE(last_checked_at,'') ASC" in src, "oldest-checked FIRST"
    assert "asyncio.gather(" in src, "parallel prefetch is real"
    assert "_RADAR_FETCH_BATCH = 8" in src


def test_02_boundary_due_skip_zero_fetch_for_idle_monitor(env, monkeypatch):
    # Wall-clock-safe: keep the last check WELL INSIDE the current H1 window
    # so the next close boundary is provably in the future regardless of when
    # the suite runs (never in the last 12 minutes of the hour).
    now = datetime.now(timezone.utc)
    mon_id = _ins_monitor()
    if now.minute >= 12:
        stamp = (now - timedelta(minutes=2)).isoformat()
    else:
        stamp = (now.replace(minute=0, second=0, microsecond=0) + timedelta(minutes=12)).isoformat()
    with db.tx() as c:
        c.execute("UPDATE analysis_monitors SET last_checked_at=? WHERE id=?", (stamp, mon_id))
    calls = {"n": 0}

    def _no_fetch(*a, **k):
        calls["n"] += 1
        return {"values": []}

    monkeypatch.setattr(md, "fetch_candles", _no_fetch)
    summary = asyncio.run(ta.poll_active_monitors(None))
    assert calls["n"] == 0, "an idle H1 monitor costs ZERO fetches"
    assert summary["not_due"] == 1


def test_03_boundary_pass_fetches_right_after_the_boundary(env, monkeypatch):
    _ins_monitor(last_checked_min_ago=65.0)         # 65min > 60min → due
    candles = []
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    base = _dt.now(_tz.utc).replace(second=0, microsecond=0)
    for i in range(50):                              # 50 closed H1 candles
        t = base - _td(hours=50 - i)
        candles.append({"datetime": t.strftime("%Y-%m-%d %H:%M:%S"),
                        "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5})
    monkeypatch.setattr(md, "fetch_candles",
                        lambda *a, **k: {"values": candles, "source": "mock"})
    monkeypatch.setattr(md, "execution_quote",
                        lambda *a, **k: {"ok": True, "price": 100.4, "provider": "biquote"})
    summary = asyncio.run(ta.poll_active_monitors(None))
    assert summary["not_due"] == 0
    assert summary["checked"] >= 1


def test_04_cycle_gate_uses_the_cycle_symbol_class(env, monkeypatch):
    ta_cycle.update(config.ADMIN_ID, ta_cycle_symbols="BTCUSD", ta_cycle_mode="fixed")
    from fysb.engines import price_gate as pg
    gated = {"sym": ""}

    def _gate(sym):
        gated["sym"] = sym
        if sym == "XAUUSD":
            raise pg.GateUnavailable("gold anchor down")
        return {}

    monkeypatch.setattr(pg, "assert_tradable", _gate)

    an = {"ok": True, "analysis": {"symbol": "BTCUSD", "direction": "NEUTRAL",
                                   "timeframe": "H1", "quality": 75, "price_time": "x"}}
    ta_res = {"mode": "NEUTRAL"}

    async def _run(uid, sym, tf, strategy="ALL"):
        return an

    async def _eval(uid, a):
        return ta_res

    async def _chart(bot, chat, a, row):
        return None

    sent = {"n": 0}

    class _Bot:
        async def send_message(self, **k):
            sent["n"] += 1

    monkeypatch.setattr(ta_cycle, "_call_run_analysis", _run)
    monkeypatch.setattr(ta_cycle, "_call_evaluate", _eval)
    monkeypatch.setattr(ta_cycle, "_call_send_chart", _chart)
    monkeypatch.setattr(ta_cycle, "_send_to_channels", _chart)
    asyncio.run(ta_cycle._start_cycle_analysis(_Bot()))
    assert gated["sym"] == "BTCUSD", "the gate checked the CYCLE symbol's class"
    assert ta_cycle._get("ta_cycle_last_note"), "the cycle noted its outcome honestly"
    assert "BTCUSD" in str(ta_cycle._get("ta_cycle_symbol"))


def test_05_ta_run_gate_pacing_admin_exempt(env):
    ctx = SimpleNamespace(user_data={})
    assert true_analysis_ui._ta_run_gate(config.ADMIN_ID, ctx) == "", "admin never paced"
    assert true_analysis_ui._ta_run_gate(999, ctx) == "", "first press passes & stamps"
    wait = true_analysis_ui._ta_run_gate(999, ctx)
    assert wait, "an immediate second press is paced"
    assert int(wait) >= 1


def test_06_luxury_verification_card(env):
    mon = {"symbol": "XAUUSD", "stability_tf": "H1", "confirm_tf": "M15",
           "activation_px": 3640.0, "invalidation_px": 3610.0,
           "entry_mode": "BREAKOUT", "zone_lo": 0.0, "zone_hi": 0.0}
    banner = ta.render_monitoring_started_banner({"monitor": mon, "expires_hours": 24})
    assert "التحقق من الثبات والتأكيد" in banner
    assert "إشارات حقيقية وتأكيدات حقيقية" in banner
    assert "24" in banner and "نافذة المراقبة" in banner


# ---------------------------------------------------------------------------
# 2 — the cycle's full lifecycle on linked channels (NEW FEATURE)
# ---------------------------------------------------------------------------
def test_07_channel_deliveries_registered_and_tracker_routes_them(env):
    ta_cycle.update(config.ADMIN_ID, ta_cycle_channels='["-100123456"]')
    with db.tx() as c:
        c.execute(
            """INSERT INTO signals(symbol, direction, entry, stop, tp1, tp2, tp3, targets, rr,
               timeframe, strategy, score, status, reason, source, created_at)
               VALUES('XAUUSD','BUY',3630,3610,3660,3690,3730,'3660,3690,3730',1.5,
               'H1','TRUE_ANALYSIS',88,'ACTIVE','x','TRUE_ANALYSIS_CONFIRMED','2026-11-30')"""
        )
        sid = int(c.execute("SELECT MAX(id) FROM signals").fetchone()[0])
    n = ta_cycle.register_cycle_channels_for_signal(sid)
    assert n == 1
    with db.conn() as c:
        row = c.execute("SELECT * FROM signal_deliveries WHERE signal_id=?", (sid,)).fetchone()
    assert row["user_id"] == 0 and row["chat_id"] == "-100123456"
    # the tracker's lifecycle alerts now ROUTE to the channel automatically:
    targets = tracker._alert_targets({"id": sid, "source": "TRUE_ANALYSIS_CONFIRMED",
                                      "private_user_id": config.ADMIN_ID,
                                      "symbol": "XAUUSD"}, "TP1 HIT 🎯")
    assert any(t == "-100123456" for t, _txt in targets), "tracking mirrors to the channel"


def test_08_broadcast_signal_to_channels(env, monkeypatch):
    ta_cycle.update(config.ADMIN_ID, ta_cycle_channels='["-100123456"]')
    sig = {"id": 1, "symbol": "XAUUSD", "direction": "BUY", "timeframe": "H1",
           "entry": 3630.0, "stop": 3610.0, "tp1": 3660.0, "tp2": 3690.0,
           "tp3": 3730.0, "rr": 1.5, "score": 88, "status": "ACTIVE",
           "reason": "رادار حقيقي", "source": "TRUE_ANALYSIS_CONFIRMED",
           "created_at": "2026-11-30 19:00:00", "private_user_id": config.ADMIN_ID}
    photos = []

    class _Bot:
        async def send_photo(self, **k):
            photos.append(k)

        async def send_message(self, **k):
            photos.append({"text": k.get("text")})

    candles = [{"datetime": "2026-11-30 18:00:00", "open": 3630.0, "high": 3640.0,
                "low": 3620.0, "close": 3635.0} for _ in range(40)]
    n = asyncio.run(ta_cycle.broadcast_signal_to_channels(_Bot(), sig, candles))
    assert n == 1 and len(photos) == 1
    png = photos[0].get("photo")
    assert png is not None and photos[0].get("chat_id") == "-100123456"


def test_09_cycle_monitor_hooks_wired_in_the_radar():
    src = Path(ta.__file__).read_text(encoding="utf-8")
    assert "register_cycle_channels_for_signal" in src, "radar-fired cycle signal → channels"
    assert "broadcast_signal_to_channels" in src, "signal card+chart broadcast"
    assert "_cycle_note(" in src, "stage/invalidate notes reach the channels"
    assert "_is_cycle_monitor" in src, "hooks fire ONLY for the owner's cycle monitor"


def test_10_reading_memo_one_fetch_for_identical_candles(env, monkeypatch):
    base = datetime(2026, 11, 30, 14, 0, tzinfo=timezone.utc)
    candles = [{"datetime": (base - timedelta(hours=60 - i)).strftime("%Y-%m-%d %H:%M:%S"),
                "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5}
               for i in range(60)]
    calls = {"n": 0}

    def _fake_fetch(sym, tf, size=150):
        calls["n"] += 1
        return {"values": candles, "source": "mock", "provider": "biquote",
                "interval": "1h", "age_seconds": 10}, None

    compute = {"n": 0}
    real_struct = analytics.structure_labels

    def _counting_struct(c):
        compute["n"] += 1
        return real_struct(c)

    monkeypatch.setattr(analytics, "_fetch", _fake_fetch)
    monkeypatch.setattr(analytics, "structure_labels", _counting_struct)
    r1 = analytics._one_frame_reading("BTCUSD", "H1", None)
    r2 = analytics._one_frame_reading("BTCUSD", "H1", None)
    # v8.17.29 — the memo guards the 21-methodologies COMPUTE (the plan's
    # «كاش نتيجيات استراتيجيات 60ث»): identical candles → identical primitives,
    # served from the data-fingerprinted memo. The provider fetch itself stays
    # LIVE (market_data already dedups it with its own 25s cache).
    assert calls["n"] == 2, "the fetch stays live every reading"
    assert compute["n"] == 1, "21 methodologies re-run only when a new bar closes"
    assert r1["close"] == r2["close"] == pytest.approx(100.5)
