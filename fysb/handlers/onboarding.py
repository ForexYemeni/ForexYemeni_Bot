"""v8.29.0 — «الاستقبال الرسمي» handlers: the user tour + the ADMIN control room.

Admin authority (the owner decree): EVERYTHING is editable from the admin
account, luxuriously — each stage's title, text, photo/video + captions,
a preview-as-user mode, per-user resend, the master switch, the completion
reward, and the live drop-off funnel.
"""
from __future__ import annotations

from fysb import afn, db
from fysb.config import log
from fysb.ui import keyboards as kb
from fysb.theme import esc
from fysb.services import onboarding as ob


def _progress(n: int) -> str:
    filled = "▰" * n + "▱" * (ob.STAGES_COUNT - n)
    return f"<blockquote>📍 <b>الجولة التتويجية</b> — المرحلة {n} من {ob.STAGES_COUNT}\n{filled}</blockquote>"


def _stage_keyboard(n: int, extra_rows: list | None = None) -> "kb.InlineKeyboardMarkup":
    """Tour stage keyboard. extra_rows (the stage-5 strategy grid) ride FIRST
    so the nav row stays reachable even when the bottom-board conversion caps
    the row count."""
    rows = list(extra_rows or [])
    if n == 1:
        rows.append([kb.btn("🚀 ابدأ الجولة 👑", "u:onb:next:1", style="success"),
                     kb.btn("تخطّي", "u:onb:skip", style="primary")])
    elif n < ob.STAGES_COUNT:
        rows.append([kb.btn("التالي 👑", f"u:onb:next:{n}", style="success"),
                     kb.btn("تخطّي الجولة", "u:onb:skip", style="primary")])
    else:
        rows.append([kb.btn("🏁 إتمام الجولة — افتح حسابك", f"u:onb:next:{n}", style="success")])
    if 1 < n <= ob.STAGES_COUNT:
        rows.append([kb.btn("↩️ السابق", f"u:onb:back:{n}")])
    return kb.user_nav(rows)


async def _deliver(q, text: str, markup, bot) -> None:
    """THE platform delivery law (v8.14.16 owner verdict): pages go out as a
    FRESH message via common.render — NEVER an in-place edit. Raw
    edit_message_text "succeeds" invisibly on scrolled chats and the owner
    sees a dead button; render's guarded fresh reply + style fallback can
    never strand a press."""
    from fysb.handlers.common import render
    await render(q, text, markup, bot)


def _strat_label(code: str, title: str) -> str:
    t = (title or "").strip()
    if not t or t.upper() == code.upper():
        return code
    return f"{code} · {t}"[:42]


async def _send_photo_card(bot, uid: int, stage: dict, text: str, markup) -> None:
    """Send a stage: with its admin-attached photo/video when present."""
    mt, fid = (stage.get("media_type") or "").lower(), (stage.get("media_file_id") or "").strip()
    caption = text + (f"\n\n<i>{esc(stage.get('media_caption') or '')}</i>"
                      if stage.get("media_caption") else "")
    if fid and mt in ("photo", "video", "animation"):
        try:
            if mt == "photo":
                await bot.send_photo(uid, fid, caption=caption, parse_mode="HTML",
                                     reply_markup=markup)
            elif mt == "video":
                await bot.send_video(uid, fid, caption=caption, parse_mode="HTML",
                                     reply_markup=markup)
            else:
                await bot.send_animation(uid, fid, caption=caption, parse_mode="HTML",
                                         reply_markup=markup)
            return
        except Exception as e:
            log.warning("onboard media send failed stage=%s: %s", stage.get("n"), e)
    await bot.send_message(uid, caption, parse_mode="HTML", reply_markup=markup)


async def _live_example_block() -> str:
    """Stage 4: the LATEST REAL signal from the platform archive, rendered
    honestly — or an honest placeholder when the archive is still empty."""
    try:
        r = await afn.run(ob.latest_signal_row)
        if not r:
            return ("<blockquote>▎📭 أول إشارة حية تُولد على المنصة ستظهر بطاقتها هنا — "
                    "ولا مثال مصطنع قبل ذلك (عهد الصدق).</blockquote>")
        from fysb.ui.cards import render_signal_card
        sig = dict(r)
        seq = 1
        try:
            from fysb.engines.tracker import seq_of
            seq = seq_of(int(sig["id"]))
        except Exception:
            pass
        card = render_signal_card(sig, user_view=True)
        return ("▎—— <b>مثال حي</b> من آخر إشارات المنصة (رقمها في مركز الإشارات: "
                f"#{seq}) ——\n" + card + "\n")
    except Exception as e:
        log.warning("onboard live example failed: %s", e)
        return ""


