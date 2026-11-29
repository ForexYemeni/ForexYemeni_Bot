"""Full-system button profiler — every surface the owner actually taps.

Simulates the real Supabase round-trip (150 ms per DB connection) because the
bot runs against a remote PostgreSQL, then attributes every millisecond to a
surface. Run:  python tools/profile_all_surfaces.py [--wan 0.150] [--scale]
"""
from __future__ import annotations

import argparse
import os
import statistics
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# --------------------------------------------------------------- instrumentation
class Meter:
    def __init__(self, wan: float):
        self.wan = wan
        self.conns = 0
        self.sql_ms = 0.0
        self._real = None

    def install(self, db):
        self._real = db.conn
        meter = self

        def counted():
            meter.conns += 1
            if meter.wan:
                time.sleep(meter.wan)
            t = time.perf_counter()
            c = meter._real()
            meter.sql_ms += (time.perf_counter() - t) * 1000
            return c

        db.conn = counted

    def reset(self):
        self.conns = 0
        self.sql_ms = 0.0


def profile(meter, label, fn, repeat=5):
    """Median wall time + connection count for one surface."""
    times, conns = [], []
    err = None
    for _ in range(repeat):
        meter.reset()
        t = time.perf_counter()
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - report, never mask
            err = exc
        times.append((time.perf_counter() - t) * 1000)
        conns.append(meter.conns)
    row = {
        "surface": label,
        "ms": statistics.median(times),
        "conns": int(statistics.median(conns)),
        "err": f"{type(err).__name__}: {err}" if err else "",
    }
    flag = "❌" if err else ("🔴" if row["ms"] > 2000 else "🟠" if row["ms"] > 800 else "🟢")
    print(f"  {flag} {label:44s} {row['ms']:9.1f} ms  {row['conns']:4d} اتصال"
          + (f"   {row['err'][:70]}" if err else ""))
    return row


# ---------------------------------------------------------------------- surfaces
def build_surfaces():
    from fysb.services import (affiliates, academy, analytics, digest, gifts,
                               leaderboard, payments, promos, referrals, reports,
                               risk_journal, subscriptions, support, true_analysis,
                               users, ledger, signal_archive)
    from fysb.ui import keyboards as kb
    return locals()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wan", type=float, default=0.150, help="seconds per DB connection")
    ap.add_argument("--scale", action="store_true", help="use the synthetic scale DB")
    ap.add_argument("--repeat", type=int, default=5)
    args = ap.parse_args()

    if args.scale:
        os.environ["DB_PATH"] = "/tmp/scale.db"
    from fysb import config, db
    os.environ.pop("DB_PATH", None) if not args.scale else None
    if args.scale:
        os.environ["DB_PATH"] = "/tmp/scale.db"
        import importlib
        importlib.reload(config)
    db.init_db()

    meter = Meter(args.wan)
    meter.install(db)

    uid = 100005
    rows = []
    print(f"\n{'='*78}\n  مزوّد قاعدة البيانات: {'Supabase (محاكاة)' if args.wan else 'محلي'} "
          f"· {args.wan*1000:.0f} ms/اتصال\n{'='*78}")
    print(f"  {'السطح':44s} {'الزمن':>12s}  {'الاتصالات':>9s}")

    from fysb.services import (affiliates, analytics, leaderboard, payments,
                               promos, referrals, reports, risk_journal,
                               subscriptions, support, true_analysis, users,
                               gifts, academy, signal_archive, ledger)

    surfaces = [
        ("u:home — القائمة الرئيسية", lambda: users.get_user(uid)),
        ("u:profile — ملفي وإحصائياتي", lambda: users.get_user(uid)),
        ("u:referrals — دعوة صديق", lambda: (
            referrals.bot_username(),
            affiliates.unified_invite_link(uid, "ForexYemeni1_BOT"),
            affiliates.affiliate_stats(uid))),
        ("u:affiliate — محفظة العمولات", lambda: affiliates.render_affiliate_dashboard(
            uid, "ForexYemeni1_BOT", affiliates.affiliate_stats(uid), None)),
        ("u:dashboard — لوحة التحكم", lambda: reports.user_dashboard(uid)),
        ("u:plans — الباقات والاشتراك", lambda: subscriptions.list_plans()),
        ("u:payments — مدفوعاتي", lambda: payments.user_payments(uid)),
        ("u:signals — الإشارات المباشرة", lambda: signal_archive.recent_signals(limit=10)),
        ("u:leaderboard — المتصدرون", lambda: leaderboard.top_traders(limit=10)),
        ("u:support — الدعم والمساعدة", lambda: support.settings()),
        ("u:analytics — تحليل الآن", lambda: analytics.get_config()),
        ("u:promos — العروض", lambda: promos.active_promos()),
        ("u:gifts — الهدايا", lambda: gifts.list_gifts()),
        ("u:riskjournal — مجلة المخاطر", lambda: risk_journal.list_entries(uid)),
        ("u:academy — الأكاديمية", lambda: academy.list_courses()),
        ("u:truth — التحليل الصادق", lambda: true_analysis.get_config()),
        ("a:home — لوحة الإدارة", lambda: reports.admin_overview()),
        ("a:affiliates — بطاقة الشركاء", lambda: affiliates.render_admin_affiliates_card()),
        ("a:setup — حالة النظام (صحي)", lambda: db.healthy()),
    ]

    for label, fn in surfaces:
        rows.append(profile(meter, label, fn, repeat=args.repeat))

    ok = [r for r in rows if not r["err"]]
    bad = [r for r in rows if r["err"]]
    print(f"\n{'='*78}")
    print(f"  الأسطح المقاسة: {len(ok)} سليم · {len(bad)} معطّل")
    if ok:
        slow = sorted(ok, key=lambda r: -r["ms"])[:6]
        print("\n  أبطأ ستة أسطح:")
        for r in slow:
            print(f"    {r['ms']:8.1f} ms  {r['conns']:4d} اتصال  {r['surface']}")
        print(f"\n  مجموع الاتصالات لكل دورة تنقّل: {sum(r['conns'] for r in ok)}")
        print(f"  متوسط زمن السطح: {statistics.median([r['ms'] for r in ok]):.1f} ms")
    print("=" * 78 + "\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
