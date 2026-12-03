"""«قسم تنبيهات ساعة الأسواق» — v8.24.0, the ultra-luxury admin alerts centre.

Owner decrees wired here:
  * market open/close alerts in MECCA time, DST-true (the tz database);
  * openings of EVERY market: Sydney/Tokyo/London/New York + the weekly
    open/close + the flagship «بداية يوم تداول جديد» capital card;
  * delivery to ALL users (master switch) and to ANY channel the owner
    binds/unbinds (per-channel 📺 flag — bind = receive, unbind = silence);
  * THE ROUTING LAW: a delivery to a user/partner/channel never lands on the
    admin chat simultaneously — the admin sees everything HERE (the admin
    copy is opt-in, default OFF).
"""
from __future__ import annotations

import io

from fysb import afn, config, db
from fysb.handlers.common import render
from fysb.services import audit as audit_log
from fysb.services import market_clock
from fysb.theme import esc
from fysb.ui import alert_cards, keyboards as kb

_EVENT_ROWS = (
    ("weekly_open", "📅 افتتاح الأسبوع"),
    ("weekly_close", "📅 إغلاق الأسبوع"),
    ("daily_capital", "👑 بطاقة اليوم الجديد"),
    ("sydney_open", "🇦🇺 سيدني — افتتاح"),
    ("sydney_close", "🇦🇺 سيدني — إغلاق"),
    ("tokyo_open", "🇯🇵 طوكيو — افتتاح"),
    ("tokyo_close", "🇯🇵 طوكيو — إغلاق"),
    ("london_open", "🇬🇧 لندن — افتتاح"),
    ("london_close", "🇬🇧 لندن — إغلاق"),
    ("newyork_open", "🇺🇸 نيويورك — افتتاح"),
    ("newyork_close", "🇺🇸 نيويورك — إغلاق"),
)


def _setting(key: str, default: str = "1") -> str:
    return (db.get_setting(key, default) or default).strip()


def _on(key: str, default: str = "1") -> bool:
    return _setting(key, default) == "1"


def _channels_bound() -> list[dict]:
    with db.conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT id, title, chat_id, enabled, alerts_enabled FROM broadcast_channels "
            "ORDER BY alerts_enabled DESC, id DESC LIMIT 30").fetchall()]


async def alerts_center(q, uid, context, bot, notice: str = "") -> None:
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    upcoming = await afn.run(market_clock.upcoming_events, now, 4)
    chans = await afn.run(_channels_bound)
    n_bound = sum(1 for ch in chans if ch["alerts_enabled"])

    master = _on("alerts_enabled")
    users_all = _on("alerts_users_enabled")
    admin_copy = _on("alerts_admin_copy", "0")

    lines = ["🔔 <b><u>تنبيهات ساعة الأسواق</u></b>",
             "━━━━━━━━━━━━━━━━━━",
             f"📌 الحالة: <b>{'🟢 يعمل' if master else '⚪ متوقف'}</b>"
             f"  ·  👥 المستخدمون: <b>{'🟢 الكل' if users_all else '⚪ صامت'}</b>"
             f"  ·  📺 القنوات المرتبطة: <b>{n_bound}</b>",
             "▎👑 <b>قانون التوجيه الحصري:</b> التنبيه يصل لكل واحد بحسب طريقته — "
             "<b>ولا يُكرر للإدارة أبداً</b>؛ الإدارة ترى كل شيء هنا وتاريخه بالبطاقات.",
             "",
             "⏭ <b>التوقيتات القادمة (بتوقيت مكة — يتأقلم مع الشتاء والصيف):</b>"]
    for ev in upcoming:
        lines.append(f"▎• {esc(ev['ar'])} — <b>{esc(ev['mecca'])}</b> "
                     f"<i>({esc(ev['dst'])})</i>")
    if notice:
        lines = [f"<blockquote>✅ {esc(notice)}</blockquote>", ""] + lines

    rows = [
        [kb.btn("⏹ إيقاف التنبيهات" if master else "▶️ تشغيل التنبيهات",
                f"a:alertsm:{0 if master else 1}", style="danger" if master else "success"),
         kb.btn("👥 المستخدمون: الكل" if users_all else "👥 المستخدمون: صامت",
                f"a:alertsu:{0 if users_all else 1}", style="success" if users_all else "primary")],
        [kb.btn("📺 ربط/فصل القنوات", "a:alertschan", style="primary"),
         kb.btn("👁 نسخة للإدارة: مفعّلة" if admin_copy else "🚫 لا نسخة للإدارة (القانون)",
                f"a:alertsac:{0 if admin_copy else 1}", style="danger" if admin_copy else "primary")],
    ]
    row = []
    for code, label in _EVENT_ROWS:
        on = _on(f"alert_ev_{code}")
        row.append(kb.btn(f"{'✅' if on else '⬜'} {label}", f"a:alertsev:{code}:{0 if on else 1}",
                          style="success" if on else None))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([kb.btn("🖼 معاينة بطاقة الأسبوع", "a:alertsprev:weekly_open", style="primary"),
                 kb.btn("🖼 معاينة بطاقة اليوم", "a:alertsprev:daily_capital", style="primary")])
    rows.append([kb.btn("↩️ القنوات والتواصل", "a:hub:comms")])
    await render(q, "\n".join(lines), kb.admin_nav(rows), bot)


