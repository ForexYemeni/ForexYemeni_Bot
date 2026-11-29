"""ForexYemeni — قياس كل زر في البوت عبر الموزّع الحقيقي (لا تقدير).

العبرة على PostgreSQL ليست عدد الاتصالات فقط: **كل استعلام هو رحلة شبكة كاملة**
(150ms على Supabase). لذلك يقيس هذا الملف الرحلات (statements) لا الاتصالات.

    python tools/profile_buttons.py                 # محلي بلا تأخير
    python tools/profile_buttons.py --wan 0.150     # محاكاة Supabase
    python tools/profile_buttons.py --json out.json
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
import asyncio

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from tests import helpers as H  # noqa: E402,F401  (isolates DB + .env first)
from tests.helpers import (FakeUser, MockBot, MockContext, MockMessage,  # noqa: E402
                           MockQuery)

from fysb import config, db  # noqa: E402
from fysb.handlers import dispatcher  # noqa: E402
from fysb.services import users as users_service  # noqa: E402

# ------------------------------------------------------- round-trip instrument
COUNTED = {"stmts": 0, "conns": 0}


def install_meter(wan: float):
    """Count every SQL statement via SQLite's native trace hook — zero wrapping,
    so the real code path is untouched. On PostgreSQL each statement is one
    network round trip, so `stmts` IS the user-visible latency driver."""
    real = db.conn

    def counted():
        COUNTED["conns"] += 1
        c = real()
        try:
            c.set_trace_callback(_on_stmt if not wan else _on_stmt_slow)
        except Exception:
            pass
        return c

    def _on_stmt(_sql):
        COUNTED["stmts"] += 1

    def _on_stmt_slow(_sql):
        COUNTED["stmts"] += 1
        time.sleep(wan)

    import importlib
    for mod_name in ("fysb.services.users", "fysb.services.subscriptions",
                     "fysb.services.affiliates", "fysb.handlers.user_pages",
                     "fysb.handlers.common", "fysb.services.reports",
                     "fysb.services.payments", "fysb.services.users"):
        try:
            mod = importlib.import_module(mod_name)
            if hasattr(mod, "db"):
                mod.db.conn = counted
        except Exception:
            pass
    db.conn = counted
    return real


# --------------------------------------------------------------------- seeding
def seed_world(admin: int, *uids: int) -> None:
    db.init_db()
    for uid in (admin, *uids):
        try:
            users_service.ensure_user(FakeUser(uid))
        except Exception:
            pass
    import datetime as _dt
    now = _dt.datetime.now(_dt.timezone.utc).isoformat()
    with db.conn() as c:
        ids = []
        for i in range(40):
            c.execute(
                "INSERT OR IGNORE INTO signals(symbol, direction, timeframe, entry, stop,"
                " tp1, tp2, tp3, rr, score, reason, source, status, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("XAUUSD" if i % 2 else "EURUSD", "BUY" if i % 3 else "SELL", "M15",
                 2400.0 + i, 2390.0 + i, 2415.0 + i, 2425.0 + i, 2440.0 + i,
                 2.5, 84, "seed", "AUTO", "ACTIVE", now))
            ids.append(c.execute("SELECT last_insert_rowid()").fetchone()[0])
        for uid in uids:
            for sid in ids[:25]:
                c.execute("INSERT OR IGNORE INTO signal_deliveries"
                          "(signal_id, user_id, delivered_at) VALUES(?,?,?)",
                          (sid, uid, now))


# --------------------------------------------------------------------- surfaces
BUTTONS = [
    ("u:home", "🏠 القائمة الرئيسية"),
    ("u:profile", "👤 ملفي وإحصائياتي"),
    ("u:dashboard", "📊 لوحة التحكم"),
    ("u:signals", "📡 الإشارات المباشرة"),
    ("u:plans", "💎 الباقات والاشتراك"),
    ("u:payments", "🧾 مدفوعاتي"),
    ("u:referrals", "🤝 دعوة صديق"),
    ("u:affiliate", "💸 محفظة العمولات"),
    ("u:preferences", "🌐 أسواقي وتخصيصي"),
    ("u:support", "🎧 الدعم والمساعدة"),
    ("u:signow", "⚡ إشارة الآن (مرحلة 1)"),
    ("u:analytics", "🔬 تحليل الآن"),
    ("u:demo", "🧪 التداول التجريبي"),
    ("u:leaderboard", "🏆 المتصدرون"),
    ("a:home", "🛠 لوحة الإدارة"),
]


def fire(data: str, uid: int, bot: MockBot):
    q = MockQuery(data, uid)
    q.message = MockMessage()
    ctx = MockContext(bot)
    upd = type("Update", (), {})()
    upd.callback_query = q
    upd.update_id = None
    asyncio.run(dispatcher.buttons(upd, ctx))
    return q


def measure(data: str, uid: int, bot, repeat: int) -> dict:
    times, stmts, conns, err = [], [], [], ""
    for _ in range(repeat):
        COUNTED.update(stmts=0, conns=0)
        t = time.perf_counter()
        try:
            fire(data, uid, bot)
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
        times.append((time.perf_counter() - t) * 1000)
        stmts.append(COUNTED["stmts"])
        conns.append(COUNTED["conns"])
    return {"data": data, "ms": round(statistics.median(times), 1),
            "stmts": int(statistics.median(stmts)),
            "conns": int(statistics.median(conns)), "err": err}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wan", type=float, default=0.0)
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--json")
    args = ap.parse_args()

    admin = config.ADMIN_ID
    uids = (555300, 555301, 555302)
    seed_world(admin, *uids)

    install_meter(args.wan)
    bot = MockBot()

    print(f"\n{'='*80}")
    print(f"  {'الزر':34s} {'الزمن':>9s} {'رحلات':>7s} {'اتصالات':>8s}")
    print("─" * 80)
    rows = []
    for data, label in BUTTONS:
        uid = admin if data.startswith("a:") else uids[0]
        r = measure(data, uid, bot, args.repeat)
        rows.append({**r, "label": label})
        icon = "❌" if r["err"] else ("🔴" if r["stmts"] > 12 else "🟠" if r["stmts"] > 6 else "🟢")
        print(f"  {icon} {label:32s} {r['ms']:8.0f}ms {r['stmts']:6d} {r['conns']:7d}"
              + (f"  {r['err'][:40]}" if r["err"] else ""))
    print("=" * 80)

    ok = [r for r in rows if not r["err"]]
    bad = [r for r in rows if r["err"]]
    print(f"  سليم: {len(ok)} · معطّل: {len(bad)}")
    if ok:
        print(f"  مجموع الرحلات: {sum(r['stmts'] for r in ok)}"
              f"  ·  متوسط الزمن: {statistics.median([r['ms'] for r in ok]):.0f} ms")
        print("\n  أثقل خمسة (بعدد الرحلات):")
        for r in sorted(ok, key=lambda x: -x["stmts"])[:5]:
            print(f"    {r['stmts']:3d} رحلة · {r['ms']:7.0f} ms · {r['label']}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=2)
        print(f"\n  saved → {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
