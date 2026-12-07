"""v8.4.0 — Royal «تحليل ForexYemeni الحقيقي» (True Analysis Live Radar & Instant Execution).

100% REAL, CANDLE-GROUNDED INSTITUTIONAL ENGINE — ZERO FAKE OR SYNTHETIC SIGNALS:
  1. Access & Monetization:
     - Strictly private per-user subscription (NEVER enabled for public channels
       or regular users by default).
     - Admin-editable price ($), subscription duration (days), and configurable
       free-trial duration (days; 0 = disabled).
     - Admin can grant (trial / 30d / 90d / unlimited) or revoke access for ANY
       user in 1 tap from User Detail, and configure settings from Admin Panel.
  2. Continuity Guard:
     - When a subscriber requests a new analysis on a symbol that ALREADY has an
       active signal born from their previous True Analysis, the bot protects
       them from conflicting views and displays the live running status + pips +
       targets of their ongoing analysis & signal!
     - When a live chart radar monitor is already watching that symbol, displays
       its live stage (waiting stability close vs waiting confirm close) with an
       optional 1-tap cancel button.
  3. Instant Real Execution OR 2-Stage Closed-Candle Live Monitoring:
     - Path A (INSTANT_SIGNAL): When the real chart at analysis time ALREADY
       satisfies closed-candle confirmation (body >= 55% in direction, beyond
       activation level + 0.15*ATR buffer, valid R:R), immediately emits a
       PRIVATE real signal + ForexYemeni institutional chart!
     - Path B (MONITORING): Otherwise registers an active 2-stage radar:
       * Stage 1 (`WATCHING_STABILITY`): verifies an ACTUAL CLOSED candle on the
         stability timeframe (e.g. H1) with body >= 55% beyond activation + ATR
         buffer. Wick-only spikes are rejected.
       * Stage 2 (`WATCHING_CONFIRM`): waits for a SUBSEQUENT CLOSED candle on
         the confirmation timeframe (e.g. M15) holding in the same direction
         without violating invalidation, then emits the PRIVATE real signal +
         fresh ForexYemeni chart and links it to live TP1/TP2/TP3 tracking.
       * Protection (`INVALIDATED` / `EXPIRED`): if a real closed candle breaks
         invalidation before trigger, cancels immediately and notifies the user.
"""
from __future__ import annotations

import asyncio
import io
import threading
import time
from datetime import datetime, timedelta, timezone

from fysb import config, db, instruments
from fysb.config import log
from fysb.engines import market_data, news_guard
from fysb.theme import esc, tf_name


def is_market_open_at(category: str, now_dt: datetime | None = None) -> bool:
    """UTC session-calendar gate (v8.5.0 Market-Hours & Weekend Shield).

    Crypto trades 24/7 (always True). Forex / Metals / Indices / Commodities
    close on Friday 22:00 UTC through Sunday 22:00 UTC and during the daily
    22:00-23:00 UTC settlement rollover. Prevents PAXG weekend drift from ever
    firing false signals or falsely invalidating XAUUSD / FX monitors!
    """
    cat = str(category or "").lower()
    if cat == "crypto":
        return True
    if cat in ("forex", "metal", "index", "commodity"):
        now = now_dt or _now_utc()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        wd, h = now.weekday(), now.hour
        if wd == 5:                    # Saturday (all day closed)
            return False
        if wd == 6 and h < 22:         # Sunday before 22:00 UTC open
            return False
        if wd == 4 and h >= 22:        # Friday after 22:00 UTC close
            return False
        if h == 22 and wd != 6:        # Daily 22:00 UTC rollover pause
            return False
        return True
    return True

# Exact stability -> confirmation timeframe pairing + honest expiry window (hours)
_TF_SPEC = {
    # tf: (stability_tf, confirm_tf, expiry_hours, tf_seconds_stab, tf_seconds_conf)
    "M1":  ("M1",  "M1",  2,  60,    60),
    "M5":  ("M5",  "M1",  4,  300,   60),
    "M15": ("M15", "M5",  6,  900,   300),
    "M30": ("M30", "M15", 12, 1800,  900),
    "H1":  ("H1",  "M15", 24, 3600,  900),
    "H4":  ("H4",  "H1",  48, 14400, 3600),
    "D1":  ("D1",  "H1",  72, 86400, 3600),
    "W1":  ("D1",  "H4",  96, 86400, 14400),
}

_TF_TO_INTERVAL = {
    "M1": "1min", "M5": "5min", "M15": "15min", "M30": "30min",
    "H1": "1h", "H4": "4h", "D1": "1day", "W1": "1week",
}

_TF_SECONDS = {
    "M1": 60, "M5": 300, "M15": 900, "M30": 1800,
    "H1": 3600, "H4": 14400, "D1": 86400, "W1": 604800,
}

_ACTIVE_SIG_STATUSES = ("ACTIVE", "RUNNING", "TP1_HIT", "TP2_HIT")
_WATCH_STATUSES = ("WATCHING_STABILITY", "WATCHING_CONFIRM")


def _parse_utc(raw: str) -> datetime | None:
    s = str(raw or "").strip()
    if not s:
        return None
    s = s.replace("Z", "+00:00").replace(" ", "T")
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Admin-Editable Settings & Per-User Access / Trial Control
# ---------------------------------------------------------------------------
# v8.15.0 — «الفوترة الذكية للمجهود»: the three COUNT(*) queries below are the
# ADMIN dashboard's numbers. They used to run on EVERY `has_access()` call, i.e.
# on every user's «الباقات» button and every affiliate commission page — three
# WAN round trips paid by people who never see them. They are now counted only
# when a caller explicitly asks for them (`with_stats=True`), and cached briefly
# because the admin panel refreshes far more often than the numbers move.
_TA_STATS_TTL = 20.0
_ta_stats_cache: dict = {}
_ta_stats_at = 0.0
_ta_stats_lock = threading.Lock()


def access_settings() -> dict:
    """Only what an access decision needs: zero database round trips beyond the
    (already memory-cached) settings reads."""
    enabled_global = db.get_setting("true_analysis_enabled_global", "1") == "1"
    try:
        price_usd = max(0.0, float(db.get_setting("true_analysis_price_usd", "99") or 99))
    except Exception:
        price_usd = 99.0
    try:
        duration_days = max(1, int(float(db.get_setting("true_analysis_days", "30") or 30)))
    except Exception:
        duration_days = 30
    try:
        trial_days = max(0, int(float(db.get_setting("true_analysis_trial_days", "3") or 3)))
    except Exception:
        trial_days = 3
    return {"enabled_global": enabled_global, "price_usd": price_usd,
            "duration_days": duration_days, "trial_days": trial_days,
            "subscribers_count": 0, "watching_count": 0, "active_signals_count": 0}


def _stats_counts() -> dict:
    """The admin dashboard's three counters — ONE statement, cached 20 s."""
    global _ta_stats_cache, _ta_stats_at
    now_m = time.monotonic()
    with _ta_stats_lock:
        if _ta_stats_cache and (now_m - _ta_stats_at) < _TA_STATS_TTL:
            return dict(_ta_stats_cache)
    with db.conn() as c:
        row = c.execute(
            "SELECT"
            " (SELECT COUNT(*) FROM users WHERE COALESCE(true_analysis_enabled,0)=1) AS subs,"
            " (SELECT COUNT(*) FROM analysis_monitors"
            "    WHERE status IN ('WATCHING_STABILITY','WATCHING_CONFIRM')) AS watch,"
            " (SELECT COUNT(*) FROM analysis_monitors WHERE status='SIGNAL_ACTIVE') AS active"
        ).fetchone()
    out = {"subscribers_count": int(row["subs"] or 0),
           "watching_count": int(row["watch"] or 0),
           "active_signals_count": int(row["active"] or 0)}
    with _ta_stats_lock:
        _ta_stats_cache, _ta_stats_at = dict(out), now_m
    return out


def settings_snapshot(with_stats: bool = True) -> dict:
    """Access settings, plus the admin counters only when asked for.

    v8.15.0: `with_stats=False` keeps the exact same dict shape (so no caller
    breaks) while skipping the counting entirely — the access paths use it.
    """
    if not with_stats:
        return access_settings()
    enabled_global = db.get_setting("true_analysis_enabled_global", "1") == "1"
    try:
        price_usd = max(0.0, float(db.get_setting("true_analysis_price_usd", "99") or 99))
    except Exception:
        price_usd = 99.0
    try:
        duration_days = max(1, int(float(db.get_setting("true_analysis_days", "30") or 30)))
    except Exception:
        duration_days = 30
    try:
        trial_days = max(0, int(float(db.get_setting("true_analysis_trial_days", "3") or 3)))
    except Exception:
        trial_days = 3
    return {
        "enabled_global": enabled_global,
        "price_usd": price_usd,
        "duration_days": duration_days,
        "trial_days": trial_days,
        **_stats_counts(),
    }