async def _live_strat_block(uid: int) -> tuple[str, list]:
    """Stage 5 (owner redesign): the wall of truncated one-liners is GONE.
    A compact count line + a FULL-NAME button grid; every tap opens the
    complete explanation (identity page) with smooth prev/next navigation.
    TRUE identities only — no percentages (standing decree)."""
    strats = await afn.run(ob.live_strategies)
    if not strats:
        return "<blockquote>▎⛔ لا توجد استراتيجيات مفعلة حالياً — تُفتح تلقائياً عند اكتمال محركاتها.</blockquote>", []
    intro = (f"▎🧩 <b>{len(strats)} منهجية منفذة فعلاً في محركك الآن</b> —\n"
             "▎اضغط أي واحدة بالأسفل لتقرأ <b>شرحها الكامل</b>: ما هي، وكيف يدخلها "
             "المحرك ميكانيكياً خطوة بخطوة.")
    rows = []
    for i in range(0, len(strats), 2):
        rows.append([kb.btn(_strat_label(s["code"], s["title"]), f"u:onb:strat:{s['code']}")
                     for s in strats[i:i + 2]])
    return intro, rows


async def _live_plan_block(uid: int) -> str:
    """Stage 6: the user's LIVE scope from plan_live_scope — no invention."""
    from fysb.services import subscriptions as subs
    plan = await afn.run(subs.plan_for, uid)
    scope = await afn.run(subs.plan_live_scope, plan)
    m, t, s = scope["markets"], scope["tfs"], scope["strats"]
    mk = " · ".join(m[:8]) + (f" (+{len(m) - 8} أخرى)" if len(m) > 8 else "")
    return ("<blockquote>"
            f"▎💠 الباقة: <b>{esc(plan['title'])}</b> [{esc((plan.get('code') or 'FREE').upper())}]\n"
            f"▎🌐 الأسواق الحية لك ({len(m)}): <code>{esc(mk or '—')}</code>\n"
            f"▎⏱ الأطر ({len(t)}): <code>{esc(' · '.join(t) or '—')}</code>\n"
            f"▎🧠 الاستراتيجيات ({len(s)}): <code>{esc(' · '.join(s) or '—')}</code>\n"
            f"▎📡 حد إشاراتك اليومي: <b>{int(plan.get('max_signals_per_day') or 0)}</b> · "
            f"🔬 حد التحليلات: <b>{int(plan.get('max_analyses_per_day') or 0)}</b>\n"
            f"⏳ ساعات تجربتك الممنوحة: <b>+{await afn.run(ob.reward_hours)}</b> عند إتمام هذه الجولة"
            "</blockquote>")


async def _stage_content(uid: int, n: int) -> tuple[str, "kb.InlineKeyboardMarkup"]:
    stage = await afn.run(ob.get_stage, n)
    text = stage["text"]
    if n == 4 and "{live_example}" in text:
        text = text.replace("{live_example}", await _live_example_block())
    markup = _stage_keyboard(n)
    if n == 5 and "{strat_list}" in text:
        block, strat_rows = await _live_strat_block(uid)
        text = text.replace("{strat_list}", block)
        if strat_rows:
            markup = _stage_keyboard(n, extra_rows=strat_rows)
    if n == 6 and "{plan_block}" in text:
        text = text.replace("{plan_block}", await _live_plan_block(uid))
    if n == ob.STAGES_COUNT and "{reward_line}" in text:
        h = await afn.run(ob.reward_hours)
        text = text.replace("{reward_line}",
                            ("🎁 <b>هدية الإتمام:</b> +" + str(h) + " ساعة تجربة مجانية تُضاف "
                             "لحسابك تلقائياً عند إتمام هذه الجولة (مرة واحدة).\n"
                             if h > 0 else ""))
    return f"{_progress(n)}\n\n{text}", markup


