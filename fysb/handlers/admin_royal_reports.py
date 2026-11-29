"""v8.17.0 — «التقارير الملكية» — the Royal Reports admin UI: the REAL
backtest and the WATCHED-PAPER monitor.

Owner's decree implemented here: run a real backtest per strategy/timeframe/
tool for any market → an ultra-luxury PNG card + honest summary, shareable to
the owner, the channels, or everyone, schedulable daily/weekly/monthly; plus
the watched-paper monitor (fixed-duration window, market/timeframe filters,
auto-send reports) — all through the existing verified delivery primitives,
never reimplementing the engine, never fabricating a number.
"""
from __future__ import annotations

import asyncio
import io

from fysb import afn, config, db
from fysb.handlers.common import render
from fysb.services import audit as audit_log
from fysb.theme import esc
from fysb.engines.strategies import REGISTRY
from fysb.ui import keyboards as kb
from fysb.ui import report_cards

# v8.17.4 — EVERY implemented strategy is selectable (the owner's decree:
# «لايوجد الاستراتيجيات كاملة» — dead forever): ALL + all 18 REGISTRY engines.
BT_CODES = ("ALL",) + tuple(c for c in REGISTRY if hasattr(REGISTRY[c], "evaluate"))
BT_TFS = ("M15", "H1", "H4", "D1")
BT_DAYS = (30, 90, 180, 365)
BT_MARKET_CATS = (("metal", "🥇 المعادن", "معادن"), ("forex", "💱 الفوركس", "فوركس"),
                  ("crypto", "🪙 العملات الرقمية", "عملات رقمية"), ("stock", "📈 الأسهم", "أسهم"),
                  ("index", "🏦 المؤشرات", "مؤشرات"), ("commodity", "🛢️ السلع والطاقة", "سلع وطاقة"))
BT_SYM_PAGE = 12                 # markets per page in the category browser
PERIODS = ("off", "daily", "weekly", "monthly")
PERIOD_AR = {"off": "إيقاف", "daily": "يومي", "weekly": "أسبوعي", "monthly": "شهري"}
TARGETS = ("me", "ch", "all")
TARGET_AR = {"me": "لي", "ch": "القنوات", "all": "الكل (بث)"}
PAPER_DURATIONS = (7, 14, 30, 90)


def _catalog_categories() -> list[tuple[str, str, int]]:
    """(cat, arabic label, count) for every populated catalog category —
    ALL markets the admin seeded, not just the enabled ones."""
    counts: dict[str, int] = {}
    try:
        with db.conn() as c:
            for r in c.execute("SELECT category, COUNT(*) n FROM market_catalog "
                               "GROUP BY category"):
                counts[str(r["category"] or "other")] = int(r["n"] or 0)
    except Exception:
        counts = {}
    out = []
    for cat, _btn, ar in BT_MARKET_CATS:
        if counts.get(cat):
            out.append((cat, ar, counts[cat]))
    return out


