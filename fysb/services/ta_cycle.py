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

import asyncio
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
_CYCLE_MIN_GAP_S = 900.0   # v8.25.0 — 15-minute machine floor (was 300s)
_ANALYSIS_CHAT_GAP_S = 900.0  # v8.25.0 — 15-minute per-chat floor (was 240s)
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
    (instant signal or staged monitor) then runs untouched by this cycle.
    v8.17.29 — the price gate is checked against the CYCLE SYMBOL'S OWN
    class (the old code gated XAUUSD literally — a BTCUSD cycle froze on
    the gold reference!). The symbol is picked ONCE here so rotation never
    skips on a gate pause."""
    sym = _pick_symbol()
    try:
        # the price gate before ANY new analysis — scoped to THIS symbol's
        # class (non-gold symbols pass through the gold-only anchor gate).
        from fysb.engines import price_gate as _pgate
        _pgate.assert_tradable(sym)
    except Exception as gexc:
        # the price gate pauses the cycle WITHOUT disabling it — it resumes
        # automatically once the market reference is proven again
        _note(f"أُجّلت الدورة بصدق — بوابة السعر ({sym}): {str(gexc)[:150]}")
        return
    try:
        await _start_cycle_analysis_inner(bot, sym)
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


async def _start_cycle_analysis_inner(bot, sym: str | None = None) -> None:
    admin = config.ADMIN_ID
    acc = ta.has_access(admin)
    if not acc["active"]:
        ta.grant_access(admin, 0, actor=0)          # the owner's own feature
    if not sym:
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
        # v8.17.29 — the cycle's REAL signal reaches the linked channels with
        # its full lifecycle: the card+chart NOW, and the tracker's TP/SL
        # alerts mirror automatically via the registered channel deliveries.
        sig = (ta_res.get("signal") or {})
        if sig.get("id"):
            register_cycle_channels_for_signal(int(sig["id"]))
            try:
                await broadcast_signal_to_channels(bot, sig, (an.get("chart_data") or {}).get("candles") or [])
            except Exception as e:
                log.warning("ta_cycle signal broadcast skipped: %s", e)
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


# ---------------------------------------------------------------------------
# v8.17.29 — «دورة ملكية شاملة على القنوات»: the owner's self-driving cycle
# broadcasts its WHOLE True Analysis lifecycle to the linked channels —
# the analysis (existing), the stage milestones, the REAL signal with its
# chart, the honest invalidation/expiry notes, and the tracker's TP1/TP2/
# TP3/SL alerts mirrored via channel delivery rows (user_id<=0). Private
# subscriber signals stay PRIVATE — only the owner's cycle broadcasts.
# ---------------------------------------------------------------------------
def register_cycle_channels_for_signal(sig_id: int) -> int:
    """Register every linked cycle channel as a delivery target for the
    cycle's own signal — the tracker's lifecycle alerts then mirror to the
    channels automatically (the existing user_id<=0 routing law)."""
    n = 0
    try:
        with db.tx() as c:
            for cid in _channels_ids():
                try:
                    cur = c.execute(
                        "INSERT OR IGNORE INTO signal_deliveries"
                        "(signal_id, user_id, chat_id, delivered_at, message_id) "
                        "VALUES(?,?,?,?,?)",
                        (int(sig_id), 0, str(cid), config.now(), 0),
                    )
                    n += max(0, cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0)
                except Exception:
                    continue
    except Exception as e:
        log.warning("ta_cycle channel delivery registration failed sig=%s: %s", sig_id, e)
    return n


async def cycle_note_to_channels(bot, text: str) -> int:
    """Short lifecycle notice (stage confirm / invalidation / expiry) to the
    linked channels — explicit sends, nothing scheduled-blind."""
    if not _channels_ids():
        return 0
    return await _send_to_channels(bot, text)


async def broadcast_signal_to_channels(bot, sig: dict, candles: list[dict] | None = None) -> int:
    """The cycle's REAL signal card + fresh chart to every linked channel."""
    if not (sig and sig.get("id")) or not _channels_ids():
        return 0
    from fysb.services import true_analysis as _ta
    from fysb.ui import charts as _charts
    _pats: list[str] = []
    try:
        _bars = list(candles or [])
        if len(_bars) >= 16:
            from fysb.engines.analysis import candle_patterns as _cp
            _pats = _cp(_bars[-60:])[:3]
    except Exception:
        _pats = []
    cap = _ta.render_private_signal_card(
        sig, instant=False, stab_tf=str(sig.get("timeframe") or "H1"),
        conf_tf=str(sig.get("timeframe") or "H1"), body_pct=65.0,
        trigger_kind="BREAKOUT", tp_grounded=True, patterns=_pats,
    )
    png = None
    try:
        bars = list(candles or [])
        if not bars:
            pl = await asyncio.to_thread(
                market_data.fetch_candles, str(sig.get("symbol") or "XAUUSD"),
                "15min", config.market_api_key(), 90, True)
            bars = list(pl.get("values") or [])
        if bars:
            png = await asyncio.to_thread(_charts.render_signal_chart, sig, bars)
    except Exception as e:
        log.warning("ta_cycle signal chart render skipped: %s", e)
    sent = 0
    for cid in _channels_ids():
        try:
            if png:
                import io as _io
                await bot.send_photo(chat_id=cid, photo=_io.BytesIO(png),
                                     caption=cap[:1020], parse_mode="HTML")
            else:
                await bot.send_message(chat_id=cid, text=cap, parse_mode="HTML")
            sent += 1
        except Exception as e:
            log.warning("ta_cycle signal broadcast failed chat=%s: %s", cid, e)
    return sent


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