async def maybe_launch(uid: int, context) -> None:
    """Called from common.start AFTER the user panel + home card are delivered.
    Never blocks, never breaks start, never opens twice, skips blocked users."""
    if not await afn.run(ob.enabled):
        return
    step = await afn.run(ob.start_step, uid)
    if not step:
        return
    try:
        text, markup = await _stage_content(uid, step)
        resuming = step > 1
        header = ("🔄 <b>لديك جولة تعريفية غير مكتملة — نكمل من حيث توقفت</b>\n\n" if resuming else "")
        await _send_photo_card(context.bot, uid, await afn.run(ob.get_stage, step),
                               header + text, markup)
    except Exception:
        log.exception("onboard launch failed uid=%s", uid)


async def handle_user_onboarding(q, uid: int, action: str, context, bot) -> bool:
    """u:onb:* — next / skip / back / strat identity pages / strategy list.
    EVERY page rides common.render (fresh delivery — the platform law)."""
    parts = action.split(":")
    act = parts[1] if len(parts) > 1 else ""
    if act not in ("next", "skip", "back", "strat", "strats", "resume"):
        return False
    if not await afn.run(ob.enabled) and act != "strat":
        return True   # tour disabled mid-flight: swallow silently
    if act == "strat":
        return await _deliver_strategy_page(q, uid, parts[2] if len(parts) > 2 else "", bot)
    arg = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
    if act == "skip":
        await afn.run(ob.skip, uid)
        await _deliver(q,
            "👑 <b>تم إيقاف الجولة</b> — يمكنك دائماً استكشاف كل الأقسام من لوحتك السفلية.\n"
            "عند أي وقت تحتاج دليلاً، أرسل <code>/start</code>.", None, bot)
        return True
    if act in ("resume", "strats"):
        step = 5 if act == "strats" else (await afn.run(ob.start_step, uid) or 1)
        text, markup = await _stage_content(uid, step)
        await _deliver(q, text, markup, bot)
        return True
    if act == "back":
        n = max(1, arg - 1)
        await afn.run(ob.advance, uid, n)   # record honest step position
        text, markup = await _stage_content(uid, n)
        await _deliver(q, text, markup, bot)
        return True
    # act == "next": arg = the stage we were ON; move forward
    nxt = arg + 1
    if nxt > ob.STAGES_COUNT:
        completed = await afn.run(ob.complete, uid)
        granted = await afn.run(ob.grant_reward, uid) if completed else 0
        text = ("🏁 <b>أتممت الجولة التتويجية — أهلاً بك رسمياً في ForexYemeni</b>\n\n"
                "<blockquote>"
                "▎✅ تعرفت على محركك وأصله الصادق\n"
                "▎✅ قرأت شرح كل استراتيجية بلا تجميل\n"
                "▎✅ تعرف بالضبط ما تمنحه لك باقتك\n"
                "</blockquote>\n"
                + (f"🎁 <b>تمت إضافة +{granted} ساعة تجربة مجانية لحسابك.</b>\n" if granted else "")
                + "\nلوحتك السفلية هي مقرك الدائم — والسوق ينتظرك.")
        await _deliver(q, text, kb.user_nav([
            [kb.btn("⚡ إشارة الآن", "u:signow", style="success"),
             kb.btn("🔬 تحليل الآن", "u:analytics", style="primary")],
            [kb.btn("🧪 التداول التجريبي", "u:demo", style="success")],
        ]), bot)
        return True
    await afn.run(ob.advance, uid, nxt)
    text, markup = await _stage_content(uid, nxt)
    await _deliver(q, text, markup, bot)
    return True


