"""Background loops — market engine, lifecycle tracker, subscription maintenance.

Single-instance protected (lock file), graceful shutdown, per-loop error
isolation: one failing loop never kills the bot.
"""
import asyncio
import io
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from fysb import afn, config, db
from fysb.config import log

LOCK_FILE = config.BASE_DIR / "fysb.lock"
_held_lock_paths: set[str] = set()


def _lock_key() -> str:
    try:
        return str(LOCK_FILE.resolve())
    except Exception:
        return str(LOCK_FILE)


def release_lock_file() -> bool:
    """Release fysb.lock if owned by the current PID (safe before os.execve).

    Prevents the Linux os.execve self-deadlock during /update where the newly
    exec'd main.py inherits the exact same PID and /proc start_tick.
    """
    _held_lock_paths.discard(_lock_key())
    try:
        if not LOCK_FILE.exists():
            return True
        text = LOCK_FILE.read_text().strip()
        pid_text = text.split(":")[0] if text else ""
        if not pid_text.isdigit() or int(pid_text) == os.getpid():
            LOCK_FILE.unlink(missing_ok=True)
            return True
    except OSError:
        pass
    return False


def _proc_start_tick(pid: int) -> str:
    """Linux: field 22 of /proc/<pid>/stat — jiffies at process start.

    Identifies a *specific process incarnation*, immune to PID reuse. In
    short-lived containers (bot-hosting.net, Pterodactyl) a restarted process
    frequently gets the SAME low PID as the dead one — a bare PID check then
    locks the bot out of its own stale lock. The start tick disambiguates.
    """
    try:
        raw = Path(f"/proc/{pid}/stat").read_bytes().decode("utf-8", "replace")
        tail = raw[raw.rfind(")") + 2:].split()
        return tail[19] if len(tail) > 19 else ""
    except Exception:
        return ""


def _is_genuine_second_instance(pid: int) -> bool:
    """True only when `pid` is a live python run of main.py FROM this folder.

    Used for legacy locks (plain PID, no start tick): a reused PID belonging
    to any other program (pip, daemon shell, container init) must NOT block.
    """
    if Path("/proc").is_dir():
        try:
            cwd = Path(f"/proc/{pid}/cwd").resolve()
            if cwd != Path(config.BASE_DIR).resolve():
                return False
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace")
            return "main.py" in cmd
        except Exception:
            return False  # unreadable → cannot prove a genuine twin → take over
    return True  # non-Linux (no /proc): keep the conservative legacy behaviour


def _lock_identity_alive(pid: int, boot_tick: str) -> bool:
    """Is the lock held by a genuinely running process incarnation?

    Within one boot, /proc start ticks grow monotonically — so a matching tick
    proves the SAME incarnation is alive; any mismatch proves the lock belongs
    to a dead predecessor whose PID slot got reused (the bot-hosting bug).

    For our OWN pid: only alive if THIS Python interpreter actually acquired the
    lock (blocks accidental double-acquire in the same process, while allowing a
    freshly os.execve()'d process from /update to cleanly take over a leftover
    lock even when upgrading from pre-v6.12.0).
    """
    my_tick = _proc_start_tick(os.getpid())
    if boot_tick:
        if pid == os.getpid():
            return (_lock_key() in _held_lock_paths) and bool(my_tick) and boot_tick == my_tick
        return _pid_alive(pid) and _proc_start_tick(pid) == boot_tick
    # Legacy plain-PID lock (pre-6.6.3): the new format always carries a tick,
    # so a tick-less lock naming OUR pid can only be a dead predecessor.
    if pid == os.getpid():
        return False
    if not _pid_alive(pid):
        return False
    return _is_genuine_second_instance(pid)


class SingleInstanceLock:
    """Cross-platform single-instance guard, restart-proof.

    Lock content: `<pid>:<start-tick>` (tick empty where /proc is absent).
    On acquire, ANY of these means "stale — take over silently":
      PID equals ours · PID dead · start-tick mismatch (PID reused) ·
      legacy lock whose PID is not a main.py run from this folder.
    Only a genuine live second instance from the SAME folder blocks.
    """

    def __init__(self):
        self.acquired = False

    def acquire(self) -> bool:
        try:
            if LOCK_FILE.exists():
                if not self._holder_is_live():
                    LOCK_FILE.unlink(missing_ok=True)
                else:
                    return False
            fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()}:{_proc_start_tick(os.getpid())}".encode())
            os.close(fd)
            self.acquired = True
            _held_lock_paths.add(_lock_key())
            return True
        except FileExistsError:
            return False
        except OSError:
            return True  # cannot enforce — proceed but log
        except Exception:
            return True

    def _holder_is_live(self) -> bool:
        try:
            text = LOCK_FILE.read_text().strip()
        except OSError:
            return False  # unreadable lock — treat as stale
        parts = text.split(":")
        pid_text = parts[0] if parts else ""
        if not pid_text.isdigit():
            return False  # garbage lock — stale
        boot_tick = parts[1] if len(parts) > 1 else ""
        return _lock_identity_alive(int(pid_text), boot_tick)

    def release(self):
        try:
            if self.acquired:
                _held_lock_paths.discard(_lock_key())
                LOCK_FILE.unlink(missing_ok=True)
        except OSError:
            pass
        finally:
            self.acquired = False


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, ValueError):
        return False
    except PermissionError:
        return True  # exists but owned by another user


def _armed_scan_timeframes() -> list[str]:
    """v6.24.0 (#5) Multi-timeframe auto scanner list from `engine_scan_timeframes`
    intersected with enabled+verified rows in `timeframe_catalog`.
    v8.22.0 — «دائماً يبحث المحرك بحسب ما هو مضبط مع القناة»: the enabled
    auto_signals channels' timeframes stay UNIONED into the scan list
    ('ALL' contributes nothing — it is a delivery filter, not a scan request).
    v8.23.0 — owner decree «يعمل المحرك بجميع الأطر الزمنية»: the default is
    EVERY canonical timeframe the platform's catalog enables ('ALL'), the
    legacy v8.22 default 'M15,H1' upgrades to the full list automatically,
    an explicit custom setting still narrows it deliberately, and the old
    6-TF cap is lifted to the full 8-TF canon."""
    _CANON = ["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"]
    raw = (db.get_setting("engine_scan_timeframes", "ALL") or "ALL").strip().upper()
    with db.conn() as c:
        enabled = {
            r["code"].upper()
            for r in c.execute("SELECT code FROM timeframe_catalog WHERE enabled=1 AND verified=1").fetchall()
        }
        # v8.22.0 — the channel-driven scan union lives in the SAME checkout.
        ch_tfs: set[str] = set()
        try:
            for r in c.execute(
                "SELECT timeframes FROM broadcast_channels WHERE enabled=1 AND auto_signals=1"
            ).fetchall():
                for x in str(r["timeframes"] or "").split(","):
                    x = x.strip().upper()
                    if x and x != "ALL" and (not enabled or x in enabled):
                        ch_tfs.add(x)
        except Exception:
            ch_tfs = set()
    if raw in ("", "ALL"):                  # v8.25.0 (A3): the one-time migration
        wanted = list(_CANON)               # upgrades the stored legacy default;
                                            # an explicit M15,H1 is now SACRED
    else:
        wanted = [x.strip().upper() for x in raw.split(",") if x.strip()]
    tfs = [tf for tf in wanted if not enabled or tf in enabled]
    if not tfs:
        tfs = [tf for tf in _CANON if tf in enabled] or ["M15"]
    merged = set(tfs) | ch_tfs
    ordered = [tf for tf in _CANON if tf in merged] or tfs
    return ordered[:8]


def _pin_admin_delivery(signal_id: int, msg) -> None:
    """v6.24.0 (#4) Pin Admin's auto-signal message_id in signal_deliveries so
    tracker.py live-edits the Admin's exact signal card on TP1/TP2/TP3/SL."""
    if not config.ADMIN_ID or msg is None:
        return
    message_id = getattr(msg, "message_id", None)
    chat_id = getattr(msg, "chat_id", None)
    if chat_id is None:
        chat = getattr(msg, "chat", None)
        chat_id = getattr(chat, "id", None)
    if not message_id or chat_id is None:
        return
    with db.conn() as c:
        c.execute(
            """INSERT OR IGNORE INTO signal_deliveries(user_id, signal_id, delivered_at, chat_id, message_id)
               VALUES(?,?,?,?,?)""",
            (int(config.ADMIN_ID), int(signal_id), config.now(), str(chat_id), int(message_id)),
        )
        c.execute(
            "UPDATE signal_deliveries SET chat_id=?, message_id=? WHERE user_id=? AND signal_id=?",
            (str(chat_id), int(message_id), int(config.ADMIN_ID), int(signal_id)),
        )


def _build_free_trial_drip_payload(item: dict) -> tuple[str, list]:
    """v6.24.0 (#8) Build luxury FREE-trial drip card + 1-tap upgrade buttons."""
    from fysb.services import subscriptions as subs
    from fysb.ui import keyboards as kb
    from fysb.ui.cards import render_luxury_upgrade_card

    uid = int(item["user_id"])
    stage = str(item["stage"])
    hours_left = int(item.get("hours_left") or 0)
    trial_days = int(item.get("trial_days") or 7)
    target = subs.next_higher_plan("FREE")
    t_code = (target["code"] if target else "PRO").upper()
    t_title = target["title"] if target else "PRO"
    t_price = f"{float(target['price']):g}$" if target else "19$"

    if stage == "expired":
        paid_plans = sorted(
            [p for p in subs._plans_map().values() if str(p.get("code") or "").upper() != "FREE"],
            key=lambda p: float(p.get("price") or 0),
        )
        reason = f"انتهت فترتك المجانية ({trial_days} يوم) — قم بالترقية الآن للاستمرار في الإشارات الحية"
        text = render_luxury_upgrade_card(
            reason,
            current_plan=subs.plan_for(uid),
            paid_plans=paid_plans,
            recommended_plan=target,
            trial_expired=True,
        )
        rows = [
            [kb.btn(f"⚡ الترقية السريعة إلى {t_title} ({t_price})", f"u:plan:{t_code}", style="success")],
            [
                kb.btn("👑 VIP", "u:plan:VIP", style="primary"),
                kb.btn("🏆 ROYAL", "u:plan:ROYAL", style="primary"),
            ],
            [kb.btn("💎 مقارنة جميع الباقات", "u:plans")],
        ]
        return text, rows

    urgency = "🚨 تنبيه أخير" if stage == "24h" else "⏳ تذكير ملكي"
    text = (
        f"{urgency} — <b><u>فترتك التجريبية المجانية توشك على الانتهاء</u></b>\n\n"
        f"<blockquote>"
        f"▎⏱ الوقت المتبقي: <b>~{hours_left} ساعة</b> (من أصل {trial_days} أيام)\n"
        f"▎✨ رَقِّ حسابك الآن إلى <b>{t_title}</b> ({t_price}/شهرياً) لتحصل على:\n"
        f"▎   • <b>4 إشارات يومية + 4 تحليلات فورية</b>\n"
        f"▎   • أسواق <b>الذهب + العملات الرئيسية</b> على <b>M15/M30/H1/H4</b>\n"
        f"▎   • استراتيجيات <b>Price Action · Fibonacci · Ichimoku</b>\n"
        f"▎   • تتبع حي مستمر بدون انقطاع!</blockquote>"
    )
    rows = [
        [kb.btn(f"🚀 الترقية الآن إلى {t_title} ({t_price})", f"u:plan:{t_code}", style="success")],
        [kb.btn("💎 استعراض جميع الباقات", "u:plans", style="primary")],
    ]
    return text, rows


