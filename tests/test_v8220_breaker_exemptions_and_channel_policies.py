"""v8.22.0 acceptance — «القنوات فوق القاطع» + إعفاء الإدارة + سياسة القنوات.

Owner decrees executed on explicit order:
  * (د) ADMIN_SIGNAL_NOW is fully exempt from the daily-loss breaker (exactly
    like the user's SIGNAL_NOW);
  * «القنوات فوق القاطع تماماً»: when the daily breaker trips, the qualified
    AUTO signal is STILL issued and delivered to the admin channels only —
    the user/auto feed is what gets held. Only a stopped channel or a
    stopped engine halts the channels;
  * the −5% threshold is UNCHANGED (owner picked «إبقاء −5%»);
  * per-channel signal policy: ∞ always (default = zero behavior change) /
    🔒 limited (daily UTC-rolled cap) + the existing markets/timeframes/
    strategies filters; and the engine scan unions the channels' timeframes
    (capped at 6, canonical order) so it always searches per the channels'
    configuration.
"""
from __future__ import annotations

import asyncio
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, ".")

# The CI hermeticity law (tests/helpers.py): dotenv isolation BEFORE fysb.
import tests.helpers  # noqa: F401

from fysb import config, db
from fysb.engines import risk
from fysb.handlers import admin_channels
from fysb.handlers.background import _armed_scan_timeframes, _deliver_engine_signal


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v8220.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    db.init_db()
    yield tmp_path


def _closed_loser(n: int = 7) -> None:
    """Seed n full-loss AUTO signals closed THIS UTC day → daily_pct ≈ −n%."""
    with db.conn() as c:
        for i in range(n):
            c.execute(
                """INSERT INTO signals(symbol,direction,timeframe,entry,stop,tp1,tp2,tp3,targets,rr,score,
                   strategy,reason,status,source,created_at,closed_at,pips_result,data_source,data_time)
                   VALUES('XAUUSD','SELL','M15',3000,3010,2980,2970,2960,'2980,2970,2960',2.0,90,
                   'SMC','t','SL_HIT','AUTO',?,?,-50.0,'LIVE','')""",
                (config.now(), config.now()))


def _sig(sig_id: int = 1, symbol: str = "XAUUSD", tf: str = "M15", strategy: str = "ICT") -> dict:
    return {"id": sig_id, "symbol": symbol, "direction": "BUY", "timeframe": tf,
            "entry": 3000.0, "stop": 2995.0, "tp1": 3010.0, "tp2": 3015.0, "tp3": 3020.0,
            "targets": "3010,3015,3020", "rr": 2.0, "score": 90, "strategy": strategy,
            "reason": "t", "status": "ACTIVE", "source": "AUTO", "created_at": config.now(),
            "data_source": "LIVE", "data_time": "", "pips_result": 0, "live_px": 0}


def _chan(title: str = "Royal", **fields) -> int:
    cid = admin_channels.add_channel(f"-100{abs(hash(title)) % 900000 + 700000}", title, "channel")
    enabled = fields.pop("enabled", 1)
    admin_channels.update_channel(cid, enabled=enabled, auto_signals=1, **fields)
    return cid


def _enable_catalog(*tfs: str) -> None:
    """The scan union intersects with timeframe_catalog (the platform's TF
    availability truth) — tests enable the TFs they exercise."""
    with db.conn() as c:
        for tf in tfs:
            c.execute("UPDATE timeframe_catalog SET enabled=1, verified=1 WHERE code=?", (tf,))


class _Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append({"chat_id": chat_id, "text": text})
        return type("M", (), {"message_id": len(self.sent) + 400})()


# ---------------------------------------------------------------------------
# (د) the ADMIN_SIGNAL_NOW exemption + the breaker-hold decision
# ---------------------------------------------------------------------------
def test_01_admin_signow_exempt_user_auto_held(env):
    _closed_loser(7)  # daily_pct ≈ −7% < −5% → the breaker is tripped
    d_auto = risk.check_signal("XAUUSD", 2.0, 2.0, source="AUTO")
    assert d_auto.allowed is True and d_auto.breaker_hold is True
    assert "قنوات الإدارية" in d_auto.reason or "القنوات" in d_auto.reason
    d_admin = risk.check_signal("XAUUSD", 2.0, 2.0, source="ADMIN_SIGNAL_NOW")
    assert d_admin.allowed is True and d_admin.breaker_hold is False
    d_user = risk.check_signal("XAUUSD", 2.0, 2.0, source="SIGNAL_NOW")
    assert d_user.allowed is True and d_user.breaker_hold is False


