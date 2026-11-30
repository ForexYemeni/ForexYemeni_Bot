"""v8.17.17 Regression Suite — «ضد طوفان التحليلات» (owner report #10).

«حل مشكلة تكرار ارسال التحليلات بشكل غير طبيعي» — four proven flood vectors,
each sealed by an institutional guard:

  1. THE TA-CYCLE MACHINEGUN: a cycle fired a fresh analysis (card + chart)
     to EVERY selected channel on EVERY 60-second tick whenever
     cooldown_min=0 (+ cap 0) — the settings literally allowed a per-minute
     machinegun. SEAL: a machine-level rate floor — a cycle analysis may
     START at most once per 5 minutes, claim stamped BEFORE the attempt so
     even fast failures can never become a retry storm. No setting bypasses.
  2. THE CLAIM-THEN-SEND SLOT: post_analysis stamped last_sent only AFTER
     sending — a send that succeeded but a stamp write that failed (DB
     contention) re-fired the SAME analysis every 120s tick. SEAL: the slot
     is claimed UPFRONT; a fully-failed interval simply waits its turn.
  3. DUPLICATE CHANNEL LINKS: add_channel had NO chat_id uniqueness — the
     same chat linked twice posted every analysis twice per interval.
     SEAL: idempotent linking (existing row returned) + one-entry-per-chat
     in due_channels.
  4. THE PER-CHAT ANALYSIS GAP: ta_cycle never delivers two ANALYSIS
     payloads to the same chat within 4 minutes (short notices exempt).
"""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

import tests.helpers  # noqa: F401 — pins the test env BEFORE fysb imports
from fysb import config, db
from fysb.handlers import admin_channels
from fysb.services import ta_cycle


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v81717.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    monkeypatch.setattr(config, "ADMIN_ID", 817171)
    db.init_db()
    ta_cycle._LAST_CYCLE_START["t"] = 0.0
    ta_cycle._LAST_ANALYSIS_SEND.clear()
    for k in ("ta_cycle_enabled", "ta_cycle_state", "ta_cycle_monitor_id",
              "ta_cycle_last_start_epoch", "ta_cycle_cooldown_until",
              "ta_cycle_done_count", "ta_cycle_done_date"):
        db.set_setting(k, {"ta_cycle_enabled": "0", "ta_cycle_state": "IDLE",
                           "ta_cycle_monitor_id": "0",
                           "ta_cycle_last_start_epoch": "0"}.get(k, "0" if "epoch" in k else ""))
    return tmp_path


# ---------------------------------------------------------------------------
# 1 — the machinegun is dead: 5-minute floor on cycle STARTS, no bypass
# ---------------------------------------------------------------------------
def test_01_rate_floor_blocks_per_minute_cycles(env):
    db.set_setting("ta_cycle_enabled", "1")
    db.set_setting("ta_cycle_cooldown_min", "0")   # the dangerous setting
    db.set_setting("ta_cycle_cap_daily", "0")      # unlimited
    db.set_setting("ta_cycle_state", "IDLE")
    db.set_setting("ta_cycle_monitor_id", "0")
    db.set_setting("ta_cycle_last_start_epoch", "0")
    calls = {"n": 0}

    async def _fake_run(admin, sym, tf, strategy):
        calls["n"] += 1
        return {"ok": False, "error": "لا مرجع"}   # fails fast, cycle stops? no — disabled only on res ok False

    async def _noop(*a, **k):
        return None

    with patch.object(ta_cycle, "_call_run_analysis", side_effect=_fake_run), \
         patch.object(ta_cycle, "_call_evaluate", side_effect=_noop), \
         patch.object(ta_cycle, "_call_send_chart", side_effect=_noop):
        # tick 1 — allowed; ticks 2/3 simulate a re-arm seconds later (the
        # failed start self-disables the cycle, an owner re-enables it):
        # the floor must STILL block both.
        expectations = ("new_analysis", "rate_limited", "rate_limited")
        for expect in expectations:
            db.set_setting("ta_cycle_enabled", "1")
            db.set_setting("ta_cycle_state", "IDLE")
            out = asyncio.run(ta_cycle.tick(None))
            assert out["action"] == expect, out
    assert calls["n"] == 1, "ONE cycle start per floor window — the machinegun is dead"


# ---------------------------------------------------------------------------
# 2 — claim-then-send: a failed send consumed the slot → NO 2-minute resend
# ---------------------------------------------------------------------------
def test_02_claim_before_send_no_resend_after_failure(env):
    cid = admin_channels.add_channel("-1008171701", "Flood Test", "channel")
    ch = admin_channels.get_channel(cid)
    assert ch["last_sent"] == ""

    class _Bot:
        send_message = AsyncMock(side_effect=RuntimeError("blocked"))
        send_photo = AsyncMock(side_effect=RuntimeError("blocked"))
        get_chat = AsyncMock()

    with patch.object(admin_channels, "_verify_posting_rights", return_value=None), \
         patch.object(admin_channels, "run_analysis",
                      return_value={"ok": False, "error": "تعذر"}):
        res = asyncio.run(admin_channels.post_analysis(cid, _Bot(), ch))
    assert res["ok"] is False
    # the slot was CLAIMED before generation — the 2-minute tick can't refire
    ch2 = admin_channels.get_channel(cid)
    assert ch2["last_sent"], "the slot must be claimed even when everything fails"
    assert admin_channels.due_channels() == [], \
        "no resend next tick — the flood vector is sealed"