async def _deliver_strategy_page(q, uid: int, code: str, bot) -> bool:
    """The FULL explanation of one strategy — plus SMOOTH navigation: flip
    through every live strategy with prev/next, or jump back to the list."""
    text = await afn.run(ob.strategy_identity_page, code)
    strats = await afn.run(ob.live_strategies)
    codes = [s["code"] for s in strats]
    rows: list = []
    if code in codes and len(codes) > 1:
        i = codes.index(code)
        pv, nx = strats[(i - 1) % len(codes)], strats[(i + 1) % len(codes)]
        rows.append([kb.btn(f"❮ {_strat_label(pv['code'], pv['title'])}"[:42],
                            f"u:onb:strat:{pv['code']}", style="primary"),
                     kb.btn(f"{_strat_label(nx['code'], nx['title'])} ❯"[:42],
                            f"u:onb:strat:{nx['code']}", style="primary")])
    rows.append([kb.btn("🧩 كل الاستراتيجيات", "u:onb:strats", style="primary"),
                 kb.btn("↩️ الجولة", "u:onb:resume")])
    await _deliver(q, text, kb.user_nav(rows), bot)
    return True


# ------------------------------------------------------------------ ADMIN
async def handle_admin(q, uid: int, act: str, arg: str, arg2: str, context, bot) -> None:
    ud = context.user_data
    if act == "onb":
        return await _panel(q, uid, context, bot)
    if act == "onbtoggle":
        new = not (await afn.run(ob.enabled))
        await afn.run(ob.set_enabled, new)
        from fysb.services import audit_log as _al
        await _al.log(uid, f"onboard_toggle:{new}")
        return await _panel(q, uid, context, bot)
    if act == "onbreward":
        h = await afn.run(ob.reward_hours)
        new = 0 if h <= 0 else 12
        await afn.run(ob.set_reward_hours, new)
        return await _panel(q, uid, context, bot)
    if act == "onbrewardset":
        ud["awaiting_onb_reward"] = True
        return await _edit_prompt(q, "⏳ أرسل <b>عدد ساعات</b> مكافأة الإتمام (رقم، 0 = بلا مكافأة، مثال: 12):", uid, bot)
    if act == "onbedit":
        n = int(arg or 1)
        return await _edit_menu(q, uid, n, bot)
    if act == "onbtitle":
        n = int(arg or 1)
        ud["awaiting_onb_title"] = n
        return await _edit_prompt(q, f"✏️ أرسل <b>العنوان الجديد</b> للمرحلة {n}:", uid, bot)
    if act == "onbtext":
        n = int(arg or 1)
        ud["awaiting_onb_text"] = n
        return await _edit_prompt(q, f"📝 أرسل <b>النص الجديد الكامل</b> للمرحلة {n} "
                                     "(HTML تيليجرام — المتغيرات الديناميكية: {live_example} · {strat_list} · "
                                     "{plan_block} · {reward_line} — أرسل «_» لإبقاء النص الحالي):", uid, bot)
    if act == "onbmedia":
        n = int(arg or 1)
        ud["awaiting_onb_media"] = n
        return await _edit_prompt(q, f"🖼 أرسل الآن <b>صورة أو فيديو أو GIF</b> للمرحلة {n} "
                                     "(مع تعليق اختياري في الكابشن — أرسل «حذف» لإزالة الوسائط):", uid, bot)
    if act == "onbreset":
        n = int(arg or 1)
        await afn.run(ob.reset_stage, n)
        return await _edit_menu(q, uid, n, bot)
    if act == "onbpreview":
        n = int(arg or 1)
        text, markup = await _stage_content(uid, n)
        await _send_photo_card(bot, uid, await afn.run(ob.get_stage, n), text, markup)
        return
    if act == "onbsend":
        ud["awaiting_onb_resend"] = True
        return await _edit_prompt(q, "📤 أرسل <b>رقم المستخدم الرقمي</b> لإعادة إطلاق الجولة له من المرحلة 1:", uid, bot)
    if act == "onbfunnel":
        return await _funnel(q, uid, bot)
    await _panel(q, uid, context, bot)


async def _edit_prompt(q, text: str, uid: int, bot) -> None:
    from fysb.handlers.common import render
    await render(q, text, kb.admin_nav([[kb.btn("❌ إلغاء", "a:onb", style="danger")]]), bot)