def test_02_threshold_unchanged_at_5(env):
    """Owner picked «إبقاء −5%» — the effective threshold stays 5.0."""
    assert float(db.get_setting("max_daily_loss_pct", "5.0")) == 5.0
    _closed_loser(4)  # −4% is INSIDE the limit → no hold at all
    d = risk.check_signal("XAUUSD", 2.0, 2.0, source="AUTO")
    assert d.allowed is True and d.breaker_hold is False


def test_03_breaker_hold_only_at_the_daily_gate(env):
    """Another gate (the global open cap) still REJECTS hard — no hold flag."""
    _closed_loser(7)
    with db.conn() as c:
        for i in range(14):
            c.execute(
                """INSERT INTO signals(symbol,direction,timeframe,entry,stop,tp1,tp2,tp3,targets,rr,score,
                   strategy,reason,status,source,created_at,closed_at)
                   VALUES('XAUUSD','SELL','M15',3000,3010,2980,2970,2960,'2980,2970,2960',2.0,90,
                   'SMC','t','RUNNING','AUTO',?,'')""",
                (config.now(),))
    d = risk.check_signal("XAUUSD", 2.0, 2.0, source="AUTO")
    assert d.allowed is False and d.breaker_hold is False


# ---------------------------------------------------------------------------
# «القنوات فوق القاطع» — the delivery router
# ---------------------------------------------------------------------------
def test_04_breaker_hold_delivers_channels_only(env):
    cid = _chan()
    bot = _Bot()
    held = {"status": "SIGNAL_CREATED", "signal_id": 1, "breaker_hold": True}
    stats = asyncio.run(_deliver_engine_signal(held, _sig(1), type("A", (), {"bot": bot})(), None))
    assert stats["channels_sent"] == 1 and stats.get("breaker_hold") is True
    chat_id = admin_channels.get_channel(cid)["chat_id"]
    assert len(bot.sent) == 1 and str(chat_id) == str(bot.sent[0]["chat_id"])

    normal = {"status": "SIGNAL_CREATED", "signal_id": 2}
    stats2 = asyncio.run(_deliver_engine_signal(normal, _sig(2), type("A", (), {"bot": bot})(),
                                                _Bot()))
    assert stats2.get("sent") == 0, "no eligible users in the empty DB"
    assert len(bot.sent) == 2, "the normal path delivers the qualified signal to the channel too"


# ---------------------------------------------------------------------------
# the per-channel policy: ∞ always / 🔒 limited (UTC cap) + filters
# ---------------------------------------------------------------------------
def test_05_limited_cap_blocks_and_rolls(env):
    cid = _chan(sig_mode="limited", sig_daily_limit=2)
    bot = _Bot()
    for sid in (1, 2, 3):
        st = asyncio.run(admin_channels.emit_to_channels(_sig(sid), bot))
        if sid <= 2:
            assert st["channels_sent"] == 1, f"signal #{sid} rides the cap"
        else:
            assert st["channels_sent"] == 0 and st["channels_limited"] == 1
    with db.conn() as c:
        row = dict(c.execute("SELECT sig_count, sig_count_date FROM broadcast_channels WHERE id=?", (cid,)).fetchone())
    assert row["sig_count"] == 2 and row["sig_count_date"] == config.now()[:10]
    # the next UTC day rolls the counter
    admin_channels.update_channel(cid, sig_count_date="2020-01-01", sig_count=2)
    st = asyncio.run(admin_channels.emit_to_channels(_sig(9), bot))
    assert st["channels_sent"] == 1
    with db.conn() as c:
        row = dict(c.execute("SELECT sig_count, sig_count_date FROM broadcast_channels WHERE id=?", (cid,)).fetchone())
    assert row["sig_count"] == 1 and row["sig_count_date"] == config.now()[:10]


def test_06_always_mode_has_no_cap(env):
    cid = _chan()  # defaults: always / 0
    bot = _Bot()
    for sid in (1, 2, 3, 4, 5):
        st = asyncio.run(admin_channels.emit_to_channels(_sig(sid), bot))
        assert st["channels_sent"] == 1, "always-mode rides every qualified signal"
    assert "channels_limited" not in st


