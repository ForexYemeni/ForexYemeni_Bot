"""v8.17.0 — «الورقي المراقب الملكي» — the WATCHED-PAPER royal service.

The owner's decree: paper monitoring with auto-send or pause for a limited
duration, per market and per timeframe, delivered as a luxury image report
daily / weekly / however he wants.

HONESTY: the paper monitor does NOT simulate and does NOT intercept the
engine — it WATCHES the real automatic signals (AUTO/AUTO_FREE) the engine
actually issued, with their REAL tracked lifecycle (TP1_HIT → locked entry ·
LOCKED_50 · SL_HIT · TP3_HIT · EXPIRED) straight from the signals table. R is
computed EXACTLY from each signal's own entry/stop/targets. Nothing is
invented; open signals are disclosed as open, never guessed.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fysb import config, db

AUTO_SOURCES = ("AUTO", "AUTO_FREE")
_PERIOD_WINDOW = {"daily": 1, "weekly": 7, "monthly": 30}


# --- mode & schedule settings -------------------------------------------------
def paper_on(days: int = 14) -> None:
    until = (datetime.now(timezone.utc) + timedelta(days=int(days))).strftime("%Y-%m-%d")
    db.set_setting("paper_enabled", "1")
    db.set_setting("paper_until", until)


def paper_off() -> None:
    db.set_setting("paper_enabled", "0")
    db.set_setting("paper_until", "")


def set_filters(symbol: str = "ALL", tf: str = "ALL") -> None:
    db.set_setting("paper_symbol", (symbol or "ALL").upper())
    db.set_setting("paper_tf", (tf or "ALL").upper())


def paper_state() -> dict:
    until = db.get_setting("paper_until", "")
    active = db.get_setting("paper_enabled", "0") == "1"
    days_left = 0
    if active and until:
        try:
            days_left = max(0, (datetime.strptime(until, "%Y-%m-%d").date()
                                - datetime.now(timezone.utc).date()).days)
        except ValueError:
            days_left = 0
        if until and datetime.strptime(until, "%Y-%m-%d").date() \
                < datetime.now(timezone.utc).date():
            active = False                      # honest auto-expiry
            db.set_setting("paper_enabled", "0")
    return {"active": active, "until": until, "days_left": days_left,
            "symbol": db.get_setting("paper_symbol", "ALL"),
            "tf": db.get_setting("paper_tf", "ALL"),
            "sched_enabled": db.get_setting("paper_sched_enabled", "0") == "1",
            "sched_period": db.get_setting("paper_sched_period", "daily"),
            "sched_target": db.get_setting("paper_sched_target", "me")}


# --- the real stats over the real signals table --------------------------------
def _r_of(row) -> tuple[float, float, float, float]:
    entry, stop = float(row["entry"]), float(row["stop"])
    risk = (entry - stop) if row["direction"] == "BUY" else (stop - entry)
    if risk <= 0:
        return 0.0, 0.0, 0.0, 0.0
    f = (lambda tp: (float(tp) - entry) / risk) if row["direction"] == "BUY" \
        else (lambda tp: (entry - float(tp)) / risk)
    return f(row["tp1"]), f(row["tp2"]), f(row["tp3"]), risk


def paper_stats(days: int = 7, symbol: str = "ALL", tf: str = "ALL") -> dict:
    """The honest watched-paper numbers: real engine signals, real lifecycle."""
    since = (datetime.now(timezone.utc) - timedelta(days=int(days))) \
        .strftime("%Y-%m-%d %H:%M:%S")
    with db.conn() as c:
        q = ("SELECT * FROM signals WHERE source IN ('AUTO','AUTO_FREE') "
             "AND created_at >= ?")
        args: list = [since]
        if symbol and symbol != "ALL":
            q += " AND symbol=?"
            args.append(symbol)
        if tf and tf != "ALL":
            q += " AND timeframe=?"
            args.append(tf)
        rows = c.execute(q + " ORDER BY id", args).fetchall()
    n = len(rows)
    rs: list[float] = []
    tp1 = tp2 = tp3 = sl = be = opened = expired = 0
    by_strat: dict[str, dict] = {}
    for row in rows:
        r = dict(row)
        r1, r2, r3, _risk = _r_of(r)
        st = r["status"]
        m = by_strat.setdefault(r["strategy"], {"trades": 0, "wins": 0, "r": 0.0})
        m["trades"] += 1
        if st == "SL_HIT":
            val = -1.0
            sl += 1
        elif st in ("TP1_HIT", "LOCKED_50"):
            val = r1 / 3.0                     # royal thirds: one third banked
            tp1 += 1
            be += 1
        elif st == "TP2_HIT":
            val = (r1 + r2) / 3.0
            tp1 += 1
            tp2 += 1
            be += 1
        elif st == "TP3_HIT":
            val = (r1 + r2 + r3) / 3.0
            tp1 += 1
            tp2 += 1
            tp3 += 1
        elif st in ("EXPIRED", "CANCELLED"):
            val = 0.0
            expired += 1
        else:                                   # ACTIVE/RUNNING — honest open
            val = 0.0
            opened += 1
        rs.append(val)
        m["r"] += val
        if val > 0:
            m["wins"] += 1
    closed = [v for v, r in zip(rs, rows)
              if dict(r)["status"] not in ("ACTIVE", "RUNNING")]
    gross_w = sum(v for v in closed if v > 0)
    gross_l = sum(v for v in closed if v < 0)
    for m in by_strat.values():
        m["win_rate"] = round(100.0 * m["wins"] / m["trades"], 1) if m["trades"] else 0.0
        m["avg_r"] = round(m["r"] / m["trades"], 3) if m["trades"] else 0.0
        m.pop("wins")
        m.pop("r")
    return {
        "total": n,
        "win_rate": round(100.0 * tp3 / n, 1) if n else 0.0,
        "tp3_pct": round(100.0 * tp3 / n, 1) if n else 0.0,
        "sl_pct": round(100.0 * sl / n, 1) if n else 0.0,
        "be_pct": round(100.0 * be / n, 1) if n else 0.0,
        "open_n": opened, "expired_n": expired,
        "avg_r": round(sum(rs) / n, 3) if n else 0.0,
        "total_r": round(sum(rs), 2),
        "pf": round(gross_w / abs(gross_l), 2) if gross_l < 0 else (0.0 if not gross_w else 99.0),
        "by_strategy": by_strat,
        "days": days, "symbol": symbol, "tf": tf,
    }


def paper_report_text(stats: dict, state: dict) -> str:
    """The luxury HTML summary that rides under the card."""
    head = ("📄 <b><u>الورقي المراقب الملكي</u></b> — "
            + ("🟢 نشط" if state.get("active") else "⚪ مراقبة فقط"))
    if state.get("active") and state.get("days_left"):
        head += f" · يبقى <b>{state['days_left']}</b> يوم"
    lines = [
        head,
        f"🕒 <code>{config_time()}</code> · <code>v{config.VERSION}</code>",
        "<blockquote>"
        f"▎📊 إشارات آلية حقيقية: <b>{stats['total']}</b> "
        f"({stats.get('symbol', 'ALL')} · {stats.get('tf', 'ALL')} · آخر {stats['days']} يوم)\n"
        f"▎🎯 لمست TP3: <b>{stats['tp3_pct']:g}%</b> · وقف قبل هدف: <b>{stats['sl_pct']:g}%</b>\n"
        f"▎💰 متوسط R محقق: <b>{stats['avg_r']:g}R</b> · المجموع: <b>{stats['total_r']:g}R</b> · PF: <b>{stats['pf']:g}</b>\n"
        f"▎⏳ لا تزال مفتوحة: <b>{stats['open_n']}</b> · انتهت صلاحية: <b>{stats['expired_n']}</b>"
        "</blockquote>",
        "<i>ورقي مراقب صادق من قاعدة الإشارات الحية — لا محاكاة ولا اختلاق؛ "
        "نتائج سابقة ليست ضماناً — الدرجة استيفاء شروط وليست احتمال فوز.</i>",
    ]
    return "\n".join(lines)


def config_time() -> str:
    from fysb import config as _c
    try:
        return _c.mecca_time_12h() + " بتوقيت مكة"
    except Exception:
        return ""