async def _panel(q, uid: int, context, bot) -> None:
    from fysb.handlers.common import render
    on = await afn.run(ob.enabled)
    h = await afn.run(ob.reward_hours)
    f = await afn.run(ob.funnel)
    lines = [
        "👑 <b><u>الاستقبال الرسمي — غرفة التحكم</u></b>\n",
        f"▎🎛 الحالة: <b>{'🟢 مفعّل — الجولة تستقبل كل مستخدم جديد' if on else '⚪ متوقف — /start بالسلوك الأصلي'}</b>\n"
        f"▎🎁 مكافأة الإتمام: <b>{'+%d ساعة تجربة' % h if h > 0 else 'معطلة'}</b>\n",
        "<blockquote>"
        f"▎👣 بدأوا الجولة: <b>{f['started']}</b>\n"
        f"▎🏁 أكملوها: <b>{f['completed']}</b> · ⏭ تخطوها: <b>{f['skipped']}</b>\n"
        + " · ".join(f"M{k}: {v}" for k, v in f["per_step"].items())
        + "</blockquote>\n"
        "✏️ <b>حرر أي مرحلة</b> — العنوان، النص، الصورة/الفيديو، والمعاينة كالمستخدم:",
    ]
    rows = []
    for i in range(1, ob.STAGES_COUNT + 1):
        st = await afn.run(ob.get_stage, i)
        media_tag = " 🖼" if (st.get("media_file_id") or "").strip() else ""
        rows.append([kb.btn(f"{i}. {st['title'][:24]}{media_tag}", f"a:onbedit:{i}", style="primary")])
    rows.append([kb.btn("🎛 " + ("إيقاف الاستقبال" if on else "تفعيل الاستقبال"),
                        "a:onbtoggle", style="danger" if on else "success"),
                 kb.btn("🎁 المكافأة: " + ("+" + str(h) + "س" if h > 0 else "معطلة"),
                        "a:onbreward", style="success" if h > 0 else "primary")])
    rows.append([kb.btn("⏳ تعديل ساعات المكافأة", "a:onbrewardset"),
                 kb.btn("📤 إعادة الإرسال لمستخدم", "a:onbsend")])
    rows.append([kb.btn("📊 قمع التساقط (تحديث)", "a:onbfunnel", style="primary")])
    await render(q, "\n".join(lines), kb.admin_nav(rows), bot)


async def _edit_menu(q, uid: int, n: int, bot) -> None:
    st = await afn.run(ob.get_stage, n)
    media = "🖼 مرفقة" if (st.get("media_file_id") or "").strip() else "⚪ بلا وسائط"
    body = (f"✏️ <b><u>تحرير المرحلة {n} — {esc(st['title'])}</u></b>\n"
            f"<blockquote>▎📄 النص الحالي: <i>{esc((st['text'] or '')[:120])}…</i>\n"
            f"▎🖼 الوسائط: <b>{media}</b></blockquote>\n"
            "كل تعديل ينعكس فوراً على كل مستخدم جديد — والمعاينة تريك البطاقة كما يراها بالضبط:")
    rows = [
        [kb.btn("✏️ العنوان", f"a:onbtitle:{n}", style="primary"),
         kb.btn("📝 النص", f"a:onbtext:{n}", style="success")],
        [kb.btn("🖼 الصورة/الفيديو", f"a:onbmedia:{n}"),
         kb.btn("👁 معاينة كالمستخدم", f"a:onbpreview:{n}", style="primary")],
        [kb.btn("♻️ استعادة النص الافتراضي", f"a:onbreset:{n}", style="danger")],
    ]
    if n < ob.STAGES_COUNT:
        rows.append([kb.btn(f"↩️ المرحلة التالية ({n + 1})", f"a:onbedit:{n + 1}")])
    if n > 1:
        rows.append([kb.btn(f"⬅️ المرحلة السابقة ({n - 1})", f"a:onbedit:{n - 1}")])
    rows.append([kb.btn("↩️ غرفة التحكم", "a:onb")])
    from fysb.handlers.common import render
    await render(q, body, kb.admin_nav(rows), bot)


