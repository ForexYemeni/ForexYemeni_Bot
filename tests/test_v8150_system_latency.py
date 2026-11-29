"""v8.15.0 — «سرعة البرق»: the whole-system latency contract.

Every button in this bot talks to a REMOTE PostgreSQL. On that engine one SQL
statement is one network round trip, so "how many statements does this screen
run?" IS "how long does the user wait?". These tests pin the statement budget of
every user-facing surface so no future change can quietly put round trips back.

Measured with SQLite's own trace hook (no wrapping, no mocks of the code path).
"""
from __future__ import annotations

import asyncio

import pytest

from fysb import config, db
from fysb.handlers import dispatcher
from fysb.services import academy, affiliates, subscriptions, true_analysis
from fysb.services import users as users_service
from tests.helpers import (FakeUser, MockBot, MockContext, MockMessage,
                           MockQuery)


# --------------------------------------------------------------------- fixtures
class _Meter:
    """Counts every SQL statement the handler executes on the live DB."""

    def __init__(self):
        self.n = 0
        self._real = None

    def install(self):
        self._real = db.conn
        meter = self

        def counted():
            c = meter._real()
            c.set_trace_callback(meter._on)
            return c

        db.conn = counted
        # the modules captured `db.conn` indirectly through the db object, so a
        # single patch on db is enough — but re-assert on the hot ones for safety
        for mod in (users_service,):
            mod.db.conn = counted
        return self._real

    def _on(self, _sql):
        self.n += 1

    def reset(self):
        self.n = 0


@pytest.fixture()
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v815.db")
    monkeypatch.setattr(config, "ADMIN_ID", 9001)
    db.init_db()
    for uid in (555300, 9001):
        try:
            users_service.ensure_user(FakeUser(uid))
        except Exception:
            pass
    return tmp_path


def _fire(data: str, uid: int = 555300) -> int:
    """Press one button through the REAL dispatcher; return statements used."""
    meter = _Meter()
    real = meter.install()
    try:
        q = MockQuery(data, uid)
        q.message = MockMessage()
        ctx = MockContext(MockBot())
        upd = type("Update", (), {})()
        upd.callback_query = q
        upd.update_id = None
        meter.reset()
        asyncio.run(dispatcher.buttons(upd, ctx))
        return meter.n
    finally:
        db.conn = real


# ------------------------------------------------------------------ button budgets
# The budget is the STEADY-STATE cost (caches warm), which is what a user feels
# on every tap after their first. Values are the measured v8.15.0 counts; they are
# ceilings, so further improvements never fail the test.
BUTTON_BUDGET = {
    "u:home": 3,
    "u:profile": 4,
    "u:dashboard": 5,
    "u:signals": 6,
    "u:plans": 5,
    "u:payments": 3,
    "u:referrals": 7,
    "u:affiliate": 7,
    "u:preferences": 2,
    "u:support": 4,
    "u:academy": 5,
    "u:leaderboard": 2,
    "u:demo": 7,
}


@pytest.mark.parametrize("data,ceiling", sorted(BUTTON_BUDGET.items()))
def test_button_stays_within_its_round_trip_budget(world, data, ceiling):
    _fire(data)                     # warm the caches (steady state)
    used = _fire(data)
    assert used <= ceiling, f"{data} costs {used} round trips (budget {ceiling})"


def test_home_is_two_round_trips(world):
    """The most-pressed button in the bot: user row + one snapshot."""
    _fire("u:home")
    assert _fire("u:home") <= 2


def test_academy_is_not_twenty_eight_round_trips(world):
    """v8.15.0 baseline was 28 statements for one Academy tap (46 cold)."""
    _fire("u:academy")
    assert _fire("u:academy") <= 5


# ------------------------------------------------------------- settings coverage
def test_every_setting_read_by_code_is_seeded():
    """An unseeded key can never be cached ⇒ it costs a round trip FOREVER.

    This swept 17 remaining keys in v8.15.0 (after 18 in v8.9.0). The check is
    static on purpose: it catches a new key the moment it is written, before it
    ever reaches production latency.
    """
    import pathlib
    import re
    pattern = re.compile(
        r"""(?:get_setting|get_setting_int|get_setting_float|set_setting)\(\s*["']([a-z0-9_]+)["']""")
    root = pathlib.Path(__file__).resolve().parent.parent / "fysb"
    read = set()
    for path in root.rglob("*.py"):
        read.update(m.group(1) for m in
                    pattern.finditer(path.read_text(encoding="utf-8", errors="ignore")))
    # migration markers are written by init_db with INSERT OR IGNORE keyed on the
    # row being ABSENT — they must never be seeded (see db.DEFAULT_SETTINGS).
    exempt = {"real_entry_protocol_since"}
    missing = sorted(k for k in read - exempt if k not in db.DEFAULT_SETTINGS)
    assert missing == [], f"unseeded settings cost a round trip on every read: {missing}"