def test_07_filters_still_route_delivery(env):
    _chan(markets="XAUUSD")            # gold-only channel
    bot = _Bot()
    st = asyncio.run(admin_channels.emit_to_channels(_sig(1, symbol="BTCUSD"), bot))
    assert st["channels_sent"] == 0
    st = asyncio.run(admin_channels.emit_to_channels(_sig(1), bot))
    assert st["channels_sent"] == 1
    _chan(title="Strats", strategies="SMC")
    st = asyncio.run(admin_channels.emit_to_channels(_sig(2, strategy="ICT"), bot))
    assert st["channels_sent"] == 1, "the ICT signal reaches only the gold channel"
    st = asyncio.run(admin_channels.emit_to_channels(_sig(3, strategy="SMC"), bot))
    assert st["channels_sent"] == 2, "the SMC signal reaches both channels"


def test_08_disabled_channel_silent(env):
    cid = _chan()
    admin_channels.update_channel(cid, enabled=0)
    st = asyncio.run(admin_channels.emit_to_channels(_sig(1), _Bot()))
    assert st["channels_sent"] == 0


def test_09_update_channel_accepts_policy_fields(env):
    cid = _chan()
    admin_channels.update_channel(cid, sig_mode="limited", sig_daily_limit=5,
                                  sig_count=1, sig_count_date=config.now()[:10])
    ch = admin_channels.get_channel(cid)
    assert ch["sig_mode"] == "limited" and ch["sig_daily_limit"] == 5
    assert ch["sig_count"] == 1


# ---------------------------------------------------------------------------
# «دائماً يبحث المحرك» — the scan-timeframe union
# ---------------------------------------------------------------------------
def test_10_scan_unions_channel_timeframes(env):
    # v8.23.0 default is ALL — pin an explicit custom base to keep testing the
    # v8.22.0 channel-union law in isolation.
    db.set_setting("engine_scan_timeframes", "M15")
    _enable_catalog("H4", "D1", "W1")
    _chan(title="A", timeframes="H4,D1")
    _chan(title="B", timeframes="W1")
    tfs = _armed_scan_timeframes()
    assert tfs == ["M15", "H4", "D1", "W1"]


def test_11_scan_ignores_disabled_and_all(env):
    db.set_setting("engine_scan_timeframes", "M15")   # explicit base (ALL is the v8.23 default)
    _chan(title="off", timeframes="M1", enabled=0)
    _chan(title="all", timeframes="ALL")
    assert _armed_scan_timeframes() == ["M15"]


def test_12_scan_cap_six_canonical(env):
    _enable_catalog("M1", "M5", "M30", "H4", "D1", "W1")
    for tfs in ("M1,M5", "M30", "D1,W1,H4"):
        _chan(title=f"c{tfs}", timeframes=tfs)
    tfs = _armed_scan_timeframes()
    # v8.23.0 — owner decree «المحرك بجميع الأطر»: the cap is lifted to the
    # full 8-TF canon (still canonically ordered).
    assert len(tfs) <= 8 and tfs == sorted(tfs, key=["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"].index)


# ---------------------------------------------------------------------------
# the numeric limit input + the navigation-clearing law
# ---------------------------------------------------------------------------
def test_13_limit_input_valid_invalid_and_law(env):
    from fysb.handlers import inputs as _inp
    cid = _chan()
    assert "awaiting_chan_limit" in _inp.CLEAR_ON_NAV

    class M:
        class effective_message:
            pass

    async def reply(text, **kw):
        M.last = text

    upd = type("U", (), {})()
    upd.effective_message = type("EM", (), {})()
    upd.effective_message.reply_text = reply
    ctx = type("C", (), {})()
    ctx.user_data = {"awaiting_chan_limit": cid}

    assert asyncio.run(admin_channels.handle_limit_input(upd, ctx, 9001, "7")) is True
    assert admin_channels.get_channel(cid)["sig_daily_limit"] == 7
    assert "awaiting_chan_limit" not in ctx.user_data

    ctx.user_data["awaiting_chan_limit"] = cid
    assert asyncio.run(admin_channels.handle_limit_input(upd, ctx, 9001, "abc")) is True
    assert ctx.user_data.get("awaiting_chan_limit") == cid, "invalid input keeps the flow alive"
    assert admin_channels.get_channel(cid)["sig_daily_limit"] == 7