def test_03_successful_post_claims_and_next_interval_waits(env):
    cid = admin_channels.add_channel("-1008171702", "Ok Test", "channel")
    admin_channels.update_channel(cid, markets="XAUUSD")
    ch = admin_channels.get_channel(cid)
    an_ok = {"ok": True, "analysis": {"symbol": "XAUUSD", "timeframe": "H1",
                                      "direction": "NEUTRAL", "quality": 70,
                                      "price": 3650.0, "price_time": config.now(),
                                      "strategy": "SMC", "summary": [], "zones": [],
                                      "chart_data": {"candles": [{"open": 1, "high": 1, "low": 1,
                                                                  "close": 1, "datetime": "2026-11-30 00:00:00"}]}}}

    class _Bot:
        send_message = AsyncMock(return_value={"ok": True})
        send_photo = AsyncMock(return_value=True)
        get_chat = AsyncMock()

    with patch.object(admin_channels, "_verify_posting_rights", return_value=None), \
         patch.object(admin_channels, "run_analysis", return_value=an_ok), \
         patch.object(admin_channels, "_market_row", return_value=None), \
         patch("fysb.ui.charts.send_analysis_chart_photo", return_value=(b"x", "cap")):
        res = asyncio.run(admin_channels.post_analysis(cid, _Bot(), ch))
    assert res["ok"] is True and res["posted"] == ["XAUUSD"]
    assert admin_channels.get_channel(cid)["last_sent"]
    assert admin_channels.due_channels() == []


# ---------------------------------------------------------------------------
# 3 — duplicate links: idempotent + one due entry per chat
# ---------------------------------------------------------------------------
def test_04_duplicate_link_idempotent_and_due_deduped(env):
    cid1 = admin_channels.add_channel("-1008171703", "Dup", "channel")
    cid2 = admin_channels.add_channel("-1008171703", "Dup again", "channel")
    assert cid1 == cid2, "the same chat must reuse its existing row — never a second posting row"
    with db.conn() as c:
        rows = c.execute("SELECT id FROM broadcast_channels WHERE chat_id='-1008171703'").fetchall()
    assert len(rows) == 1, "exactly ONE row per chat_id"
    # both hypothetical rows would be due (empty last_sent) — the scan yields ONE entry
    ch = admin_channels.get_channel(cid1)
    with patch.object(admin_channels, "in_quiet_hours", return_value=False):
        due = admin_channels.due_channels()
    same_chat = [d for d in due if str(d["chat_id"]) == "-1008171703"]
    assert len(same_chat) == 1


def test_05_corrupt_last_sent_skips_instead_of_refiring(env):
    cid = admin_channels.add_channel("-1008171704", "Corrupt", "channel")
    admin_channels.update_channel(cid, last_sent="not-a-date")
    with patch.object(admin_channels, "in_quiet_hours", return_value=False):
        due = admin_channels.due_channels()
    assert all(str(d["id"]) != str(cid) for d in due), \
        "a corrupt stamp must SKIP the tick, never instant-refire"


# ---------------------------------------------------------------------------
# 4 — the per-chat analysis gap in the cycle's channel sender
# ---------------------------------------------------------------------------
def test_06_per_chat_analysis_gap_in_cycle_sender(env):
    db.set_setting("ta_cycle_channels", "[-1008171799]")

    class _Bot:
        send_message = AsyncMock(return_value={"ok": True})
        send_photo = AsyncMock(return_value=True)

    an = {"symbol": "XAUUSD", "direction": "BUY", "quality": 80}
    # hermetic: the SUBJECT is the per-chat gap map, not settings plumbing —
    # pin the channel resolution so slow runners can't serve a stale TTL entry.
    with patch.object(ta_cycle, "_channels_ids", return_value=["-1008171799"]):
        s1 = asyncio.run(ta_cycle._send_to_channels(_Bot(), "card1", an=an))
        s2 = asyncio.run(ta_cycle._send_to_channels(_Bot(), "card2", an=an))
        assert s1 == 1 and s2 == 0, "the second analysis inside the gap must be skipped"
        assert _Bot.send_message.await_count == 1
        # short notices always pass even inside the gap
        s3 = asyncio.run(ta_cycle._send_to_channels(_Bot(), "اكتمل التتبع"))
        assert s3 == 1