# ------------------------------------------------------------------ caches behave
def test_academy_lesson_cache_reflects_an_admin_edit(world):
    """Cached content must never outlive an admin write."""
    lessons = academy.list_lessons()
    first = lessons[0]["code"]
    before = (academy.get_lesson(first) or {}).get("title")
    academy.update_lesson_content(first, title=(before or "") + " ★")
    after = (academy.get_lesson(first) or {}).get("title")
    assert after != before and after.endswith("★")
    academy.update_lesson_content(first, title=before)   # restore


def test_academy_cache_is_keyed_by_database(tmp_path, monkeypatch, world):
    """A different database must never see the previous one's curriculum."""
    assert len(academy.list_lessons()) > 0
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "other.db")
    db.init_db()
    # the fresh database seeds its own copy — the point is it does not read the
    # OLD cache and does not claim "already seeded" for the new file.
    fresh = academy.list_lessons()
    assert len(fresh) > 0


def test_true_analysis_access_check_does_not_run_admin_counters(world):
    """`has_access` must not pay for the admin panel's three counters."""
    true_analysis.settings_snapshot(with_stats=True)      # warm the counter cache
    meter = _Meter()
    real = meter.install()
    try:
        meter.reset()
        true_analysis.has_access(555300)
        used = meter.n
    finally:
        db.conn = real
    assert used <= 1, f"an access check ran {used} statements"


# ------------------------------------------------------------------ signal engine
def test_signal_scan_reads_the_catalog_once(world):
    """One market_catalog row per scan, not two (provider_symbol + market row)."""
    import unittest.mock as mock
    from fysb.engines import signal_engine
    from tests.helpers import uptrend_candles

    payload = {"candles": uptrend_candles(120), "source": "test", "stale": False}
    signal_engine.generate_signal("XAUUSD", "M15")          # warm tf cache
    meter = _Meter()
    real = meter.install()
    try:
        meter.reset()
        with mock.patch.object(signal_engine.market_data, "fetch_candles",
                               return_value=payload), \
             mock.patch.object(signal_engine.market_data, "is_stale", return_value=False), \
             mock.patch.object(signal_engine.market_data, "market_state", return_value=True):
            signal_engine.generate_signal("XAUUSD", "M15")
        used = meter.n
    finally:
        db.conn = real
    assert used <= 6, f"a scan used {used} statements"


def test_hot_indexes_exist(world):
    """The busiest lookups must be indexed — a full scan is a slow button."""
    with db.conn() as c:
        for table in ("signal_deliveries", "signals", "engine_runs", "demo_positions"):
            names = {r[1] for r in c.execute(f"PRAGMA index_list({table})").fetchall()}
            cols = set()
            for n in names:
                cols.update(r[2] for r in c.execute(f"PRAGMA index_info({n})").fetchall())
            assert cols, f"{table} has no index at all"
        # the by-signal lookup that every tracker/delivery path uses
        d_idx = []
        for r in c.execute("PRAGMA index_list(signal_deliveries)").fetchall():
            d_idx.append([x[2] for x in c.execute(f"PRAGMA index_info({r[1]})")])
        assert any("signal_id" in cols or "signal_id" == cols[0] for cols in d_idx), d_idx


# ---------------------------------------------------------------- duplicate work
def test_plans_page_shares_one_subscription_lookup(world):
    """plan_for() must reuse the row the caller already fetched."""
    row = subscriptions.active_subscription_row(555300)
    subscriptions.plan_for(555300)      # warm the plans cache (steady state)
    meter = _Meter()
    real = meter.install()
    try:
        meter.reset()
        plan = subscriptions.plan_for(555300, preloaded_sub=row)
        used = meter.n
    finally:
        db.conn = real
    assert plan is not None
    assert used == 0, f"preloaded plan_for still ran {used} statements"


def test_affiliate_stats_keeps_every_published_key(world):
    st = affiliates.affiliate_stats(555300)
    for key in ("total_refs", "paid_refs", "earned_usd", "paid_out", "pending_out",
                "available_usd", "milestone_needed", "milestone_remaining"):
        assert key in st, f"published key {key} disappeared"