async def _funnel(q, uid: int, bot) -> None:
    f = await afn.run(ob.funnel)
    lines = ["📊 <b><u>قمع الاستقبال الرسمي — الحي</u></b>\n",
             f"<blockquote>▎👣 بدأوا: <b>{f['started']}</b> · 🏁 أكملوا: <b>{f['completed']}</b> · "
             f"⏭ تخطوا: <b>{f['skipped']}</b></blockquote>\n"
             "📍 <b>واقفون عند كل مرحلة الآن:</b>\n<blockquote>"]
    lines += [f"▎M{k} — {ob.STAGE_TITLES[k - 1][:30]}: <b>{v}</b>" for k, v in f["per_step"].items()]
    lines.append("</blockquote>")
    from fysb.handlers.common import render
    await render(q, "\n".join(lines), kb.admin_nav([[kb.btn("↩️ غرفة التحكم", "a:onb")]]), bot)


# ------------------------------------------------------------- text/media
async def handle_admin_text(update, context, uid: int, text: str) -> bool:
    ud = context.user_data
    n = ud.pop("awaiting_onb_title", None)
    if n is not None:
        n = int(n)
        await afn.run(ob.update_stage, n, title=text)
        await update.effective_message.reply_text(f"✅ حُدّث عنوان المرحلة {n}.", parse_mode="HTML")
        return True
    if ud.pop("awaiting_onb_reward", None):
        try:
            h = max(0, int(float(text)))
            await afn.run(ob.set_reward_hours, h)
            await update.effective_message.reply_text(
                f"✅ مكافأة الإتمام الآن: <b>{'+%d ساعة تجربة' % h if h > 0 else 'معطلة'}</b>.",
                parse_mode="HTML")
        except ValueError:
            ud["awaiting_onb_reward"] = True
            await update.effective_message.reply_text("❌ أرسل رقماً صحيحاً (مثال: 12 أو 0 للإلغاء).")
        return True
    if ud.pop("awaiting_onb_resend", None):
        try:
            target = int(text.strip())
        except ValueError:
            await update.effective_message.reply_text("❌ أرسل رقم مستخدم رقمي (مثال: 990101).")
            return True
        ok = await afn.run(ob.relaunch, target)
        await update.effective_message.reply_text(
            f"{'✅ أُعيد إطلاق الجولة للمستخدم ' + str(target) + ' — سيراها عند /start القادم.' if ok else '⚠️ المستخدم غير موجود.'}",
            parse_mode="HTML")
        return True
    n = ud.get("awaiting_onb_text")
    if n:
        n = int(n)
        if text.strip() == "_":
            ud.pop("awaiting_onb_text", None)
            await update.effective_message.reply_text("↩️ أُبقي النص الحالي دون تغيير.")
            return True
        await afn.run(ob.update_stage, n, text=text)
        ud.pop("awaiting_onb_text", None)
        await update.effective_message.reply_text(
            f"✅ حُدّث نص المرحلة {n} — ينعكس فوراً على كل مستخدم جديد.\n"
            "استخدم 👁 المعاينة من قائمة التحرير لرؤيتها كما يراها المستخدم.",
            parse_mode="HTML")
        return True
    return False


async def handle_admin_photo(update, context, uid: int) -> bool:
    ud = context.user_data
    n = ud.pop("awaiting_onb_media", None)
    if n is None:
        return False
    n = int(n)
    photo = update.effective_message.photo[-1]
    caption = (update.effective_message.caption or "").strip()
    await afn.run(ob.update_stage, n, media_type="photo", media_file_id=photo.file_id,
                  media_caption=caption)
    await update.effective_message.reply_text(
        f"✅ أُرفقت الصورة بالمرحلة {n}" + (" مع التعليق." if caption else "."),
        parse_mode="HTML")
    return True


async def handle_admin_media(update, context, uid: int) -> bool:
    """Video/animation attachments ride the media handler."""
    ud = context.user_data
    n = ud.pop("awaiting_onb_media", None)
    if n is None:
        return False
    n = int(n)
    msg = update.effective_message
    if msg.video:
        mt, fid = "video", msg.video.file_id
    elif msg.animation:
        mt, fid = "animation", msg.animation.file_id
    else:
        return False
    caption = (msg.caption or "").strip()
    await afn.run(ob.update_stage, n, media_type=mt, media_file_id=fid, media_caption=caption)
    await update.effective_message.reply_text(
        f"✅ أُرفق الـ{('فيديو' if mt == 'video' else 'GIF')} بالمرحلة {n}.", parse_mode="HTML")
    return True