async def _set_and_back(q, uid, context, bot, key: str, val: str, notice: str) -> None:
    await afn.run(db.set_setting, key, str(val))
    await afn.run(audit_log.log, uid, f"{key}:{val}")
    await alerts_center(q, uid, context, bot, notice=notice)


async def alerts_master(q, uid, context, bot, val: str) -> None:
    await _set_and_back(q, uid, context, bot, "alerts_enabled", val,
                        "التوقيت الصيفي/الشتوي يُحسب تلقائياً — التنبيهات تعمل" if val == "1"
                        else "أُيقفت التنبيهات بالكامل")


async def alerts_users(q, uid, context, bot, val: str) -> None:
    await _set_and_back(q, uid, context, bot, "alerts_users_enabled", val,
                        "التنبيهات تصل لكل المستخدمين" if val == "1"
                        else "المستخدمون صامتون — القنوات المرتبطة تبقى تعمل")


async def alerts_admin_copy(q, uid, context, bot, val: str) -> None:
    await _set_and_back(q, uid, context, bot, "alerts_admin_copy", val,
                        "⚠️ فُعّلت نسخة الإدارة — مخالفة لقانون التوجيه الافتراضي (اختيارك مسؤول)"
                        if val == "1" else "قانون التوجيه محفوظ: لا نسخة للإدارة — ترى كل شيء هنا")


async def alerts_event(q, uid, context, bot, code: str, val: str) -> None:
    await _set_and_back(q, uid, context, bot, f"alert_ev_{code}", val,
                        f"التنبيه {market_clock.event_ar(code)} مفعّل" if val == "1"
                        else f"التنبيه {market_clock.event_ar(code)} أُغلق")


async def alerts_channels(q, uid, context, bot) -> None:
    """The bind/unbind picker — the owner picks ANY channel and closes any."""
    chans = await afn.run(_channels_bound)
    rows = []
    row = []
    for ch in chans:
        on = bool(ch["alerts_enabled"])
        label = f"{'🔔' if on else '🔕'} {(ch['title'] or '')[:16]}"
        row.append(kb.btn(label, f"a:alertschant:{ch['id']}", style="success" if on else None))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([kb.btn("↩️ التنبيهات", "a:alerts")])
    body = ("📺 <b><u>ربط القنوات بتنبيهات ساعة الأسواق</u></b>\n"
            "<blockquote>▎🔔 مرتبطة — تستقبل بطاقات الافتتاح/الإغلاق وبطاقة اليوم\n"
            "▎🔕 مغلقة — لا تستقبل شيئاً حتى تربطها\n"
            "▎كل واحد يصل بطريقته — ولا نسخة للإدارة بنفس الوقت (القانون الحصري)</blockquote>")
    await render(q, body, kb.admin_nav(rows), bot)


def _toggle_channel_alerts(cid: int) -> int | None:
    """Bind (1) / unbind (0) — sync so the async handler never opens the DB."""
    with db.conn() as c:
        r = c.execute("SELECT alerts_enabled FROM broadcast_channels WHERE id=?", (cid,)).fetchone()
        if r is None:
            return None
        new_val = 0 if int(r["alerts_enabled"] or 0) == 1 else 1
        c.execute("UPDATE broadcast_channels SET alerts_enabled=? WHERE id=?", (new_val, cid))
        return new_val


async def alerts_channel_toggle(q, uid, context, bot, cid: int) -> None:
    new_val = await afn.run(_toggle_channel_alerts, cid)
    if new_val is None:
        await alerts_channels(q, uid, context, bot)
        return
    await afn.run(audit_log.log, uid, f"channel_alerts:{cid}:{new_val}")
    await alerts_channels(q, uid, context, bot)


async def alerts_preview(q, uid, context, bot, kind: str) -> None:
    png, cap = await afn.run(alert_cards.render_preview, kind)
    if png:
        await bot.send_photo(config.ADMIN_ID, io.BytesIO(png), caption=cap[:1024],
                             parse_mode="HTML")
        await alerts_center(q, uid, context, bot, notice="أُرسلت البطاقة الفاخرة — هذه هي بالضبط التي تصل للمستخدمين والقنوات")
    else:
        await alerts_center(q, uid, context, bot, notice="Pillow غير متاح — النص يُرسل وحده (لا انقطاع)")