async def _deliver_engine_signal(result: dict, sig: dict, app, bot_send) -> dict:
    """v8.22.0 — «القنوات فوق القاطع» (owner decree): a breaker-held signal is
    delivered to the admin CHANNELS only — the user/auto feed stays held while
    the daily breaker is active, and the channels keep receiving every
    qualified signal (only a stopped channel or a stopped engine halts them).
    Normal signals ride emit_to_users exactly as before."""
    if not result.get("breaker_hold"):
        from fysb.engines.signal_engine import emit_to_users
        return await emit_to_users(sig, bot_send, bot=app.bot, include_channels=True)
    from fysb.handlers.admin_channels import emit_to_channels
    ch_stats = await emit_to_channels(sig, app.bot)
    log.info("signal #%s delivered channels-only (daily breaker hold): %s",
             sig.get("id"), ch_stats)
    return {"sent": 0, "skipped_quota": 0, "failed": 0, "skipped_filters": 0,
            "channels_sent": ch_stats.get("channels_sent", 0),
            "channels_failed": ch_stats.get("channels_failed", 0),
            "channels_limited": ch_stats.get("channels_limited", 0),
            "auto_executed": 0, "breaker_hold": True}


_TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800,
               "H1": 3600, "H4": 14400, "D1": 86400, "W1": 604800}
_SCAN_BUCKETS: dict[tuple[str, str], int] = {}
_EMIT_AT: dict[str, float] = {}
_SCAN_PRIORITY = ("H1", "M15", "M30", "H4", "D1", "W1", "M5", "M1")
_SCAN_MAX_PER_CYCLE = 120          # the provider budget guard per 600s cycle
_FAST_TFS = ("M1", "M5")


