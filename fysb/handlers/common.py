"""Common handlers — render(), start, /admin, error handler, /backup.

CRITICAL (v6.8.4 ROYAL RESTORE — owner demand 2026-11-23, «هذه النسخة كانت
تعمل فيها الأزرار بشكل حقيقي وفاخر جداً»):
  * the render contract is EXACTLY v6.8.0 again: every callback page is a
    FRESH message (reply_text) right under the tapped panel — Telegram moves
    nothing, hides nothing, edits nothing; the page ALWAYS appears where the
    owner is looking. This is the last build whose buttons worked flawlessly
    on the owner's hosting, and it is now the permanent contract again.
  * every callback is still answered IMMEDIATELY (dispatcher: q.answer())
  * fallback for >48h InaccessibleMessage panels uses msg.chat (v6.8.2
    knowledge) — still a fresh page, never an edit, never a dead tap.
"""
import asyncio
import html
import time

BOOT_TS = time.time()   # v6.8.3: /ping reports uptime

from telegram import Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, Conflict
from telegram.ext import ContextTypes

from fysb import afn, config, db
from fysb.config import log
from fysb.handlers import callback_feedback
from fysb.services import users as users_service
from fysb.services import audit as audit_log
from fysb.ui import keyboards as kb

# Set to True when telegram.error.Conflict shut the bot down, so main()
# can exit with code 3 and the installer can explain the remedy.
conflict_detected = False

# ---------------------------------------------------------------------------
# Legacy panel bookkeeping (v6.8.2–v6.8.3): kept as inert bookkeeping so all
# call sites and tests stay stable — the v6.8.4 render NEVER consults it and
# NEVER edits in place. One fresh page per tap, like v6.8.0. Always.
# ---------------------------------------------------------------------------
_last_panel: dict[int, int] = {}


def register_panel(chat_id, message_id) -> None:
    """Inert since v6.8.4 (kept for call-site/test compatibility)."""
    try:
        if chat_id is not None and message_id:
            _last_panel[int(chat_id)] = int(message_id)
    except (TypeError, ValueError):
        pass


def safe(s) -> str:
    return html.escape(str(s if s is not None else ""))


# v8.14.27 — «الاستبدال الآلي» — قائمة بطاقات المحتوى الدائم التي لا تُحذف
# أبداً حتى مع تفعيل الوضع (قاعدة الأمان: عند الشك يُضاف البند هنا).
_REPLACE_KEEP_ACTIONS = frozenset({
    "signalview",       # بطاقة الإشارة وتفاصيلها (a: و u:) — المتتبع الحي يثبّت مراجعها ويعيد رسمها
    "scale",            # a:scale:* — بطاقات الميزان المؤسسي (v8.14.23–25): صفحات القياس والمشغول والنتائج
    "reports",          # مركز التقارير
    "repfb",            # صفحات مركز التقارير الفرعية (التقارير والدِجِست وبطاقات الصور)
    "enginediagprobe",  # بطاقة /probe التشخيصية للمحرك
})
# fyprobe (اختبار الحرس الملكي — بطاقة الدليل) يُحمى مباشرة بالبيانات الكاملة أدناه.


def _replace_act_of(data: str) -> str:
    """The action token of a callback (`a:scale:run` -> `scale`, `fyprobe` -> itself)."""
    parts = (data or "").split(":")
    return parts[1] if len(parts) >= 2 else (data or "")


async def _royal_replace_delete(q) -> None:
    """v8.14.27 — حذف الصفحة القديمة بعد وصول الجديدة كاملة (تزيين لا أساس).
    كل استثناء يُبتلع بصمت (التسليم لا يعتمد على الحذف أبداً)، ولا تُلمس
    إلا q.message (الضغطات المتسارعة لا تقتل بعضها — أسوأ حالة: صفحتان)."""
    try:
        deleter = getattr(q.message, "delete", None)
        if callable(deleter):
            await deleter()
    except Exception:
        pass


