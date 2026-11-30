"""v8.17.7 — «الدورة الملكية الذاتية» — the owner's decree for the royal
True Analysis studio:

a SINGLE self-driving cycle: analysis → (instant signal OR staged radar) →
tracking → the tracking ENDS (completed/invalidated/expired) → optional
cooldown → a NEW analysis → and so on, forever, until the owner stops it.

One cycle at a time (the royal single-flight law). Every decision is honest
and audited; the market-closed shield, news guard and anti-chase filters of
the radar itself stay untouched — the cycle only WAITS when the market is
closed, never fabricates a cycle.

Owner controls (all in the True Analysis studio):
  ▶️/⏹ enable · market mode fixed|rotation|auto_best · symbols set ·
  timeframe · cooldown minutes (0=fresh) · completion rule (always cycle |
  only after a REAL signal) · daily cap · delivery channels (from the
  channels registry + any new ones added there).
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta, timezone

from fysb import config, db, instruments
from fysb.engines import market_data
from fysb.services import true_analysis as ta

log = logging.getLogger(__name__)

STATE_IDLE, STATE_TRACKING, STATE_COOLDOWN = "IDLE", "TRACKING", "COOLDOWN"
_DEFAULTS = {
    "ta_cycle_enabled": "0",
    "ta_cycle_mode": "auto_best",          # fixed | rotation | auto_best
    "ta_cycle_symbols": "XAUUSD,BTCUSD",   # CSV for fixed/rotation pools
    "ta_cycle_rotation_idx": "0",
    "ta_cycle_tf": "H1",
    "ta_cycle_strategy": "ALL",            # "" or a methodology code; ALL = full desk
    "ta_cycle_cooldown_min": "15",         # 0 => a new analysis immediately
    "ta_cycle_complete": "always",         # always | signal_only
    "ta_cycle_cap_daily": "12",
    "ta_cycle_channels": "[]",             # JSON list of chat_id strings
    "ta_cycle_state": STATE_IDLE,
    "ta_cycle_monitor_id": "0",
    "ta_cycle_symbol": "",
    "ta_cycle_cooldown_until": "",
    "ta_cycle_done_date": "",
    "ta_cycle_done_count": "0",
    "ta_cycle_cap_notified": "0",
    "ta_cycle_last_note": "",
}
_FINISHED = ("COMPLETED", "INVALIDATED", "EXPIRED", "CANCELLED")

# v8.17.17 — «ضد طوفان التحليلات»: machine-level rate floors that NO setting
# can bypass. cooldown_min=0 + cap 0 used to mean «a fresh analysis every
# 60-second tick» — a machinegun of card+chart posts to every selected
# channel (the owner's flood report). A cycle analysis may now start at most
# once per _CYCLE_MIN_GAP_S, and any chat receives at most one cycle
# ANALYSIS per _ANALYSIS_CHAT_GAP_S (short completion notices are exempt).
_CYCLE_MIN_GAP_S = 300.0
_ANALYSIS_CHAT_GAP_S = 240.0
_LAST_CYCLE_START: dict = {"t": 0.0}
_LAST_ANALYSIS_SEND: dict[str, float] = {}


def _get(key: str) -> str:
    return db.get_setting(key, _DEFAULTS.get(key, ""))


def _set(key: str, value) -> None:
    db.set_setting(key, str(value))


def get_settings() -> dict:
    d = {k: _get(k) for k in _DEFAULTS}
    d["symbols"] = [s.strip().upper() for s in _get("ta_cycle_symbols").split(",") if s.strip()]
    try:
        d["channels"] = json.loads(_get("ta_cycle_channels") or "[]")
    except Exception:
        d["channels"] = []
    d.pop("ta_cycle_symbols"), d.pop("ta_cycle_channels")
    return d


def update(actor: int, **kv) -> dict:
    """Validated cycle-control writes — every change audited."""
    known = {"ta_cycle_mode", "ta_cycle_symbols", "ta_cycle_tf", "ta_cycle_cooldown_min",
             "ta_cycle_complete", "ta_cycle_cap_daily", "ta_cycle_channels",
             "ta_cycle_enabled", "ta_cycle_strategy"}
    if "ta_cycle_strategy" in kv:
        v = (kv["ta_cycle_strategy"] or "ALL").strip().upper()
        if v != "ALL" and v:
            from fysb.engines.strategies import REGISTRY
            if v not in REGISTRY:
                raise RuntimeError(f"منهجية غير معروفة: {v}")
        kv["ta_cycle_strategy"] = v or "ALL"
    for k, v in kv.items():
        if k not in known:
            raise RuntimeError(f"إعداد دورة غير معروف: {k}")
        _set(k, v)
    from fysb.services import audit
    try:
        audit.log(actor, f"ta_cycle_update:{json.dumps(kv, ensure_ascii=False)[:180]}")
    except Exception:
        pass
    return get_settings()


def snapshot() -> dict:
    """The live cycle state for the studio page — nothing invented."""
    st = get_settings()
    mon = None
    mid = int(_get("ta_cycle_monitor_id") or 0)
    if mid:
        with db.conn() as c:
            r = c.execute("SELECT id, symbol, status, signal_id, updated_at "
                          "FROM analysis_monitors WHERE id=?", (mid,)).fetchone()
        mon = dict(r) if r else None
    return {"settings": st, "state": _get("ta_cycle_state"),
            "symbol": _get("ta_cycle_symbol"), "monitor": mon,
            "cooldown_until": _get("ta_cycle_cooldown_until"),
            "done_count": int(_get("ta_cycle_done_count") or 0),
            "cap": int(st["ta_cycle_cap_daily"] or 0),
            "last_note": _get("ta_cycle_last_note")}


def _today() -> str:
    return config.now()[:10]


def _note(text: str) -> None:
    _set("ta_cycle_last_note", text[:220])


def _channels_ids() -> list[str]:
    try:
        ids = json.loads(_get("ta_cycle_channels") or "[]")
        return [str(x) for x in ids if str(x).strip()]
    except Exception:
        return []


def _pick_symbol() -> str:
    st = get_settings()
    pool = st["symbols"] or ["XAUUSD"]
    mode = st["ta_cycle_mode"]
    if mode == "auto_best":
        try:
            since = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
            with db.conn() as c:
                r = c.execute("SELECT symbol, MAX(score) ms FROM signals "
                              "WHERE created_at>=? GROUP BY symbol "
                              "ORDER BY ms DESC LIMIT 1", (since,)).fetchone()
            if r and str(r["symbol"]).upper() in pool:
                return str(r["symbol"]).upper()
        except Exception:
            pass
        # honest fallback: the rotation pool carries the choice
    if mode == "rotation":
        try:
            idx = int(_get("ta_cycle_rotation_idx") or 0) % len(pool)
        except Exception:
            idx = 0
        _set("ta_cycle_rotation_idx", idx + 1)
        return pool[idx]
    return pool[0]                       # fixed — and the auto_best fallback


async def _send_to_channels(bot, text: str, an: dict | None = None, row: dict | None = None) -> int:
    """The analysis (luxury chart + card) and later notices reach the EXACT
    channels the owner selected — explicit sends, nothing scheduled-blind.
    v8.17.17: an ANALYSIS payload (an is not None) is skipped for a chat that
    received one less than _ANALYSIS_CHAT_GAP_S ago — no chat ever gets a
    wall of analyses; short notices always pass."""
    sent = 0
    if an is not None:
        try:
            from fysb.ui import charts as _charts
        except Exception:
            _charts = None
    now_m = time.monotonic()
    for cid in _channels_ids():
        try:
            if an is not None:
                # v8.17.17 hotfix: «never sent» is an explicit None sentinel —
                # a 0.0 default reads as «sent at boot» and on a freshly
                # started process (monotonic < gap) the FIRST analysis to a
                # channel is silently dropped (exposed by CI runners, real
                # for any newly deployed bot).
                last = _LAST_ANALYSIS_SEND.get(str(cid))
                if last is not None and (now_m - last) < _ANALYSIS_CHAT_GAP_S:
                    log.info("ta_cycle anti-flood: analysis send to %s skipped (%.0fs < gap %.0fs)",
                             cid, now_m - last, _ANALYSIS_CHAT_GAP_S)
                    continue
                _LAST_ANALYSIS_SEND[str(cid)] = now_m
            # the CARD TEXT lands first — a chart-render hiccup never blocks it
            await bot.send_message(chat_id=cid, text=text, parse_mode="HTML")
            sent += 1
            if an is not None and _charts is not None:
                try:
                    await _charts.send_analysis_chart_photo(bot, cid, an, market_row=row)
                except Exception as e:
                    log.warning("ta_cycle channel chart skipped chat=%s: %s", cid, e)
        except Exception as e:
            log.warning("ta_cycle channel send failed chat=%s: %s", cid, e)
    return sent


async def _start_cycle_analysis(bot) -> None:
    """ONE honest analysis as the OWNER's account; the radar machinery
    (instant signal or staged monitor) then runs untouched by this cycle."""
    try:
        # the price gate before ANY new analysis — _pick_symbol is NOT called
        # here (it mutates rotation state); the gate is market-class scoped.
        from fysb.engines import price_gate as _pgate
        _pgate.assert_tradable("XAUUSD")
    except Exception as gexc:
        # the price gate pauses the cycle WITHOUT disabling it — it resumes
        # automatically once the market reference is proven again
        _note(f"أُجّلت الدورة بصدق — بوابة السعر: {str(gexc)[:150]}")
        return
    try:
        await _start_cycle_analysis_inner(bot)
    except Exception as e:
        # honest self-report — the cycle never dies silently
        log.exception("ta_cycle start failed")
        _set("ta_cycle_enabled", "0")
        _set("ta_cycle_state", STATE_IDLE)
        _note(f"توقفت بصدق: فشل بدء الدورة — {type(e).__name__}: {str(e)[:140]}")


async def _call_run_analysis(admin, sym, tf, strategy="ALL"):
    """Indirection hook — the royal seam tests patch deterministically."""
    from fysb.services import analytics as anl
    import asyncio as _aio
    return await _aio.to_thread(anl.run_analysis, admin, sym, tf, "", "", strategy,
                                enforce_plan=False)


async def _call_evaluate(admin, an):
    from fysb.services import true_analysis as ta
    import asyncio as _aio
    return await _aio.to_thread(ta.evaluate_on_analysis_created, admin, an)


async def _call_send_chart(bot, chat, an, row):
    from fysb.ui import charts as _charts
    await _charts.send_analysis_chart_photo(bot, chat, an, market_row=row)


async def _start_cycle_analysis_inner(bot) -> None:
    admin = config.ADMIN_ID
    acc = ta.has_access(admin)
    if not acc["active"]:
        ta.grant_access(admin, 0, actor=0)          # the owner's own feature
    sym = _pick_symbol()
    st = get_settings()
    tf = st["ta_cycle_tf"] or "H1"
    strategy = (st.get("ta_cycle_strategy") or "ALL").strip().upper() or "ALL"
    res = await _call_run_analysis(admin, sym, tf, strategy)
    if not res.get("ok"):
        _set("ta_cycle_enabled", "0")
        _set("ta_cycle_state", STATE_IDLE)
        _note(f"توقفت بصدق: تعذر تحليل {sym} — {str(res.get('error') or '')[:120]}")
        return
    an = res["analysis"]
    ta_res = await _call_evaluate(admin, an)
    mode = str(ta_res.get("mode") or "")
    row = None
    with db.conn() as c:
        r = c.execute("SELECT * FROM market_catalog WHERE UPPER(symbol)=?", (sym,)).fetchone()
        row = dict(r) if r else None
    from fysb.ui.cards import render_analysis_card
    try:
        card = render_analysis_card(an, market_row=row)
    except Exception as e:
        # a card-render hiccup must NEVER kill the cycle — honest fallback text
        log.warning("ta_cycle card render failed: %s", e)
        card = (f"👑 <b><u>تحليل ForexYemeni الحقيقي — {sym} · {tf}</u></b>\n"
                f"▎الانحياز: <b>{an.get('direction') or 'NEUTRAL'}</b> · جودة السياق: "
                f"<b>{an.get('quality') or 0}/100</b>\n"
                f"<i>الدرجة استيفاء شروط وليست احتمال فوز ولا ضمان ربح.</i>")
    count = int(_get("ta_cycle_done_count") or 0) + 1
    _set("ta_cycle_done_count", count)
    _set("ta_cycle_symbol", sym)
    if mode == "MONITORING" and ta_res.get("monitor"):
        mid = int(ta_res["monitor"]["id"])
        _set("ta_cycle_monitor_id", mid)
        _set("ta_cycle_state", STATE_TRACKING)
        _note(f"تحليل {sym} · {tf} — رادار مراقبة مرحلي #{mid} يعمل الآن")
    elif mode == "INSTANT_SIGNAL" and ta_res.get("monitor_id"):
        _set("ta_cycle_monitor_id", int(ta_res["monitor_id"]))
        _set("ta_cycle_state", STATE_TRACKING)
        _note(f"تحليل {sym} · {tf} — إشارة فورية صادقة وتتبعها يعمل الآن")
    else:                                           # NEUTRAL / no-access etc.
        _set("ta_cycle_monitor_id", "0")
        _set("ta_cycle_state", STATE_COOLDOWN)
        _set("ta_cycle_cooldown_until",
             (datetime.now(timezone.utc) + timedelta(minutes=_cooldown_min())).isoformat())
        _note(f"تحليل {sym} · {tf} — بلا انحياز مؤسسي مؤهَل الآن (بصدق، لا إشارة مُختلقة)")
    try:
        chat = admin
        await _call_send_chart(bot, chat, an, row)
        await bot.send_message(chat_id=chat, text=card, parse_mode="HTML")
    except Exception as e:
        log.warning("ta_cycle admin delivery failed: %s", e)
    await _send_to_channels(bot, card, an=an, row=row)


def _cooldown_min() -> int:
    try:
        return max(0, int(_get("ta_cycle_cooldown_min") or 0))
    except Exception:
        return 15


def _enter_cooldown() -> None:
    _set("ta_cycle_state", STATE_COOLDOWN)
    _set("ta_cycle_cooldown_until",
         (datetime.now(timezone.utc) + timedelta(minutes=_cooldown_min())).isoformat())


def _parse_iso(raw: str) -> datetime | None:
    try:
        return ta._parse_utc(raw)
    except Exception:
        return None


async def tick(bot) -> dict:
    """The royal state machine — called from the 60s background loop."""
    out = {"action": "none"}
    if _get("ta_cycle_enabled") != "1":
        return out
    if _get("ta_cycle_done_date") != _today():
        _set("ta_cycle_done_date", _today())
        _set("ta_cycle_done_count", "0")
        _set("ta_cycle_cap_notified", "0")
    cap = int(get_settings()["ta_cycle_cap_daily"] or 0)
    if cap and int(_get("ta_cycle_done_count") or 0) >= cap:
        if _get("ta_cycle_cap_notified") != "1":
            _set("ta_cycle_cap_notified", "1")
            _set("ta_cycle_state", STATE_IDLE)
            _set("ta_cycle_monitor_id", "0")
            _note(f"بلغ السقف اليومي الآمن ({cap} دورة) — يتوقف تلقائياً حتى الغد")
            try:
                await bot.send_message(
                    chat_id=config.ADMIN_ID,
                    text=f"👑 <b>الدورة الذاتية وصلت سقفها اليومي ({cap})</b> — توقفت تلقائياً لحماية الموارد. تعمل مجدداً غداً أو عند رفع السقف من الاستوديو.",
                    parse_mode="HTML")
            except Exception:
                pass
        out["action"] = "capped"
        return out

    state = _get("ta_cycle_state")
    mid = int(_get("ta_cycle_monitor_id") or 0)
    if state == STATE_TRACKING and mid:
        with db.conn() as c:
            r = c.execute("SELECT * FROM analysis_monitors WHERE id=?", (mid,)).fetchone()
        mon = dict(r) if r else None
        finished = (mon is None) or (str(mon["status"]).upper() in _FINISHED)
        if not finished:
            out["action"] = "tracking"
            return out
        status = str(mon["status"]).upper() if mon else "GONE"
        sym = str(mon["symbol"]) if mon else _get("ta_cycle_symbol")
        ar = {"COMPLETED": "اكتمل التتبع — الإشارة أُغلقت بنتيجتها الحقيقية",
              "INVALIDATED": "أُبطلت الفكرة بإغلاق حقيقي خلف المستوى (درع الإبطال)",
              "EXPIRED": "انتهت صلاحية المراقبة بلا تفعيل مؤسسي مؤهل",
              "GONE": "اختفى الرادار من السجل"}.get(status, status)
        await _send_to_channels(
            bot, f"👑 <b>الدورة الذاتية — اكتمل التتبع</b>\n▎📊 {sym} — {ar}\n"
                 f"<i>الدرجة استيفاء شروط وليست احتمال فوز ولا ضمان ربح.</i>")
        _set("ta_cycle_monitor_id", "0")
        if get_settings()["ta_cycle_complete"] == "signal_only" and \
                (mon is None or not int(mon["signal_id"] or 0)):
            _set("ta_cycle_state", STATE_IDLE)
            _note(f"توقفت بصدق: دورة {sym} انتهت بلا إشارة فعلية والقاعدة «فقط بعد إشارة»")
            try:
                await bot.send_message(
                    chat_id=config.ADMIN_ID,
                    text=f"👑 <b>الدورة الذاتية توقفت بصدق</b>\n▎دورة {sym} انتهت بلا إشارة فعلية والقاعدة «فقط بعد إشارة فعلية» مفعّلة — شغّلها من الاستوديو متى شئت.",
                    parse_mode="HTML")
            except Exception:
                pass
            out["action"] = "stopped_no_signal"
            return out
        _enter_cooldown()
        out["action"] = "cooldown"
        return out

    if state == STATE_COOLDOWN:
        until = _parse_iso(_get("ta_cycle_cooldown_until"))
        if until and datetime.now(timezone.utc) < until:
            out["action"] = "waiting"
            return out
        _set("ta_cycle_state", STATE_IDLE)
        state = STATE_IDLE
    if state == STATE_IDLE and not _get("ta_cycle_monitor_id") or state == STATE_IDLE:
        if state == STATE_IDLE and _get("ta_cycle_monitor_id") in ("", "0"):
            # v8.17.17 — the machine-level rate floor: a new cycle analysis
            # may START at most once per _CYCLE_MIN_GAP_S, no matter what
            # cooldown/cap settings say. The claim is stamped BEFORE the
            # attempt so fast failures can never become a retry storm.
            try:
                last_start = float(_get("ta_cycle_last_start_epoch") or 0.0)
            except Exception:
                last_start = 0.0
            gap_left = _CYCLE_MIN_GAP_S - max(time.time() - max(last_start, _LAST_CYCLE_START["t"]), 0.0)
            if gap_left > 0:
                out["action"] = "rate_limited"
                return out
            _LAST_CYCLE_START["t"] = time.monotonic()
            _set("ta_cycle_last_start_epoch", f"{time.time():.3f}")
            out["action"] = "new_analysis"
            await _start_cycle_analysis(bot)
    return out