def _scan_due_sync(markets: list[dict], tfs: list[str], fast_markets: list[str]) -> list[tuple[str, str]]:
    """v8.25.0 (A1) — «مسح إغلاق الشمعة»: a (symbol, TF) pair is due ONLY when
    its closed-candle bucket has changed since the last scan — an M15 candle
    closes every 15 minutes, so scanning it every 600s cycle still fires at
    most once per closed candle. M1/M5 (the fast lane) scan ONLY the admin's
    fast-market list (default: gold) — every other market still gets them
    instantly via channels/watchers/Signal-Now. Ordered by the measured
    priority (H1/M15/M30 first), capped per cycle to protect the providers."""
    now = time.time()
    fast_set = {m.strip().upper() for m in (fast_markets or []) if m.strip()}
    wanted: list[tuple[str, str]] = []
    for tf in tfs:
        sec = _TF_SECONDS.get(tf, 900)
        bucket = int(now // sec)
        for m in markets:
            sym = m["symbol"]
            if tf in _FAST_TFS and sym.upper() not in fast_set:
                continue
            key = (sym, tf)
            if _SCAN_BUCKETS.get(key) != bucket:
                wanted.append((sym, tf))
    wanted.sort(key=lambda p: (_SCAN_PRIORITY.index(p[1]) if p[1] in _SCAN_PRIORITY else 99, p[0]))
    return wanted[:_SCAN_MAX_PER_CYCLE]


def _scan_mark_done(sym: str, tf: str, ok: bool = True) -> None:
    """Mark the (sym, tf) candle bucket consumed — an ERROR keeps the pair due
    for the next tick (an honest retry), a scan consumes its candle forever."""
    if not ok:
        return
    sec = _TF_SECONDS.get(tf, 900)
    _SCAN_BUCKETS[(sym, tf)] = int(time.time() // sec)


def _cross_tf_blocked(sym: str, cooldown_min: float) -> bool:
    """v8.25.0 (A2) — one market, one story: a market that just emitted on one
    timeframe stays silent on the others for the cooldown window (default 60
    minutes) — no three parallel cards for the same market in one cycle."""
    if cooldown_min <= 0:
        return False
    last = _EMIT_AT.get(sym, 0.0)
    return last > 0 and (time.time() - last) < cooldown_min * 60.0


def _mark_emit(sym: str) -> None:
    _EMIT_AT[sym] = time.time()


def reset_scan_state_for_tests() -> None:
    _SCAN_BUCKETS.clear()
    _EMIT_AT.clear()


async def market_engine_loop(app):
    """Signal-only scanner — real data, honest rejections, never places orders.

    Works WITHOUT any API key: the hidden real-time provider chain (gold/crypto)
    serves the engine; keyed providers add forex coverage.
    v6.24.0: Multi-timeframe scanner + live-editable Admin card + FREE tier companion pick.
    """
    from fysb.engines.signal_engine import (
        admin_accepts_market,
        emit_to_users,
        generate_signal,
    )

    async def bot_send(uid: int, text: str, reply_markup=None):
        # Return the sent Message — emit_to_users pins its chat/message ids so
        # the tracker can edit this exact original card live later.
        if reply_markup is not None:
            try:
                return await app.bot.send_message(uid, text, reply_markup=reply_markup, parse_mode="HTML")
            except Exception:
                from fysb.ui.keyboards import strip_button_styles
                return await app.bot.send_message(
                    uid, text, reply_markup=strip_button_styles(reply_markup), parse_mode="HTML",
                )
        return await app.bot.send_message(uid, text, parse_mode="HTML")

    bot_send._bot = app.bot

    # v8.11.0 (P4): engine-silence watchdog — the loop can run while EVERY scan
    # attempt is blocked (stale data, news data void, full risk ceiling …).
    # The admin hears the truth with real reasons, rate-limited, instead of a
    # silent "no opportunities" that is actually an infrastructure block.
    silence = {"streak": 0, "alerted": False}

    while True:
        try:
            # v6.25.0 / v7.4.0: Luxury Pre-News Alert to Admin + Auto-Broadcast to Users/Partners/Channels
            try:
                from fysb.engines import news_guard as _ng
                lead_m = await afn.run(_ng.lead_minutes)
                auto_news = await afn.run(_ng.auto_broadcast_enabled)
                for ev in await afn.run(_ng.due_pre_news_alerts, lead_m):
                    card_txt = await afn.run(_ng.render_luxury_news_alert_card, ev)
                    if auto_news:
                        b_stats = await _ng.broadcast_news_to_targets(app.bot, card_txt, include_admin=True)
                        log.info("auto luxury news broadcast (%s %s): %s", ev.get("currency"), ev.get("title"), b_stats)
                    elif config.ADMIN_ID:
                        await _safe_send(app.bot, config.ADMIN_ID, card_txt)
            except Exception:
                pass
            if await afn.run(db.get_setting, "engine_enabled", "0") == "1" \
                    and not await afn.run(db.kill_switch_on) \
                    and await afn.run(db.get_setting, "signal_push_enabled", "1") == "1":
                markets = await afn.run(_armed_market_rows)
                scan_tfs = await afn.run(_armed_scan_timeframes)
                fast_markets = [x.strip().upper() for x in
                                (db.get_setting("engine_fast_markets", "XAUUSD") or "").split(",") if x.strip()]
                cooldown_min = await afn.run(db.get_setting_float, "engine_cross_tf_cooldown_min", 60.0)
                due_pairs = await afn.run(_scan_due_sync, markets, scan_tfs, fast_markets)
                iter_results: list[dict] = []
                emitted_this_cycle: set[str] = set()
                for sym, tf in due_pairs:
                    if sym in emitted_this_cycle or _cross_tf_blocked(sym, cooldown_min):
                        continue
                    try:
                        result = await asyncio.to_thread(generate_signal, sym, tf)
                        ok = str(result.get("status") or "") != "ERROR"
                        await afn.run(_scan_mark_done, sym, tf, ok)
                        if result["status"] == "SIGNAL_CREATED":
                            emitted_this_cycle.add(sym)
                            await afn.run(_mark_emit, sym)
                        iter_results.append({"symbol": sym, "tf": tf,
                                             "status": str(result.get("status") or "ERROR"),
                                             "reason": str(result.get("reason") or "")})
                        if result["status"] == "SIGNAL_CREATED":
                            sig = await afn.run(_signal_row_by_id, result["signal_id"])
                            if sig:
                                # v8.22.0 — breaker-held signals go
                                # channels-only (users' feed held).
                                stats = await _deliver_engine_signal(result, dict(sig), app, bot_send)
                                log.info("auto signal #%s (%s %s) emitted: %s",
                                         result["signal_id"], sym, tf, stats)
                                if await afn.run(admin_accepts_market, sym):
                                    try:
                                        from fysb.engines.tracker import seq_of
                                        from fysb.ui.cards import render_signal_card
                                        mrow = await afn.run(_market_row, sym)
                                        seq = await afn.run(seq_of, result["signal_id"])
                                        card = render_signal_card(
                                            dict(sig), user_view=False,
                                            row=dict(mrow) if mrow else None)
                                        card += (f"\n\n<blockquote>📡 <b>إشارة آلية جديدة #{seq}"
                                                 f" ({sym} · {tf}) — جودة {result.get('score')}/100</b>\n"
                                                 f"▎📤 التسليم: {stats['sent']} مستلم"
                                                 f" · قنوات: {stats.get('channels_sent', 0)}"
                                                 f" · تجاوز الحد: {stats.get('skipped_quota', 0)}"
                                                 f" · فشل: {stats.get('failed', 0)}</blockquote>")
                                        admin_msg = await app.bot.send_message(config.ADMIN_ID, card, parse_mode="HTML")
                                        # v6.24.0 (#4): pin Admin message_id for live tracker edits!
                                        await afn.run(_pin_admin_delivery, result["signal_id"], admin_msg)
                                        # v6.26.0 (#13): auto zero-cost institutional signal chart PNG
                                        from fysb.ui import charts as _charts
                                        if await afn.run(_charts.charts_enabled):
                                            from fysb.handlers.user_pages import _build_signal_chart_png
                                            png_b, _ = await asyncio.to_thread(_build_signal_chart_png, dict(sig), False)
                                            if png_b:
                                                import io as _io
                                                await app.bot.send_photo(
                                                    chat_id=config.ADMIN_ID,
                                                    photo=_io.BytesIO(png_b),
                                                    caption=f"📊 شارت الإشارة الآلية #{seq} · <b>{sym}</b> {sig['direction']} ({tf})",
                                                    parse_mode="HTML",
                                                )
                                    except Exception:
                                        pass
                            # v6.24.0 (#6): deliver companion FREE-tier pick if one was created
                            free_sid = result.get("free_fallback_signal_id")
                            if free_sid:
                                free_sig = await afn.run(_signal_row_by_id, free_sid)
                                if free_sig:
                                    f_stats = await emit_to_users(
                                        dict(free_sig), bot_send, bot=app.bot, include_channels=False
                                    )
                                    log.info("free companion signal #%s (%s %s): %s",
                                             free_sid, sym, tf, f_stats)
                    except Exception as e:
                        iter_results.append({"symbol": sym, "tf": tf,
                                             "status": "ERROR", "reason": type(e).__name__})
                        log.warning("engine scan failed for %s %s: %s", sym, tf, type(e).__name__)
                    await asyncio.sleep(config.MARKET_SYMBOL_DELAY_SECONDS)
                # v8.11.0 (P4): end-of-cycle silence evaluation — two consecutive
                # fully-blocked cycles raise ONE rate-limited admin card with the
                # real gate reasons; a later productive cycle sends ONE recovery
                # card. NO_SETUP/DUPLICATE are honest market states, not silence.
                blocked = [r for r in iter_results if r["status"] in ("REJECTED", "ERROR")]
                if iter_results and len(blocked) == len(iter_results):
                    silence["streak"] += 1
                else:
                    if silence["alerted"] and iter_results:
                        try:
                            await _safe_send(app.bot, config.ADMIN_ID,
                                             "✅ <b>عاد الماسح الآلي إلى الإنتاج</b>\n"
                                             "الحجب السابق انتهى — المحرك يجد فرصاً مؤهلة أو حالات سوق صادقة من جديد.")
                        except Exception:
                            pass
                    silence["alerted"] = False
                    silence["streak"] = 0
                if silence["streak"] >= 2 and not silence["alerted"]:
                    if await _maybe_silence_alert(app, iter_results):
                        silence["alerted"] = True
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("market engine loop iteration failed")
        interval = await afn.run(db.get_setting_int, "engine_interval_seconds", 300)
        await asyncio.sleep(max(60, interval))


def _silence_card(iter_results: list[dict]) -> str:
    """v8.11.0 (P4)+v8.11.1 luxury admin card: why every attempt was blocked —
    fully Arabic (no vendor names, no raw English codes)."""
    from fysb.theme import esc as _esc, ar_reason as _ar_reason, ar_result as _ar_result
    from fysb.engines import news_guard as _ng, risk as _risk
    counts: dict[str, int] = {}
    samples: dict[str, list[str]] = {}
    for r in iter_results:
        key = _ar_reason(r["reason"][:120]).strip() or _ar_result(r["status"])
        counts[key] = counts.get(key, 0) + 1
        lst = samples.setdefault(key, [])
        if len(lst) < 4:
            lst.append(f"{_esc(r['symbol'])} {_esc(r['tf'])}")
    lines = [
        "🔇 <b><u>الماسح الآلي يعمل بلا فرص مؤهلة — التشخيص الحقيقي</u></b>",
        f"<blockquote>▎♻️ دورتان متتاليتان بلا نتيجة واحدة · {len(iter_results)} محاولة كلها محجوبة</blockquote>",
        "",
        "<b>🚧 أسباب الحجب الفعلية (من سجل المحرك):</b>",
    ]
    for key, n in sorted(counts.items(), key=lambda kv: -kv[1])[:6]:
        lines.append(f"  • <b>{n}×</b> {_esc(key)} <i>({ '، '.join(samples[key]) })</i>")
    nh = _ng.feed_health()
    nh_txt = {"OK": "🟢 سليم ومحدّث",
              "CACHED": f"🟡 يعمل ببيانات محفوظة ({nh['cache_age_minutes']} د) — القرار يبقى صادقاً",
              "UNKNOWN": "🔴 لا توجد بيانات تقويم صالحة"}.get(nh["state"], "؟")
    lines += ["", "<b>🚦 حالة البوابات الآن:</b>",
              f"  🛡 مفتاح القتل: {'⛔ مشغّل — لا إصدار إطلاقاً' if db.kill_switch_on() else '✅ حر'}",
              f"  📰 درع الأخبار: {nh_txt}" + ("" if nh["state"] != "UNKNOWN" else
                    (" (وضع الفتح عند الفراغ مفعّل من الإدارة)" if _ng.fail_open() else " (يمنع الإصدار)")),
              f"  🔑 مفتاح البيانات الموسّع (KEYED): {'✅ مضبوط' if config.has_market_api() else '⚪ غير مضبوط — سلسلة البيانات أضيق'}"]
    try:
        rk = _risk.open_caps_snapshot()
        if rk["ceiling_full"]:
            lines.append(f"  🛡 السقف الكلي: ⛔ ممتلئ ({rk['open']}/{rk['cap_open']}) — يحجب أي إشارة جديدة")
        else:
            lines.append(f"  🛡 السقف الكلي: ✅ متاح ({rk['open']}/{rk['cap_open']})")
        if rk["daily_breached"]:
            lines.append(f"  💥 قاطع الخسارة اليومي: ⛔ مشغّل ({rk['daily_pnl_pct']:+.1f}% ≤ -{rk['max_daily_loss_pct']:.1f}%)")
    except Exception:
        pass
    lines += ["",
              "<i>💡 افتح 🔍 تشخيص بوابات الإشارات من المحرك لعرض كل بوابة لحظياً، أو جرّب «🧪 فحص بيانات حي».</i>"]
    return "\n".join(lines)


async def _maybe_silence_alert(app, iter_results: list[dict]) -> bool:
    """v8.11.0 (P4): rate-limited (default once / 6h) — admin config via
    `engine_silence_alert_hours`. Returns True when a card was actually sent."""
    hours = max(1, await afn.run(db.get_setting_int, "engine_silence_alert_hours", 6))
    last = await afn.run(db.get_setting_int, "engine_last_silence_alert", 0)
    if time.time() - last < hours * 3600:
        return False
    if not config.ADMIN_ID:
        return False
    card = await afn.run(_silence_card, iter_results)
    ok = await _safe_send(app.bot, config.ADMIN_ID, card)
    if ok:
        await afn.run(db.set_setting, "engine_last_silence_alert", int(time.time()))
        log.info("engine silence alert sent (%s blocked attempts)", len(iter_results))
    return ok


def _norm_chat_id(chat_id):
    """Normalize numeric string chat IDs ('-100123...') to int for PTB."""
    if isinstance(chat_id, str):
        s = chat_id.strip()
        if s.lstrip("-").isdigit():
            return int(s)
        return s
    return chat_id


async def _safe_send(bot, chat_id, text: str) -> bool:
    """Send an HTML Telegram message (user DM or linked channel) with RetryAfter protection."""
    from telegram.error import RetryAfter
    cid = _norm_chat_id(chat_id)
    for _ in range(2):
        try:
            await bot.send_message(cid, text, parse_mode="HTML")
            await asyncio.sleep(0.05)
            return True
        except RetryAfter as exc:
            wait = min(float(getattr(exc, "retry_after", 2.0) or 2.0) + 0.5, 30.0)
            await asyncio.sleep(wait)
        except Exception as exc:
            log.warning("_safe_send failed chat_id=%s: %s", chat_id, exc)
            return False
    return False


async def _safe_edit(bot, chat_id, message_id: int, text: str, reply_markup=None) -> bool:
    """Edit an HTML Telegram message in place with FloodWait / RetryAfter protection,
    preserving the signal's interactive action keyboard (🎮 تجريبي الآن / 📊 شارت / 🧮 لوت)."""
    from telegram.error import RetryAfter
    from fysb.engines import tracker as _trk
    cid = _norm_chat_id(chat_id)
    mk = reply_markup if reply_markup is not None else _trk.markup_for_edit(cid, int(message_id))
    for _ in range(2):
        try:
            kwargs = {"chat_id": cid, "message_id": int(message_id), "parse_mode": "HTML"}
            if mk is not None:
                kwargs["reply_markup"] = mk
            await bot.edit_message_text(text, **kwargs)
            await asyncio.sleep(0.05)
            return True
        except TypeError:
            await bot.edit_message_text(text, chat_id=cid, message_id=int(message_id), parse_mode="HTML")
            await asyncio.sleep(0.05)
            return True
        except RetryAfter as exc:
            wait = min(float(getattr(exc, "retry_after", 2.0) or 2.0) + 0.5, 30.0)
            await asyncio.sleep(wait)
        except Exception as exc:
            if "message is not modified" not in str(exc).lower():
                log.warning("_safe_edit failed chat_id=%s mid=%s: %s", chat_id, message_id, exc)
            return False
    return False


async def tracker_loop(app):
    """Signal lifecycle updates from real prices + expiry sweep + half-TP1 alerts
    + LIVE-CARD EDITS: the user's ORIGINAL signal message is re-rendered on
    every transition and meaningful price move — the first card is the board.

    Tracking runs UNCONDITIONALLY (every 60s): open signals are obligations the
    platform already issued — the engine toggle governs generating NEW signals
    only. A paused engine must never leave issued signals unattended.
    """
    from fysb.engines import tracker
    # v8.14.0 — flush the royal fresh-page mandatory notice (queued at boot by
    # the one-time wipe) now that Telegram is actually up.
    try:
        import json as _json
        if db.get_setting("fresh_page_notice_pending", "") == "1":
            holders = _json.loads(db.get_setting("fresh_page_notice_holders", "[]") or "[]")
            for t_uid in sorted({int(u) for u in holders} | {config.ADMIN_ID}):
                try:
                    await _safe_send(app.bot, t_uid, tracker.EOD_MANDATORY_TEXT)
                except Exception:
                    pass
            db.set_setting("fresh_page_notice_pending", "0")
            log.info("fresh-page mandatory notice delivered to %s holders", len(holders))
    except Exception:
        log.exception("fresh-page notice flush failed")
    while True:
        try:
            result = await asyncio.to_thread(tracker.check_open_signals, config.market_api_key())
            if result["stats"]["updated"]:
                log.info("tracker updated %s signals", result["stats"]["updated"])
            for uid, text in result["notifications"]:
                await _safe_send(app.bot, uid, text)
            for uid, chat_id, message_id, text in result.get("edits", []):
                await _safe_edit(app.bot, chat_id, message_id, text)
            # v7.3.0: Ultra-Luxury Live Tracking Charts for users & market-filtered Chart-Only Channels
            admin_proof_sent_sids: set[int] = set()
            if result.get("chart_events"):
                try:
                    import io as _io
                    from fysb.services import chart_channels as _cch
                    from fysb.ui import charts as _charts
                    from fysb.ui import keyboards as _kb
                    if await afn.run(_charts.charts_enabled):
                        for ev in result["chart_events"]:
                            try:
                                esig = ev["sig"]
                                ev_name = str(ev.get("event") or "").upper()
                                png = await asyncio.to_thread(
                                    _charts.render_tracking_chart,
                                    esig,
                                    ev.get("candles") or [],
                                    ev_name,
                                )
                                if not png:
                                    continue
                                sid = int(esig["id"])
                                seq = await afn.run(tracker.seq_of, sid)
                                cap = _cch.build_luxury_tracking_chart_caption(
                                    esig,
                                    ev_name,
                                    live_px=float(ev.get("live_px") or 0.0),
                                    pips=float(ev.get("pips") or 0.0),
                                    seq=seq,
                                )
                                pub_kb = (
                                    _kb.InlineKeyboardMarkup([[
                                        _kb.btn("🏆 نشر الإثبات للقنوات الآن", f"a:sigproof:{sid}", style="success"),
                                    ]])
                                    if ev_name in ("TP2_HIT", "TP3_HIT") else None
                                )
                                for tgt in ev.get("targets") or []:
                                    try:
                                        norm_t = _norm_chat_id(tgt)
                                        is_adm_t = bool(config.ADMIN_ID and str(norm_t) == str(config.ADMIN_ID))
                                        await app.bot.send_photo(
                                            chat_id=norm_t,
                                            photo=_io.BytesIO(png),
                                            caption=cap,
                                            reply_markup=(pub_kb if is_adm_t else None),
                                            parse_mode="HTML",
                                        )
                                        if is_adm_t and ev_name in ("TP2_HIT", "TP3_HIT"):
                                            admin_proof_sent_sids.add(sid)
                                    except Exception:
                                        pass
                                # Route ONLY the chart to matching market-filtered Chart-Only Channels
                                # (STRICT ISOLATION: NEVER broadcast private True Analysis signals!)
                                if not int(esig.get("private_user_id") or 0):
                                    await _cch.deliver_chart_to_matching_channels(
                                        app.bot, esig, png, cap, mode="tracking", skip_private=True
                                    )
                            except Exception:
                                log.debug("tracking chart send failed for sig #%s", ev.get("sig", {}).get("id"))
                except Exception:
                    pass
            # v6.26.0 (#14): Fallback Before/After Proof Chart to Admin if not already sent above
            for ps in result.get("proof_signals", []):
                try:
                    sid = int(ps["id"])
                    priv_uid = int(ps.get("private_user_id") or 0)
                    if priv_uid and priv_uid != int(config.ADMIN_ID or 0):
                        continue
                    if sid in admin_proof_sent_sids:
                        continue
                    from fysb.ui import charts as _charts
                    from fysb.ui import keyboards as _kb
                    if config.ADMIN_ID and await afn.run(_charts.charts_enabled):
                        png = await asyncio.to_thread(_charts.render_proof_chart, ps, ps.get("candles") or [])
                        if png:
                            import io as _io
                            pips = float(ps.get("pips_result") or 0.0)
                            cap = (
                                f"🏆 <b>شارت إثبات صفقة رابحة #{sid}</b> — "
                                f"<b>{ps['symbol']}</b> {ps['direction']} · <b>{pips:+.1f} pips</b> ({ps['status']})\n"
                                "<i>اضغط أدناه لنشر الإثبات في جميع قنواتك المفعّلة بضغطة واحدة.</i>"
                            )
                            pub_kb = _kb.InlineKeyboardMarkup([[
                                _kb.btn("🏆 نشر الإثبات للقنوات الآن", f"a:sigproof:{sid}", style="success"),
                            ]])
                            await app.bot.send_photo(
                                chat_id=config.ADMIN_ID,
                                photo=_io.BytesIO(png),
                                caption=cap,
                                reply_markup=pub_kb,
                                parse_mode="HTML",
                            )
                except Exception:
                    pass
            expired, expiry_edits, expiry_notes = await afn.run(tracker.expire_with_alerts)
            for uid, chat_id, message_id, text in expiry_edits:
                await _safe_edit(app.bot, chat_id, message_id, text)
            for uid, text in expiry_notes:
                await _safe_send(app.bot, uid, text)
            if expired:
                log.info("expired %s stale signals", expired)
            # v8.13.7 — royal end-of-day close: once per UTC day at the configured
            # time (default 21:30 UTC = 30min before the market close): every open
            # signal ends with the day, holders get the MANDATORY notice, and the
            # admin receives the RENEWED risk board («نظام جديد»). The engine keeps
            # hunting new opportunities 24h — only issued signals end.
            triggered, eod_n, eod_edits, eod_notes = await afn.run(tracker.maybe_daily_close)
            if triggered:
                for uid, chat_id, message_id, text in eod_edits:
                    await _safe_edit(app.bot, chat_id, message_id, text)
                for uid, text in eod_notes:
                    await _safe_send(app.bot, uid, text)
                try:
                    from fysb.handlers.admin_trading import risk_board_text
                    await _safe_send(app.bot, config.ADMIN_ID, await afn.run(risk_board_text))
                except Exception:
                    pass
                log.info("EOD royal close: %s open signals ended with the day", eod_n)
            # v8.17.0 — «التقارير الحصرية»: scheduled real backtest + watched
            # paper reports (once per period, guarded internally, honest errors).
            await _royal_reports_tick(app)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("tracker loop failed")
        await asyncio.sleep(60)


async def _royal_report_send(bot, png: bytes, caption: str, target: str) -> tuple[int, int]:
    """v8.17.1 — deliver a scheduled royal report PNG: me / channels / all
    (bot passed directly — one delivery truth shared with the button flows)."""
    sent = failed = 0
    import io as _io
    if target == "me":
        try:
            await bot.send_photo(config.ADMIN_ID, _io.BytesIO(png),
                                 caption=caption[:1024], parse_mode="HTML")
            sent += 1
        except Exception:
            failed += 1
        return sent, failed
    if target == "ch":
        from fysb.handlers.admin_trading import _active_channel_chat_ids
        targets = await afn.run(_active_channel_chat_ids)
        for t in targets:
            try:
                await bot.send_photo(t, _io.BytesIO(png), caption=caption[:1024],
                                     parse_mode="HTML")
                sent += 1
            except Exception:
                failed += 1
        return sent, failed
    # all — the real broadcast audience: upload once, then the verified broadcaster
    from fysb.services import broadcast as _bc
    fid = ""
    try:
        m = await bot.send_photo(config.ADMIN_ID, _io.BytesIO(png),
                                 caption=caption[:1024], parse_mode="HTML")
        fid = getattr(getattr(m, "photo", None)[-1] if getattr(m, "photo", None) else None,
                      "file_id", "") or ""
    except Exception:
        pass
    if fid:
        bid = await afn.run(_bc.create, config.ADMIN_ID, "all", "", caption, fid)
        targets = await afn.run(_bc.audience_ids, "all", "")
        asyncio.create_task(_bc.run_broadcast(bid, bot, targets))
        return len(targets), 0
    return 0, 0


async def _royal_reports_tick(app):
    """v8.17.1 — the owner's scheduled royal reports: LAUNCH-AND-STAMP with a
    detached job — the tracker pulse NEVER blocks on the heavy fetch/replay
    (stamped at launch = once per period; failures are logged honestly)."""
    bot = app.bot

    async def _one(family: str, enabled_key: str, last_key: str,
                   period_key: str, target_key: str):
        en = await afn.run(db.get_setting, enabled_key, "0")
        if en != "1":
            return
        per = await afn.run(db.get_setting, period_key, "daily")
        now = datetime.now(timezone.utc)
        stamp = {"daily": now.strftime("%Y-%m-%d"), "weekly": now.strftime("%G-W%V"),
                 "monthly": now.strftime("%Y-%m")}.get(per)
        if not stamp:
            return
        last = await afn.run(db.get_setting, last_key, "")
        if last == stamp:
            return
        target = await afn.run(db.get_setting, target_key, "me")
        await afn.run(db.set_setting, last_key, stamp)      # launch-stamp: once per period
        _spawn_sched_job(bot, family, per, target)

    await _one("bt", "bt_sched_enabled", "bt_sched_last",
               "bt_sched_period", "bt_sched_target")
    await _one("paper", "paper_sched_enabled", "paper_sched_last",
               "paper_sched_period", "paper_sched_target")


def _spawn_sched_job(bot, family: str, per: str, target: str):
    """v8.17.1 — the detached royal report launcher (module-level so the tests
    can drain it deterministically on the same loop)."""
    import asyncio as _aio
    return _aio.get_running_loop().create_task(_sched_job(bot, family, per, target))


async def _sched_job(bot, family: str, per: str, target: str) -> None:
    """The detached scheduled royal report — build + deliver, honest failures."""
    from fysb.services import backtest as _bt
    from fysb.services import paper as _pp
    from fysb.ui import report_cards as _rc
    try:
        if family == "bt":
            # v8.17.3 — the scheduled suite also runs in the ISOLATED process
            # under the single-flight slot (skipped honestly when busy).
            if not await afn.run(_bt.try_acquire_slot):
                log.info("royal report bt skipped: another computation holds the slot")
                return
            try:
                sym = await afn.run(db.get_setting, "bt_last_sym", "XAUUSD")
                tf = await afn.run(db.get_setting, "bt_last_tf", "H1")
                code = await afn.run(db.get_setting, "bt_last_code", "ALL")
                days = int(await afn.run(db.get_setting, "bt_sched_days", "90"))
                suite = await afn.run(_bt.run_backtest_suite_offloaded,
                                      sym, tf, days, code)
            finally:
                await afn.run(_bt.release_slot)
            png = await afn.run(_rc.render_backtest_card, suite["params"], suite)
            caption = (f"🧪 <b>الباك-تست التلقائي ({per})</b> — "
                       f"{sym} · {tf}")[:1024]
        else:
            days = _PERIOD_WINDOW.get(per, 1)
            st = await afn.run(_pp.paper_state)
            stats = await afn.run(_pp.paper_stats, days, st["symbol"], st["tf"])
            png = await afn.run(_rc.render_paper_card,
                                {"symbol": st["symbol"], "tf": st["tf"],
                                 "days": days, "active": st["active"]}, stats)
            caption = (f"📄 <b>الورقي المراقب التلقائي ({per})</b> — "
                       f"{st['symbol']} · {st['tf']}")[:1024]
        if png:
            sent, failed = await _royal_report_send(bot, png, caption, target)
            log.info("royal report %s (%s) sent=%s failed=%s", family, per, sent, failed)
    except Exception:
        log.exception("royal report %s failed (honest, no fabrication)", family)


_PERIOD_WINDOW = {"daily": 1, "weekly": 7, "monthly": 30}


async def subscriptions_loop(app):
    """Expiry marking, reminders, payment-pending digest to admin (daily-ish)."""
    from fysb.services import subscriptions as subs
    last_digest_day = ""
    while True:
        try:
            expired_targets = await afn.run(subs.mark_expired_and_notify_targets)
            for t in expired_targets:
                try:
                    await app.bot.send_message(t["user_id"],
                                               f"⌛ انتهت صلاحية اشتراكك في باقة <b>{t['plan']}</b>. جدّد من قسم الباقات.",
                                               parse_mode="HTML")
                except Exception:
                    pass
            for s in await afn.run(subs.due_reminders):
                hours_left = max(1, 24 * 3)
                try:
                    from datetime import datetime
                    ends = datetime.fromisoformat(s["ends_at"])
                    hours_left = max(1, int((ends - datetime.now(ends.tzinfo)).total_seconds() // 3600))
                except Exception:
                    pass
                try:
                    await app.bot.send_message(s["user_id"],
                                               f"⏳ تنبيه: ينتهي اشتراكك ({s['plan_code']}) بعد <b>~{hours_left} ساعة</b>. جدّد مبكراً لتفادي التوقف.",
                                               parse_mode="HTML")
                    await afn.run(subs.mark_reminded, s["id"], s["stage"])
                except Exception:
                    pass
            # v6.24.0 (#8): FREE Trial luxury drip reminders (48h / 24h / expired)
            from telegram import InlineKeyboardMarkup
            from fysb.ui.keyboards import strip_button_styles
            for item in await afn.run(subs.free_trial_due_reminders):
                try:
                    drip_txt, drip_rows = await afn.run(_build_free_trial_drip_payload, item)
                    markup = InlineKeyboardMarkup(drip_rows)
                    try:
                        await app.bot.send_message(item["user_id"], drip_txt, reply_markup=markup, parse_mode="HTML")
                    except Exception:
                        await app.bot.send_message(
                            item["user_id"], drip_txt,
                            reply_markup=strip_button_styles(markup), parse_mode="HTML",
                        )
                    await afn.run(subs.mark_free_trial_reminded, item["user_id"], item["stage"])
                except Exception:
                    pass
            day = config.now()[:10]
            if day != last_digest_day and config.ADMIN_ID:
                pending = db.get_setting and await afn.run(_pending_payments_count)
                if pending:
                    try:
                        await app.bot.send_message(config.ADMIN_ID,
                                                   f"💳 تذكير يومي: <b>{pending}</b> طلب دفع معلق بانتظار المراجعة.",
                                                   parse_mode="HTML")
                    except Exception:
                        pass
                last_digest_day = day
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("subscriptions loop failed")
        await asyncio.sleep(1800)


def _pending_payments_count() -> int:
    with db.conn() as c:
        return c.execute("SELECT COUNT(*) n FROM payments WHERE status='PENDING'").fetchone()["n"]


async def tick_alert_loop(app):
    """v8.20.0 — «فورية التتبع» (owner decree): a 20-second live-tick pass over
    the open signals. The fill card, near-lock whisper, lock arming, lock close
    and halfway advisory fire on the REAL tick — the user never waits for a
    candle close to be told what the market just did. TP/SL settlement remains
    candle-confirmed in the 60s pass (the accounting truth, spike-guarded)."""
    from fysb.engines import tracker
    while True:
        try:
            res = await asyncio.to_thread(tracker.tick_tracking_events, config.market_api_key())
            st = res.get("stats") or {}
            if st.get("events"):
                log.info("tick alerts: %s events / %s checked (%s errors)",
                         st.get("events"), st.get("checked"), st.get("errors"))
            for uid, chat_id, message_id, text in res.get("edits", []):
                await _safe_edit(app.bot, chat_id, message_id, text)
            for uid, text in res.get("notifications", []):
                await _safe_send(app.bot, uid, text)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("tick alert loop failed")
        await asyncio.sleep(20)


def _in_mecca_quiet() -> bool:
    """v8.25.0 (A4) — 01:00–07:59 Mecca: the alerts quiet window (the same law
    as the channels' quiet hours)."""
    from fysb.handlers.admin_channels import in_quiet_hours
    return in_quiet_hours()


def _alerts_user_ids() -> list[int]:
    with db.conn() as c:
        return [r["user_id"] for r in c.execute(
            "SELECT user_id FROM users WHERE is_blocked=0 AND user_id!=?",
            (config.ADMIN_ID,)).fetchall()]


def _alerts_bound_channels() -> list[dict]:
    with db.conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT id, chat_id FROM broadcast_channels WHERE enabled=1 AND alerts_enabled=1").fetchall()]


def _alert_claim(code: str, date: str) -> bool:
    """True when THIS tick is the first to honour (code, date) — the dedupe law."""
    with db.conn() as c:
        cur = c.execute(
            "INSERT OR IGNORE INTO alert_events(event_code, event_date, sent_at, delivered) "
            "VALUES(?,?,?,0)", (code, date, config.now()))
        return cur.rowcount > 0


def _alert_mark(code: str, date: str, n: int) -> None:
    with db.conn() as c:
        c.execute("UPDATE alert_events SET delivered=? WHERE event_code=? AND event_date=?",
                  (n, code, date))


async def _alerts_deliver(app, png, caption: str) -> int:
    """v8.24.0 — the royal routing law in ONE place: a market alert reaches
    EVERY user (blocked users and the admin excluded) and every CHANNEL the
    owner bound — each by its own path — and NEVER lands on the admin chat
    simultaneously (the admin copy is opt-in via alerts_admin_copy, default
    OFF; he sees everything in the alerts centre)."""
    delivered = 0
    caption = caption[:1024]
    if (db.get_setting("alerts_users_enabled", "1") or "1") == "1":
        uids = await afn.run(_alerts_user_ids)
        for uid_ in uids:
            try:
                if png:
                    await app.bot.send_photo(uid_, io.BytesIO(png), caption=caption,
                                             parse_mode="HTML")
                else:
                    await app.bot.send_message(uid_, caption, parse_mode="HTML")
                delivered += 1
            except Exception:
                pass
    chans = await afn.run(_alerts_bound_channels)
    for ch in chans:
        try:
            if png:
                await app.bot.send_photo(ch["chat_id"], io.BytesIO(png), caption=caption,
                                         parse_mode="HTML")
            else:
                await app.bot.send_message(ch["chat_id"], caption, parse_mode="HTML")
            delivered += 1
        except Exception:
            pass
    if (db.get_setting("alerts_admin_copy", "0") or "0") == "1":
        try:
            if png:
                await app.bot.send_photo(config.ADMIN_ID, io.BytesIO(png), caption=caption,
                                         parse_mode="HTML")
            else:
                await app.bot.send_message(config.ADMIN_ID, caption, parse_mode="HTML")
            delivered += 1
        except Exception:
            pass
    return delivered


async def alerts_tick_once(app, *, first_pass: bool = False) -> list[str]:
    """One honour pass — separated for tests: returns the codes sent NOW.
    The cursor (alerts_last_check) persists across ticks; alert_events
    dedupes by (code, local-date) so a restart never double-sends."""
    from fysb.services import market_clock as _clock
    from fysb.ui import alert_cards as _cards
    from datetime import datetime, timedelta, timezone
    sent: list[str] = []
    if (db.get_setting("alerts_enabled", "1") or "1") != "1":
        return sent                        # the master gate lives here too
    now = datetime.now(timezone.utc)
    raw = (db.get_setting("alerts_last_check", "") or "").strip()
    if first_pass and not raw:
        # never resurrect stale weekend events after a fresh boot: the cursor
        # starts NOW — the future belongs to the future
        db.set_setting("alerts_last_check", now.isoformat())
        return sent
    try:
        last = datetime.fromisoformat(raw) if raw else now - timedelta(minutes=1)
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
    except ValueError:
        last = now - timedelta(minutes=1)
    from fysb.services import market_clock as _mclk
    events = await afn.run(_clock.due_market_events, last, now)
    # v8.25.0 (A4) — «حترام صمت الفجر بصدق»: during the quiet window pending
    # honours are NOT sent and the cursor HOLDS at the earliest pending event
    # (it never skips them), so they deliver right after 07:59 Mecca with
    # their REAL occurrence time on the card. Quiet without pending events
    # advances the cursor normally.
    if ((db.get_setting("alerts_respect_quiet", "1") or "1") == "1"
            and events and await afn.run(_in_mecca_quiet)):
        earliest = min(e["moment_utc"] for e in events)
        db.set_setting("alerts_last_check", min(earliest, now).isoformat())
        return []
    db.set_setting("alerts_last_check", now.isoformat())
    for ev in events:
        if (db.get_setting(f"alert_ev_{ev['code']}", "1") or "1") != "1":
            continue
        fresh = await afn.run(_alert_claim, ev["code"], ev["event_date"])
        if not fresh:
            continue                        # already honoured — never twice
        png, cap = await afn.run(_cards.card_for_event, ev)
        n = await _alerts_deliver(app, png, cap)
        await afn.run(_alert_mark, ev["code"], ev["event_date"], n)
        sent.append(ev["code"])
        log.info("royal alert %s (%s) delivered to %s targets",
                 ev["code"], ev["event_date"], n)
    return sent


async def alerts_loop(app):
    """v8.24.0 — «تنبيهات ساعة الأسواق» worker (owner decree): market open/close
    alerts in MECCA time that «يتأقلم مع الشتاء والصيف» — every session is a
    local wall-clock in its own IANA timezone, so DST shifts resolve
    themselves forever. A 30s pass computes the crossings inside the persisted
    (alerts_last_check) window and dedupes by (event_code, local-date) in
    alert_events — a restart can never double-send an honour. Per-event
    toggles + the master + users-all + per-channel binding live in the admin
    alerts centre; the ROUTING LAW forbids a simultaneous admin push."""
    first_pass = True
    while True:
        try:
            if (db.get_setting("alerts_enabled", "1") or "1") == "1":
                await alerts_tick_once(app, first_pass=first_pass)
            first_pass = False
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("royal alerts loop failed")
        await asyncio.sleep(30)


async def demo_loop(app):
    """Demo maintenance: auto SL/TP closes + half-TP1 secure-profit partial
    closes with luxury notifications."""
    from fysb.engines import demo
    from fysb import instruments as inst
    from fysb.theme import esc
    while True:
        try:
            uids = await afn.run(_open_position_uids)
            for uid in uids:
                events = await asyncio.to_thread(demo.sync_positions_with_real_prices, uid, config.market_api_key())
                for e in events:
                    try:
                        if e["kind"] == "SL":
                            await app.bot.send_message(uid,
                                f"🛑 <b>أُغلقت صفقتك التجريبية #{e['position_id']} ({esc(e['symbol'])}) عند وقف الخسارة</b>\n"
                                f"النتيجة: <b>{e['pnl']:+,.2f} USD</b>\n"
                                f"<i>الخسارة كانت محدودة سلفاً بخطة الوقف — الالتزام بالإدارة يحمي رأس المال.</i>",
                                parse_mode="HTML")
                        elif e["kind"] == "TP":
                            await app.bot.send_message(uid,
                                f"🎯 <b>أُغلقت صفقتك التجريبية #{e['position_id']} ({esc(e['symbol'])}) على الهدف</b>\n"
                                f"النتيجة: <b>{e['pnl']:+,.2f} USD</b> ✨\n"
                                f"<i>أُضيفت للرصيد فوراً — تابع لوحة حسابك التجريبي.</i>",
                                parse_mode="HTML")
                        elif e["kind"] == "HALF_TP1":
                            px_fmt = inst.fmt_price(e["symbol"], float(e.get("price") or 0.0))
                            await app.bot.send_message(uid,
                                f"💧 <b>تنبيه تأمين الربح — وصل السعر نصف الطريق نحو الهدف الأول</b>\n"
                                f"▎🌐 {esc(e['symbol'])} · {'شراء' if e.get('direction') == 'BUY' else 'بيع'}\n"
                                f"▎✅ أُغلق <b>50%</b> من الصفقة تلقائياً ({e['closed_lots']:g} lot) وحقق: <b>{e['pnl']:+,.2f} USD</b>\n"
                                f"▎🛡 نقلنا وقف الخسارة إلى نقطة الدخول — الصفقة المتبقية ({e['remaining_lots']:g} lot) تعمل بلا مخاطرة نحو الأهداف التالية\n"
                                f"▎💰 سعر اللحظة: <code>{esc(px_fmt)}</code>",
                                parse_mode="HTML")
                        elif e["kind"] == "PARTIAL_DONE":
                            await app.bot.send_message(uid,
                                f"💧 أُغلق الجزء المتبقي من صفقتك #{e['position_id']} بالكامل ({e['pnl']:+,.2f} USD).",
                                parse_mode="HTML")
                    except Exception:
                        pass
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("demo loop failed")
        await asyncio.sleep(120)


async def channels_loop(app):
    """Scheduled auto-analysis & auto-signals to linked channels (Mecca time)
    + VIP Gatekeeper periodic expiry sweep (v6.21.0)."""
    from fysb.handlers import admin_channels
    from fysb.services import partners as partners_svc
    tick = 0
    while True:
        try:
            for ch in await afn.run(admin_channels.due_channels):
                try:
                    partner = await afn.run(partners_svc.partner_for_channel, ch)
                    is_partner_ch = int(ch.get("owner_partner_id") or 0) > 0
                    if is_partner_ch and (not partner or not partner.get("enabled")):
                        continue
                    # v8.28.3 — «الجدولة لا تصمت»: a failed scheduled post now
                    # reaches the OWNER with its precise Arabic diagnosis
                    # (throttled 4h per channel+kind) — «متوقف» بلا سبب لم تعد
                    # تجربة مقبولة. The result was discarded here for years.
                    if ch["auto_analysis"] and (not is_partner_ch or partner.get("perm_auto_analysis")):
                        res_an = await admin_channels.post_analysis(ch["id"], app.bot, ch)
                        if not res_an.get("ok"):
                            await admin_channels.notify_channel_post_failure(
                                app.bot, ch, "analysis", res_an.get("error") or "غير معروف")
                    if ch["auto_signals"] and (not is_partner_ch or partner.get("perm_auto_signals")):
                        res_sig = await admin_channels.post_signal(ch["id"], app.bot, ch)
                        if not res_sig.get("ok"):
                            await admin_channels.notify_channel_post_failure(
                                app.bot, ch, "signal", res_sig.get("error") or "غير معروف")
                except Exception:
                    log.exception("channel auto-post failed cid=%s", ch["id"])
            # VIP Gatekeeper expiry sweep every ~10 minutes (every 2 loop ticks)
            tick += 1
            if tick % 2 == 1:
                try:
                    sw = await partners_svc.sweep_expired_vip_members(app.bot)
                    if sw.get("removed"):
                        log.info("VIP gatekeeper sweep removed %s expired member(s)", sw["removed"])
                except Exception:
                    log.exception("VIP gatekeeper sweep failed")
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("channels loop failed")
        await asyncio.sleep(120)


async def watchers_loop(app):
    """v6.10.0 + v8.4.0 — Runs BOTH «إشارة الآن» auto-search watchers AND the
    Royal «تحليل ForexYemeni الحقيقي» 2-stage closed-candle radar every 60s.
    v8.11.0 (P4): a DISABLED engine is a decision, not silence — one gentle
    daily admin reminder so «لا فرص تلقائية» is never mistaken for a fault."""
    from fysb.handlers import signal_now
    from fysb.services import true_analysis
    while True:
        try:
            await signal_now.run_due_watchers(app)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("watchers loop failed")
        try:
            await true_analysis.poll_active_monitors(app.bot)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("true_analysis radar loop failed")
        try:
            from fysb.services import ta_cycle as _tac
            await _tac.tick(app.bot)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("ta_cycle loop failed")
        try:
            # v8.17.8 — the price-gate continuity monitor: state transitions
            # reach the admin with the real numbers, always.
            from fysb.engines import price_gate as _pgate
            gnote = _pgate.watch()
            if gnote.get("admin_notice"):
                await app.bot.send_message(chat_id=config.ADMIN_ID,
                                           text=gnote["admin_notice"], parse_mode="HTML")
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("price_gate watch failed")
        try:
            await _engine_disabled_daily_notice(app)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("engine disabled notice failed")
        await asyncio.sleep(60)


async def _engine_disabled_daily_notice(app) -> None:
    """v8.11.0 (P4): once per UTC day, if the AUTO engine is disabled, the
    admin gets a single honest reminder (never spammed). All DB ops offloaded."""
    if not config.ADMIN_ID:
        return
    if await afn.run(db.get_setting, "engine_enabled", "0") == "1":
        return
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if await afn.run(db.get_setting, "engine_disabled_notice_day", "") == today:
        return
    await afn.run(db.set_setting, "engine_disabled_notice_day", today)
    await _send_disabled_notice(app)


async def _send_disabled_notice(app) -> None:
    await _safe_send(
        app.bot, config.ADMIN_ID,
        "🧠 <b>تذكير لطيف:</b> المحرك الآلي <b>متوقف</b> حالياً — لن تُولَد أي إشارات تلقائية.\n"
        "▎إن أردت استئناف البحث الآلي عن الفرص: افتح 🧠 <b>محرك السوق</b> واضغط «▶️ تشغيل المحرك».\n"
        "▎التتبع وإدارة الإشارات المفتوحة يستمران بالكامل رغم توقف المحرك.",
    )


async def scheduled_charts_loop(app):
    """v7.0.2 / v7.3.0: Periodic live candlestick chart updates for open RUNNING/TP1/TP2 trades
    every N minutes (5 / 10 / 15 / 30 / 60 min) as configured by Admin, routing
    to Admin, broadcast channels (if enabled), AND market-filtered Chart-Only Channels."""
    import io as _io
    import time as _time
    from fysb.handlers.admin_trading import _active_channel_chat_ids, _open_running_signals_sync
    from fysb.handlers.user_pages import build_signal_chart_bundle
    from fysb.services import chart_channels as _cch
    from fysb.theme import esc
    from fysb.ui import charts as _charts
    from fysb.ui import keyboards as _kb

    last_sent_ts = 0.0
    _chart_state: dict[int, tuple] = {}      # sig_id -> (tf_bucket, status, proof, pips_band)

    def _chart_key(sig: dict, b: dict, tf: str) -> tuple:
        """v8.25.0 — the flood killer: a periodic chart re-sends ONLY when the
        world actually changed — a new closed candle of the signal's OWN
        timeframe, a status/proof flip, or a real ≥15-pip drift. Identical
        cards for a static D1 candle every 5 minutes are mechanically dead."""
        sec = _TF_SECONDS.get((sig.get("timeframe") or "H1").upper(), 3600)
        bucket = int(_time.time() // sec)
        return (bucket, str(sig.get("status") or ""), bool(b.get("is_proof")),
                int(float(b.get("pips") or 0.0) // 15))

    while True:
        try:
            sched_min = await afn.run(db.get_setting_int, "chart_schedule_minutes", 0)
            enabled = await afn.run(_charts.charts_enabled)
            now_m = _time.monotonic()
            if enabled and sched_min >= 5 and (now_m - last_sent_ts) >= (sched_min * 60):
                last_sent_ts = now_m
                sigs = await afn.run(_open_running_signals_sync, 10)
                if sigs:
                    to_ch = (await afn.run(db.get_setting, "chart_schedule_channels", "0") or "0") == "1"
                    chat_ids = await afn.run(_active_channel_chat_ids) if to_ch else []
                    admin_sent = 0
                    for sig in sigs:
                        try:
                            b = await asyncio.to_thread(build_signal_chart_bundle, sig, False)
                            if not b["png"]:
                                continue
                            # Auto-upgrade to proof banner if live floating profit >= +20 pips
                            if b["pips"] >= 20.0 and not b["is_proof"]:
                                b = await asyncio.to_thread(build_signal_chart_bundle, sig, True)
                            key = _chart_key(sig, b, sig.get("timeframe") or "H1")
                            if _chart_state.get(sig["id"]) == key:
                                continue          # nothing real changed — silence beats spam
                            _chart_state[sig["id"]] = key
                            cap = (
                                f"📊 <b><u>تحديث شارت دوري (كل {sched_min}د) — {esc(sig['symbol'])} {sig['direction']}</u></b>\n"
                                f"▎⏱ {esc(sig['timeframe'])} · 🧠 {esc(sig['strategy'])}\n"
                                f"{b['pips_line']}\n"
                                f"▎🛡 متابعة حية تلقائية من محرك ForexYemeni Royal."
                            )
                            if config.ADMIN_ID and admin_sent < 5:
                                pub_kb = _kb.InlineKeyboardMarkup([
                                    [_kb.btn("🏆 نشر الإثبات للقنوات الآن", f"a:sigproof:{sig['id']}", style="success")],
                                    [
                                        _kb.btn("⏹ إيقاف التحديث الدوري الآن", "a:chartsched:0", style="danger"),
                                        _kb.btn("⚙️ إعدادات الشارتات", "a:chartsmenu", style="primary"),
                                    ],
                                ])
                                await app.bot.send_photo(
                                    chat_id=config.ADMIN_ID,
                                    photo=_io.BytesIO(b["png"]),
                                    caption=cap,
                                    reply_markup=pub_kb,
                                    parse_mode="HTML",
                                )
                                admin_sent += 1
                            for cid in chat_ids:
                                try:
                                    target = int(cid) if cid.lstrip("-").isdigit() else cid
                                    await app.bot.send_photo(
                                        chat_id=target,
                                        photo=_io.BytesIO(b["png"]),
                                        caption=cap,
                                        parse_mode="HTML",
                                    )
                                except Exception:
                                    pass
                            # v7.3.0: Always route chart-only photo to matching market-filtered Chart-Only Channels
                            await _cch.deliver_chart_to_matching_channels(
                                app.bot, sig, b["png"], cap, mode="schedule", skip_private=True
                            )
                        except Exception:
                            log.exception("scheduled chart send failed for signal #%s", sig.get("id"))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("scheduled_charts_loop failed")
        await asyncio.sleep(30)


async def webapp_tunnel_loop(app):
    """v7.2.0: Zero-config Auto-HTTPS Cloudflare Tunnel for Bot-Hosting / VPS.
    Automatically brings Telegram Mini App & Admin Web Panel online without any
    website, domain, or manual terminal commands whenever WEBAPP_URL is unset."""
    from fysb.webapp import server as _wsrv
    from fysb.webapp import tunnel as _tun
    from fysb.ui import keyboards as _kb

    notified_url = ""
    health_ticks = 0
    fail_backoff = 0
    while True:
        try:
            # v7.5.1 one-time self-healing: clear any stuck GitHub Pages flag from earlier sessions
            # where `clear` failed to reset `webapp_gh_pages_enabled`, restoring direct Ngrok/HTTPS immediately.
            if (await afn.run(db.get_setting, "v751_ghpages_reset_done", "") or "") != "1":
                await afn.run(db.set_setting, "webapp_gh_pages_enabled", "0")
                await afn.run(db.set_setting, "v751_ghpages_reset_done", "1")
                config.WEBAPP_GH_PAGES_ENABLED = False
            custom_db = (await afn.run(db.get_setting, "webapp_custom_url", "") or "").strip().rstrip("/")
            auto_db = (await afn.run(db.get_setting, "webapp_auto_tunnel", "1") or "1") == "1"
            config.WEBAPP_GH_PAGES_ENABLED = (await afn.run(db.get_setting, "webapp_gh_pages_enabled", "0") or "0") == "1"
            is_frontdoor = bool(custom_db and await afn.run(_tun.is_proxy_frontdoor_url, custom_db))

            if custom_db.lower().startswith("https://") and not config.WEBAPP_URL_STATIC:
                src_tag = "worker_proxy" if is_frontdoor else "db_custom"
                if config.WEBAPP_URL != custom_db:
                    config.set_runtime_webapp_url(custom_db, source=src_tag)
                if not is_frontdoor:
                    if _tun.is_tunnel_alive():
                        await _tun.stop_tunnel()
                    await asyncio.sleep(30)
                    continue

            should_run = bool(
                config.WEBAPP_ENABLED
                and config.WEBAPP_AUTO_TUNNEL
                and auto_db
                and not config.WEBAPP_URL_STATIC
            )
            if should_run:
                # Ensure embedded HTTP server is running before opening tunnel
                if getattr(post_init, "_webapp_srv", None) is None:
                    post_init._webapp_srv = await _wsrv.start_webapp_server()
                if getattr(post_init, "_webapp_srv", None) is not None:
                    # Periodic live health verification every ~3 min to catch stale 1033 tunnels
                    if _tun.is_tunnel_alive():
                        fail_backoff = 0
                        health_ticks += 1
                        if health_ticks >= 9:
                            health_ticks = 0
                            ok, _ = await _tun.verify_https_health(_tun.tunnel_status()["url"], retries=2, delay=1.5)
                            if not ok:
                                log.warning("WEBAPP TUNNEL: live health probe failed — restarting tunnel")
                                await _tun.stop_tunnel()
                    if not _tun.is_tunnel_alive():
                        if fail_backoff > 0:
                            fail_backoff -= 20
                            await asyncio.sleep(20)
                            continue
                        health_ticks = 0
                        url = await _tun.start_tunnel(port=config.WEBAPP_PORT)
                        if url:
                            fail_backoff = 0
                            display_url = config.WEBAPP_URL or url
                            if display_url != notified_url and config.ADMIN_ID:
                                notified_url = display_url
                                prov = _tun.tunnel_status().get("provider") or "HTTPS"
                                try:
                                    await app.bot.send_message(
                                        config.ADMIN_ID,
                                        "🌐 <b><u>التطبيق المصغّر جاهز ومفحوص 100% (HTTP 200)!</u></b>\n"
                                        "<blockquote>"
                                        f"▎🟢 الرابط المباشر (HTTPS): <code>{display_url}</code>\n"
                                        f"▎🛰 المزوّد النشط: <b>{prov}</b> (تم التحقق الحي قبل الإرسال)\n"
                                        "▎📱 أصبح زر التطبيق ظاهراً الآن في القائمة الرئيسية للمستخدمين ولك!"
                                        "</blockquote>",
                                        reply_markup=_kb.InlineKeyboardMarkup([
                                            [_kb.webapp_btn("🖥 فتح لوحة الإدارة الويب", config.webapp_page_url("/admin", base_url=display_url), style="success")],
                                            [_kb.webapp_btn("📱 فتح التطبيق المصغر (Mini App)", config.webapp_page_url("/", base_url=display_url), style="primary")],
                                        ]),
                                        parse_mode="HTML",
                                    )
                                except Exception:
                                    pass
                        else:
                            fail_backoff = 180
            elif _tun.is_tunnel_alive():
                await _tun.stop_tunnel()
                notified_url = ""
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("webapp_tunnel_loop failed")
        finally:
            try:
                from fysb.handlers.bottom_kb import sync_admin_menu_button
                await sync_admin_menu_button(app.bot)   # the opener follows every tunnel change
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
        await asyncio.sleep(20)


async def _send_personal_royal_digests(bot) -> int:
    """v8.14.11 — the royal personal digest: every paid subscriber gets HIS
    OWN closed-trades summary daily (wins, royal locks, honest stops, net
    pips — all from recorded rows). Subscribers with zero closed activity in
    the window receive nothing — no vanity empty cards, ever."""
    from fysb.services import digest as _digest

    def _paid_active_user_ids() -> list[int]:
        now_iso = config.now()
        with db.conn() as c:
            rows = c.execute("""SELECT DISTINCT user_id FROM subscriptions
                                WHERE status='ACTIVE' AND ends_at IS NOT NULL AND ends_at>?
                                AND plan_code != 'FREE'""", (now_iso,)).fetchall()
        return [int(r["user_id"]) for r in rows]

    sent = 0
    for uid in await afn.run(_paid_active_user_ids):
        try:
            txt = await afn.run(_digest.personal_royal_digest, uid, 1)
            if txt:
                await bot.send_message(uid, txt, parse_mode="HTML")
                sent += 1
        except Exception:
            continue
    return sent


async def auto_digest_loop(app):
    """v8.5.3 — Hourly check for automated Weekly (Sunday 10:00pm Mecca) & Monthly (Day 1 11:00am Mecca) luxury digests."""
    from fysb.services import digest as _digest
    await asyncio.sleep(45)
    while True:
        try:
            # v8.14.15 «ختم الملخصات الحصري»: now_dt/today are computed ALWAYS at
            # the top of the loop — the v8.14.11 personal-digest block reads
            # now_dt.hour outside `if enabled:`, so when auto digests are OFF
            # the old code raised UnboundLocalError('now_dt') every 30 minutes.
            now_dt = config.mecca_now()
            today = now_dt.strftime("%Y-%m-%d")
            enabled = (await afn.run(db.get_setting, "auto_digest_enabled", "1") or "1") == "1"
            if enabled:
                # Sunday (weekday == 6) at/after 10:00pm Mecca -> Weekly 7d Digest
                if now_dt.weekday() == 6 and now_dt.hour >= 22:
                    last_w = await afn.run(db.get_setting, "last_weekly_digest_day", "")
                    if last_w != today:
                        await _digest.publish_digest(
                            app.bot, days=7, include_channels=True, notify_admin=True, auto_scheduled=True
                        )
                        log.info("auto weekly performance digest published (%s)", today)
                # 1st of month at/after 11:00am Mecca -> Monthly 30d Digest
                if now_dt.day == 1 and now_dt.hour >= 11:
                    last_m = await afn.run(db.get_setting, "last_monthly_digest_day", "")
                    if last_m != today:
                        await _digest.publish_digest(
                            app.bot, days=30, include_channels=True, notify_admin=True, auto_scheduled=True
                        )
                        log.info("auto monthly performance digest published (%s)", today)
            # v8.14.11 — the royal personal digest: daily at/after 9:00pm Mecca.
            if now_dt.hour >= 21:
                last_p = await afn.run(db.get_setting, "last_personal_digest_day", "")
                if last_p != today:
                    n = await _send_personal_royal_digests(app.bot)
                    await afn.run(db.set_setting, "last_personal_digest_day", today)
                    log.info("royal personal digests sent (%s)", n)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("auto_digest_loop error: %s", e)
        await asyncio.sleep(1800)


def _migrate_scan_tfs_one_time() -> None:
    """v8.25.0 (A3) — the honest migration: the STORED legacy default M15,H1
    (never admin-touched) upgrades to ALL exactly once; after that, ANY value
    — including a deliberate M15,H1 — is respected literally. No more hijack."""
    if (db.get_setting("scan_tf_migrated_v825", "") or "") == "1":
        return
    raw = (db.get_setting("engine_scan_timeframes", "ALL") or "").strip().upper()
    if raw == "M15,H1":
        db.set_setting("engine_scan_timeframes", "ALL")
    db.set_setting("scan_tf_migrated_v825", "1")


async def post_init(app):
    global _TASKS
    # v6.8.2: pre-warm the PostgreSQL pool in a worker thread so the FIRST
    # button press after a boot never pays the cold WAN connect cost
    # (connect_timeout=15s worst case on Supabase). SQLite: no-op.
    if config.USE_PG:
        try:
            await asyncio.to_thread(_warm_pg)
        except Exception:
            log.warning("pg pool warm-up skipped (will self-heal on demand)")
    try:
        await afn.run(_migrate_scan_tfs_one_time)
    except Exception:
        log.exception("scan-tf migration skipped (will retry next boot)")
    try:
        from fysb.handlers.bottom_kb import sync_admin_menu_button
        await sync_admin_menu_button(app.bot)
    except Exception:
        log.exception("admin menu-button sync skipped")
    from fysb.engines.crypto_ws import crypto_ws_loop
    _TASKS = [
        asyncio.create_task(market_engine_loop(app), name="fysb-market-engine"),
        asyncio.create_task(tracker_loop(app), name="fysb-tracker"),
        asyncio.create_task(tick_alert_loop(app), name="fysb-tick-alerts"),
        asyncio.create_task(subscriptions_loop(app), name="fysb-subs"),
        asyncio.create_task(demo_loop(app), name="fysb-demo"),
        asyncio.create_task(channels_loop(app), name="fysb-channels"),
        asyncio.create_task(watchers_loop(app), name="fysb-watchers"),
        asyncio.create_task(alerts_loop(app), name="fysb-royal-alerts"),
        asyncio.create_task(crypto_ws_loop(app), name="fysb-crypto-ws"),
        asyncio.create_task(ui_health_loop(app), name="fysb-ui-valve"),
        asyncio.create_task(scheduled_charts_loop(app), name="fysb-sched-charts"),
    ]
    # v7.0.0 / v7.2.0: start embedded Mini App & Admin Web Panel HTTP server
    # whenever WEBAPP_ENABLED=1 and either a static WEBAPP_URL or Auto-HTTPS
    # Tunnel (Bot-Hosting) is active.
    post_init._webapp_srv = None
    custom_db_url = (await afn.run(db.get_setting, "webapp_custom_url", "") or "").strip()
    if custom_db_url.lower().startswith("https://") and not config.WEBAPP_URL_STATIC:
        config.set_runtime_webapp_url(custom_db_url, source="db_custom")
    auto_tun_db = (await afn.run(db.get_setting, "webapp_auto_tunnel", "1") or "1") == "1"
    want_webapp = bool(
        config.WEBAPP_ENABLED
        and (config.WEBAPP_URL or (config.WEBAPP_AUTO_TUNNEL and auto_tun_db))
    )
    if want_webapp:
        try:
            from fysb.webapp.server import set_bot_runtime, start_webapp_server
            set_bot_runtime(app.bot, asyncio.get_running_loop())
            post_init._webapp_srv = await start_webapp_server()
        except Exception:
            log.warning("webapp server startup skipped")
    if config.WEBAPP_ENABLED and config.WEBAPP_AUTO_TUNNEL and not config.WEBAPP_URL_STATIC:
        _TASKS.append(asyncio.create_task(webapp_tunnel_loop(app), name="fysb-webapp-tunnel"))
    _TASKS.append(asyncio.create_task(auto_digest_loop(app), name="fysb-auto-digest"))
    post_init._tasks_ref = _TASKS
    log.info("background loops started (%d)", len(_TASKS))
    # v8.14.13 — «الصمّام الوقائي»: the boot card + the absence report ride a
    # DETACHED timed task — polling starts INSTANTLY and boot can never hang
    # on any network send (the v8.14.11 block awaited inside post_init).
    _TASKS.append(asyncio.create_task(_boot_valve_task(app), name="fysb-boot-valve"))


async def _boot_valve_task(app):
    """v8.14.13 — fires 25s after boot, hard-timeboxed at every step:
    the life card (build + DB verdict + the valve is armed), then the honest
    absence report. Boot latency is now structurally independent of both."""
    try:
        await asyncio.sleep(25)
        try:
            await asyncio.wait_for(_safe_send(
                app.bot, config.ADMIN_ID,
                f"👑 <b>البنية حية — v{config.VERSION}</b>\n"
                "<blockquote>▎🛡 الصمّام الوقائي مسلّح: كل ضغطة صامتة أو عالقة "
                "تُسجَّل وتُبلَّغ تلقائياً\n"
                "▎🩺 العين: أرسل <code>/btnfail</code> · الإصلاح الفوري: "
                "<code>/fix</code> · الفحص: <code>/ping</code></blockquote>"), 20)
        except Exception:
            pass
        try:
            from fysb.services import absence as _absence
            report, gap = await asyncio.wait_for(
                afn.run(_absence.build_absence_report), 15)
            if report:
                await asyncio.wait_for(_safe_send(app.bot, config.ADMIN_ID, report), 20)
                log.warning("ABSENCE: %s seconds since the last heartbeat — report sent", int(gap))
        except Exception:
            log.debug("absence report skipped (valve safe)")
    except asyncio.CancelledError:
        raise
    except Exception:
        log.debug("boot valve task ended harmlessly")


async def ui_health_loop(app):
    """v8.14.13 — the royal main valve loop (60s tick): starvation self-heal
    + silence alarm. The tick itself is `_valve_tick` — directly testable."""
    await asyncio.sleep(90)
    starve_ticks = 0
    while True:
        starve_ticks = await _valve_tick(app, starve_ticks)
        await asyncio.sleep(60)


async def _valve_tick(app, starve_ticks: int = 0) -> int:
    """One royal main valve cycle: (a) UI-pool starvation self-heal — a
    sustained queue recycles the worker pool automatically; (b) the silence
    alarm — ≥2 dead presses within 10 minutes PUSH the eye report to the
    owner (he never needs a working button to learn why his buttons died)."""
    from fysb import afn as _afn_mod
    from fysb.services import ui_diagnostics as _eye
    from fysb.services import audit as _audit
    try:
        depth = _afn_mod.stats()
        if depth["queued"] >= 4:
            starve_ticks += 1
        else:
            starve_ticks = 0
        if starve_ticks >= 2:
            starve_ticks = 0
            await afn.run(_afn_mod.recycle)
            await afn.run(_audit.log, 0, "ui_pool_recycled:auto")
            log.warning("VALVE: UI pool recycled after sustained starvation (%s)", depth)
            try:
                await asyncio.wait_for(_safe_send(
                    app.bot, config.ADMIN_ID,
                    "♻️ <b>الصمّام الوقائي شفى تجوّع عمال الواجهة تلقائياً</b> — "
                    f"الطابور كان {depth['queued']} عمليات معلقة. الأزرار تعود للعمل الآن؛ "
                    "السبب الحقيقي في العين: <code>/btnfail</code>"), 20)
            except Exception:
                pass
        # silence alarm — every event kind the eye records as a dead press
        recent = await afn.run(_eye.recent, 10)
        fresh = [e for e in recent
                 if e["kind"] in ("FAIL", "SILENT", "TIMEOUT")
                 and _absence_or_none(e) < 600]
        if len(fresh) >= 2:
            last = await afn.run(db.get_setting, "last_valve_alarm", "")
            if last != config.mecca_now().strftime("%Y-%m-%d %H:%M"):
                await afn.run(db.set_setting, "last_valve_alarm",
                              config.mecca_now().strftime("%Y-%m-%d %H:%M"))
                body = (
                    "🚨 <b><u>إنذار الصمّام الوقائي — ضغطات ميتة الآن</u></b>\n"
                    "<blockquote>" + "\n".join(
                        f"▎{_eye.KIND_LABEL.get(e['kind'], e['kind'])} — "
                        f"<code>{e['data'][:36]}</code> ({e['duration_ms'] or '?'}ms)"
                        for e in fresh[:5]) + "\n"
                    "▎🛠 الإصلاح الفوري من لوحة المفاتيح: <code>/fix</code> — "
                    "والسبب الحقيقي: <code>/btnfail</code></blockquote>")
                await asyncio.wait_for(_safe_send(app.bot, config.ADMIN_ID, body), 20)
                log.warning("VALVE: silence alarm pushed (%d dead presses/10min)", len(fresh))
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.debug("valve tick skipped: %s", type(e).__name__)
    return starve_ticks


def _absence_or_none(e: dict) -> float:
    """Age (seconds) of a ui_event row since now; broken stamps read ancient."""
    try:
        from datetime import datetime, timezone
        dt = datetime.fromisoformat(str(e.get("created_at") or ""))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).total_seconds()
    except Exception:
        return 1e12


def _warm_pg() -> None:
    """Warm the PG pool + prove connectivity with one cheap statement."""
    from fysb import pglayer
    # v6.11.0: four pre-opened keepalive sessions — with parallel worker-thread
    # DB calls the first buttons never pay a WAN connect, even under bursts.
    pglayer.warm(4)
    c = pglayer._acquire()
    try:
        cur = c.cursor()
        cur.execute("SELECT 1")
        cur.fetchall()
        cur.close()
    finally:
        pglayer._release(c)


async def post_shutdown(app):
    try:
        from fysb.webapp import tunnel as _tun
        await _tun.stop_tunnel()
    except Exception:
        pass
    srv = getattr(post_init, "_webapp_srv", None)
    if srv is not None:
        try:
            srv.close()
            await srv.wait_closed()
        except Exception:
            pass
    for t in getattr(post_init, "_tasks_ref", []) or []:
        t.cancel()
    for t in getattr(post_init, "_tasks_ref", []) or []:
        try:
            await t
        except asyncio.CancelledError:
            pass
    afn.shutdown()
    log.info("background loops stopped")


# --- v6.11.0 thread-offload helpers ---
def _armed_market_rows() -> list[dict]:
    """(v6.11.0 thread-offload helper) enabled+verified market rows for the engine."""
    with db.conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT symbol FROM market_catalog WHERE enabled=1 AND verified=1").fetchall()]


def _signal_row_by_id(signal_id: int):
    """(v6.11.0 thread-offload helper) one full signal row by id."""
    with db.conn() as c:
        return c.execute("SELECT * FROM signals WHERE id=?", (signal_id,)).fetchone()


def _market_row(symbol: str):
    """(v6.11.0 thread-offload helper) market_catalog row for card rendering."""
    with db.conn() as c:
        return c.execute("SELECT * FROM market_catalog WHERE symbol=?", (symbol,)).fetchone()


def _open_position_uids() -> list[int]:
    """(v6.11.0 thread-offload helper) users with OPEN demo positions."""
    with db.conn() as c:
        return [r["user_id"] for r in c.execute(
            "SELECT DISTINCT user_id FROM demo_positions WHERE status='OPEN'").fetchall()]