async def _send_guarded(send_fn, text: str, markup=None):
    """Bulletproof Telegram sender: tries full HTML + styled buttons first,
    then automatically degrades (strip Bot API 9.4 styles -> repaired HTML ->
    plain text) on BadRequest so NO button press can EVER die silently."""
    from fysb.ui import htmlguard
    try:
        return await send_fn(
            text=text,
            reply_markup=markup,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
    except BadRequest as first_err:
        log.warning("render BadRequest (%s) -> retrying with style-stripped fallback", first_err)
        plain_mk = kb.strip_button_styles(markup)
        for body, pmode in (
            (text, ParseMode.HTML),
            (htmlguard.truncate_safe(text, 3900), ParseMode.HTML),
            (htmlguard.plain_fallback(text)[:3900], None),
        ):
            try:
                kw = {"text": body, "reply_markup": plain_mk, "disable_web_page_preview": True}
                if pmode is not None:
                    kw["parse_mode"] = pmode
                return await send_fn(**kw)
            except BadRequest:
                continue
        raise first_err


def _reply_conversion(q, markup):
    """v8.28.0 — «الأزرار كلها سفلية بنفس الشكل» لكل الحسابات: an admin (a:),
    user (u:) or partner (p:) page delivers its menu as the SAME-SHAPE colored
    reply keyboard — same labels, same Bot API 9.4 styles, same rows — and its
    labels register in the scope's text-route map. a:home delivers the MAIN
    admin panel (with the dynamic update row); u:/p: homes convert the same
    way. Pages the keyboard cannot carry honestly (copy-text, repeated labels)
    keep their inline delivery."""
    data = (getattr(q, "data", "") or "")
    if data[:2] not in ("a:", "u:", "p:"):
        return markup
    try:
        from fysb.handlers.bottom_kb import home_panel_from_menu, reply_markup_from_inline
        if data == "a:home":
            panel = home_panel_from_menu(markup)
            return panel if panel is not None else markup
        conv = reply_markup_from_inline(markup) if markup is not None else None
        if conv is not None:
            return conv
    except Exception:
        pass
    return markup


# v8.27-era name kept as an alias (older callers/tests).
_admin_reply_conversion = _reply_conversion


async def render(q, text: str, markup=None, bot=None, force_new: bool = False):
    """Deliver callback pages reliably (v8.14.16 — «إعدام وضع التعديل المكاني»).

    The legacy In-Place Edit toggle (a:toggleuimode / ui_edit_in_place) is
    EXECUTED per the owner's verdict: its edit_text delivery hid pages on
    scrolled chats and swallowed even /probe's own success card — every press
    "succeeded" as an invisible edit while the owner saw a DEAD button.
    The ONLY delivery from this day is the proven fresh page: reply_text
    right under the tap (or bot.send_message for >48h panels), with the
    automatic style-strip fallback so buttons NEVER fail. force_new stays
    for caller compatibility; delivery NEVER edits an old message again.

    Returns the delivered Message object so callers (like u:signalview)
    can pin message_id/chat_id for live tracker edits.
    """
    t0 = time.monotonic()
    # v8.27.0/v8.28.0 — the ALL-BOTTOM decree: every scope's menu rides the
    # client keyboard.
    markup = _reply_conversion(q, markup)

    if q.message is not None and hasattr(q.message, "reply_text"):
        msg = await _send_guarded(q.message.reply_text, text, markup)
        callback_feedback.page_delivered(q)
        log.info("PAGE RENDERED | user=%s | method=new_message | %.0fms",
                 q.from_user.id, (time.monotonic() - t0) * 1000)
        # v8.14.27 — «الاستبدال الآلي»: عند تفعيل nav_replace_mode (لجميع
        # الحسابات — هذا المسار مركزي لكل المستخدمين) تُحاول حذف الصفحة القديمة
        # بعد نجاح الإرسال بالكامل فقط. بطاقات المحتوى الدائم (القائمة أعلاه +
        # fyprobe) لا تُحذف أبداً، والفشل هنا يبتلع بصمت — التسليم أساس والحذف تزيين.
        if (db.get_setting("nav_replace_mode", "0") == "1"
                and (q.data or "") != "fyprobe"
                and _replace_act_of(q.data or "") not in _REPLACE_KEEP_ACTIONS):
            await _royal_replace_delete(q)
        return msg

    chat = getattr(q.message, "chat", None) if q.message is not None \
        else getattr(q, "message_chat", None)
    if chat is None or bot is None:
        raise RuntimeError("callback message is no longer available")

    async def _chat_send(**kw):
        t = kw.pop("text")
        return await bot.send_message(chat.id, t, **kw)

    msg = await _send_guarded(_chat_send, text, markup)
    callback_feedback.page_delivered(q)
    log.info("PAGE RENDERED | user=%s | method=chat_fallback | %.0fms",
             q.from_user.id, (time.monotonic() - t0) * 1000)
    return msg


def is_private_user_update(update: object) -> bool:
    """v8.0.1: True ONLY when the update is from a real Telegram user in a private chat.

    Channel posts (`channel_post` / `edited_channel_post`) have `effective_user=None`
    and `effective_chat.type='channel'`; group/supergroup messages have non-private
    chat types. Rejecting them guarantees the bot NEVER crashes or replies inside
    any Telegram channel or group where it was added as admin/member.
    """
    if update is None:
        return False
    if getattr(update, "channel_post", None) is not None or getattr(update, "edited_channel_post", None) is not None:
        return False
    if getattr(update, "effective_user", None) is None:
        return False
    chat = getattr(update, "effective_chat", None)
    if chat is not None:
        ctype = str(getattr(chat, "type", "") or "").lower()
        if ctype and ctype != "private":
            return False
    return True


def _admin_home_snapshot() -> dict:
    """Single lightweight DB checkout for the Super Admin live executive header."""
    admin_id = config.ADMIN_ID
    try:
        with db.conn() as c:
            # A pooled connection still pays network latency on every execute.
            # Independent counters can share one SQL round trip without caching
            # user permissions or changing any existing counting rules.
            counts = c.execute("""
                SELECT
                  (SELECT COUNT(*) FROM users WHERE user_id!=?) AS users_n,
                  (SELECT COUNT(*) FROM subscriptions WHERE status='ACTIVE'
                     AND plan_code!='FREE' AND user_id!=?) AS paid_n,
                  (SELECT COUNT(*) FROM payments WHERE status='PENDING') AS pending_pay,
                  (SELECT COUNT(*) FROM signals WHERE status IN ('ACTIVE','RUNNING','TP1_HIT','TP2_HIT')
                     AND (closed_at IS NULL OR closed_at='')) AS open_sigs,
                  (SELECT COUNT(*) FROM broadcast_channels WHERE enabled=1) AS ch_on,
                  (SELECT COUNT(*) FROM tickets WHERE status='OPEN') AS tickets
            """, (admin_id, admin_id)).fetchone()
            users_n, paid_n, pending_pay, open_sigs, ch_on, tickets = (
                int(counts[k] or 0) for k in
                ("users_n", "paid_n", "pending_pay", "open_sigs", "ch_on", "tickets")
            )
            try:
                ta_radars = int(c.execute(
                    "SELECT COUNT(*) n FROM analysis_monitors WHERE status IN ('WATCHING_STABILITY','WATCHING_CONFIRM','SIGNAL_ACTIVE')"
                ).fetchone()["n"] or 0)
            except Exception:
                ta_radars = 0
            engine_on = db.get_setting("engine_enabled", "0") == "1"
            news_on = db.get_setting("news_guard_enabled", "1") == "1"
            kill_on = db.get_setting("global_kill_switch", "0") == "1"
        return {
            "users": users_n, "paid": paid_n, "pending_pay": pending_pay,
            "open_sigs": open_sigs, "ch_on": ch_on, "tickets": tickets,
            "ta_radars": ta_radars, "engine_on": engine_on,
            "news_on": news_on, "kill_on": kill_on,
        }
    except Exception:
        return {}


async def _admin_home_delivery_parts() -> tuple[str, bytes | None, str]:
    """v8.15.4 — unified admin-home parts: (card_text, emblem_png|None,
    new_release_tag). Shared by every admin-home entry (callback render,
    /start, /panel) so NO caller can ever mistake the tuple for plain text."""
    text, emblem = await build_admin_home_card()
    new_tag = ""
    try:
        from fysb.ui import update_emblem as _uem
        rel = await afn.run(_uem.latest_remote_release)
        new_tag = str((rel or {}).get("tag") or "")
    except Exception:
        new_tag = ""
    return text, emblem, new_tag


async def _send_update_emblem_photo(bot, chat_id: int, text: str, emblem) -> None:
    """v8.15.4 — photo-first royal emblem delivery; a photo failure NEVER
    blocks the card (guarded, warning-only)."""
    if emblem is None:
        return
    try:
        from fysb.handlers import admin_reports_ui
        cap = text.split("✨ <i>")[0]
        await admin_reports_ui.await_bot_photo(bot, chat_id, emblem,
                                               caption=cap[:1024])
    except Exception as e:
        log.warning("update emblem delivery failed (%s); text card only", type(e).__name__)


async def deliver_admin_home(q, bot) -> None:
    """v8.15.3 — the royal home delivery: when a newer release exists, the
    luxury update emblem goes FIRST as a photo (caption = the update banner
    via await_bot_photo) and the full command-center card follows as the
    fresh page; otherwise the card is delivered exactly as before (zero
    visual change when up-to-date). A photo failure never blocks the card."""
    text, emblem, new_tag = await _admin_home_delivery_parts()
    await _send_update_emblem_photo(bot, config.ADMIN_ID, text, emblem)
    await render(q, text, kb.admin_menu(new_tag), bot)


async def build_admin_home_card() -> tuple[str, bytes | None]:
    """v8.6.0: Sovereign Ultra-Luxury Super Admin Command Center header.
    v8.15.3: returns (card_text, update_emblem_png|None) — when a newer
    GitHub release exists, the card carries the ultra-luxury royal update
    banner («لديك إصدار جديد — اضغط للتحديث») AND its luxury emblem image
    (delivered photo-first with the card as caption; detection is cached
    and the update flow itself stays the existing verified installer)."""
    emblem = None
    try:
        from fysb.ui import update_emblem
        rel = await afn.run(update_emblem.latest_remote_release)
        if rel:
            banner_line = (f"🚨 <b>لديك إصدار جديد:</b> <code>v"
                           f"{str(rel['tag']).lstrip('vV')}</code> — اضغط للتحديث الآن")
            try:
                emblem = await afn.run(update_emblem.render_update_emblem,
                                       config.VERSION, str(rel["tag"]),
                                       str(rel.get("title") or ""))
            except Exception:
                emblem = None
        else:
            banner_line = ""
    except Exception:
        banner_line = ""
    snap = await afn.run(_admin_home_snapshot)
    now_ksa = config.mecca_time_12h()
    brand_e = html.escape(str(config.BRAND or "FOREXYEMENI"))
    ver_e = html.escape(str(config.VERSION or ""))
    if not snap:
        body = (
            f"👑 <b><u>{brand_e} | SUPER ADMIN COMMAND CENTER</u></b>\n"
            f"🕒 <code>{html.escape(now_ksa)}</code> · <code>v{ver_e}</code>\n"
            + (banner_line + "\n" if banner_line else "")
            + "اختر القسم من لوحة التحكم الرئيسية:"
        )
        return body, emblem
    eng = "🟢 يعمل" if snap["engine_on"] else "⚪ متوقف"
    ng = "🟢 مفعّل" if snap["news_on"] else "⚪ متوقف"
    ks = "⛔ مفعّل" if snap["kill_on"] else "🟢 آمن"
    pay_badge = f"🔔 <b>{snap['pending_pay']}</b>" if snap["pending_pay"] else "<b>0</b>"
    tkt_badge = f"🔔 <b>{snap['tickets']}</b>" if snap["tickets"] else "<b>0</b>"
    banner_block = ""
    if banner_line:
        banner_block = (
            "<blockquote>"
            f"▎{banner_line}\n"
            "▎💎 التحديث عبر القناة الموثقة (بصمة SHA-256) — إعادة تشغيل قصيرة"
            "</blockquote>\n"
        )
    body = (
        f"👑 <b><u>{brand_e} | SUPER ADMIN COMMAND CENTER</u></b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"🕒 <code>{html.escape(now_ksa)}</code>  ·  🏷 <code>v{ver_e}</code>\n\n"
        + banner_block
        + "<blockquote>"
        f"▎🧠 المحرك الآلي: <b>{eng}</b>  ·  📰 درع الأخبار: <b>{ng}</b>\n"
        f"▎🛡 Kill Switch: <b>{ks}</b>  ·  📺 قنوات نشطة: <b>{snap['ch_on']}</b>\n"
        f"▎📡 إشارات مفتوحة: <b>{snap['open_sigs']}</b>  ·  👁‍🗨 رادارات حقيقية: <b>{snap['ta_radars']}</b>"
        "</blockquote>\n"
        "<blockquote>"
        f"▎👥 المستخدمون: <b>{snap['users']}</b>  ·  💎 المدفوعون: <b>{snap['paid']}</b>\n"
        f"▎💳 مدفوعات معلقة: {pay_badge}  ·  🎫 تذاكر مفتوحة: {tkt_badge}"
        "</blockquote>\n"
        "✨ <i>غرفة القيادة المؤسسية جاهزة — اختر الوحدة المطلوبة من الأزرار بالأسفل:</i>"
    )
    return body, emblem


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_private_user_update(update):
        return
    tg_user = update.effective_user
    uid = tg_user.id
    try:
        await afn.run(users_service.ensure_user, tg_user)
    except PermissionError:
        await update.effective_message.reply_text(
            "⛔ التسجيل مغلق مؤقتاً. تواصل مع الدعم إذا كان لديك حساب قائم.")
        return
    # ensure_user already updated last_seen — no redundant touch() round trip.
    # --- Royal referral capture (first link wins, server-side only) ---------
    # /start ref<CODE> — e.g. https://t.me/<bot>?start=refROYAL
    payload = (context.args or [""])[0] if context.args else ""
    if isinstance(payload, str) and payload.lower().startswith("ref_") and payload[4:].isdigit() \
            and uid != config.ADMIN_ID:
        try:
            from fysb.services import affiliates as _aff
            if await afn.run(_aff.bind_referral, int(payload[4:]), uid):
                await afn.run(audit_log.log, uid, f"affiliate_ref_bound:{payload[4:]}")
        except Exception:
            log.exception("affiliate referral bind failed")
    elif isinstance(payload, str) and payload.lower().startswith("ref") and len(payload) > 3 \
            and uid != config.ADMIN_ID:
        try:
            from fysb.services import referrals
            cap = await afn.run(referrals.capture, payload[3:], uid)
            if cap.get("captured"):
                await afn.run(audit_log.log, uid, f"referral_captured:{payload[3:].upper()}")
        except Exception:
            log.exception("referral capture failed")
    if uid == config.ADMIN_ID:
        # v8.26.1 — the luxury bottom panel IS the admin's pinned board: /start
        # (including after the chat was deleted and history reset) RESTORES the
        # luxury colored panel — never the v8.21.0 command rows. The markup rides
        # the welcome card silently: NO once-per-version throttle on the restore
        # path (a deleted chat loses the client keyboard; restoring must never
        # be gated). The old commands remain the typed rollback (/admin /menu…).
        try:
            from fysb.handlers.bottom_kb import admin_reply_keyboard
            start_kb = admin_reply_keyboard() or kb.reply_menu(True)
        except Exception:
            start_kb = kb.reply_menu(True)
        await _send_guarded(
            update.effective_message.reply_text,
            "👑 <b>لوحة الإدارة السفلية جاهزة</b> — أقسام الإدارة بألوانها أسفل شاشة الدردشة دائماً.",
            start_kb,
        )
        txt, emblem, new_tag = await _admin_home_delivery_parts()
        await _send_update_emblem_photo(context.bot, uid, txt, emblem)
        from fysb.handlers.bottom_kb import home_markup_for_tag
        await _send_guarded(
            update.effective_message.reply_text,
            txt,
            home_markup_for_tag(new_tag),
        )
        await afn.run(audit_log.log, uid, "admin_panel_open")
        return
    from fysb.services import partners as partners_svc
    active_p = await afn.run(partners_svc.get_partner_by_user, uid)
    if active_p and active_p.get("enabled"):
        # v6.21.2 Strict Partner-Only Mode: while registered & active as a
        # Channel Partner, the regular User account interface is closed and
        # /start opens ONLY the Partner Command Panel until Admin disables or
        # removes the partner.
        from fysb.handlers import admin_partners
        await admin_partners.render_partner_start(update, active_p)
        return
    from fysb.handlers.user_pages import build_user_home_card
    from fysb.services import users as _users_svc
    u_row = await afn.run(_users_svc.get_user, uid)
    auto_on = bool(u_row["notifications"]) if u_row else True
    # v8.28.0 — «الأزرار كلها سفلية» للمستخدم: the COLORED panel opens the
    # session (uniform with the admin path); the home card's menu converts to
    # the same-shape keyboard too. The old /menu command rows remain the
    # typed rollback. The card stays the LAST message every contract reads.
    from fysb.handlers.bottom_kb import reply_markup_from_inline, sync_user_panel_keys
    sync_user_panel_keys(None)
    user_panel = None
    try:
        user_panel = reply_markup_from_inline(kb.user_menu(auto_signals_on=auto_on))
    except Exception:
        user_panel = None
    await _send_guarded(
        update.effective_message.reply_text,
        "📱 <b>لوحتك السفلية جاهزة</b> — كل أقسامك بألوانها أسفل شاشة الدردشة دائماً.",
        user_panel or kb.reply_menu(False),
    )
    home_text = await build_user_home_card(uid, tg_user.full_name or tg_user.username or "", preloaded_u=u_row)
    card_markup = kb.user_menu(auto_signals_on=auto_on)
    if user_panel is not None:
        card_markup = user_panel
    await _send_guarded(
        update.effective_message.reply_text,
        home_text,
        card_markup,
    )
    # the NATIVE app opener: the chat's Telegram menu button follows the live
    # tunnel URL (never stale).
    try:
        from fysb.handlers.bottom_kb import sync_menu_button
        await sync_menu_button(context.bot, uid, "/", "📱 فتح التطبيق")
    except Exception:
        pass
    # v8.29.0 — «الاستقبال الرسمي»: the luxurious onboarding tour follows the
    # panel for NEW users (resumable, fully optional, never blocks start).
    try:
        from fysb.handlers import onboarding as _onb
        await _onb.maybe_launch(uid, context)
    except Exception:
        log.exception("onboarding launch failed (never blocks start)")


async def menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await start(update, context)


def _is_owner(update) -> bool:
    uid = getattr(getattr(update, "effective_user", None), "id", 0) or 0
    return uid == config.ADMIN_ID


async def btnfail_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """v8.14.13 — «عين الأزرار» by COMMAND: the eye survives any button
    outage (commands ride a completely separate pipeline from callbacks)."""
    if not _is_owner(update):
        return
    from fysb.services import ui_diagnostics as _eye
    events = await afn.run(_eye.recent, 12)
    cnt = await afn.run(_eye.counts)
    arr = _eye.arrival_stats()
    lines = [
        "🩺 <b><u>فحص الأزرار الشامل (أمر مباشر)</u></b>",
        "<blockquote>"
        f"▎💥 أعطال: <b>{cnt.get('FAIL', 0)}</b> · "
        f"👁 صامتة: <b>{cnt.get('SILENT', 0)}</b> · "
        f"⏱ مهلات: <b>{cnt.get('TIMEOUT', 0)}</b> · "
        f"🔁 مطابقة: <b>{cnt.get('NOT_MODIFIED', 0)}</b>\n"
        f"▎🛡 الحرس: نقرات الجلسة <b>{arr.get('total', 0)}</b> (آخرها "
        f"<code>{safe(str(arr.get('last_data') or '—')[:36])}</code>) · إسقاطات <b>{cnt.get('DROP', 0)}</b> · "
        f"خام <b>{cnt.get('RAW', 0)}</b> · اختبارات <b>{cnt.get('PROBE', 0)}</b>"
        "</blockquote>",
    ]
    if not events:
        lines.append("<blockquote>▎✨ لا أحداث — لا ضغطات صامتة ولا أعطال مسجلة.</blockquote>")
    for e in events:
        lines.append(
            f"▎<b>{_eye.KIND_LABEL.get(e['kind'], e['kind'])}</b> "
            f"<code>{safe(str(e['data'] or '')[:36])}</code> — {safe(str(e['created_at'] or '')[:16])}")
        d = str(e.get("detail") or "").strip()
        if d:
            lines.append(f"  <i>{safe(d.splitlines()[0][:150])}</i>")
    await update.effective_message.reply_text("\n".join(lines), parse_mode="HTML")


async def fix_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """v8.14.13 — «الصمّام الوقائي»: instant self-heal from the keyboard —
    UI-pool recycle + live DB probe (read & write latency) + the eye state.
    The guaranteed rescue lane when buttons are dead across all panels."""
    if not _is_owner(update):
        return
    import time as _time
    from fysb import afn as _afn_mod
    from fysb.services import ui_diagnostics as _eye

    def _probe():
        t = _time.monotonic()
        db.set_setting("last_fix_probe", config.now())          # WRITE probe
        w_ms = (_time.monotonic() - t) * 1000
        t = _time.monotonic()
        ok = db.healthy()[0]                                     # READ probe
        r_ms = (_time.monotonic() - t) * 1000
        return ok, r_ms, w_ms

    ok, r_ms, w_ms = await afn.run(_probe)
    before = _afn_mod.stats()
    await afn.run(_afn_mod.recycle)
    after = _afn_mod.stats()
    cnt = await afn.run(_eye.counts)
    engine = "PostgreSQL (Supabase)" if config.USE_PG else "SQLite محلية"
    db_line = (f"✅ قاعدة البيانات: قراءة <b>{r_ms:.0f}ms</b> · كتابة <b>{w_ms:.0f}ms</b> ({engine})"
               if ok else
               f"⛔ قاعدة البيانات لا تستجيب بسرعة (قراءة {r_ms:.0f}ms) — إن تكرر فهذا هو القاتل الحقيقي للأزرار")
    body = (
        "🛠 <b><u>الصمّام الوقائي — إصلاح ذاتي فوري</u></b>\n"
        "<blockquote>"
        f"▎{db_line}\n"
        f"▎♻️ مسبح عمال الواجهة: <b>{before['workers']}</b> عمال أُعيد بناؤه "
        f"(قبل: نشِط {before['active']} · طابور {before['queued']} → الآن: طابور {after['queued']})\n"
        f"▎🩺 العين: أعطال <b>{cnt.get('FAIL', 0)}</b> · صامتة <b>{cnt.get('SILENT', 0)}</b> · "
        f"مهلات <b>{cnt.get('TIMEOUT', 0)}</b>\n"
        "▎👑 إن كانت الأزرار ميتة: أُصلح أشيع سببها (تجوّع المسبح) الآن — وأعد الضغطة مباشرة."
        "</blockquote>\n"
        "<i>هذا الأمر خارج مسار الأزرار بنيةً — يعمل حتى لو ماتت كل الأزرار.</i>"
    )
    await update.effective_message.reply_text(body, parse_mode="HTML")


async def probe_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """v8.14.14 — «الحرس الملكي»: /probe sends a dedicated test button.

    The owner's own finger proves the FULL chain alive end-to-end in seconds:
    Telegram → polling → dispatch gate → guard → engine → page. A successful
    press records PROBE in the eye; a dead one is impossible to hide because
    every layer around it records its own evidence.
    """
    if not is_private_user_update(update):
        return
    await update.effective_message.reply_text(
        "🛡 <b>اختبار درع الحماية</b>\n"
        "اضغط الزر أدناه. إن جاءت بطاقة النجاح فالسلسلة كاملة حيّة من الزر حتى المحرك.\n"
        "وإن لم يأتِ شيء: أرسل <code>/btnfail</code> — كل طبقة حول الضغطة تسجّل إثباتها تلقائياً، "
        "فالطبقة الميتة ستظهر بالاسم.",
        parse_mode=ParseMode.HTML, reply_markup=kb.guard_probe_button())


async def ping_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """v6.8.3 — the 5-second remote diagnosis.

    Proves INSIDE Telegram, with zero log access:
      * which exact build the container runs (old build => no /ping at all,
        because the handler does not exist in it — absence is the answer)
      * which engine is live (SQLite vs PostgreSQL/Supabase) + round-trip ms
      * how long the process has been up (a tiny uptime => the bot just
        restart-looped; a huge uptime => the old process never restarted)
    No secrets: engine type, latency and version only.
    """
    if not is_private_user_update(update):
        return
    uid = update.effective_user.id
    t0 = time.monotonic()
    ok, _integrity = await afn.run(db.healthy)
    db_ms = (time.monotonic() - t0) * 1000
    engine = "PostgreSQL (Supabase)" if config.USE_PG else "SQLite محلية"
    up = max(0, int(time.time() - BOOT_TS))
    up_txt = f"{up // 3600} ساعة {up % 3600 // 60} د" if up >= 3600 else f"{up // 60} دقيقة {up % 60} ث"
    db_state = f"✅ متصلة ({db_ms:.0f}ms)" if ok else f"⛔ لا تستجيب ({db_ms:.0f}ms)"
    import telegram as _tg
    ui_mode = "رسالة جديدة (فورية) — الوضع الوحيد منذ v8.14.16 (وضع التعديل المكاني أُعدم نهائياً)"
    # v8.14.13 — the royal main valve state rides the live diagnosis
    try:
        from fysb.services import ui_diagnostics as _eye
        from fysb import afn as _afn_mod
        _cnt = await afn.run(_eye.counts)
        _depth = _afn_mod.stats()
        valve = (f"◆ عين الأزرار: نقرات الجلسة {_eye.arrival_stats().get('total', 0)} · أعطال {_cnt.get('FAIL', 0)} · صامتة {_cnt.get('SILENT', 0)} · "
                 f"مهلات {_cnt.get('TIMEOUT', 0)} · عمال الواجهة: نشِط {_depth['active']} · طابور {_depth['queued']}\n")
    except Exception:
        valve = ""
    color_state = "✅ مفعّلة بالكامل" if kb._HAS_STYLE else "⚠️ تحتاج تحديث python-telegram-bot>=22.7"
    await update.effective_message.reply_text(
        f"🩺 <b>فحص سريع — {config.BRAND}</b>\n"
        f"<blockquote>◆ الإصدار: <b>v{config.VERSION}</b>\n"
        f"◆ المحرك: {engine}\n"
        f"◆ قاعدة البيانات: {db_state}\n"
        f"◆ وضع الأزرار: {ui_mode} · الألوان: {color_state}\n"
        f"◆ مكتبة تلغرام: PTB v{getattr(_tg, '__version__', '?')} · مدة التشغيل: {up_txt}\n"
        f"{valve}</blockquote>\n"
        "✅ معالج الأزرار مفعّل في هذه النسخة.\n"
        "<i>إذا لم يرد هذا الأمر أصلاً، فالنسخة العاملة على الاستضافة قديمة — أعد رفع الملفات الجديدة وأعد التشغيل.</i>",
        parse_mode=ParseMode.HTML)
    await afn.run(audit_log.log, uid, "ping")


async def update_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """v6.16.0 — التحديث الذاتي الفاخر من داخل تلغرام (الإدارة فقط).

    الأوضاع المدعومة:
      * /update              ← التحديث لأحدث إصدار منشور على GitHub
      * /update v6.14.1      ← تثبيت إصدار محدد (ترقية أو رجوع لإصدار سابق أو إعادة تثبيت)
      * /update list         ← عرض أحدث الإصدارات بأزرار تثبيت وتراجع فوري
      * /update rollback     ← تراجع فوري لآخر نسخة محفوظة محلياً (حتى بلا إنترنت)
    """
    if not is_private_user_update(update):
        return
    uid = update.effective_user.id
    if uid != config.ADMIN_ID:
        await afn.run(audit_log.log, uid, "security:update_command_denied")
        await update.effective_message.reply_text("⛔ هذا الأمر للإدارة المخولة فقط.")
        return
    import updater
    from fysb.services import update_notices
    update_bot = getattr(context, "bot", None)
    args = list(getattr(context, "args", None) or [])
    arg = (args[0].strip() if args else "")
    arg_l = arg.lower()

    # --- 1) List available versions with 1-tap buttons -----------------------
    if arg_l in ("list", "versions", "ls", "الإصدارات", "اصدارات"):
        msg = await update.effective_message.reply_text(
            "🔎 <b>جارٍ جلب قائمة الإصدارات من GitHub...</b>",
            parse_mode=ParseMode.HTML)
        releases = await asyncio.to_thread(updater.list_releases, 8)
        snaps = await asyncio.to_thread(updater.list_rollback_snapshots)
        lines = [
            "🔄 <b><u>إدارة إصدارات البوت</u></b>",
            f"<blockquote>◆ الإصدار الحالي: <b>v{safe(config.VERSION)}</b>",
        ]
        if snaps:
            lines.append(f"◆ نسخة تراجع محلية جاهزة: <b>v{safe(updater.snapshot_version(snaps[0]))}</b>")
        lines.append("</blockquote>")
        rows_kb = []
        if releases:
            lines.append("<b>الإصدارات المتاحة على GitHub (اضغط للتثبيت أو الرجوع):</b>")
            for rel in releases[:8]:
                tag = rel["tag"]
                ver = updater.display_tag(tag)
                is_cur = updater.parse_version(tag) == updater.parse_version(config.VERSION)
                mark = "✅ الحالي" if is_cur else ("⬆️ أحدث" if updater.is_newer(tag, config.VERSION) else "⬇️ سابق")
                lines.append(f"  • <code>/update {safe(tag)}</code> — {mark}")
                rows_kb.append([kb.btn(
                    f"{'🔄 إعادة تثبيت' if is_cur else ('⬆️ ترقية' if updater.is_newer(tag, config.VERSION) else '⬇️ رجوع')} v{ver}",
                    f"a:updver:{tag}",
                    style="success" if updater.is_newer(tag, config.VERSION) else ("primary" if not is_cur else ""),
                )])
                rows_kb.append([kb.btn(f"📋 إصلاحات وتحسينات {ver}", f"a:updnotes:{tag}", style="primary")])
        else:
            lines.append("⚠️ تعذّر جلب قائمة GitHub حالياً — يمكنك كتابة <code>/update v6.14.1</code> مباشرة أو استخدام التراجع المحلي.")
        if snaps:
            rows_kb.append([kb.btn(
                f"↩️ تراجع فوري للنسخة السابقة (v{updater.snapshot_version(snaps[0])})",
                "a:updrollback",
                style="danger",
            )])
        rows_kb.append([kb.btn("📚 أرشيف جميع الإصدارات", "a:updates", style="primary")])
        lines.append("\n<i>مثال سريع للرجوع لأي إصدار: <code>/update v6.14.1</code></i>")
        await _send_guarded(msg.edit_text, "\n".join(lines), kb.InlineKeyboardMarkup(rows_kb) if rows_kb else None)
        return

    # --- 2) Instant offline rollback to previous local snapshot --------------
    if arg_l in ("rollback", "back", "prev", "تراجع", "رجوع"):
        msg = await update.effective_message.reply_text(
            "↩️ <b>جارٍ استعادة النسخة السابقة المحفوظة محلياً...</b>\n"
            f"◆ الإصدار الحالي: v{config.VERSION}",
            parse_mode=ParseMode.HTML)
        res = await asyncio.to_thread(updater.rollback_update)
        if res.get("status") == "rolled_back":
            await afn.run(audit_log.log, uid,
                          f"self_update_rollback:{res.get('local')}->{res.get('restored_version')}")
            await msg.edit_text(
                f"✅ <b>تم التراجع بنجاح إلى الإصدار v{safe(res.get('restored_version'))}.</b>\n"
                f"◆ الملفات المستعادة: {res.get('files', 0)}\n"
                "♻️ إعادة تشغيل البوت الآن — جاهز خلال لحظات.\n"
                "<i>بعد الإقلاع أرسل /ping للتحقق من الإصدار.</i>",
                parse_mode=ParseMode.HTML)
            await asyncio.sleep(1.5)
            updater.restart()
            return
        await afn.run(audit_log.log, uid, f"self_update_rollback:error:{str(res.get('detail', ''))[:80]}")
        await msg.edit_text(
            "⚠️ <b>تعذّر التراجع المحلي.</b>\n"
            f"◆ السبب: {safe(res.get('detail') or 'غير معروف')}\n"
            "<i>يمكنك الرجوع لأي إصدار من GitHub مباشرة: <code>/update v6.14.1</code></i>",
            parse_mode=ParseMode.HTML)
        return

    # --- 3) Pin / install a specific version (upgrade, downgrade, reinstall) -
    if arg:
        norm = updater.normalize_tag(arg)
        if not norm:
            await update.effective_message.reply_text(
                "⚠️ <b>صيغة أمر التحديث غير معروفة.</b>\n"
                "<blockquote>◆ أحدث إصدار: <code>/update</code>\n"
                "◆ إصدار محدد: <code>/update v6.14.1</code>\n"
                "◆ قائمة الإصدارات: <code>/update list</code>\n"
                "◆ تراجع فوري: <code>/update rollback</code></blockquote>",
                parse_mode=ParseMode.HTML)
            return
        msg = await update.effective_message.reply_text(
            f"🔎 <b>جارٍ جلب وتثبيت الإصدار {safe(norm)}...</b>\n"
            f"◆ الإصدار الحالي: v{config.VERSION}\n"
            "<i>سيتم حفظ نسخة تراجع تلقائية قبل التثبيت دون المساس بـ .env أو قاعدة البيانات.</i>",
            parse_mode=ParseMode.HTML)
        res = await update_notices.install(update_bot, norm, True)
    else:
        # --- 4) Default: upgrade to latest GitHub release --------------------
        msg = await update.effective_message.reply_text(
            "🔎 <b>جارٍ فحص الإصدار الأحدث على GitHub...</b>\n"
            f"◆ الإصدار الحالي: v{config.VERSION}",
            parse_mode=ParseMode.HTML)
        res = await update_notices.install(update_bot)

    status = res.get("status")
    if status == "updated":
        direction = res.get("direction") or "upgrade"
        dir_label = {
            "downgrade": "⬇️ تم الرجوع وتثبيت الإصدار",
            "reinstall": "🔄 تمت إعادة تثبيت الإصدار",
        }.get(direction, "✅ تم تنزيل وتثبيت الإصدار")
        sha_line = update_notices.summary(res)
        sha_line += "◆ بصمة SHA-256: ✅ موثّقة\n" if res.get("sha256_verified") else ""
        bak_line = (f"◆ نسخة تراجع محفوظة: <code>{safe(res.get('rollback_backup'))}</code>\n"
                    if res.get("rollback_backup") else "")
        await afn.run(audit_log.log, uid,
                      f"self_update:{direction}:{res.get('local')}->{res.get('remote')}")
        await msg.edit_text(
            f"<b>{dir_label} v{safe(updater.display_tag(res.get('remote')))} بنجاح.</b>\n"
            f"◆ الملفات المثبتة: {res.get('files', 0)}\n"
            f"{sha_line}{bak_line}"
            "♻️ إعادة تشغيل البوت الآن — جاهز خلال لحظات.\n"
            "<i>بعد الإقلاع أرسل /ping للتحقق من الإصدار، وللتراجع أرسل /update rollback.</i>",
            parse_mode=ParseMode.HTML)
        await asyncio.sleep(1.5)     # الوقت اللازم لتوصيل الرد قبل استبدال العملية
        updater.restart()            # استبدال فوري للعملية — لا يعود
        return
    if status == "no_update":
        await afn.run(audit_log.log, uid, "self_update:no_update")
        await msg.edit_text(
            "🟢 <b>أنت على أحدث إصدار بالفعل.</b>\n"
            f"◆ المحلي: v{safe(res.get('local'))}\n"
            f"◆ الأحدث على GitHub: v{safe(updater.display_tag(res.get('remote')))}\n"
            "<i>لعرض كل الإصدارات أو الرجوع لإصدار سابق: <code>/update list</code> أو <code>/update v6.14.1</code></i>",
            parse_mode=ParseMode.HTML)
        return
    await afn.run(audit_log.log, uid, f"self_update:error:{str(res.get('detail', ''))[:80]}")
    await msg.edit_text(
        "⚠️ <b>تعذّر التحديث الآن — الإصدار الحالي ما زال يعمل بشكل طبيعي.</b>\n"
        f"◆ الإصدار الحالي: v{safe(res.get('local'))}\n"
        f"◆ السبب: {safe(res.get('detail') or 'غير معروف')}\n"
        "<i>جرّب <code>/update list</code> لعرض الإصدارات أو <code>/update rollback</code> للتراجع المحلي.</i>",
        parse_mode=ParseMode.HTML)


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_private_user_update(update):
        return
    uid = update.effective_user.id
    if uid != config.ADMIN_ID:
        await afn.run(audit_log.log, uid, "security:admin_command_denied")
        await update.effective_message.reply_text("⛔ هذا الأمر للإدارة المخولة فقط.")
        return
    txt, emblem, new_tag = await _admin_home_delivery_parts()
    await _send_update_emblem_photo(context.bot, uid, txt, emblem)
    try:
        from fysb.handlers.bottom_kb import ensure_admin_bottom_keyboard
        await ensure_admin_bottom_keyboard(context.bot, uid)
    except Exception:
        pass  # the keyboard never blocks the home card
    from fysb.handlers.bottom_kb import home_markup_for_tag
    sent = await _send_guarded(
        update.effective_message.reply_text,
        txt,
        home_markup_for_tag(new_tag),
    )
    if sent is not None:
        register_panel(getattr(sent, "chat_id", None), getattr(sent, "message_id", None))


async def backup_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_private_user_update(update):
        return
    uid = update.effective_user.id
    if uid != config.ADMIN_ID:
        await update.effective_message.reply_text("⛔ هذا الأمر للإدارة فقط.")
        return
    from fysb.services import backup as backup_service
    try:
        dest = await afn.run(backup_service.quick_db_snapshot, "admin")
        if dest is None:
            await update.effective_message.reply_text(
                "⏳ قاعدة البيانات مشغولة حالياً — تعذر أخذ نسخة لحظية الآن. حاول بعد قليل.")
            return
        with open(dest, "rb") as f:
            await update.effective_message.reply_document(f, filename=dest.name)
        await afn.run(audit_log.log, uid, f"database_backup:{dest.name}")
        await update.effective_message.reply_text(
            f"✅ تم إنشاء النسخة الاحتياطية ({dest.stat().st_size // 1024} KB) وإرسالها.")
    except Exception:
        log.exception("backup failed")
        await update.effective_message.reply_text("❌ فشل إنشاء النسخة الاحتياطية. راجع السجل.")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    global conflict_detected
    err = context.error
    # --- Double-instance conflict (Telegram enforces one getUpdates per token).
    #     Instead of spamming tracebacks forever, announce it ONCE with the exact
    #     remedy and shut down gracefully (post_shutdown still runs).
    if isinstance(err, Conflict):
        if not conflict_detected:
            conflict_detected = True
            log.critical("Telegram Conflict: another bot instance is polling with this token")
            print()
            print("⛔ " + "=" * 58)
            print("⛔ يوجد نسخة أخرى من البوت تعمل الآن بنفس BOT_TOKEN.")
            print("   تلغرام يسمح بنسخة واحدة فقط تستقبل التحديثات (getUpdates).")
            print("   ➜ أوقف النسخة الأخرى أولاً (على هذا الجهاز أو على الجهاز/السيرفر الآخر):")
            print("      • ابحث عن العملية:  ps aux | grep main.py")
            print("      • أوقفها:           kill <PID>")
            print("   ➜ ثم أعد التشغيل:    ./INSTALL_AND_RUN.sh")
            print("⛔ " + "=" * 58)
            try:
                context.application.stop_running()  # documented graceful stop
            except Exception:
                pass
        return
    # v8.14.14 — the guard's last net: ANY unhandled error PTB delivers here
    # (including one raised before/around the dispatcher armor) lands in the
    # eye with the real traceback — and the callback spinner is cleared.
    try:
        q = getattr(update, "callback_query", None)
        if q is not None:
            import traceback as _tb
            from fysb.services import ui_diagnostics
            uid = getattr(getattr(q, "from_user", None), "id", 0) or 0
            tb_txt = "".join(_tb.format_exception(type(err), err, err.__traceback__))[-1200:] if err else ""
            await afn.run(ui_diagnostics.record, "RAW", uid, q.data or "",
                          f"{type(err).__name__}: {err}\n{tb_txt}", None)
            try:
                await asyncio.wait_for(q.answer(), 1.0)
            except Exception:
                pass
    except Exception:
        pass
    log.error("Unhandled application error", exc_info=err)
    try:
        # v8.0.1: NEVER post error replies into Telegram channels or groups!
        if is_private_user_update(update) and hasattr(update, "effective_message") and update.effective_message:
            await update.effective_message.reply_text("⚠️ حدث خطأ غير متوقع. أعد المحاولة.")
    except Exception:
        pass