def has_access(uid: int) -> dict:
    """Return full access state for `uid` (auto-expiring elapsed subscriptions)."""
    cfg = settings_snapshot(with_stats=False)
    if uid == config.ADMIN_ID:
        return {
            **cfg,
            "active": True,
            "mode": "ADMIN",
            "until": "",
            "days_left": 9999,
            "trial_used": True,
            "trial_available": False,
        }
    with db.conn() as c:
        row = c.execute(
            "SELECT true_analysis_enabled, true_analysis_until, true_analysis_trial_used "
            "FROM users WHERE user_id=?",
            (uid,),
        ).fetchone()
    if not row:
        return {
            **cfg,
            "active": False,
            "mode": "NONE",
            "until": "",
            "days_left": 0,
            "trial_used": False,
            "trial_available": bool(cfg["enabled_global"] and cfg["trial_days"] > 0),
        }
    enabled = bool(int(row["true_analysis_enabled"] or 0))
    until_s = str(row["true_analysis_until"] or "").strip()
    trial_used = bool(int(row["true_analysis_trial_used"] or 0))
    days_left = 0
    if enabled and until_s:
        dt_until = _parse_utc(until_s)
        if dt_until is not None:
            rem_sec = (dt_until - _now_utc()).total_seconds()
            if rem_sec <= 0:
                # Expired cleanly -> turn off automatically
                with db.tx() as c:
                    c.execute(
                        "UPDATE users SET true_analysis_enabled=0 WHERE user_id=?",
                        (uid,),
                    )
                enabled = False
                days_left = 0
            else:
                days_left = max(1, int((rem_sec + 86399) // 86400))
    elif enabled and not until_s:
        days_left = 9999  # Unlimited / lifetime granted by Admin

    active = bool(enabled and cfg["enabled_global"])
    mode = "NONE"
    if active:
        mode = "LIFETIME" if not until_s else ("TRIAL" if (trial_used and days_left <= max(cfg["trial_days"], 1) and cfg["trial_days"] > 0) else "SUB")
    return {
        **cfg,
        "active": active,
        "mode": mode,
        "until": until_s,
        "days_left": days_left,
        "trial_used": trial_used,
        "trial_available": bool((not active) and cfg["enabled_global"] and cfg["trial_days"] > 0 and (not trial_used)),
    }


def grant_access(uid: int, days: int | None, actor: int = 0, *, is_trial: bool = False) -> dict:
    """Grant True Analysis access to `uid`. `days=0` or `None` => Unlimited."""
    until_s = ""
    if days and int(days) > 0:
        until_s = (_now_utc() + timedelta(days=int(days))).isoformat()
    with db.tx() as c:
        if is_trial:
            c.execute(
                "UPDATE users SET true_analysis_enabled=1, true_analysis_until=?, "
                "true_analysis_trial_used=1 WHERE user_id=?",
                (until_s, uid),
            )
        else:
            c.execute(
                "UPDATE users SET true_analysis_enabled=1, true_analysis_until=? WHERE user_id=?",
                (until_s, uid),
            )
    try:
        from fysb.services import audit as audit_log
        audit_log.log(actor or uid, f"true_analysis_grant:{uid}:{days or 0}:{'trial' if is_trial else 'sub'}")
    except Exception:
        pass
    return {"ok": True, "user_id": uid, "days": int(days or 0), "until": until_s, "is_trial": is_trial}


def grant_paid_access(uid: int, actor: int = 0) -> dict:
    """Called automatically by payments.approve_request when plan_code == 'TRUE_ANALYSIS'."""
    cfg = settings_snapshot(with_stats=False)
    return grant_access(uid, cfg["duration_days"], actor=actor, is_trial=False)


def revoke_access(uid: int, actor: int = 0) -> None:
    with db.tx() as c:
        c.execute(
            "UPDATE users SET true_analysis_enabled=0, true_analysis_until='' WHERE user_id=?",
            (uid,),
        )
        c.execute(
            "UPDATE analysis_monitors SET status='CANCELLED', updated_at=? "
            "WHERE user_id=? AND status IN ('WATCHING_STABILITY','WATCHING_CONFIRM')",
            (config.now(), uid),
        )
    try:
        from fysb.services import audit as audit_log
        audit_log.log(actor or uid, f"true_analysis_revoke:{uid}")
    except Exception:
        pass


def activate_user_trial(uid: int) -> dict:
    st = has_access(uid)
    if st["active"]:
        return {"ok": False, "error": "الميزة مفعّلة لديك بالفعل."}
    if not st["enabled_global"]:
        return {"ok": False, "error": "الميزة متوقفة مؤقتاً من الإدارة."}
    if st["trial_days"] <= 0:
        return {"ok": False, "error": "الفترة التجريبية غير مفعّلة حالياً من الإدارة."}
    if st["trial_used"]:
        return {"ok": False, "error": "لقد استفدت من الفترة التجريبية المجانية مسبقاً."}
    return grant_access(uid, st["trial_days"], actor=uid, is_trial=True)


def list_subscribers_and_monitors(limit: int = 25) -> dict:
    with db.conn() as c:
        subs_rows = [dict(r) for r in c.execute(
            "SELECT user_id, username, full_name, true_analysis_until, true_analysis_trial_used "
            "FROM users WHERE COALESCE(true_analysis_enabled,0)=1 ORDER BY user_id DESC LIMIT ?",
            (limit,),
        ).fetchall()]
        mon_rows = [dict(r) for r in c.execute(
            "SELECT * FROM analysis_monitors WHERE status IN ('WATCHING_STABILITY','WATCHING_CONFIRM','SIGNAL_ACTIVE') "
            "ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()]
    return {"subscribers": subs_rows, "monitors": mon_rows}


def user_monitors(uid: int) -> list[dict]:
    _sync_completed_signal_monitors(uid)
    with db.conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM analysis_monitors WHERE user_id=? "
            "AND status IN ('WATCHING_STABILITY','WATCHING_CONFIRM','SIGNAL_ACTIVE') "
            "ORDER BY id DESC LIMIT 15",
            (uid,),
        ).fetchall()]


def cancel_monitor(uid: int, monitor_id: int) -> bool:
    with db.tx() as c:
        cur = c.execute(
            "UPDATE analysis_monitors SET status='CANCELLED', updated_at=? "
            "WHERE id=? AND user_id=? AND status IN ('WATCHING_STABILITY','WATCHING_CONFIRM')",
            (config.now(), int(monitor_id), int(uid)),
        )
        return bool(cur.rowcount)


def _sync_completed_signal_monitors(uid: int | None = None) -> None:
    """Close SIGNAL_ACTIVE monitors whose linked private signal has already finished."""
    with db.tx() as c:
        if uid is not None:
            rows = c.execute(
                "SELECT m.id, s.status AS s_status FROM analysis_monitors m "
                "LEFT JOIN signals s ON s.id = m.signal_id "
                "WHERE m.user_id=? AND m.status='SIGNAL_ACTIVE'",
                (uid,),
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT m.id, s.status AS s_status FROM analysis_monitors m "
                "LEFT JOIN signals s ON s.id = m.signal_id "
                "WHERE m.status='SIGNAL_ACTIVE'",
            ).fetchall()
        now_s = config.now()
        for r in rows:
            st = str(r["s_status"] or "").upper()
            if st not in _ACTIVE_SIG_STATUSES:
                c.execute(
                    "UPDATE analysis_monitors SET status='COMPLETED', updated_at=? WHERE id=?",
                    (now_s, int(r["id"])),
                )


# ---------------------------------------------------------------------------
# Continuity Guard — Active Analysis Signal or Live Radar Check
# ---------------------------------------------------------------------------
def check_active_continuity(uid: int, symbol: str) -> dict | None:
    """Return active signal or live radar monitor for `(uid, symbol)` if any.

    Guarantees the user is notified that their previous analysis & signal are
    still active instead of getting conflicting analyses while a trade runs!
    """
    sym = instruments.normalize(symbol)
    _sync_completed_signal_monitors(uid)
    now_iso = config.now()

    with db.conn() as c:
        # 1. Check active signal spawned from a previous True Analysis on this symbol
        m_sig = c.execute(
            "SELECT * FROM analysis_monitors WHERE user_id=? AND UPPER(symbol)=? "
            "AND status='SIGNAL_ACTIVE' AND signal_id>0 ORDER BY id DESC LIMIT 1",
            (uid, sym),
        ).fetchone()
        if m_sig:
            sig = c.execute("SELECT * FROM signals WHERE id=?", (int(m_sig["signal_id"]),)).fetchone()
            if sig and str(sig["status"] or "").upper() in _ACTIVE_SIG_STATUSES:
                return {"kind": "ACTIVE_SIGNAL", "monitor": dict(m_sig), "signal": dict(sig)}

        # 2. Check active live radar watching this symbol (auto-expire if past expires_at)
        m_watch = c.execute(
            "SELECT * FROM analysis_monitors WHERE user_id=? AND UPPER(symbol)=? "
            "AND status IN ('WATCHING_STABILITY','WATCHING_CONFIRM') ORDER BY id DESC LIMIT 1",
            (uid, sym),
        ).fetchone()
    if m_watch:
        m_d = dict(m_watch)
        if m_d.get("expires_at") and m_d["expires_at"] <= now_iso:
            with db.tx() as c:
                c.execute(
                    "UPDATE analysis_monitors SET status='EXPIRED', updated_at=? WHERE id=?",
                    (now_iso, int(m_d["id"])),
                )
            return None
        return {"kind": "WATCHING", "monitor": m_d}
    return None


# ---------------------------------------------------------------------------
# 100% Real Closed-Candle Verification Math (Zero Fakeouts, Zero Premature Closes!)
# ---------------------------------------------------------------------------
def _select_latest_closed_candle(
    candles: list[dict],
    tf: str,
    now_dt: datetime | None = None,
) -> tuple[dict | None, datetime | None, datetime | None]:
    """Return `(candle, open_dt, close_dt)` for the newest GENUINELY CLOSED candle.

    A candle whose open timestamp is `open_dt` closes at `open_dt + tf_sec`.
    A still-forming candle (`close_dt > now_dt`) is NEVER treated as closed —
    not even when `len(candles) == 1`.
    """
    if not candles:
        return None, None, None
    now = now_dt or _now_utc()
    tf_sec = _TF_SECONDS.get(str(tf or "M15").upper(), 900)
    # Scan from newest to oldest and pick the first bar whose close_dt <= now
    for c in reversed(candles):
        dt_open = _parse_utc(c.get("datetime") or "")
        if dt_open is None:
            continue
        dt_close = dt_open + timedelta(seconds=tf_sec)
        if dt_close <= now:
            return c, dt_open, dt_close
    return None, None, None


def evaluate_closed_candle(
    candles: list[dict],
    *,
    tf: str,
    direction: str,
    level_px: float,
    buffer_px: float,
    invalidation_px: float,
    min_body_pct: float = 55.0,
    after_ts: str = "",
    min_close_dt: datetime | None = None,
    min_open_dt: datetime | None = None,
    now_dt: datetime | None = None,
    entry_mode: str = "BREAKOUT",
    zone_lo: float = 0.0,
    zone_hi: float = 0.0,
    atr: float = 0.0,
    max_chase_atr: float = 1.8,
) -> dict:
    """Evaluate ONLY the latest genuinely CLOSED candle against real levels (v8.5.0).

    Strict institutional guarantees:
      - NEVER evaluates an unclosed forming candle (`dt_close <= now_dt`).
      - NEVER evaluates a historical candle that closed BEFORE the monitor was
        created (`min_close_dt` gate in WATCHING_STABILITY).
      - NEVER evaluates a confirmation candle opened BEFORE the stability bar
        actually closed (`min_open_dt` gate in WATCHING_CONFIRM).
      - Checks invalidation FIRST on the freshly closed bar.
      - Supports DUAL institutional entry triggers:
          1) `PULLBACK_ZONE`: real OB/FVG retracement touch + bullish/bearish
             engulfing/rejection close out of the zone (better R:R entry!).
          2) `BREAKOUT`: real closed body >= `min_body_pct` beyond `level_px + buf`.
      - Enforces Anti-Chase Spike Filter (`OVEREXTENDED`) when a blow-off candle
        closes more than `max_chase_atr * atr` beyond the trigger level.
    """
    c, dt_open, dt_close = _select_latest_closed_candle(candles, tf, now_dt=now_dt)
    if not c or dt_open is None or dt_close is None:
        return {"state": "WAITING", "reason": "no_closed_candle_yet"}
    c_ts = str(c.get("datetime") or "")
    close_iso = dt_close.strftime("%Y-%m-%d %H:%M:%S")
    window_lbl = (
        f"{config.mecca_time_12h(dt_open, with_label=False)}"
        f"→{config.mecca_time_12h(dt_close)}"
    )

    # Gate 1: Must have closed STRICTLY AFTER the monitor was created
    if min_close_dt is not None and dt_close <= min_close_dt:
        return {
            "state": "WAITING",
            "reason": "awaiting_first_close_after_analysis",
            "candle_ts": c_ts,
            "close_iso": close_iso,
        }
    # Gate 2: For Stage 2 confirmation, must have OPENED at or after Stage 1's close
    if min_open_dt is not None and dt_open < min_open_dt:
        return {
            "state": "WAITING",
            "reason": "awaiting_confirm_candle_after_stability_close",
            "candle_ts": c_ts,
            "close_iso": close_iso,
        }
    # Legacy string timestamp guard
    if after_ts and c_ts and c_ts <= after_ts:
        return {
            "state": "WAITING",
            "reason": "awaiting_next_closed_candle",
            "candle_ts": c_ts,
            "close_iso": close_iso,
        }

    op = float(c.get("open") or 0.0)
    hi = float(c.get("high") or op)
    lo = float(c.get("low") or op)
    cl = float(c.get("close") or op)
    if cl <= 0:
        return {"state": "WAITING", "reason": "invalid_price"}

    rng = max(hi - lo, 1e-9)
    body_pct = round(100.0 * abs(cl - op) / rng, 1)
    is_buy = str(direction).upper() == "BUY"
    buf = max(0.0, float(buffer_px or 0.0))
    atr_v = max(0.0, float(atr or 0.0))

    # 1. Hard invalidation check on the freshly closed candle
    if invalidation_px > 0:
        if (is_buy and cl < invalidation_px) or ((not is_buy) and cl > invalidation_px):
            return {
                "state": "INVALIDATED",
                "candle": c,
                "candle_ts": c_ts,
                "close_iso": close_iso,
                "window_lbl": window_lbl,
                "close": cl,
                "body_pct": body_pct,
                "reason": "closed_beyond_invalidation",
            }

    dir_ok = (cl > op) if is_buy else (cl < op)

    # 2A. Institutional OB / FVG Pullback Rejection Trigger (v8.5.0)
    if str(entry_mode or "").upper() == "PULLBACK_ZONE" and zone_hi > zone_lo > 0:
        zone_mid = (zone_lo + zone_hi) / 2.0
        lower_wick_pct = round(100.0 * max(0.0, min(op, cl) - lo) / rng, 1)
        upper_wick_pct = round(100.0 * max(0.0, hi - max(op, cl)) / rng, 1)
        if is_buy:
            touched_zone = lo <= (zone_hi + buf) and (invalidation_px <= 0 or lo > invalidation_px)
            strong_body_out = dir_ok and cl >= zone_hi and body_pct >= max(45.0, min_body_pct - 5.0)
            strong_pin_reject = dir_ok and cl >= zone_mid and lower_wick_pct >= 42.0
            pb_hit = touched_zone and (strong_body_out or strong_pin_reject)
            chase_dist = max(0.0, cl - zone_hi)
        else:
            touched_zone = hi >= (zone_lo - buf) and (invalidation_px <= 0 or hi < invalidation_px)
            strong_body_out = dir_ok and cl <= zone_lo and body_pct >= max(45.0, min_body_pct - 5.0)
            strong_pin_reject = dir_ok and cl <= zone_mid and upper_wick_pct >= 42.0
            pb_hit = touched_zone and (strong_body_out or strong_pin_reject)
            chase_dist = max(0.0, zone_lo - cl)
        if pb_hit:
            if atr_v > 0 and max_chase_atr > 0 and chase_dist > (atr_v * max_chase_atr):
                return {
                    "state": "OVEREXTENDED",
                    "candle": c,
                    "candle_ts": c_ts,
                    "close_iso": close_iso,
                    "window_lbl": window_lbl,
                    "close": cl,
                    "body_pct": body_pct,
                    "chase_ratio": round(chase_dist / atr_v, 2),
                    "trigger_kind": "PULLBACK_ZONE",
                    "reason": "anti_chase_spike_rejected",
                }
            return {
                "state": "CONFIRMED",
                "candle": c,
                "candle_ts": c_ts,
                "close_iso": close_iso,
                "window_lbl": window_lbl,
                "close": cl,
                "body_pct": body_pct,
                "trigger_kind": "PULLBACK_ZONE",
                "reason": "pullback_zone_rejection_confirmed",
            }

    # 2B. Structural Breakout Confirmation + Anti-Chase Spike Filter
    lvl_ok = (cl >= level_px + buf) if is_buy else (cl <= level_px - buf)
    if dir_ok and lvl_ok and body_pct >= min_body_pct:
        chase_dist = ((cl - level_px) if is_buy else (level_px - cl)) if level_px > 0 else 0.0
        if atr_v > 0 and max_chase_atr > 0 and chase_dist > (atr_v * max_chase_atr):
            return {
                "state": "OVEREXTENDED",
                "candle": c,
                "candle_ts": c_ts,
                "close_iso": close_iso,
                "window_lbl": window_lbl,
                "close": cl,
                "body_pct": body_pct,
                "chase_ratio": round(chase_dist / atr_v, 2),
                "trigger_kind": "BREAKOUT",
                "reason": "anti_chase_spike_rejected",
            }
        return {
            "state": "CONFIRMED",
            "candle": c,
            "candle_ts": c_ts,
            "close_iso": close_iso,
            "window_lbl": window_lbl,
            "close": cl,
            "body_pct": body_pct,
            "trigger_kind": "BREAKOUT",
            "reason": "closed_body_confirmed",
        }
    return {
        "state": "WAITING",
        "candle": c,
        "candle_ts": c_ts,
        "close_iso": close_iso,
        "window_lbl": window_lbl,
        "close": cl,
        "body_pct": body_pct,
        "trigger_kind": str(entry_mode or "BREAKOUT").upper(),
        "reason": "wick_or_below_level",
    }


# ---------------------------------------------------------------------------
# Trade-Level Derivation (Liquidity & Structural S/R-Aware TPs) & Private Signal
# ---------------------------------------------------------------------------
def _extract_opposing_liquidity_levels(
    *,
    direction: str,
    entry_px: float,
    candles: list[dict] | None = None,
    sr: dict | None = None,
    obs: list[dict] | None = None,
    fvgs: list[dict] | None = None,
) -> list[float]:
    """Extract sorted real opposing liquidity walls ahead of `entry_px` (v8.5.0).

    For BUY: returns sorted ascending structural swing highs, resistance, and
    bearish OB/FVG lower edges strictly above `entry_px`.
    For SELL: returns sorted descending structural swing lows, support, and
    bullish OB/FVG upper edges strictly below `entry_px`.
    """
    is_buy = str(direction).upper() == "BUY"
    levels: list[float] = []

    if sr:
        lvl = float((sr.get("resistance") if is_buy else sr.get("support")) or 0.0)
        if lvl > 0:
            levels.append(lvl)

    opp_kind = "bearish" if is_buy else "bullish"
    for z in (obs or []) + (fvgs or []):
        if str(z.get("kind") or "").lower() == opp_kind:
            edge = float((z.get("lo") if is_buy else z.get("hi")) or 0.0)
            if edge > 0:
                levels.append(edge)

    bars = list(candles or [])
    if len(bars) >= 5:
        for i in range(1, len(bars) - 1):
            if is_buy:
                h_mid = float(bars[i].get("high") or 0.0)
                if h_mid > float(bars[i - 1].get("high") or 0.0) and h_mid >= float(bars[i + 1].get("high") or 0.0):
                    levels.append(h_mid)
            else:
                l_mid = float(bars[i].get("low") or 0.0)
                if l_mid > 0 and l_mid < float(bars[i - 1].get("low") or 1e18) and l_mid <= float(bars[i + 1].get("low") or 1e18):
                    levels.append(l_mid)

    if is_buy:
        return sorted({round(x, 6) for x in levels if x > entry_px})
    return sorted({round(x, 6) for x in levels if 0 < x < entry_px}, reverse=True)


def _derive_real_trade_plan(
    *,
    symbol: str,
    row,
    direction: str,
    entry_px: float,
    invalidation_px: float,
    atr: float,
    setup: dict | None = None,
    candles: list[dict] | None = None,
    sr: dict | None = None,
    obs: list[dict] | None = None,
    fvgs: list[dict] | None = None,
) -> dict | None:
    """Compute valid, strictly ordered real Entry / SL / TP1 / TP2 / TP3 / RR.

    v8.5.0: Snaps Take Profits cleanly ahead of real opposing structural
    liquidity pools / swing highs-lows / opposing OBs when present so traders
    bank profit BEFORE hitting an institutional wall (always keeping R:R valid).
    """
    sp = instruments.spec(symbol, row)
    digits = sp.digits
    is_buy = str(direction).upper() == "BUY"
    if entry_px <= 0:
        return None

    # Use explicit institutional setup levels when present and aligned with current entry
    if setup and str(setup.get("direction") or "").upper() == str(direction).upper():
        s_sl = float(setup.get("stop") or 0.0)
        s_tp1 = float(setup.get("tp1") or 0.0)
        s_tp2 = float(setup.get("tp2") or 0.0)
        s_tp3 = float(setup.get("tp3") or 0.0)
        sl_ok = (s_sl < entry_px) if is_buy else (s_sl > entry_px)
        tp_ok = (s_tp1 > entry_px and s_tp2 > s_tp1 and s_tp3 > s_tp2) if is_buy else (
            s_tp1 < entry_px and s_tp2 < s_tp1 and s_tp3 < s_tp2
        )
        if sl_ok and tp_ok:
            risk = abs(entry_px - s_sl)
            rr = round(abs(s_tp1 - entry_px) / max(risk, 1e-9), 2)
            if rr >= 1.2:
                return {
                    "entry": round(entry_px, digits),
                    "sl": round(s_sl, digits),
                    "tp1": round(s_tp1, digits),
                    "tp2": round(s_tp2, digits),
                    "tp3": round(s_tp3, digits),
                    "rr": rr,
                    "atr_pct": atr / max(entry_px, 1e-9) * 100,
                    "tp_grounded": True,
                }

    # Structure + ATR grounded risk
    min_risk = max(atr * 1.1, sp.pip_size * 8.0)
    if invalidation_px > 0 and ((is_buy and invalidation_px < entry_px) or ((not is_buy) and invalidation_px > entry_px)):
        sl_pad = max(atr * 0.25, sp.pip_size * 2.0)
        sl = (invalidation_px - sl_pad) if is_buy else (invalidation_px + sl_pad)
        risk = abs(entry_px - sl)
        if risk < min_risk:
            risk = min_risk
            sl = (entry_px - risk) if is_buy else (entry_px + risk)
    else:
        risk = min_risk
        sl = (entry_px - risk) if is_buy else (entry_px + risk)

    sign = 1.0 if is_buy else -1.0
    tp1 = entry_px + sign * risk * 1.5
    tp2 = entry_px + sign * risk * 2.6
    tp3 = entry_px + sign * risk * 4.0

    # v8.5.0: Liquidity & Structural S/R-Aware TP Snapping
    walls = _extract_opposing_liquidity_levels(
        direction=direction, entry_px=entry_px, candles=candles, sr=sr, obs=obs, fvgs=fvgs,
    )
    tp_pad = max(atr * 0.12, sp.pip_size * 2.0)
    snapped = False
    if walls:
        def _pick_wall(min_r: float, max_r: float, min_after: float) -> float | None:
            for w in walls:
                dist = (w - entry_px) * sign
                r_mult = dist / max(risk, 1e-9)
                if min_r <= r_mult <= max_r:
                    cand = w - sign * tp_pad
                    if ((cand - min_after) * sign) > (risk * 0.35):
                        return cand
            return None

        w1 = _pick_wall(1.15, 1.90, entry_px + sign * risk * 0.65)
        if w1 is not None:
            tp1 = w1
            snapped = True
        w2 = _pick_wall(2.15, 3.15, tp1)
        if w2 is not None:
            tp2 = w2
            snapped = True
        w3 = _pick_wall(3.35, 5.20, tp2)
        if w3 is not None:
            tp3 = w3
            snapped = True

    # Guarantee strict ordering even after structural snapping
    if (tp2 - tp1) * sign < risk * 0.6:
        tp2 = tp1 + sign * risk * 1.0
    if (tp3 - tp2) * sign < risk * 0.8:
        tp3 = tp2 + sign * risk * 1.3

    rr_final = round(abs(tp1 - entry_px) / max(risk, 1e-9), 2)
    return {
        "entry": round(entry_px, digits),
        "sl": round(sl, digits),
        "tp1": round(tp1, digits),
        "tp2": round(tp2, digits),
        "tp3": round(tp3, digits),
        "rr": rr_final,
        "atr_pct": atr / max(entry_px, 1e-9) * 100,
        "tp_grounded": snapped,
    }


def _create_private_signal(
    *,
    uid: int,
    symbol: str,
    tf: str,
    strategy: str,
    direction: str,
    plan_levels: dict,
    score: int,
    reason: str,
    source: str,
    data_time: str = "",
) -> dict:
    """Insert a STRICTLY PRIVATE real signal owned solely by `uid` (NEVER channels/others)."""
    strategy = "TRUE_ANALYSIS" if strategy in ("ALL", "") else strategy
    now_s = config.now()
    exp_h = max(6, db.get_setting_int("signal_expiry_hours", 72))
    exp_s = (_now_utc() + timedelta(hours=exp_h)).isoformat()
    entry = float(plan_levels["entry"])
    sl = float(plan_levels["sl"])
    tp1 = float(plan_levels["tp1"])
    tp2 = float(plan_levels["tp2"])
    tp3 = float(plan_levels["tp3"])
    rr = float(plan_levels["rr"])
    targets_s = f"{tp1},{tp2},{tp3}"

    from fysb.engines import issuance, news_guard, market_data
    # Historical confirmation is NOT a current execution witness. Require a
    # fresh quote to publish, and keep the idea pending until post-birth touch.
    try:
        blocked, _ = news_guard.check_news_block(symbol)
        if blocked:
            return None
        from fysb.engines.signal_engine import _provider_symbol
        quote = market_data.execution_quote(_provider_symbol(symbol), config.market_api_key())
        live_px = float(quote.get("price") or 0)
        if live_px <= 0 or not quote.get("ok"):
            return None
        from fysb.engines.signal_engine import validate_signal_geometry
        ok_geometry, _ = validate_signal_geometry(symbol, tf, direction, entry, sl, tp1, tp2, tp3)
        from fysb.engines.entry_state import is_stale_entry
        stale_entry, _ = is_stale_entry(symbol, direction, entry, sl, tp1, live_px)
        if not ok_geometry or stale_entry:
            return None
    except Exception:
        return None
    with issuance.serialized() as c:
        ok, _why = issuance.policy(symbol, strategy, direction, rr, float(plan_levels.get("atr_pct") or 0.0),
                                  source=source, user_id=uid)
        if not ok:
            return None
        existing = c.execute(
            "SELECT id FROM signals WHERE private_user_id=? AND symbol=? "
            "AND COALESCE(closed_at,'')='' AND status IN ('ACTIVE','RUNNING','TP1_HIT','TP2_HIT')",
            (uid, symbol)).fetchone()
        if existing:
            return None
        cur = c.execute(
            """INSERT INTO signals(
                symbol, direction, entry, stop, tp1, tp2, tp3, targets, rr,
                timeframe, strategy, score, status, reason, source,
                data_source, data_time, created_at, expires_at,
                filled_at, live_px, private_user_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                symbol, direction, entry, sl, tp1, tp2, tp3, targets_s, rr,
                tf, strategy or "TRUE_ANALYSIS", int(score or 80), "ACTIVE",
                reason[:500], source, "LIVE_TRUE_ANALYSIS", data_time or now_s,
                now_s, exp_s, "", live_px, int(uid),
            ),
        )
        sid = int(cur.lastrowid)
        c.execute("UPDATE signals SET accounting_model='PARTIAL_50_25_25', created_by=? WHERE id=?", (uid, sid))
        # Register ONLY `uid` in signal_deliveries so tracker.py sends TP1/TP2/TP3/SL
        # alerts EXCLUSIVELY to `uid` — NEVER to channels or any other user!
        c.execute(
            "INSERT OR IGNORE INTO signal_deliveries(signal_id, user_id, delivered_at, chat_id, message_id) "
            "VALUES(?,?,?,?,?)",
            (sid, int(uid), now_s, str(uid), 0),
        )
        sig_row = c.execute("SELECT * FROM signals WHERE id=?", (sid,)).fetchone()
    return dict(sig_row)


# ---------------------------------------------------------------------------
# Entry Point Called Right After an Analysis Completes
# ---------------------------------------------------------------------------
def evaluate_on_analysis_created(uid: int, analysis: dict, *, now_dt: datetime | None = None) -> dict:
    """Decide honestly: Instant Real Signal OR 2-Stage Live Chart Radar (v8.5.0).

    Institutional Shields enforced automatically:
      1. Market-Hours & Weekend Shield (never fires weekend PAXG drift signals).
      2. High-Impact News Guard (holds instant execution during NFP/CPI/FOMC window).
      3. Dual Entry Mode (`PULLBACK_ZONE` OB/FVG retracement + `BREAKOUT`).
      4. Liquidity & Structural S/R-Aware Take Profits.
      5. Anti-Chase Spike Filter (rejects overextended blow-off candles > 1.8x ATR).

    Returns:
      - {"mode": "NO_ACCESS"} when user does not have True Analysis access
      - {"mode": "NEUTRAL"} when analysis has no directional bias
      - {"mode": "INSTANT_SIGNAL", "signal": dict, "monitor_id": int, ...}
      - {"mode": "MONITORING", "monitor": dict, ...}
    """
    acc = has_access(uid)
    if not acc["active"]:
        return {"mode": "NO_ACCESS", "access": acc}

    direction = str(analysis.get("direction") or "NEUTRAL").upper()
    if direction not in ("BUY", "SELL"):
        return {"mode": "NEUTRAL"}

    symbol = instruments.normalize(analysis.get("symbol") or "XAUUSD")
    chart_data = analysis.get("chart_data") or {}
    conf = analysis.get("confirmation") or {}
    base_tf = str(chart_data.get("tf") or analysis.get("timeframe") or "H1").upper()
    if base_tf not in _TF_SPEC:
        base_tf = "H1"
    stab_tf, conf_tf, exp_hours, *_ = _TF_SPEC[base_tf]

    with db.conn() as c:
        mrow = c.execute("SELECT * FROM market_catalog WHERE UPPER(symbol)=?", (symbol,)).fetchone()
    mrow_d = dict(mrow) if mrow else None

    cur_px = float(analysis.get("price") or 0.0)
    atr = float(chart_data.get("atr") or 0.0)
    activation_px = float(chart_data.get("activation_px") or cur_px)
    invalidation_px = float(chart_data.get("invalidation_px") or 0.0)
    entry_mode = str(chart_data.get("entry_mode") or conf.get("entry_mode") or "BREAKOUT").upper()
    if entry_mode not in ("BREAKOUT", "PULLBACK_ZONE"):
        entry_mode = "BREAKOUT"
    zone_lo = float(chart_data.get("zone_lo") or conf.get("zone_lo") or 0.0)
    zone_hi = float(chart_data.get("zone_hi") or conf.get("zone_hi") or 0.0)
    if not (zone_hi > zone_lo > 0):
        entry_mode = "BREAKOUT"
        zone_lo = 0.0
        zone_hi = 0.0

    sp = instruments.spec(symbol, mrow_d)
    safe_pad = max(atr * 0.8, sp.pip_size * 10.0)
    # Invalidation sanity guard: a new monitor must NEVER start with invalidation on the wrong side of price!
    if direction == "BUY":
        ref_lo = min(cur_px, activation_px) if (cur_px > 0 and activation_px > 0) else cur_px
        if zone_lo > 0:
            ref_lo = min(ref_lo, zone_lo)
        if invalidation_px <= 0 or invalidation_px >= ref_lo:
            invalidation_px = round(ref_lo - safe_pad, sp.digits)
    else:
        ref_hi = max(cur_px, activation_px) if (cur_px > 0 and activation_px > 0) else cur_px
        if zone_hi > 0:
            ref_hi = max(ref_hi, zone_hi)
        if invalidation_px <= 0 or invalidation_px <= ref_hi:
            invalidation_px = round(ref_hi + safe_pad, sp.digits)
    buffer_px = max(atr * 0.15, 0.0)
    setup = chart_data.get("setup") or None
    if analysis.get("is_proxy"):
        return {"ok": False, "error": "بيانات مشتقة/بديلة للعرض فقط؛ لا يصدر منها الرادار إشارة تنفيذ"}
    strategy = str((setup or {}).get("code") or analysis.get("strategy") or "TRUE_ANALYSIS").upper()
    quality = int(analysis.get("quality") or 75)
    candles = chart_data.get("candles") or []

    plan_levels = _derive_real_trade_plan(
        symbol=symbol,
        row=mrow_d,
        direction=direction,
        entry_px=cur_px,
        invalidation_px=invalidation_px,
        atr=atr,
        setup=setup,
        candles=candles,
        sr=chart_data.get("sr") or None,
        obs=chart_data.get("obs") or None,
        fvgs=chart_data.get("fvgs") or None,
    )
    if not plan_levels:
        return {"mode": "NEUTRAL"}

    now = now_dt or _now_utc()
    now_s = now.isoformat() if now_dt is not None else config.now()
    exp_s = (now + timedelta(hours=exp_hours)).isoformat()

    # v8.5.0 Institutional Safety Shields before considering Instant Execution
    market_open = is_market_open_at(sp.category, now)
    news_blocked, news_ev = news_guard.check_news_block(symbol, now_utc=now)

    # Check if the real chart ALREADY has a confirmed closed-candle trigger RIGHT NOW!
    body_pct = float(conf.get("body_pct") or 0.0)
    already_activated = bool(conf.get("activated")) and body_pct >= 55.0
    closed_check = evaluate_closed_candle(
        candles,
        tf=stab_tf,
        direction=direction,
        level_px=activation_px,
        buffer_px=buffer_px,
        invalidation_px=invalidation_px,
        min_body_pct=55.0,
        now_dt=now,
        entry_mode=entry_mode,
        zone_lo=zone_lo,
        zone_hi=zone_hi,
        atr=atr,
    ) if candles else {"state": "WAITING"}

    instant_ready = (
        market_open
        and (not news_blocked)
        and already_activated
        and closed_check.get("state") == "CONFIRMED"
    )

    # Supersede any old WATCHING monitor for same (uid, symbol)
    with db.tx() as c:
        c.execute(
            "UPDATE analysis_monitors SET status='CANCELLED', updated_at=? "
            "WHERE user_id=? AND UPPER(symbol)=? AND status IN ('WATCHING_STABILITY','WATCHING_CONFIRM')",
            (now_s, uid, symbol),
        )

    if instant_ready:
        trig_kind = str(closed_check.get("trigger_kind") or entry_mode or "BREAKOUT").upper()
        trig_ar = "ارتداد منطقة الطلب/الأوامر (OB/FVG)" if trig_kind == "PULLBACK_ZONE" else "اختراق هيكلي وإغلاق جسم شمعة حقيقي"
        reason = (
            f"تأكيد نموذج على الشارت — بانتظار لمس الدخول بعد الإصدار ({stab_tf}) — {trig_ar} "
            f"({int(closed_check.get('body_pct') or body_pct)}%) بفارق يتجاوز 0.15×ATR دون مطاردة سعرية."
        )
        sig = _create_private_signal(
            uid=uid,
            symbol=symbol,
            tf=stab_tf,
            strategy=strategy,
            direction=direction,
            plan_levels=plan_levels,
            score=quality,
            reason=reason,
            source="TRUE_ANALYSIS_INSTANT",
            data_time=str(analysis.get("price_time") or now_s),
        )
        if not sig:
            return {"ok": False, "error": "تعذر الإصدار: بوابة الحماية أو السعر الحي لم تؤكد صلاحية الخطة"}
        with db.tx() as c:
            cur = c.execute(
                """INSERT INTO analysis_monitors(
                    user_id, symbol, timeframe, strategy, direction,
                    stability_tf, confirm_tf, activation_px, invalidation_px, buffer_px,
                    entry_mode, zone_lo, zone_hi, atr_ref,
                    entry_ref, sl, tp1, tp2, tp3, score, confidence,
                    status, stability_candle_ts, stability_confirmed_at, signal_id,
                    last_checked_at, last_price, note, created_at, expires_at, updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'SIGNAL_ACTIVE',?,?,?,?,?,?,?,?,?)""",
                (
                    uid, symbol, stab_tf, strategy, direction,
                    stab_tf, conf_tf, activation_px, invalidation_px, buffer_px,
                    entry_mode, zone_lo, zone_hi, atr,
                    plan_levels["entry"], plan_levels["sl"], plan_levels["tp1"],
                    plan_levels["tp2"], plan_levels["tp3"], quality, quality,
                    str(closed_check.get("candle_ts") or ""), now_s, int(sig["id"]),
                    now_s, cur_px, reason, now_s, exp_s, now_s,
                ),
            )
            mid = int(cur.lastrowid)
        return {
            "mode": "INSTANT_SIGNAL",
            "signal": sig,
            "monitor_id": mid,
            "stability_tf": stab_tf,
            "confirm_tf": conf_tf,
            "body_pct": int(closed_check.get("body_pct") or body_pct),
            "trigger_kind": trig_kind,
            "tp_grounded": bool(plan_levels.get("tp_grounded")),
            "candles": candles,
        }

    # Path B: Register live 2-stage institutional radar monitoring
    init_note = f"بانتظار إغلاق {stab_tf} + تأكيد {conf_tf}"
    if not market_open:
        init_note = "⏸ السوق العالمي مغلق حالياً — تستأنف المراقبة تلقائياً فور الافتتاح"
    elif news_blocked and news_ev:
        init_note = f"🛡 درع الأخبار القوية مفعّل ({news_ev.get('title') or 'خبر عالي التأثير'}) — بانتظار هدوء السوق"
    elif closed_check.get("state") == "OVEREXTENDED":
        init_note = "🛡 فلتر منع المطاردة — شمعة ممتدة حالياً، بانتظار إعادة اختبار نظيفة"

    with db.tx() as c:
        cur = c.execute(
            """INSERT INTO analysis_monitors(
                user_id, symbol, timeframe, strategy, direction,
                stability_tf, confirm_tf, activation_px, invalidation_px, buffer_px,
                entry_mode, zone_lo, zone_hi, atr_ref,
                entry_ref, sl, tp1, tp2, tp3, score, confidence,
                status, last_checked_at, last_price, note, created_at, expires_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'WATCHING_STABILITY',?,?,?,?,?,?)""",
            (
                uid, symbol, stab_tf, strategy, direction,
                stab_tf, conf_tf, activation_px, invalidation_px, buffer_px,
                entry_mode, zone_lo, zone_hi, atr,
                plan_levels["entry"], plan_levels["sl"], plan_levels["tp1"],
                plan_levels["tp2"], plan_levels["tp3"], quality, quality,
                now_s, cur_px, init_note,
                now_s, exp_s, now_s,
            ),
        )
        mid = int(cur.lastrowid)
        mon = dict(c.execute("SELECT * FROM analysis_monitors WHERE id=?", (mid,)).fetchone())
    return {
        "mode": "MONITORING",
        "monitor": mon,
        "stability_tf": stab_tf,
        "confirm_tf": conf_tf,
        "expires_hours": exp_hours,
        "market_closed": (not market_open),
        "news_blocked": news_ev if news_blocked else None,
        "anti_chase": (closed_check.get("state") == "OVEREXTENDED"),
        "tp_grounded": bool(plan_levels.get("tp_grounded")),
    }


# ---------------------------------------------------------------------------
# Ultra-Luxury Telegram Card Renderers
# ---------------------------------------------------------------------------
def render_continuity_card(cont: dict, live_px: float = 0.0) -> tuple[str, list[list]]:
    """Build the luxury card shown when user requests analysis on an active trade/radar."""
    from fysb.ui import keyboards as kb

    kind = cont["kind"]
    mon = cont["monitor"]
    sym = mon["symbol"]
    with db.conn() as c:
        mrow = c.execute("SELECT * FROM market_catalog WHERE UPPER(symbol)=?", (sym.upper(),)).fetchone()
    fmt = lambda v: instruments.fmt_price(sym, float(v or 0.0), mrow)
    dir_u = str(mon["direction"]).upper()
    dir_ar = "شراء 🟢 BUY" if dir_u == "BUY" else "بيع 🔴 SELL"

    if kind == "ACTIVE_SIGNAL":
        sig = cont["signal"]
        entry = float(sig.get("entry") or 0.0)
        cur = float(live_px or sig.get("live_px") or entry)
        pips = instruments.signed_pips(sym, dir_u, entry, cur, mrow) if (entry > 0 and cur > 0) else 0.0
        st_map = {
            "ACTIVE": "🟡 نشطة — قيد المراقبة",
            "RUNNING": "🟢 نشطة ومستمرة في السوق الآن",
            "TP1_HIT": "🏆 تحقق الهدف الأول TP1 — ومستمرة للهدف الثاني",
            "TP2_HIT": "💎 تحقق الهدف الثاني TP2 — ومستمرة للهدف الثالث",
        }
        st_txt = st_map.get(str(sig.get("status") or "").upper(), str(sig.get("status") or ""))
        pnl_icon = "📈" if pips >= 0 else "📉"
        body = (
            f"👑 <b><u>تحليل وإشارة ForexYemeni ما زالا مستمرّين — {esc(sym)}</u></b>\n"
            f"<blockquote>"
            f"▎💎 <b>الحالة:</b> {st_txt}\n"
            f"▎🧭 <b>الاتجاه:</b> <b>{dir_ar}</b> · الإطار: <code>{esc(sig.get('timeframe') or mon['stability_tf'])}</code>\n"
            f"▎💰 <b>سعر الدخول:</b> <code>{fmt(entry)}</code> · <b>السعر الحي:</b> <code>{fmt(cur)}</code>\n"
            f"▎{pnl_icon} <b>الأداء الجاري:</b> <b>{pips:+.1f} نقطة</b>\n"
            f"▎🛡 <b>وقف الخسارة (SL):</b> <code>{fmt(sig.get('stop', sig.get('sl', 0)))}</code>\n"
            f"▎🎯 <b>الأهداف:</b> TP1 <code>{fmt(sig['tp1'])}</code> · TP2 <code>{fmt(sig['tp2'])}</code> · TP3 <code>{fmt(sig['tp3'])}</code>"
            f"</blockquote>\n"
            f"<i>✨ لحمايتك من التشتّت وتضارب الرؤى: يظل التحليل السابق والإشارة المبنية عليه ساريَين ومُتابعَين لحظة بلحظة حتى ضرب الأهداف أو الوقف.</i>"
        )
        rows = [
            [kb.btn("📊 عرض شارت الصفقة الحي", f"u:sigchart:{sig['id']}", style="success")],
            [kb.btn("👑 لوحة رادار تحليلاتي", "u:true_analysis", style="primary")],
            [kb.btn("👑 تحليل سوق آخر (ForexYemeni الحقيقي)", "u:ta_anl")],
        ]
        return body, rows

    # kind == "WATCHING"
    st = mon["status"]
    stage_txt = (
        f"⏳ <b>المرحلة 1/2:</b> بانتظار إغلاق شمعة <b>{esc(mon['stability_tf'])}</b> بجسم حقيقي (≥ 55%)"
        if st == "WATCHING_STABILITY" else
        f"✅ تم تأكيد إغلاق <b>{esc(mon['stability_tf'])}</b> · ⏳ <b>المرحلة 2/2:</b> بانتظار تأكيد شمعة <b>{esc(mon['confirm_tf'])}</b>"
    )
    body = (
        f"👁‍🗨 <b><u>رادار ForexYemeni يراقب الشارت الآن — {esc(sym)}</u></b>\n"
        f"<blockquote>"
        f"▎{stage_txt}\n"
        f"▎🧭 <b>الاتجاه المرصود:</b> <b>{dir_ar}</b>\n"
        f"▎🎯 <b>مستوى التفعيل الحقيقي:</b> <code>{fmt(mon['activation_px'])}</code>\n"
        f"▎🚫 <b>مستوى الإبطال التلقائي:</b> <code>{fmt(mon['invalidation_px'])}</code>\n"
        f"▎🛡 <b>الوقف المخطط:</b> <code>{fmt(mon['sl'])}</code> · <b>TP1:</b> <code>{fmt(mon['tp1'])}</code> · <b>TP2:</b> <code>{fmt(mon['tp2'])}</code>"
        f"</blockquote>\n"
        f"<i>✨ لا داعي لإعادة التحليل — سأرسل لك الإشارة الحقيقية مرفقة بشارت ForexYemeni تلقائياً فور اكتمال الإغلاق والتأكيد.</i>"
    )
    rows = [
        [kb.btn("🗑 إلغاء هذه المراقبة وطلب تحليل جديد", f"u:tamoncancel:{mon['id']}", style="danger")],
        [kb.btn("👑 لوحة رادار تحليلاتي", "u:true_analysis", style="primary")],
        [kb.btn("👑 تحليل سوق آخر (ForexYemeni الحقيقي)", "u:ta_anl")],
    ]
    return body, rows


def render_private_signal_card(
    sig: dict,
    *,
    instant: bool,
    stab_tf: str,
    conf_tf: str,
    body_pct: float = 0.0,
    trigger_kind: str = "BREAKOUT",
    tp_grounded: bool = False,
    patterns: list[str] | None = None,
) -> str:
    """Ultra-luxury institutional card for a REAL private signal triggered by True Analysis."""
    sym = sig["symbol"]
    with db.conn() as c:
        mrow = c.execute("SELECT * FROM market_catalog WHERE UPPER(symbol)=?", (sym.upper(),)).fetchone()
    fmt = lambda v: instruments.fmt_price(sym, float(v or 0.0), mrow)
    dir_u = str(sig["direction"]).upper()
    dir_badge = "🟢 شراء مؤسسي — BUY" if dir_u == "BUY" else "🔴 بيع مؤسسي — SELL"
    mode_header = (
        "⚡ <b><u>إشارة فورية حقيقية — تنفيذ مباشر من شارت ForexYemeni</u></b>"
        if instant else
        "👑 <b><u>إشارة حقيقية مؤكّدة — رادار تحليل ForexYemeni</u></b>"
    )
    trig_badge = (
        "🏦 <b>نوع الدخول:</b> ارتداد مؤسسي صريح من منطقة الأوامر/الفجوة (OB/FVG) 💎"
        if str(trigger_kind or "").upper() == "PULLBACK_ZONE" else
        "🚀 <b>نوع الدخول:</b> اختراق هيكلي مؤكّد وإغلاق جسم حقيقي"
    )
    proof_line = (
        f"⚡ <b>التحقق الفوري:</b> إغلاق جسم شمعة <b>{esc(stab_tf)}</b> حقيقي الآن ({int(round(body_pct))}%) — التنفيذ مباشر دون انتظار!"
        if instant else
        f"🔐 <b>التحقق المزدوج الحقيقي:</b> تأكّد إغلاق <b>{esc(stab_tf)}</b> بجسم حقيقي + تأكيد <b>{esc(conf_tf)}</b> ({int(round(body_pct))}%) ✅"
    )
    tp_tag = " · <i>أهداف مرتبطة بالسيولة الهيكلية</i>" if tp_grounded else ""
    # v8.29.2 — «مدرسة الشموع»: the confirmation candle's detected Japanese
    # patterns ride the card in Arabic (theme.PATTERN_AR) — never raw codes.
    pats_note = ""
    if patterns:
        from fysb.engines.analysis import patterns_ar as _par
        pats_ar = _par(patterns)
        if pats_ar:
            pats_note = f"▎🕯 أنماط شمعة التأكيد: <b>{esc(pats_ar)}</b>\n"
    return (
        f"{mode_header}\n"
        f"<blockquote>"
        f"▎💎 <b>الأصل:</b> <b>{esc(sym)}</b> · <b>{dir_badge}</b>\n"
        f"▎{trig_badge}\n"
        f"{pats_note}"
        f"▎{proof_line}\n"
        f"▎💰 <b>سعر الدخول الحقيقي:</b> <code>{fmt(sig['entry'])}</code>\n"
        f"▎🛡 <b>وقف الخسارة (SL):</b> <code>{fmt(sig.get('stop', sig.get('sl', 0)))}</code>\n"
        f"▎🎯 <b>الهدف الأول (TP1):</b> <code>{fmt(sig['tp1'])}</code>{tp_tag}\n"
        f"▎🎯 <b>الهدف الثاني (TP2):</b> <code>{fmt(sig['tp2'])}</code>\n"
        f"▎🏆 <b>الهدف الثالث (TP3):</b> <code>{fmt(sig['tp3'])}</code>\n"
        f"▎⚖️ <b>نسبة العائد للمخاطرة:</b> <b>1 : {float(sig.get('rr') or 0):.2f}</b> · جودة: <b>{int(sig.get('score') or 80)}/100</b>"
        f"</blockquote>\n"
        f"<i>🔒 إشارة خاصة بحسابك فقط (غير منشورة في القنوات) · محمية بدرع الأخبار ومنع المطاردة · التتبع الحي مفعل تلقائياً حتى الأهداف.</i>"
    )


def render_monitoring_started_banner(res: dict) -> str:
    mon = res["monitor"]
    sym = mon["symbol"]
    with db.conn() as c:
        mrow = c.execute("SELECT * FROM market_catalog WHERE UPPER(symbol)=?", (sym.upper(),)).fetchone()
    fmt = lambda v: instruments.fmt_price(sym, float(v or 0.0), mrow)
    e_mode = str(mon.get("entry_mode") or "BREAKOUT").upper()
    z_lo = float(mon.get("zone_lo") or 0.0)
    z_hi = float(mon.get("zone_hi") or 0.0)
    if e_mode == "PULLBACK_ZONE" and z_hi > z_lo > 0:
        entry_line = (
            f"▎🏦 <b>وضع الدخول المزدوج:</b> ارتداد منطقة الأوامر/الفجوة "
            f"<code>{fmt(z_lo)} — {fmt(z_hi)}</code> <b>أو</b> اختراق <code>{fmt(mon['activation_px'])}</code>\n"
        )
    else:
        entry_line = (
            f"▎1️⃣ انتظار إغلاق شمعة <b>{esc(mon['stability_tf'])}</b> بجسم حقيقي (≥ 55%) عند <code>{fmt(mon['activation_px'])}</code>\n"
        )
    extra_shield = ""
    if res.get("market_closed"):
        extra_shield = "▎⏸ <b>درع عطلة السوق:</b> السوق العالمي مغلق حالياً — تستأنف المراقبة تلقائياً عند الافتتاح دون أي إشارات وهمية.\n"
    elif res.get("news_blocked"):
        ev_t = esc(str((res["news_blocked"] or {}).get("title") or "خبر اقتصادي عالي التأثير"))
        extra_shield = f"▎🛡 <b>درع الأخبار القوية مفعّل:</b> تم تأجيل التنفيذ الفوري مؤقتاً لحمايتك من تقلب خبر <b>{ev_t}</b>.\n"
    elif res.get("anti_chase"):
        extra_shield = "▎🛡 <b>فلتر منع المطاردة:</b> الشمعة الأخيرة ممتدة حالياً — بانتظار إعادة اختبار نظيفة لدخول احترافي.\n"

    return (
        f"\n\n👁‍🗨 <b><u>بطاقة التحقق الحي — رادار تحليل ForexYemeni الحقيقي</u></b>\n"
        f"<blockquote>"
        f"▎🔍 <b>يعمل الآن على التحقق من الثبات والتأكيد</b> على الشارت الحقيقي — "
        f"لا تخمين ولا شموع نصف مكتملة: <b>إشارات حقيقية وتأكيدات حقيقية فقط</b>.\n"
        f"{entry_line}"
        f"▎2️⃣ <b>التأكيد:</b> إغلاق فعلي لشمعة <b>{esc(mon['confirm_tf'])}</b> ثابتاً في الاتجاه دون كسر الإبطال <code>{fmt(mon['invalidation_px'])}</code>\n"
        f"▎3️⃣ <b>الإصدار:</b> فور اكتمال الشرطين تُرسل لك <b>إشارتك الحقيقية الخاصة + الشارت المحدّث</b> تلقائياً — "
        f"وأي كسر للإبطال يُلغى الرادار فوراً بحماية صادقة.\n"
        f"{extra_shield}"
        f"▎🔐 <b>الدروع النشطة:</b> إيقاف تلقائي بعطلة السوق · درع الأخبار القوية · منع مطاردة الشموع · أهداف مرتبطة بالسيولة.\n"
        f"▎⏳ <b>نافذة المراقبة:</b> تنتهي تلقائياً بعد <b>{res.get('expires_hours', 24)}</b> ساعة إن لم تكتمل الشروط — بصدق، بلا إشارة مُختلقة."
        f"</blockquote>"
    )


# ---------------------------------------------------------------------------
# Background Live Radar Poll Loop (Runs every 60s in background.py)
# ---------------------------------------------------------------------------
async def _deliver_private_signal_with_chart(
    bot,
    uid: int,
    sig: dict,
    *,
    instant: bool,
    stab_tf: str,
    conf_tf: str,
    body_pct: float,
    candles: list[dict] | None = None,
    trigger_kind: str = "BREAKOUT",
    tp_grounded: bool = False,
) -> None:
    from fysb.ui import charts as _charts
    from fysb.ui import keyboards as _kb

    # v8.29.2 — the confirmation candle's Japanese patterns, read honestly off
    # the same closed bars the radar validated (short lists yield nothing).
    _pats: list[str] = []
    try:
        if candles and len(candles) >= 16:
            from fysb.engines.analysis import candle_patterns as _cp
            _pats = _cp(list(candles)[-60:])[:3]
    except Exception:
        _pats = []
    cap = render_private_signal_card(
        sig,
        instant=instant,
        stab_tf=stab_tf,
        conf_tf=conf_tf,
        body_pct=body_pct,
        trigger_kind=trigger_kind,
        tp_grounded=tp_grounded,
        patterns=_pats,
    )
    markup = _kb.InlineKeyboardMarkup([
        [_kb.btn("🧮 حاسبة اللوت", f"u:lotcalc:{sig['id']}", style="primary"),
         _kb.btn("👑 رادار تحليلاتي", "u:true_analysis", style="success")],
    ])
    png = None
    try:
        bars = list(candles or [])
        if not bars:
            with db.conn() as c:
                mrow = c.execute("SELECT provider_symbol FROM market_catalog WHERE UPPER(symbol)=?",
                                 (sig["symbol"].upper(),)).fetchone()
            psym = (mrow["provider_symbol"] if mrow else sig["symbol"])
            iv = _TF_TO_INTERVAL.get(stab_tf, "15min")
            pl = await asyncio.to_thread(market_data.fetch_candles, psym, iv, config.market_api_key(), 90, True)
            bars = list(pl.get("values") or [])
        if bars:
            png = await asyncio.to_thread(_charts.render_signal_chart, sig, bars)
    except Exception:
        log.debug("true_analysis chart render skipped for sig #%s", sig.get("id"))

    try:
        if png and len(cap) <= 1020:
            msg = await bot.send_photo(
                chat_id=uid,
                photo=io.BytesIO(png),
                caption=cap,
                reply_markup=markup,
                parse_mode="HTML",
            )
        else:
            # v8.17.29 — a long card is split LUXURIOUSLY: the chart carries a
            # short PLAIN headline (HTML-stripped — never a broken tag soup),
            # and the full formatted card lands as its own message.
            import re as _re
            import html as _html
            head = _html.unescape(_re.sub(r"<[^>]+>", " ", cap))
            head = " ".join(head.split())[:200].strip()
            if png:
                await bot.send_photo(
                    chat_id=uid, photo=io.BytesIO(png),
                    caption=(head + "…" if len(head) >= 200 else head),
                )
            msg = await bot.send_message(chat_id=uid, text=cap, reply_markup=markup, parse_mode="HTML")
        if msg and getattr(msg, "message_id", None):
            with db.tx() as c:
                c.execute(
                    "UPDATE signal_deliveries SET chat_id=?, message_id=? WHERE signal_id=? AND user_id=?",
                    (str(uid), int(msg.message_id), int(sig["id"]), int(uid)),
                )
    except Exception as exc:
        log.warning("true_analysis deliver failed for uid=%s sig=%s: %s", uid, sig.get("id"), exc)


_RADAR_CAP = 150               # v8.17.29 — was 60 newest-first: subscribers grew,
_RADAR_FETCH_BATCH = 8         # and monitors beyond #60 were NEVER checked again.


async def poll_active_monitors(bot, *, now_dt: datetime | None = None) -> dict:
    """Inspect every active True Analysis monitor against REAL closed candles (v8.5.0).

    100% honest, institutional & deterministic:
      - Market-Hours & Weekend Shield: pauses non-crypto monitors while global
        markets are closed (zero PAXG weekend false signals or invalidations!).
      - Stage 1 (WATCHING_STABILITY): confirms real closed stability candle
        (supports BOTH `PULLBACK_ZONE` OB/FVG rejection AND `BREAKOUT`).
      - Stage 2 (WATCHING_CONFIRM): confirms subsequent real closed confirm candle
        and fires PRIVATE signal + ForexYemeni chart exclusively to owner.
      - Anti-Chase Filter: rejects overextended spike candles (> 1.8x ATR).
      - High-Impact News Guard: holds final signal trigger during NFP/CPI/FOMC window.
      - Cancels immediately on real closed-candle invalidation or expiry.

    v8.17.29 — «الرادار الملكي المتنفس»:
      * FAIR ROTATION: oldest-checked-first over a 150 cap — a monitor can
        never starve behind newer ones again (the LIMIT-60 newest-first trap).
      * BOUNDARY ALIGNMENT: a monitor whose check timeframe has not closed a
        NEW bar since its last check is skipped WITHOUT any network call —
        checks land right after their own candle boundaries (≤60s from close)
        and idle monitors cost zero fetches.
      * PARALLEL PREFETCH: candles for due monitors are fetched in fixed
        batches of 8 (the network is the cost; the DB stays serial).
      * TICK PRICE: the stored display price comes from the live provider
        tick (BiQuote-first) with the candle close as honest fallback.
      * ROYAL CYCLE LIFECYCLE ON CHANNELS: when the monitored radar belongs
        to the owner's self-driving cycle, its milestones (stage confirm,
        real signal + chart, invalidation/expiry) reach the linked channels —
        the analysis, its signals and its tracking, 100%.
    """
    summary = {
        "checked": 0,
        "stage1_confirmed": 0,
        "signals_fired": 0,
        "invalidated": 0,
        "expired": 0,
        "paused_market_closed": 0,
        "paused_news": 0,
        "anti_chase_blocked": 0,
        "not_due": 0,
    }
    _sync_completed_signal_monitors()
    with db.conn() as c:
        mons = [dict(r) for r in c.execute(
            "SELECT * FROM analysis_monitors WHERE status IN ('WATCHING_STABILITY','WATCHING_CONFIRM') "
            "ORDER BY COALESCE(last_checked_at,'') ASC LIMIT ?",
            (_RADAR_CAP,),
        ).fetchall()]
    if not mons:
        return summary

    now = now_dt or _now_utc()
    now_iso = now.isoformat()

    # ---- PHASE 1 — cheap gates + boundary due filter (no network at all) ----
    due: list[dict] = []
    for m in mons:
        summary["checked"] += 1
        mid = int(m["id"])
        uid = int(m["user_id"])
        sym = str(m["symbol"]).upper()

        # Verify user still has access
        if not has_access(uid)["active"]:
            with db.tx() as c:
                c.execute("UPDATE analysis_monitors SET status='CANCELLED', updated_at=? WHERE id=?", (now_iso, mid))
            continue

        # Lookup catalog & instrument spec FIRST for Market-Hours Shield
        with db.conn() as c:
            mrow = c.execute("SELECT * FROM market_catalog WHERE UPPER(symbol)=?", (sym,)).fetchone()
        mrow_d = dict(mrow) if mrow else None
        sp = instruments.spec(sym, mrow_d)

        # 0. Market-Hours & Weekend Shield (v8.5.0)
        # Never invalidate, expire, or fire weekend PAXG drift signals on closed global markets!
        if not is_market_open_at(sp.category, now):
            summary["paused_market_closed"] += 1
            with db.tx() as c:
                c.execute(
                    "UPDATE analysis_monitors SET last_checked_at=?, note=?, updated_at=? WHERE id=?",
                    (now_iso, "⏸ السوق العالمي مغلق حالياً (عطلة نهاية الأسبوع) — تستأنف المراقبة عند الافتتاح", now_iso, mid),
                )
            continue

        # 1. Expiry guard (checked only while market is open)
        exp_dt = _parse_utc(m.get("expires_at") or "")
        if exp_dt is not None and now >= exp_dt:
            with db.tx() as c:
                c.execute("UPDATE analysis_monitors SET status='EXPIRED', updated_at=? WHERE id=?", (now_iso, mid))
            summary["expired"] += 1
            if bot:
                try:
                    await bot.send_message(
                        uid,
                        f"⌛ <b><u>انتهت نافذة مراقبة التحليل — {esc(sym)}</u></b>\n"
                        f"<blockquote>▎لم تكتمل شروط الإغلاق والثبات الحقيقية خلال المدة المحددة — لم يتم إصدار أي إشارة غير مؤكّدة حفاظاً على رأس مالك.</blockquote>",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
            continue

        st = str(m["status"]).upper()
        check_tf = str(m["stability_tf"] if st == "WATCHING_STABILITY" else m["confirm_tf"]).upper()
        iv = _TF_TO_INTERVAL.get(check_tf, "15min")

        # 2. v8.17.29 — BOUNDARY ALIGNMENT (quiet-grid law): while the last
        # pulse ended in a QUIET heartbeat (no paused shields) and the check
        # timeframe's next candle-close boundary has not passed yet, there is
        # provably NO new closed candle to judge — skip early, zero fetches.
        # Any paused state (anti-chase / news) or a passed boundary re-opens
        # full evaluation, so the v842/v850 regression contracts stay intact.
        tf_sec = _TF_SECONDS.get(check_tf, 900)
        last_chk = _parse_utc(m.get("last_checked_at") or "")
        if last_chk is not None:
            nxt_close = datetime.fromtimestamp(
                (int(last_chk.timestamp()) // tf_sec) * tf_sec + tf_sec, tz=timezone.utc)
            if now < nxt_close and not str(m.get("pause_alert_key") or ""):
                summary["not_due"] += 1
                continue

        psym = (mrow_d["provider_symbol"] if mrow_d else sym)
        due.append({"m": m, "mid": mid, "uid": uid, "sym": sym,
                    "mrow_d": mrow_d, "st": st, "check_tf": check_tf, "psym": psym, "iv": iv})

    if not due:
        return summary

    # ---- PHASE 2 — parallel candle prefetch in fixed batches (network = cost) ----
    fetched: dict[int, list[dict]] = {}
    for i in range(0, len(due), _RADAR_FETCH_BATCH):
        batch = due[i:i + _RADAR_FETCH_BATCH]
        try:
            results = await asyncio.gather(*[
                asyncio.to_thread(
                    market_data.fetch_candles, d["psym"], d["iv"], config.market_api_key(), 80, True
                ) for d in batch
            ], return_exceptions=True)
        except Exception:
            continue
        for d, r in zip(batch, results):
            if isinstance(r, BaseException):
                log.debug("true_analysis fetch skipped for %s/%s: %s", d["sym"], d["check_tf"], r)
                continue
            vals = list((r or {}).get("values") or [])
            if vals:
                fetched[int(d["mid"])] = vals

    # ---- PHASE 3 — sequential evaluation (DB writes stay serial & honest) ----
    for d in due:
        m = d["m"]
        mid = d["mid"]
        uid = d["uid"]
        sym = d["sym"]
        mrow_d = d["mrow_d"]
        st = d["st"]
        check_tf = d["check_tf"]
        candles = fetched.get(mid)
        if not candles:
            continue

        fmt = lambda v: instruments.fmt_price(sym, float(v or 0.0), mrow_d)

        # v8.17.29 — the stored display price is the LIVE TICK (owner decree:
        # never the last candle close presented as a price); the close is the
        # honest fallback when no fresh tick exists.
        last_px = 0.0
        try:
            _lq = market_data.execution_quote(d["psym"])
            if _lq.get("ok"):
                last_px = float(_lq.get("price") or 0.0)
        except Exception:
            last_px = 0.0
        if last_px <= 0:
            last_px = float(candles[-1].get("close") or 0.0)

        created_dt = _parse_utc(m.get("created_at") or "")
        min_close_dt = created_dt if st == "WATCHING_STABILITY" else None
        min_open_dt = None
        if st == "WATCHING_CONFIRM":
            stab_open = _parse_utc(m.get("stability_candle_ts") or "")
            if stab_open is not None:
                stab_sec = _TF_SECONDS.get(str(m.get("stability_tf") or "H1").upper(), 3600)
                min_open_dt = stab_open + timedelta(seconds=stab_sec)

        atr_ref = float(m.get("atr_ref") or 0.0)
        if atr_ref <= 0 and float(m.get("buffer_px") or 0.0) > 0:
            atr_ref = float(m["buffer_px"]) / 0.15
        entry_mode = str(m.get("entry_mode") or "BREAKOUT").upper()
        zone_lo = float(m.get("zone_lo") or 0.0)
        zone_hi = float(m.get("zone_hi") or 0.0)

        res = evaluate_closed_candle(
            candles,
            tf=check_tf,
            direction=m["direction"],
            level_px=float(m["activation_px"]),
            buffer_px=(float(m["buffer_px"]) if st == "WATCHING_STABILITY" else 0.0),
            invalidation_px=float(m["invalidation_px"]),
            min_body_pct=(55.0 if st == "WATCHING_STABILITY" else 45.0),
            after_ts=(str(m.get("stability_candle_ts") or "") if st == "WATCHING_CONFIRM" else ""),
            min_close_dt=min_close_dt,
            min_open_dt=min_open_dt,
            now_dt=now,
            entry_mode=entry_mode,
            zone_lo=zone_lo,
            zone_hi=zone_hi,
            atr=atr_ref,
        )

        # v8.17.29 — the royal cycle's channel hooks (lazy import: ta_cycle
        # imports this module at the top — a module-level import would cycle).
        def _is_cycle_monitor() -> bool:
            try:
                from fysb.services import ta_cycle as _tc
                return mid == int(_tc._get("ta_cycle_monitor_id") or 0)
            except Exception:
                return False

        async def _cycle_note(text: str) -> None:
            try:
                from fysb.services import ta_cycle as _tc
                await _tc.cycle_note_to_channels(bot, text)
            except Exception:
                pass

        # Invalidation -> cancel immediately and alert user!
        if res["state"] == "INVALIDATED":
            win_txt = f" ({res.get('window_lbl')})" if res.get("window_lbl") else ""
            with db.tx() as c:
                c.execute(
                    "UPDATE analysis_monitors SET status='INVALIDATED', last_checked_at=?, last_price=?, "
                    "note=?, updated_at=? WHERE id=?",
                    (now_iso, last_px, f"كسر مستوى الإبطال عند {res['close']}{win_txt}", now_iso, mid),
                )
            summary["invalidated"] += 1
            if bot:
                try:
                    await bot.send_message(
                        uid,
                        f"⛔ <b><u>تم إلغاء تحليل {esc(sym)} تلقائياً لحمايتك</u></b>\n"
                        f"<blockquote>"
                        f"▎أغلقت شمعة <b>{esc(check_tf)}</b> حقيقية{esc(win_txt)} عند <code>{fmt(res['close'])}</code> "
                        f"خلف مستوى الإبطال <code>{fmt(m['invalidation_px'])}</code>.\n"
                        f"▎🛡 تم إيقاف الرادار فوراً — لا توجد صفقة صالحة حالياً."
                        f"</blockquote>",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
            if _is_cycle_monitor():
                await _cycle_note(
                    f"⛔ <b>الدورة الذاتية — أُبطلت فكرة {esc(sym)}</b>\n"
                    f"▎أغلقت شمعة {esc(check_tf)} عند <code>{fmt(res['close'])}</code> خلف الإبطال — الرادار توقف بحماية حقيقية.")
            continue

        # Anti-Chase Spike Filter (v8.5.0) -> DO NOT chase blow-off candle!
        if res["state"] == "OVEREXTENDED":
            summary["anti_chase_blocked"] += 1
            alert_key = f"CHASE:{res.get('candle_ts') or ''}"
            win_txt = f" ({res.get('window_lbl')})" if res.get("window_lbl") else ""
            ratio = float(res.get("chase_ratio") or 1.8)
            should_notify = (str(m.get("pause_alert_key") or "") != alert_key)
            with db.tx() as c:
                c.execute(
                    "UPDATE analysis_monitors SET last_checked_at=?, last_price=?, pause_alert_key=?, "
                    "note=?, updated_at=? WHERE id=?",
                    (
                        now_iso, last_px, alert_key,
                        f"🛡 منع المطاردة: شمعة انفجارية ممتدة ({ratio:.1f}×ATR){win_txt} — بانتظار إعادة اختبار",
                        now_iso, mid,
                    ),
                )
            if bot and should_notify:
                try:
                    await bot.send_message(
                        uid,
                        f"🛡 <b><u>فلتر منع مطاردة السعر — {esc(sym)}</u></b>\n"
                        f"<blockquote>"
                        f"▎أغلقت شمعة <b>{esc(check_tf)}</b>{esc(win_txt)} بانفجار سعري ممتد "
                        f"(<b>{ratio:.1f}×ATR</b>) عند <code>{fmt(res['close'])}</code>.\n"
                        f"▎💎 تم <b>حجب الدخول العشوائي عند القمة/القاع</b> لحماية نسبة العائد للمخاطرة — "
                        f"ويستمر الرادار بانتظار إعادة اختبار نظيفة."
                        f"</blockquote>",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
            continue

        # Confirmed!
        if res["state"] == "CONFIRMED":
            same_tf = (str(m["stability_tf"]).upper() == str(m["confirm_tf"]).upper())
            win_txt = f" ({res.get('window_lbl')})" if res.get("window_lbl") else ""
            trig_kind = str(res.get("trigger_kind") or entry_mode or "BREAKOUT").upper()
            trig_ar = "ارتداد منطقة الطلب/الأوامر (OB/FVG)" if trig_kind == "PULLBACK_ZONE" else "اختراق وإغلاق جسم حقيقي"

            if st == "WATCHING_STABILITY" and not same_tf:
                # Advance to Stage 2 (WATCHING_CONFIRM) and send real milestone update!
                with db.tx() as c:
                    c.execute(
                        "UPDATE analysis_monitors SET status='WATCHING_CONFIRM', "
                        "stability_candle_ts=?, stability_confirmed_at=?, last_checked_at=?, "
                        "last_price=?, note=?, updated_at=? WHERE id=?",
                        (
                            res["candle_ts"], now_iso, now_iso, last_px,
                            f"تأكد {trig_ar} على {m['stability_tf']}{win_txt} ({res['body_pct']}%) — بانتظار {m['confirm_tf']}",
                            now_iso, mid,
                        ),
                    )
                summary["stage1_confirmed"] += 1
                if bot:
                    try:
                        await bot.send_message(
                            uid,
                            f"✅ <b><u>تحديث رادار ForexYemeni — {esc(sym)}</u></b>\n"
                            f"<blockquote>"
                            f"▎1️⃣ <b>تم تأكيد إغلاق شمعة {esc(m['stability_tf'])}{esc(win_txt)} بنجاح!</b> ({trig_ar})\n"
                            f"▎📊 إغلاق جسم حقيقي: <b>{res['body_pct']:.0f}%</b> عند <code>{fmt(res['close'])}</code>\n"
                            f"▎2️⃣ ⏳ <b>أراقب الآن إغلاق شمعة {esc(m['confirm_tf'])} التالية</b> لإصدار إشارتك الحقيقية مع الشارت..."
                            f"</blockquote>",
                            parse_mode="HTML",
                        )
                    except Exception:
                        pass
                if _is_cycle_monitor():
                    await _cycle_note(
                        f"✅ <b>الدورة الذاتية — تأكيد المرحلة 1</b>\n"
                        f"▎{esc(sym)}: تأكد إغلاق شمعة {esc(m['stability_tf'])} بجسم <b>{res['body_pct']:.0f}%</b> "
                        f"({trig_ar}) — بانتظار تأكيد {esc(m['confirm_tf'])}.")
                continue

            # High-Impact News Guard (v8.5.0) before firing final live signal!
            news_blocked, news_ev = news_guard.check_news_block(sym, now_utc=now)
            if news_blocked and news_ev:
                summary["paused_news"] += 1
                ev_title = str(news_ev.get("title") or "خبر عالي التأثير")
                ev_dt = str(news_ev.get("dt_utc") or "")
                ev_mins = int(news_ev.get("minutes_delta") or 0)
                alert_key = f"NEWS:{ev_title}:{ev_dt}"
                should_notify = (str(m.get("pause_alert_key") or "") != alert_key)
                with db.tx() as c:
                    c.execute(
                        "UPDATE analysis_monitors SET last_checked_at=?, last_price=?, pause_alert_key=?, "
                        "note=?, updated_at=? WHERE id=?",
                        (
                            now_iso, last_px, alert_key,
                            f"🛡 درع الأخبار القوية مفعّل ({ev_title}) — تأجيل الإطلاق مؤقتاً",
                            now_iso, mid,
                        ),
                    )
                if bot and should_notify:
                    when_txt = (
                        f"بعد <b>{ev_mins}</b> دقيقة" if ev_mins > 0
                        else (f"قبل <b>{abs(ev_mins)}</b> دقيقة" if ev_mins < 0 else "<b>الآن</b>")
                    )
                    try:
                        await bot.send_message(
                            uid,
                            f"🛡 <b><u>درع الأخبار القوية مفعّل — {esc(sym)}</u></b>\n"
                            f"<blockquote>"
                            f"▎تم <b>تأجيل إطلاق إشارة {esc(sym)} مؤقتاً</b> لحمايتك من التقلبات العنيفة والانزلاق السعري!\n"
                            f"▎📰 <b>الخبر المؤثر:</b> 🔴 {esc(ev_title)} ({when_txt})\n"
                            f"▎⏳ سيستأنف الرادار التقييم تلقائياً فور انتهاء نافذة الخبر."
                            f"</blockquote>",
                            parse_mode="HTML",
                        )
                    except Exception:
                        pass
                continue

            # Final Confirmation -> Compute live liquidity-aware levels & FIRE PRIVATE REAL SIGNAL!
            confirmed_entry = float(res["close"])
            atr_est = atr_ref if atr_ref > 0 else (
                abs(float(m["entry_ref"]) - float(m["sl"])) / 1.5 if float(m["sl"]) > 0 else 0.0
            )
            live_plan = _derive_real_trade_plan(
                symbol=sym,
                row=mrow_d,
                direction=m["direction"],
                entry_px=confirmed_entry,
                invalidation_px=float(m["invalidation_px"]),
                atr=atr_est,
                setup={
                    "direction": m["direction"],
                    "stop": float(m["sl"]),
                    "tp1": float(m["tp1"]),
                    "tp2": float(m["tp2"]),
                    "tp3": float(m["tp3"]),
                },
                candles=candles,
            )
            if not live_plan:
                with db.tx() as c:
                    c.execute(
                        "UPDATE analysis_monitors SET status='EXPIRED', note=?, updated_at=? WHERE id=?",
                        ("نسبة العائد/المخاطرة لم تعد صالحة بعد الإغلاق", now_iso, mid),
                    )
                summary["expired"] += 1
                continue

            reason = (
                f"إشارة حقيقية مؤكّدة من رادار ForexYemeni — {trig_ar} "
                f"({m['stability_tf']} + {m['confirm_tf']} بجسم {res['body_pct']:.0f}%)."
            )
            sig = _create_private_signal(
                uid=uid,
                symbol=sym,
                tf=str(m["confirm_tf"]),
                strategy=str(m["strategy"] or "TRUE_ANALYSIS"),
                direction=str(m["direction"]),
                plan_levels=live_plan,
                score=int(m["score"] or 85),
                reason=reason,
                source="TRUE_ANALYSIS_CONFIRMED",
                data_time=res["candle_ts"] or now_iso,
            )
            if not sig:
                with db.tx() as c:
                    c.execute("UPDATE analysis_monitors SET last_checked_at=?, note=?, updated_at=? WHERE id=?",
                              (now_iso, "issuance safety gate rejected", now_iso, mid))
                continue
            with db.tx() as c:
                c.execute(
                    "UPDATE analysis_monitors SET status='SIGNAL_ACTIVE', confirm_candle_ts=?, "
                    "signal_id=?, last_checked_at=?, last_price=?, note=?, updated_at=? WHERE id=?",
                    (res["candle_ts"], int(sig["id"]), now_iso, confirmed_entry, reason, now_iso, mid),
                )
            summary["signals_fired"] += 1
            is_cycle = _is_cycle_monitor()
            if is_cycle:
                # v8.17.29 — the cycle's REAL signal reaches the linked channels:
                # registered in signal_deliveries (user_id<=0) so the tracker's
                # TP1/TP2/TP3/SL alerts mirror to them automatically (tracking
                # 100%), plus the signal card + chart broadcast right now.
                try:
                    from fysb.services import ta_cycle as _tc
                    _tc.register_cycle_channels_for_signal(int(sig["id"]))
                except Exception:
                    pass
            if bot:
                await _deliver_private_signal_with_chart(
                    bot, uid, sig,
                    instant=False,
                    stab_tf=str(m["stability_tf"]),
                    conf_tf=str(m["confirm_tf"]),
                    body_pct=float(res["body_pct"]),
                    candles=candles,
                    trigger_kind=trig_kind,
                    tp_grounded=bool(live_plan.get("tp_grounded")),
                )
                if is_cycle:
                    try:
                        from fysb.services import ta_cycle as _tc
                        await _tc.broadcast_signal_to_channels(bot, sig, candles)
                    except Exception:
                        pass
            continue

        # Still waiting -> update heartbeat quietly
        with db.tx() as c:
            c.execute(
                "UPDATE analysis_monitors SET last_checked_at=?, last_price=?, updated_at=? WHERE id=?",
                (now_iso, last_px, now_iso, mid),
            )

    return summary