def _catalog_markets(cat: str, page: int) -> tuple[list[dict], int]:
    """All markets of one category (paged, newest symbol order) — (rows, pages).
    The FULL catalog is browsable: the v8.17.3-era LIMIT 8 that hid metals,
    stocks, crypto… from the royal backtest is dead forever."""
    try:
        with db.conn() as c:
            rows = [dict(r) for r in c.execute(
                "SELECT symbol, title, enabled FROM market_catalog WHERE category=? "
                "ORDER BY symbol", (cat,))]
    except Exception:
        rows = []
    pages = max(1, (len(rows) + BT_SYM_PAGE - 1) // BT_SYM_PAGE)
    page = max(0, min(int(page), pages - 1))
    return rows[page * BT_SYM_PAGE:(page + 1) * BT_SYM_PAGE], pages


def _bt_selection(context) -> dict:
    sel = context.user_data.setdefault(
        "bt_sel", {"sym": "XAUUSD", "tf": "H1", "code": "ALL", "days": 90,
                   "cat": "metal", "page": 0})
    return sel


def _catalog_symbols_top(limit: int = 3) -> list[str]:
    """The top catalog symbols for compact filter rows (metals first, then the
    seeded order) — drawn from the FULL catalog, never enabled-only."""
    try:
        with db.conn() as c:
            rows = [r["symbol"] for r in c.execute(
                "SELECT symbol FROM market_catalog ORDER BY "
                "CASE WHEN category='metal' THEN 0 WHEN category='forex' THEN 1 "
                "WHEN category='crypto' THEN 2 WHEN category='stock' THEN 3 "
                "WHEN category='index' THEN 4 ELSE 5 END, symbol")]
        return rows[:limit]
    except Exception:
        return ["XAUUSD"]


# --- backtest page ------------------------------------------------------------
async def admin_backtest(q, uid, context, bot) -> None:
    sel = _bt_selection(context)
    cats = _catalog_categories()
    n_markets = sum(n for _c, _ar, n in cats)
    last = " — لم يُشغَّل بعد في هذه الجلسة"
    text = (
        "🧪 <b><u>الباك-تست الملكي الحقيقي</u></b>\n"
        f"🕒 <code>{config.mecca_time_12h()}</code> · <code>v{config.VERSION}</code>\n"
        "<blockquote>"
        "▎ replay حقيقي: شموع تاريخية حقيقية، مغلقة فقط، بلا أي نظرة مستقبلية\n"
        "▎ الاستراتيجية الحية نفسها (دخول المنطقة البنيوية + الوقف خلف الإلغاء)\n"
        "▎ غموض الشمعة يُحسم لصالح الوقف (أسوأ حالة) — لا اختلاق رسوم ولا أرقام\n"
        f"▎ الأسواق كلها <b>{n_markets} سوقاً</b>: معادن · فوركس · عملات رقمية · أسهم · مؤشرات · سلع — والاستراتيجيات <b>{len(BT_CODES) - 1} منفذة</b> كلها قابلة للاختيار\n"
        "▎ الاختيار الحالي: <b>" + esc(sel["sym"]) + " · " + esc(sel["tf"]) +
        " · " + ("كل الاستراتيجيات" if sel["code"] == "ALL" else esc(sel["code"])) +
        " · " + str(sel["days"]) + " يوم</b>" + last +
        "\n▎⏳ التشغيل بعمل منفصل فوري — النتيجة تصل هنا عند الجاهزية"
        "</blockquote>"
    )
    rows_kb = [[kb.btn("📂 تغيير السوق — كل الأسواق والفئات",
                       f"a:rbtcat:{sel.get('cat') or 'metal'}", style="primary")]]
    rows_kb.append([kb.btn(("🔵 " if sel["tf"] == t else "") + t, f"a:rbttf:{t}",
                           style="primary" if sel["tf"] == t else "") for t in BT_TFS])
    for i in range(0, len(BT_CODES), 2):
        rows_kb.append([kb.btn(("🔵 " if sel["code"] == c else "") +
                               ("🌐 كل الاستراتيجيات" if c == "ALL" else c),
                               f"a:rbtcode:{c}", style="primary" if sel["code"] == c else "")
                        for c in BT_CODES[i:i + 2]])
    rows_kb.append([kb.btn(("🔵 " if sel["days"] == d else "") + f"{d} يوم",
                           f"a:rbtdays:{d}", style="primary" if sel["days"] == d else "")
                    for d in BT_DAYS])
    rows_kb.append([kb.btn("▶️ شغّل الباك-تست الآن", f"a:rbtrun:{sel['sym']}:{sel['tf']}:{sel['code']}:{sel['days']}",
                           style="success")])
    rows_kb.append([kb.btn("⏰ جدولة الإرسال التلقائي", "a:rbtsched", style="primary"),
                    kb.btn("📄 الورقي المراقب", "a:paper", style="primary")])
    await render(q, text, kb.admin_nav(rows_kb), bot)


# --- the full market browser (every catalog category, paged) -------------------
async def admin_bt_markets(q, uid, context, bot, cat: str | None = None,
                           page: int = 0) -> None:
    sel = _bt_selection(context)
    cats = _catalog_categories()
    if not cats:
        await render(q, "📂 لا أسواق في الكتالوج بعد — أضف الأسواق من قسم الأسواق أولاً.",
                     kb.admin_nav([[kb.btn("↩️ صفحة الباك-تست", "a:rbt", style="success")]]), bot)
        return
    if cat:
        sel["cat"], sel["page"] = cat, int(page)
    cat = sel["cat"] if any(c == sel["cat"] for c, _a, _n in cats) else cats[0][0]
    rows, pages = _catalog_markets(cat, sel.get("page") or 0)
    cat_ar = next((ar for c, _b, ar in BT_MARKET_CATS if c == cat), cat)
    total = sum(n for _c, _a, n in cats)
    counts = {c: n for c, _a, n in cats}
    text = (
        "📂 <b><u>أسواق الباك-تست الملكي — الكتالوج الكامل</u></b>\n"
        f"🕒 <code>{config.mecca_time_12h()}</code> · <code>v{config.VERSION}</code>\n"
        "<blockquote>"
        f"▎ كل الأسواق المزروعة متاحة للحساب: <b>{total} سوقاً في 6 فئات</b>\n"
        f"▎ الفئة الحالية: <b>{esc(cat_ar)}</b> ({len(rows)} معروضة من "
        f"{counts.get(cat, 0)}) — "
        f"الصفحة {(sel.get('page') or 0) + 1}/{pages}\n"
        "▎ المختار حالياً: <b>" + esc(sel["sym"]) + "</b>"
        "</blockquote>"
    )
    rows_kb = []
    cat_row = []
    for c, btn, _ar in BT_MARKET_CATS:
        n = next((nn for cc, _a, nn in cats if cc == c), 0)
        if n:
            cat_row.append(kb.btn(("🔵 " if c == cat else "") + f"{btn.split(' ', 1)[1]} {n}",
                                  f"a:rbtcat:{c}", style="primary" if c == cat else ""))
    for i in range(0, len(cat_row), 3):
        rows_kb.append(cat_row[i:i + 3])
    for i in range(0, len(rows), 3):
        rows_kb.append([kb.btn(("🔵 " if r["symbol"] == sel["sym"] else "") +
                               r["symbol"] + (" ✓" if r["enabled"] else ""),
                               f"a:rbtsym:{r['symbol']}",
                               style="primary" if r["symbol"] == sel["sym"] else "")
                        for r in rows[i:i + 3]])
    if pages > 1:
        p = sel.get("page") or 0
        rows_kb.append([kb.btn("◀️ السابق", f"a:rbtcat:{cat}:{max(0, p - 1)}",
                               style="" if p == 0 else "primary"),
                        kb.btn(f"📄 {p + 1}/{pages}", "a:rbtcat", style=""),
                        kb.btn("التالي ▶️", f"a:rbtcat:{cat}:{min(pages - 1, p + 1)}",
                               style="" if p >= pages - 1 else "primary")])
    rows_kb.append([kb.btn("↩️ صفحة الباك-تست", "a:rbt", style="success")])
    await render(q, text, kb.admin_nav(rows_kb), bot)


async def _bt_select(q, uid, context, bot, key: str, val: str) -> None:
    sel = _bt_selection(context)
    if key == "sym":
        sel["sym"] = val
    elif key == "tf":
        sel["tf"] = val
    elif key == "code":
        sel["code"] = val
    elif key == "days":
        sel["days"] = int(val)
    await afn.run(audit_log.log, uid, f"bt_select:{key}:{val}")
    await admin_backtest(q, uid, context, bot)


# --- the run -------------------------------------------------------------------
async def _run_suite(sym: str, tf: str, code: str, days: int) -> dict:
    """v8.17.3 — the suite runs in the ISOLATED worker process (zero impact on
    the bot's loop/latency) under the single-flight royal slot."""
    from fysb.services import backtest
    if not await afn.run(backtest.try_acquire_slot):
        raise RuntimeError("يوجد حساب باك-تست جارٍ الآن — انتظر رسالة نتيجته ثم أعد المحاولة.")
    try:
        return await afn.run(backtest.run_backtest_suite_offloaded,
                             sym, tf, int(days), code)
    finally:
        await afn.run(backtest.release_slot)


def _suite_text(suite: dict) -> str:
    agg = suite["aggregate"]
    p = suite["params"]
    code_ar = "كل الاستراتيجيات" if p["code"] == "ALL" else p["code"]
    lines = [
        "🧪 <b><u>الباك-تست الملكي الحقيقي</u></b> — انتهى",
        f"🕒 <code>{config.mecca_time_12h()}</code> · <code>v{config.VERSION}</code>",
        "<blockquote>"
        f"▎📂 {esc(p['symbol'])} · {esc(p['tf'])} · {esc(code_ar)} · آخر {p['days']} يوم · {p['bars']} شمعة حقيقية\n"
        f"▎📊 صفقات مُحاكاة: <b>{agg['trades']}</b> · لمست هدفاً: <b>{agg['win_rate']:g}%</b>\n"
        f"▎ ladder: TP1 <b>{agg['tp1_pct']:g}%</b> · TP2 <b>{agg['tp2_pct']:g}%</b> · TP3 <b>{agg['tp3_pct']:g}%</b> · وقف أولاً <b>{agg['sl_pct']:g}%</b>\n"
        f"▎💰 متوسط <b>{agg['avg_r']:g}R</b> · مجموع <b>{agg['total_r']:g}R</b> · PF <b>{agg['pf']:g}</b> · MAE متوسط <b>{agg['avg_mae_r']:g}R</b>\n"
        f"▎📉 أقصى خسائر متتالية: <b>{agg['max_consec_losses']}</b> · BUY {agg['by_direction']['BUY']['avg_r']:g}R / SELL {agg['by_direction']['SELL']['avg_r']:g}R"
        "</blockquote>",
        "<i>نتائج تاريخية ليست ضماناً للمستقبل — الدرجة استيفاء شروط وليست احتمال فوز ولا ضمان ربح.</i>",
    ]
    return "\n".join(lines)


async def admin_bt_run(q, uid, context, bot, sym, tf, code, days) -> None:
    """v8.17.1 — INSTANT luxury ack + DETACHED royal job (the radical valve fix):
    the heavy fetch/replay NEVER blocks the button route (the royal valve kills
    20s-stuck routes) — the owner gets a luxury waiting page in <100ms and the
    finished card is DELIVERED to his chat the moment it is ready. Honesty is
    untouched: failures arrive as honest messages, never fabricated."""
    from fysb.services import backtest as _bt
    if not await afn.run(_bt.try_acquire_slot):
        await render(q,
                     "⏳ <b><u>يوجد حساب باك-تست جارٍ الآن</u></b>\n"
                     f"🕒 <code>{config.mecca_time_12h()}</code> · <code>v{config.VERSION}</code>\n"
                     "<blockquote>▎عامل واحد ملكي في وقت واحد — حماية لسرعة البوت\n"
                     "▎📬 انتظر رسالة نتيجة الحساب الحالي ثم أعد الضغط</blockquote>",
                     kb.admin_nav([[kb.btn("📄 الورقي المراقب", "a:paper", style="primary"),
                                    kb.btn("↩️ تغيير الإعدادات", "a:rbt", style="success")]]), bot)
        return
    await afn.run(_bt.release_slot)
    await afn.run(audit_log.log, uid, f"rbtrun:{sym}:{tf}:{code}:{days}:queued")
    await render(q, _waiting_text(sym, tf, code, days), kb.admin_nav([
        [kb.btn("📄 الورقي المراقب", "a:paper", style="primary"),
         kb.btn("↩️ تغيير الإعدادات", "a:rbt", style="success")],
    ]), bot)
    _spawn_bt_job(bot, getattr(context, "user_data", None), sym, tf, code, int(days))


def _waiting_text(sym, tf, code, days) -> str:
    code_ar = "كل الاستراتيجيات" if code == "ALL" else esc(code)
    return (
        "⏳ <b><u>الباك-تست الملكي الحقيقي — جارٍ التنفيذ</u></b>\n"
        f"🕒 <code>{config.mecca_time_12h()}</code> · <code>v{config.VERSION}</code>\n"
        "<blockquote>"
        f"▎📂 {esc(sym)} · {esc(tf)} · {esc(code_ar)} · آخر {days} يوم\n"
        "▎🧠 الاستراتيجية الحية نفسها · شموع حقيقية مغلقة فقط · أسوأ حالة للشمعة\n"
        "▎⏱ ثوانٍ عادةً؛ حتى دقائق قليلة على أكبر النوافذ (كل الاستراتيجيات) — الضغطة لم تعد عالقة أبداً\n"
        "▎📬 <b>ستصل البطاقة الفاخرة هنا فور اكتمال الحساب</b> مع أزرار المشاركة"
        "</blockquote>"
    )


def _share_kb(sym, tf, code, days):
    return kb.admin_nav([
        [kb.btn("📡 إرسال البطاقة للقنوات", f"a:rbtshare:ch:{sym}:{tf}:{code}:{days}", style="primary"),
         kb.btn("📢 بثها للكل", f"a:rbtshare:all:{sym}:{tf}:{code}:{days}", style="danger")],
        [kb.btn("🔁 تغيير الإعدادات", "a:rbt", style="success")],
    ])


def _spawn_bt_job(bot, user_data, sym, tf, code, days, deliver_to: str = "me"):
    import asyncio as _aio
    return _aio.get_running_loop().create_task(
        _bt_job(bot, user_data, sym, tf, code, int(days), deliver_to))


async def _bt_job(bot, user_data, sym, tf, code, days, deliver_to: str = "me") -> None:
    """The detached royal runner: fetch + replay + luxury card + DELIVERY.
    Lives outside the button route so no valve can ever kill it."""
    try:
        suite = await _run_suite(sym, tf, code, int(days))
        png = await afn.run(report_cards.render_backtest_card, suite["params"], suite)
        text = _suite_text(suite)
        await afn.run(db.set_setting, "bt_last_sym", sym)
        await afn.run(db.set_setting, "bt_last_tf", tf)
        await afn.run(db.set_setting, "bt_last_code", code)
        await afn.run(db.set_setting, "bt_last_days", str(days))
        if user_data is not None:
            user_data["bt_last"] = {"params": suite["params"], "png": png, "text": text}
        cap = (f"🧪 الباك-تست الملكي الحقيقي — {esc(sym)} · {esc(tf)}")[:1024]
        if deliver_to == "me":
            if png:
                from fysb.handlers import admin_reports_ui
                await admin_reports_ui.await_bot_photo(bot, config.ADMIN_ID, png, caption=cap)
            await bot.send_message(
                config.ADMIN_ID,
                text + "\n\n✅ <b>اكتمل الباك-تست — شاركه أو غيّر الإعدادات:</b>",
                reply_markup=_share_kb(sym, tf, code, days),
                parse_mode="HTML", disable_web_page_preview=True)
        else:
            sent, failed = (0, 0)
            if png:
                sent, failed = await _deliver_png(bot, png, cap, deliver_to)
            await bot.send_message(
                config.ADMIN_ID,
                text + f"\n\n📤 <b>تم الإرسال ({deliver_to}):</b> وصل <b>{sent}</b> · فشل <b>{failed}</b>",
                parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:
        try:
            await bot.send_message(
                config.ADMIN_ID,
                "🧪 <b>الباك-تست الملكي</b>\n"
                f"⛔ فشل صادق بلا أي اختلاق: <code>{esc(str(e)[:300])}</code>\n"
                "<i>جرّب سوقاً/فريماً آخراً أو أعد المحاولة — المحرك لا يختلق بيانات أبداً.</i>",
                parse_mode="HTML", disable_web_page_preview=True)
        except Exception:
            pass


async def _deliver_png(bot, png: bytes, cap: str, what: str) -> tuple[int, int]:
    """One delivery truth for the PNG card: me / enabled channels / broadcast-all."""
    if what == "me":
        from fysb.handlers import admin_reports_ui
        await admin_reports_ui.await_bot_photo(bot, config.ADMIN_ID, png, caption=cap)
        return 1, 0
    if what == "ch":
        from fysb.handlers.admin_trading import _active_channel_chat_ids
        targets = await afn.run(_active_channel_chat_ids)
        return await _send_png_targets(bot, png, cap, targets)
    from fysb.services import broadcast
    targets = await afn.run(broadcast.audience_ids, "all", "")
    return await _send_png_targets(bot, png, cap, targets)


# --- sharing --------------------------------------------------------------------
async def _send_png_targets(bot, png: bytes, caption: str, targets: list) -> tuple[int, int]:
    sent = failed = 0
    for t in targets:
        try:
            await bot.send_photo(t, io.BytesIO(png), caption=caption[:1024], parse_mode="HTML")
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.05)
    return sent, failed


async def admin_bt_share(q, uid, context, bot, what: str, sym, tf, code, days) -> None:
    """v8.17.1 — cache-first share (instant when the card is built), and when
    the cache is missing: the same instant-ack + detached-job royal path —
    the share press NEVER blocks on a rebuild either."""
    last = getattr(context, "user_data", {}).get("bt_last")
    if last and last.get("png") and last["params"].get("symbol") == sym:
        png, text = last["png"], last["text"]
        cap = f"🧪 الباك-تست الملكي — {sym} · {tf}"[:1024]
        sent, failed = await _deliver_png(bot, png, cap, what)
        await afn.run(audit_log.log, uid, f"rbtshare:{what}:{sym}:{tf}:{code}:{days}:{sent}/{failed}")
        await render(q, text + f"\n\n📤 <b>تم الإرسال ({what}):</b> وصل <b>{sent}</b> · فشل <b>{failed}</b>",
                     kb.admin_nav(), bot)
        return
    await afn.run(audit_log.log, uid, f"rbtshare:{what}:{sym}:{tf}:{code}:{days}:queued")
    await render(q, _waiting_text(sym, tf, code, days)
                 + "\n▎📤 <b>وسيُرسَل تلقائياً إلى: "
                 + {"me": "لك", "ch": "القنوات المفعّلة", "all": "بث الكل"}.get(what, what)
                 + " فور الجاهزية</b>",
                 kb.admin_nav(), bot)
    _spawn_bt_job(bot, getattr(context, "user_data", None), sym, tf, code, int(days),
                  deliver_to=what)


# --- backtest schedule -----------------------------------------------------------
async def admin_bt_sched(q, uid, context, bot) -> None:
    en = await afn.run(db.get_setting, "bt_sched_enabled", "0") == "1"
    per = await afn.run(db.get_setting, "bt_sched_period", "daily")
    tgt = await afn.run(db.get_setting, "bt_sched_target", "me")
    days = await afn.run(db.get_setting, "bt_sched_days", "90")
    sym = await afn.run(db.get_setting, "bt_last_sym", "XAUUSD")
    tf = await afn.run(db.get_setting, "bt_last_tf", "H1")
    code = await afn.run(db.get_setting, "bt_last_code", "ALL")
    text = (
        "⏰ <b><u>جدولة الباك-تست الملكي</u></b>\n"
        f"🕒 <code>{config.mecca_time_12h()}</code> · <code>v{config.VERSION}</code>\n"
        "<blockquote>"
        f"▎الحالة: <b>{'🟢 تعمل تلقائياً' if en else '⚪ متوقفة'}</b> · الدورية: <b>{PERIOD_AR.get(per, per)}</b>\n"
        f"▎المرسل إليه: <b>{TARGET_AR.get(tgt, tgt)}</b> · النافذة: <b>{days} يوم</b>\n"
        f"▎الإعداد الثابت: <b>{esc(sym)} · {esc(tf)} · {'كل الاستراتيجيات' if code == 'ALL' else esc(code)}</b>\n"
        "▎تُرسل البطاقة الفاخرة تلقائياً بعد إغلاق يوم التداول في الدورية المحددة"
        "</blockquote>"
    )
    rows_kb = [
        [kb.btn(("🔵 " if per == p else "") + PERIOD_AR[p], f"a:rbtsp:{p}",
                style="primary" if per == p else "") for p in PERIODS],
        [kb.btn(("🔵 " if tgt == t else "") + TARGET_AR[t], f"a:rbtst:{t}",
                style="primary" if tgt == t else "") for t in TARGETS],
        [kb.btn(("🔵 " if days == str(d) else "") + f"{d} يوم", f"a:rbtsw:{d}",
                style="primary" if days == str(d) else "") for d in (30, 90, 180)],
        [kb.btn("🟢 تشغيل الجدولة" if not en else "⏹ إيقاف الجدولة", "a:rbtschedtoggle", style="success" if not en else "danger")],
        [kb.btn("↩️ صفحة الباك-تست", "a:rbt", style="primary")],
    ]
    await render(q, text, kb.admin_nav(rows_kb), bot)


async def _bt_sched_set(q, uid, context, bot, key: str, val: str) -> None:
    await afn.run(db.set_setting, key, val)
    await afn.run(audit_log.log, uid, f"bt_sched:{key}:{val}")
    await admin_bt_sched(q, uid, context, bot)


async def admin_bt_sched_toggle(q, uid, context, bot) -> None:
    cur = await afn.run(db.get_setting, "bt_sched_enabled", "0") == "1"
    await afn.run(db.set_setting, "bt_sched_enabled", "0" if cur else "1")
    await afn.run(audit_log.log, uid, f"bt_sched_toggle:{'off' if cur else 'on'}")
    await admin_bt_sched(q, uid, context, bot)


# --- watched paper ---------------------------------------------------------------
async def admin_paper(q, uid, context, bot, notice: str = "") -> None:
    from fysb.services import paper
    st = await afn.run(paper.paper_state)
    text = (
        "📄 <b><u>الورقي المراقب الملكي</u></b>\n"
        f"🕒 <code>{config.mecca_time_12h()}</code> · <code>v{config.VERSION}</code>\n"
        "<blockquote>"
        f"▎الحالة: <b>{'🟢 نشط — يبقى ' + str(st['days_left']) + ' يوم' if st['active'] else '⚪ متوقف'}</b>\n"
        f"▎الفلاتر: سوق <b>{esc(st['symbol'])}</b> · فريم <b>{esc(st['tf'])}</b>\n"
        "▎يراقب الإشارات الآلية الحقيقية للمحرك بحياة كاملة — لا محاكاة ولا اختلاق\n"
        f"▎الجدولة: <b>{'🟢 ' + PERIOD_AR.get(st['sched_period'], '') if st['sched_enabled'] else '⚪ متوقفة'}</b>"
        f" → {TARGET_AR.get(st['sched_target'], '')}\n"
        + (f"▎{notice}" if notice else "")
        + "</blockquote>"
    )
    rows_kb = [
        [kb.btn(f"▶️ تشغيل {d} يوم", f"a:papero:{d}", style="success") for d in PAPER_DURATIONS[:2]],
        [kb.btn(f"▶️ تشغيل {d} يوم", f"a:papero:{d}", style="success") for d in PAPER_DURATIONS[2:]],
        [kb.btn("⏹ إيقاف المراقبة الآن", "a:paperox", style="danger")],
        [kb.btn("🌐 كل الأسواق" if st["symbol"] != "ALL" else "🔵 كل الأسواق", "a:paperfsym:ALL", style="primary" if st["symbol"] != "ALL" else "")]
        + [kb.btn(("🔵 " if st["symbol"] == s else "") + s, f"a:paperfsym:{s}",
                  style="primary" if st["symbol"] == s else "") for s in _catalog_symbols_top(3)],
        [kb.btn(("🔵 " if st["tf"] == t else "") + t, f"a:paperftf:{t}",
                style="primary" if st["tf"] == t else "") for t in ("ALL", "M15", "H1", "H4")],
        [kb.btn("📊 تقرير الآن (أسبوع)", "a:paperrep:7", style="success"),
         kb.btn("📊 تقرير الآن (يوم)", "a:paperrep:1", style="primary")],
        [kb.btn("⏰ جدولة التقارير", "a:psched", style="primary")],
        [kb.btn("🧪 الباك-تست الملكي", "a:rbt", style="primary")],
    ]
    await render(q, text, kb.admin_nav(rows_kb), bot)


async def admin_paper_on(q, uid, context, bot, days: int) -> None:
    from fysb.services import paper
    await afn.run(paper.paper_on, int(days))
    await afn.run(audit_log.log, uid, f"paper_on:{days}")
    await admin_paper(q, uid, context, bot, notice=f"بدأت المراقبة لمدة {days} يوم — تنتهي وتتوقف تلقائياً.")


async def admin_paper_off(q, uid, context, bot) -> None:
    from fysb.services import paper
    await afn.run(paper.paper_off)
    await afn.run(audit_log.log, uid, "paper_off")
    await admin_paper(q, uid, context, bot, notice="أُوقفت المراقبة الآن.")


async def _paper_filter(q, uid, context, bot, key: str, val: str) -> None:
    from fysb.services import paper
    st = await afn.run(paper.paper_state)
    await afn.run(paper.set_filters, val if key == "sym" else st["symbol"],
                  val if key == "tf" else st["tf"])
    await afn.run(audit_log.log, uid, f"paper_filter:{key}:{val}")
    await admin_paper(q, uid, context, bot)


async def admin_paper_report(q, uid, context, bot, days: int,
                             deliver_to: str = "") -> None:
    from fysb.services import paper
    st = await afn.run(paper.paper_state)
    stats = await afn.run(paper.paper_stats, int(days), st["symbol"], st["tf"])
    png = await afn.run(report_cards.render_paper_card,
                        {"symbol": st["symbol"], "tf": st["tf"], "days": days,
                         "active": st["active"]}, stats)
    text = paper.paper_report_text(stats, st)
    if png:
        from fysb.handlers import admin_reports_ui
        cap = ("📄 الورقي المراقب الملكي — " + esc(st["symbol"]) + " · "
               + esc(st["tf"]) + " · آخر " + str(days) + " يوم")[:1024]
        await admin_reports_ui.await_bot_photo(bot, config.ADMIN_ID, png, caption=cap)
    context.user_data["paper_last"] = {"png": png, "days": days}
    await afn.run(audit_log.log, uid, f"paper_report:{days}")
    if deliver_to:
        await admin_paper_share(q, uid, context, bot, deliver_to, int(days), text, png)
        return
    rows_kb = [
        [kb.btn("📡 إرسال التقرير للقنوات", f"a:papersh:ch:{days}", style="primary"),
         kb.btn("📢 بثه للكل", f"a:papersh:all:{days}", style="danger")],
        [kb.btn("⏰ جدولة التقارير", "a:psched", style="primary"),
         kb.btn("↩️ صفحة الورقي", "a:paper", style="success")],
    ]
    await render(q, text, kb.admin_nav(rows_kb), bot)


async def admin_paper_share(q, uid, context, bot, what: str, days: int,
                            text: str = "", png: bytes | None = None) -> None:
    last = context.user_data.get("paper_last")
    if png is None and last and last.get("days") == days:
        png = last.get("png")
    if not png:
        await admin_paper_report(q, uid, context, bot, days, deliver_to=what)
        return
    cap = f"📄 الورقي المراقب الملكي — آخر {days} يوم"[:1024]
    if what == "me":
        from fysb.handlers import admin_reports_ui
        await admin_reports_ui.await_bot_photo(bot, config.ADMIN_ID, png, caption=cap)
        sent, failed = 1, 0
    elif what == "ch":
        from fysb.handlers.admin_trading import _active_channel_chat_ids
        targets = await afn.run(_active_channel_chat_ids)
        sent, failed = await _send_png_targets(bot, png, cap, targets)
    else:
        from fysb.services import broadcast
        targets = await afn.run(broadcast.audience_ids, "all", "")
        sent, failed = await _send_png_targets(bot, png, cap, targets)
    await afn.run(audit_log.log, uid, f"paper_share:{what}:{days}:{sent}/{failed}")
    await render(q, (text or "") + f"\n\n📤 <b>تم الإرسال ({what}):</b> وصل <b>{sent}</b> · فشل <b>{failed}</b>",
                 kb.admin_nav(), bot)


# --- paper schedule ---------------------------------------------------------------
async def admin_psched(q, uid, context, bot) -> None:
    from fysb.services import paper
    st = await afn.run(paper.paper_state)
    en, per, tgt = st["sched_enabled"], st["sched_period"], st["sched_target"]
    text = (
        "⏰ <b><u>جدولة الورقي المراقب</u></b>\n"
        f"🕒 <code>{config.mecca_time_12h()}</code> · <code>v{config.VERSION}</code>\n"
        "<blockquote>"
        f"▎الحالة: <b>{'🟢 تعمل تلقائياً' if en else '⚪ متوقفة'}</b> · الدورية: <b>{PERIOD_AR.get(per, per)}</b>\n"
        f"▎المرسل إليه: <b>{TARGET_AR.get(tgt, tgt)}</b> · الفلاتر: {esc(st['symbol'])} · {esc(st['tf'])}\n"
        "▎تقرير فاخر تلقائي (يومي/أسبوعي/شهري) عن نافذة الدورية نفسها"
        "</blockquote>"
    )
    rows_kb = [
        [kb.btn(("🔵 " if per == p else "") + PERIOD_AR[p], f"a:psp:{p}",
                style="primary" if per == p else "") for p in PERIODS],
        [kb.btn(("🔵 " if tgt == t else "") + TARGET_AR[t], f"a:pst:{t}",
                style="primary" if tgt == t else "") for t in TARGETS],
        [kb.btn("🟢 تشغيل الجدولة" if not en else "⏹ إيقاف الجدولة", "a:pstoggle",
                style="success" if not en else "danger")],
        [kb.btn("↩️ صفحة الورقي", "a:paper", style="primary")],
    ]
    await render(q, text, kb.admin_nav(rows_kb), bot)


async def _psched_set(q, uid, context, bot, key: str, val: str) -> None:
    await afn.run(db.set_setting, key, val)
    await afn.run(audit_log.log, uid, f"paper_sched:{key}:{val}")
    await admin_psched(q, uid, context, bot)


async def admin_psched_toggle(q, uid, context, bot) -> None:
    cur = await afn.run(db.get_setting, "paper_sched_enabled", "0") == "1"
    await afn.run(db.set_setting, "paper_sched_enabled", "0" if cur else "1")
    await afn.run(audit_log.log, uid, f"paper_sched_toggle:{'off' if cur else 'on'}")
    await admin_psched(q, uid, context, bot)


# --- the single dispatcher entry ----------------------------------------------------
# NOTE: the dispatcher hands us the RAW action tail (act already split off) so the
# multi-segment routes (sym:tf:code:days) arrive whole — never re-split by the hub.
async def route(q, uid: int, act: str, action: str, context, bot) -> None:
    seg = action.split(":")[1:]          # everything after the act itself
    arg = seg[0] if seg else ""
    if act == "rbt":
        await admin_backtest(q, uid, context, bot)
    elif act == "rbtsym":
        await _bt_select(q, uid, context, bot, "sym", arg)
    elif act == "rbtcat":
        # v8.17.4 — the FULL market browser: every catalog category, paged.
        cat = seg[0] if seg else ""
        page = int(seg[1]) if len(seg) > 1 and str(seg[1]).isdigit() else 0
        await admin_bt_markets(q, uid, context, bot, cat or None, page)
    elif act == "rbttf":
        await _bt_select(q, uid, context, bot, "tf", arg)
    elif act == "rbtcode":
        await _bt_select(q, uid, context, bot, "code", arg)
    elif act == "rbtdays":
        await _bt_select(q, uid, context, bot, "days", arg)
    elif act == "rbtrun":
        sym, tf, code, days = (seg + ["H1", "ALL", "90"])[:4]
        await admin_bt_run(q, uid, context, bot, sym, tf, code, int(days))
    elif act == "rbtshare":
        what, sym, tf, code, days = (seg + ["me", "H1", "ALL", "90"])[:5]
        await admin_bt_share(q, uid, context, bot, what, sym, tf, code, int(days))
    elif act == "rbtsched":
        await admin_bt_sched(q, uid, context, bot)
    elif act == "rbtsp":
        await _bt_sched_set(q, uid, context, bot, "bt_sched_period", arg)
    elif act == "rbtst":
        await _bt_sched_set(q, uid, context, bot, "bt_sched_target", arg)
    elif act == "rbtsw":
        await _bt_sched_set(q, uid, context, bot, "bt_sched_days", arg)
    elif act == "rbtschedtoggle":
        await admin_bt_sched_toggle(q, uid, context, bot)
    elif act == "paper":
        await admin_paper(q, uid, context, bot)
    elif act == "papero":
        await admin_paper_on(q, uid, context, bot, int(arg or 14))
    elif act == "paperox":
        await admin_paper_off(q, uid, context, bot)
    elif act == "paperfsym":
        await _paper_filter(q, uid, context, bot, "sym", arg)
    elif act == "paperftf":
        await _paper_filter(q, uid, context, bot, "tf", arg)
    elif act == "paperrep":
        await admin_paper_report(q, uid, context, bot, int(arg or 7))
    elif act == "papersh":
        what, days = (seg + ["me", "7"])[:2]
        await admin_paper_share(q, uid, context, bot, what, int(days))
    elif act == "psched":
        await admin_psched(q, uid, context, bot)
    elif act == "psp":
        await _psched_set(q, uid, context, bot, "paper_sched_period", arg)
    elif act == "pst":
        await _psched_set(q, uid, context, bot, "paper_sched_target", arg)
    elif act == "pstoggle":
        await admin_psched_toggle(q, uid, context, bot)
