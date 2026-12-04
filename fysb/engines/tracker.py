"""Signal lifecycle tracker — status updates from REAL price data only.

Rules:
  * Statuses: ACTIVE -> RUNNING -> TP1_HIT -> TP2_HIT -> TP3_HIT (or SL_HIT /
    CANCELLED / EXPIRED). RUNNING = candle data confirms price actually traded
    through the entry level — the signal is IN the market, no longer «بانتظار
    التنفيذ». A signal whose entry was never touched stays ACTIVE honestly.
  * REAL-ENTRY DISCIPLINE (v6.6.4): an UNFILLED (ACTIVE) signal earns NO
    lifecycle rewards — no TP banking, no halfway celebration. Price reaching
    TP1 without ever touching the entry KILLS the idea (CANCELLED — «فات
    الدخول»), it never gets re-branded as a winner. Targets are evaluated
    strictly FROM the fill candle onward (filled_at cutoff), so a pre-fill
    visit to TP1 can never be banked after a late retrace fill.
  * A TP/SL is only recorded when provider candles confirm the price actually
    traded through the level. On gaps where a candle spans both SL and TP, the
    conservative rule applies (SL first) — documented, never optimistic.
  * Missing/stale data -> skip the check entirely; no fabricated outcomes.
  * Users who received the signal are notified on state transitions (once).
"""
import json

from fysb import config, db, instruments
from fysb.engines import honesty, market_data
from fysb.config import log

TERMINAL = ("SL_HIT", "TP3_HIT", "CANCELLED", "EXPIRED", "LOCKED_50")
# v8.14.17 — the lock threshold is now the OWNER-EDITABLE setting
# honesty.lock_pips()/lock_usd() (default 50 gold pips = $5 at 0.01 lot).
# LOCK50_USD/NEAR50_USD below are only the documented DEFAULT fallbacks.
LOCK50_USD = 5.0
NEAR50_USD = 4.0

# v6.8.0 — CONSERVATIVE target confirmation: a target is banked only when the
# provider candle PENETRATES the level by this margin, not merely grazes it.
# Asymmetric by design, like every other rule here: SL stays EXACT (never
# optimistic on the loss side), TP requires real penetration (never optimistic
# on the win side). This kills single-tick feed-noise wicks from banked profits
# — the live complaint: «TP1 verified (+582.0 pips)» while the chart showed the
# high at 3637 vs TP1 3644 — a feed-noise touch must never read as a goal.
TP_CONFIRM_PIPS = 2.0


def _utc_cutoff(iso: str) -> str:
    """Normalize ANY stored timestamp to 'YYYY-MM-DD HH:MM:SS' (UTC) so it can
    be compared with candle datetimes of the same format.

    The pipeline stores created_at as config.now() -> ISO with a 'T' separator
    ("2026-11-23T00:41:33+00:00"), while every provider candle carries a
    'YYYY-MM-DD HH:MM:SS' string with a plain space. A raw string comparison
    (' ' < 'T') silently excluded EVERY candle newer than the signal — signals
    then stayed ACTIVE forever. Both sides are normalized here; timestamps are
    stored UTC-only platform-wide, and tz-aware values are converted to UTC.
    """
    s = (iso or "").strip()
    if not s:
        return "0000-01-01 00:00:00"
    try:
        from datetime import datetime, timezone
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return s.replace("T", " ")[:19]


def _provider_symbol(symbol: str) -> str:
    with db.conn() as c:
        r = c.execute("SELECT provider_symbol FROM market_catalog WHERE symbol=?", (symbol,)).fetchone()
    return r["provider_symbol"] if r else symbol


def _tracking_intervals_for(since_iso: str) -> tuple[tuple[str, int], ...]:
    """Pick the finest candle interval whose window covers `since_iso`.

    5min x 200 covers ~16.6h; 15min x 120 covers ~30h; 1h x 100 covers ~100h.
    Always retains all three intervals as a failover chain.
    """
    if not since_iso:
        return (("5min", 200), ("15min", 120), ("1h", 100))
    try:
        from datetime import datetime, timezone
        cut = _utc_cutoff(since_iso)
        dt = datetime.strptime(cut, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        age_hours = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0)
        if age_hours > 28.0:
            return (("1h", 100), ("15min", 120), ("5min", 200))
        if age_hours > 14.0:
            return (("15min", 120), ("1h", 100), ("5min", 200))
    except Exception:
        pass
    return (("5min", 200), ("15min", 120), ("1h", 100))


def _tracking_payload(provider_symbol: str, api_key: str, since_iso: str = "") -> dict:
    """Fetch a candle window LONG ENOUGH to cover the signal's whole lifetime.

    A young signal needs fine granularity (5min); an older one needs deeper
    history (15min -> 1h) so fills/TPs beyond 16h are never missed. Raises
    RuntimeError when everything fails.
    """
    last_err: Exception | None = None
    for interval, size in _tracking_intervals_for(since_iso):
        try:
            payload = market_data.fetch_candles(provider_symbol, interval, api_key, outputsize=size)
        except RuntimeError as e:
            last_err = e
            continue
        if market_data.is_stale(payload):
            last_err = RuntimeError(f"stale {interval} payload")
            continue
        bars = payload.get("values") or []
        if since_iso and (not bars or _utc_cutoff(bars[0]["datetime"]) > _utc_cutoff(since_iso)):
            last_err = RuntimeError(f"incomplete {interval} tracking history since {since_iso}")
            continue
        return payload
    raise last_err or RuntimeError("تعذر جلب شموع التتبع — كل المزودين فشلوا")


def fill_candle(sig: dict, candles: list[dict]) -> dict | None:
    """Candle-confirmed entry fill: the FIRST candle that actually traded
    through the entry level (a SELL fills when price trades at or ABOVE the
    entry; a BUY fills when price trades at or BELOW it). Returns that candle
    — its datetime becomes `filled_at`, the anchor for all TP/SL evaluation."""
    entry = float(sig["entry"])
    if sig["direction"] == "BUY":
        for c in candles:
            if float(c["low"]) <= entry:
                return c
        return None
    for c in candles:
        if float(c["high"]) >= entry:
            return c
    return None


def entry_filled(sig: dict, candles: list[dict]) -> bool:
    """Boolean form of fill_candle (kept for external callers)."""
    return fill_candle(sig, candles) is not None


def missed_target(sig: dict, candles: list[dict]) -> bool:
    """The entry was NEVER touched but price already reached TP1 — the idea is
    dead (the market ran away without giving the plan its fill). No result is
    credited: an unentered trade cannot win.
    Uses per-asset conservative TP confirmation buffer (v8.0.0)."""
    tp1 = float(sig["tp1"])
    pip = max(instruments.spec(sig["symbol"]).pip_size, 1e-9)
    buf = instruments.tp_confirm_pips(sig["symbol"]) * pip
    if sig["direction"] == "BUY":
        return any(float(c["high"]) >= tp1 + buf for c in candles)
    return any(float(c["low"]) <= tp1 - buf for c in candles)


def _legacy_active(sig: dict) -> bool:
    """Signals born BEFORE the Real-Entry protocol carry no birth quote and no
    filled_at — an at-market birth under the old pipeline is invisible to the
    candle-touch check (price left the entry forever and never came back: the
    exact «بانتظار التنفيذ للأبد» bug). Rows created after the protocol epoch
    have an exact birth status and are NEVER touched by the heuristic."""
    if sig.get("filled_at"):
        return False
    epoch = db.get_setting("real_entry_protocol_since", "")
    if not epoch:
        return True          # epoch not seeded yet — treat as legacy
    return (sig.get("created_at") or "") < epoch


def _legacy_birth_fill(sig: dict, candles: list[dict]) -> dict | None:
    """Salvage proof for legacy at-market births: the first tracked candle's
    OPEN is the closest recorded witness of the birth price. If it sits ON the
    fill side or within a small at-market band (10% of the risk leg, min 5
    pips), the trade filled at birth. Pending-retrace rows (open far on the
    waiting side) are never touched."""
    if not candles:
        return None
    first = candles[0]
    entry = float(sig["entry"])
    risk = abs(entry - float(sig["stop"]))
    pip = max(instruments.spec(sig["symbol"]).pip_size, 1e-9)
    band = max(0.10 * risk, 5 * pip)
    try:
        o = float(first.get("open") or first.get("close") or 0.0)
    except (TypeError, ValueError):
        return None
    if sig["direction"] == "BUY":
        return first if o <= entry + band else None
    return first if o >= entry - band else None


def check_open_signals(api_key: str) -> dict:
    """Scan all open signals against recent candles; update states.

    Returns stats + notifications [(user_id, text), ...] + LIVE-CARD edits
    [(user_id, chat_id, message_id, text), ...] — the caller edits the user's
    ORIGINAL signal message in place so the first card never goes stale.
    """
    stats = {"checked": 0, "updated": 0, "refreshed": 0, "skipped_stale": 0, "errors": 0}
    notifications: list[tuple[int, str]] = []
    edits: list[tuple[int, str, int, str]] = []
    proof_signals: list[dict] = []
    chart_events: list[dict] = []
    admin_notice = ""
    with db.conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM signals WHERE status IN ('ACTIVE','RUNNING','TP1_HIT','TP2_HIT') "
            "AND (closed_at IS NULL OR closed_at='') ORDER BY id").fetchall()]
    catalog_map = _load_market_catalog_map() if rows else {}

    def _record_chart_event(s: dict, ev_name: str, pay: dict, lpx: float, res_pips: float, notes_list: list):
        chart_bars = list((pay or {}).get("values") or [])[-60:]
        if len(chart_bars) < 5:
            return
        targets = [t for t, _ in (notes_list or [])]
        eff_status = {"TP1_BE": "TP1_HIT", "TP2_BE": "TP2_HIT", "HALFWAY": "RUNNING"}.get(ev_name, ev_name)
        eff_hit = {"TP1_HIT": 1, "TP1_BE": 1, "TP2_HIT": 2, "TP2_BE": 2, "TP3_HIT": 3}.get(ev_name, int(s.get("hit_tp") or 0))
        chart_events.append({
            "sig": {
                **s,
                "status": eff_status,
                "hit_tp": eff_hit,
                "pips_result": res_pips if res_pips != 0.0 else float(s.get("pips_result") or 0.0),
                "live_px": lpx,
            },
            "event": ev_name,
            "candles": chart_bars,
            "targets": targets,
            "live_px": lpx,
            "pips": res_pips if res_pips != 0.0 else (drift_pips(s["symbol"], s["direction"], float(s["entry"]), lpx) if lpx else 0.0),
        })

    for sig in rows:
        stats["checked"] += 1
        symbol = sig["symbol"]
        mkt_row = catalog_map.get(symbol)
        prov_sym = (mkt_row["provider_symbol"] if mkt_row and mkt_row.get("provider_symbol") else symbol)
        try:
            since = sig.get("filled_at") or sig.get("created_at") or ""
            payload = _tracking_payload(prov_sym, api_key, since_iso=since)
        except RuntimeError as e:
            stats["errors"] += 1
            _log(symbol, sig["timeframe"], "TRACK_ERROR", str(e)[:200])
            continue
        # candles strictly AFTER signal creation (avoid counting the forming bar)
        cutoff = _utc_cutoff(sig["created_at"])
        candles = [c for c in payload["values"] if c["datetime"] >= cutoff]
        if not candles:
            stats["skipped_stale"] += 1
            continue
        live_px = _payload_close(payload)

        # ---- UNFILLED signals: fill watch or honest death — nothing else ----
        if sig["status"] == "ACTIVE":
            fill_c = fill_candle(sig, candles)
            if fill_c is None and _legacy_active(sig):
                fill_c = _legacy_birth_fill(sig, candles)
            if fill_c:
                stats["updated"] += 1
                sig["filled_at"] = fill_c["datetime"]
                # v8.20.0 — FILL CARD FIRST (owner decree, guaranteed): the
                # documented fill card is emitted BEFORE every other alert —
                # even when this same tracking pass also documents a lock
                # close. The user-visible chronology now always equals the
                # market chronology: دخلت → أُمّنت → أُغلقت. The trade itself
                # is still evaluated from the fill candle onward, unchanged.
                notes, _, fill_edits = _apply_transition(
                    sig, "RUNNING", payload, live_px, filled_at=fill_c["datetime"])
                notifications.extend(notes)
                edits.extend(fill_edits)
                sig["status"] = "RUNNING"
                # v8.14.11 — the royal fill gate: demo auto-execution fires on
                # the TRUE fill — even when the close lands in this same pass
                # (each demo position is governed by real prices by its own
                # maintenance loop, so an opened-then-locked trade still lives
                # honestly in the demo ledger).
                try:
                    from fysb.services import user_trade as _ut
                    notifications.extend(_ut.dispatch_demo_fills(sig))
                except Exception:
                    pass
                _lock_info: dict = {}
                transition = _evaluate_signal(sig, candles, cutoff=fill_c["datetime"],
                                              lock_out=_lock_info)
                _handle_lock_arm(sig, _lock_info, transition, payload, live_px, notifications,
                                chart_event=_record_chart_event)
                if transition:
                    notes, res_pips, new_edits = _apply_transition(
                        sig, transition, payload, live_px, filled_at=fill_c["datetime"])
                    notifications.extend(notes)
                    edits.extend(new_edits)
                    sig["status"] = transition
                    _record_chart_event(sig, transition, payload, live_px, res_pips, notes)
                    if transition in ("TP2_HIT", "TP3_HIT"):
                        proof_signals.append({
                            **sig,
                            "status": transition,
                            "pips_result": res_pips,
                            "candles": list(payload["values"])[-72:],
                        })
                    continue
                # Same-pass half-TP1 check (post-fill candles only) — mirrors
                # the standing pass below; the activation edit already
                # refreshed the card, so only notes are extended.
                half_fired = False
                if not sig.get("half_notified"):
                    try:
                        post = [c for c in candles
                                if c["datetime"] >= _utc_cutoff(sig["filled_at"])]
                        if post and halfway_reached(sig, post):
                            with db.conn() as c:
                                c.execute("UPDATE signals SET half_notified=1 WHERE id=? AND half_notified=0",
                                          (sig["id"],))
                            h_notes, _ = _halfway_notes(sig, post, live_px)
                            notifications.extend(h_notes)
                            _record_chart_event(sig, "HALFWAY", payload, live_px, 0.0, h_notes)
                            half_fired = True
                    except Exception:
                        pass
                if not half_fired:
                    _record_chart_event(sig, "RUNNING", payload, live_px, 0.0, notes)
                _persist_floating_extremes(sig, payload)   # v8.28.5 lifetime extremes
                continue
            if missed_target(sig, candles):
                stats["updated"] += 1
                notes, _, new_edits = _apply_transition(sig, "CANCELLED", payload, live_px)
                notifications.extend(notes)
                edits.extend(new_edits)
                _log(symbol, sig["timeframe"], "MISSED_ENTRY",
                     f"signal #{sig['id']} reached TP1 without ever touching the entry")
                continue
            # v6.25.0 (#8): Smart pending CHoCH auto-invalidation
            inv_ok, inv_why = detect_pending_choch_invalidation(sig, candles)
            if inv_ok:
                stats["updated"] += 1
                notes, _, new_edits = _apply_transition(sig, "CANCELLED", payload, live_px)
                notifications.extend(notes)
                edits.extend(new_edits)
                _log(symbol, sig["timeframe"], "PENDING_INVALIDATED", f"signal #{sig['id']} {inv_why}")
                continue
            # Still a live pending plan: keep the card pulsing with the real
            # price, but NEVER bank targets or celebrate halfway for a trade
            # the market has not given us yet.
            if live_px and _should_refresh(sig, live_px):
                refs = _delivery_refs(sig["id"])
                if refs:
                    edits.extend(_card_refresh_edits(sig, live_px, refs))
                    with db.conn() as c:
                        c.execute("UPDATE signals SET live_px=?, data_time=? WHERE id=?",
                                  (live_px, payload["last_candle_iso"], sig["id"]))
                    stats["refreshed"] += 1
            continue

        # ---- FILLED signals: full lifecycle from the fill candle onward ----
        _lock_info = {}
        transition = _evaluate_signal(sig, candles, live_px=live_px, lock_out=_lock_info)
        _handle_lock_arm(sig, _lock_info, transition, payload, live_px, notifications,
                                chart_event=_record_chart_event)
        if transition:
            stats["updated"] += 1
            notes, result_pips, new_edits = _apply_transition(sig, transition, payload, live_px)
            notifications.extend(notes)
            edits.extend(new_edits)
            _record_chart_event(sig, transition, payload, live_px, result_pips, notes)
            if transition in ("TP2_HIT", "TP3_HIT"):
                proof_signals.append({
                    **sig,
                    "status": transition,
                    "pips_result": result_pips,
                    "candles": list(payload["values"])[-72:],
                })
            continue
        # Half-TP1 secure-profit advisory (one-time per signal, data-verified,
        # strictly while RUNNING — never fires retroactively after TP1/TP2 is already banked)
        if not sig.get("half_notified") and sig["status"] == "RUNNING":
            try:
                fill_cut = _utc_cutoff(sig.get("filled_at") or sig["created_at"])
                post = [c for c in candles if c["datetime"] >= fill_cut]
                if post and halfway_reached(sig, post):
                    with db.conn() as c:
                        c.execute("UPDATE signals SET half_notified=1 WHERE id=? AND half_notified=0", (sig["id"],))
                    notes, new_edits = _halfway_notes(sig, post, live_px)
                    notifications.extend(notes)
                    edits.extend(new_edits)
                    _record_chart_event(sig, "HALFWAY", payload, live_px, 0.0, notes)
            except Exception:
                pass
        # v6.25.0 (#10): Early Invalidation Warning (one-time per RUNNING trade)
        if sig["status"] == "RUNNING" and int(sig.get("hit_tp") or 0) == 0 and live_px:
            try:
                warn_ok, warn_txt = detect_early_invalidation(sig, live_px, candles)
                if warn_ok and warn_txt:
                    notifications.extend(_alert_targets(sig, warn_txt))
            except Exception:
                pass
        # Live-card pulse: re-render the ORIGINAL delivered card while the price
        # moved meaningfully — the user's first message is the live board.
        _persist_floating_extremes(sig, payload)   # v8.28.5 lifetime extremes (filled, open)
        if live_px and _should_refresh(sig, live_px):
            refs = _delivery_refs(sig["id"])
            if refs:
                edits.extend(_card_refresh_edits(sig, live_px, refs))
                with db.conn() as c:
                    c.execute("UPDATE signals SET live_px=?, data_time=? WHERE id=?",
                              (live_px, payload["last_candle_iso"], sig["id"]))
                stats["refreshed"] += 1
    # v8.14.11 — the honest heartbeat: one stamp per cycle feeds the
    # boot-time Absence Ledger (the bot never pretends it was always there).
    try:
        from fysb.services.absence import stamp_cycle
        stamp_cycle()
    except Exception:
        pass
    return {"stats": stats, "notifications": notifications,
            "admin_notice": admin_notice, "edits": edits,
            "proof_signals": proof_signals, "chart_events": chart_events}


def _persist_floating_extremes(sig: dict, payload: dict) -> None:
    """v8.28.5 — «التوثيق الملكي»: keep the LIFETIME floating extremes on the
    row (guarded MAX updates — they only grow, never shrink, never rewrite
    history). Called on every tracking pass over FILLED open signals so the
    audit record carries أقصى ربح عائم / أقصى خسارة عائمة at all times."""
    try:
        fav_px, fav_pips = _documented_extreme(sig, payload, adverse=False)
        adv_px, adv_pips = _documented_extreme(sig, payload, adverse=True)
        if not fav_px and not adv_px:
            return
        with db.tx(immediate=True) as c:
            c.execute("""UPDATE signals SET
                         max_fav_px=CASE WHEN ? > max_fav_pips THEN ? ELSE max_fav_px END,
                         max_fav_pips=MAX(max_fav_pips, ?),
                         max_adv_px=CASE WHEN ? > max_adv_pips THEN ? ELSE max_adv_px END,
                         max_adv_pips=MAX(max_adv_pips, ?)
                         WHERE id=?""",
                      (float(fav_pips), float(fav_px), float(fav_pips),
                       float(adv_pips), float(adv_px), float(adv_pips), int(sig["id"])))
    except Exception as e:
        _log(sig.get("symbol", "?"), sig.get("timeframe", "?"), "EXTREMES_SKIP", str(e)[:120])


def _documented_extreme(sig: dict, payload: dict, adverse: bool = False) -> tuple[float, float]:
    """(extreme_price, signed_pips) — the furthest documented price travel
    within the tracked window AFTER the fill anchor. v8.13.5: the side is
    HONEST to the card being sent — target/running cards witness the trade's
    own direction (favour side), while SL_HIT/BE cards must witness the
    OPPOSITE side (for a SELL: the max HIGH is the stop-touch evidence; the
    old favour-side min-low printed a self-contradicting «-14.3 pips» witness
    next to a «-118.2 pips» stop announcement)."""
    try:
        entry = float(sig["entry"])
        cut = _utc_cutoff(sig.get("filled_at") or sig.get("created_at") or "")
        post = [c for c in (payload.get("values") or []) if c.get("datetime", "") >= cut]
        if not post:
            return 0.0, 0.0
        if (sig["direction"] == "BUY") != bool(adverse):
            ext = max(float(c["high"]) for c in post)      # BUY-favour / SELL-adverse
        else:
            ext = min(float(c["low"]) for c in post)       # SELL-favour / BUY-adverse
        return ext, drift_pips(sig["symbol"], sig["direction"], entry, ext)
    except Exception:
        return 0.0, 0.0


def _alert_targets(sig: dict, text: str) -> list[tuple]:
    """Build deduplicated push-alert targets for a signal.

    * Respects private SIGNAL_NOW isolation (does NOT spam ADMIN_ID on a
      subscriber's private on-demand query).
    * Deduplicates targets so ADMIN_ID never receives 2 copies if already
      present in signal_deliveries.
    * Includes broadcast channels (user_id <= 0 routed via chat_id).
    """
    from fysb.engines.signal_engine import admin_accepts_market
    with db.conn() as c:
        refs = [dict(r) for r in c.execute(
            "SELECT user_id, chat_id FROM signal_deliveries WHERE signal_id=?", (sig["id"],))]
    notes: list[tuple] = []
    seen: set[str] = set()
    for r in refs:
        duid = int(r["user_id"] or 0)
        target = r["chat_id"] if duid <= 0 else duid
        if target in (None, "", 0):
            continue
        key = str(target)
        if key not in seen:
            seen.add(key)
            notes.append((target, text))
    sig_src = (sig.get("source") or "AUTO").upper()
    private = bool(sig.get("private_user_id")) or sig_src in (
        "SIGNAL_NOW", "TRUE_ANALYSIS_INSTANT", "TRUE_ANALYSIS_CONFIRMED")
    if (not private and config.ADMIN_ID
            and str(config.ADMIN_ID) not in seen
            and admin_accepts_market(sig["symbol"])):
        notes.append((config.ADMIN_ID, text))
    return notes


def _halfway_notes(sig: dict, candles: list[dict], live_px: float = 0.0) -> tuple[list[tuple[int, str]], list]:
    """LUXURY half-way secure-profit advisory (v6.8.0) — for every receiver AND
    the admin (the old one-liner «💧 إشارة #N … نصف الطريق» is gone; admin sees
    the same royal card with REAL numbers: documented travel, progress toward
    TP1, USD at 0.01 lot for any pair, and the money-management protocol).
    (+ live-card edits so the original message shows the current state)."""
    from fysb import instruments
    from fysb.theme import bar, dir_badge, esc, tf_name
    symbol = sig["symbol"]
    entry = float(sig["entry"])
    tp1 = float(sig["tp1"])
    dist = abs(tp1 - entry)
    px = float(live_px or 0.0)
    drift = drift_pips(symbol, sig["direction"], entry, px) if px else 0.0
    progress = min(100.0, max(0.0, (drift / instruments.pips(symbol, entry, tp1) * 100.0)
                              if instruments.pips(symbol, entry, tp1) > 0 else 0.0))
    remaining = instruments.pips(symbol, entry, tp1) - max(0.0, drift)
    usd_now = instruments.usd_move(symbol, drift, 0.01, px=px) if px else 0.0
    usd_tp1 = instruments.usd_move(symbol, instruments.pips(symbol, entry, tp1), 0.01, px=tp1)
    tp2_val = float(sig["tp2"] or tp1)
    tp3_val = float(sig["tp3"] or tp1)
    usd_tp2 = instruments.usd_move(symbol, instruments.pips(symbol, entry, tp2_val), 0.01, px=tp2_val)
    usd_tp3 = instruments.usd_move(symbol, instruments.pips(symbol, entry, tp3_val), 0.01, px=tp3_val)
    text = (
        f"💧 <b>إدارة الصفقة</b> — {esc(symbol)} {dir_badge(sig['direction'])} ⏱ {tf_name(sig['timeframe'])}\n"
        f"<blockquote>"
        f"▎✨ وصل السعر <b>نصف الطريق</b> نحو الهدف الأول.\n"
        f"▎✅ <b>الصفقة تعتبر رابحة حتى الآن</b> — حققت <b>{drift:+.1f} نقطة</b> من الدخول"
        + (f" و<b>{usd_now:+,.2f} $</b> بـ 0.01 لوت.\n" if px else "\n")
        + f"▎📍 السعر الآن: <code>{instruments.fmt_price(symbol, px)}</code>"
        f" · <b>{drift:+.1f} pips</b> من الدخول"
        + (f" · تقدم {progress:.0f}% نحو TP1 {bar(progress, 100)}\n" if px else "\n")
        + (f"▎🏁 المتبقي نحو TP1: <b>{max(0.0, remaining):.1f} pips</b> (الهدف <code>{instruments.fmt_price(symbol, tp1)}</code>)\n"
           if px else f"▎🎯 الهدف الأول: <code>{instruments.fmt_price(symbol, tp1)}</code>\n")
        + f"▎💵 <b>الربح الحقيقي الآن بـ 0.01 لوت:</b> <b>{usd_now:+,.2f} $</b>"
          f" · وعند TP1: <b>{usd_tp1:+,.2f} $</b>\n"
        + f"▎📈 مسار الربح الكامل بـ 0.01 لوت: TP1 <b>{usd_tp1:+,.2f} $</b> · TP2 <b>{usd_tp2:+,.2f} $</b> · TP3 <b>{usd_tp3:+,.2f} $</b>\n"
        + f"▎🛡 <b>بروتوكول التأمين (نصيحة مالية):</b> انقل وقف الخسارة الآن إلى نقطة الدخول "
          f"<code>{instruments.fmt_price(symbol, entry)}</code> وأغلق <b>50%</b> من الحجم — "
          f"تصبح الصفقة المتبقية خالية من المخاطرة تماماً.\n"
        + f"▎⏱ الحالة: <b>نشطة — متابعة لحظية حتى الأهداف أو الوقف</b>\n"
        + f"</blockquote>\n"
        + f"<i>أرقام موثقة من أسعار السوق الفعلية — إدارة صفقتك بيدك، والتنبيه لا ينفذ في حسابك تلقائياً إلا إذا فعّلت التنفيذ الآلي في حسابك التجريبي.</i>"
    )
    notes = _alert_targets(sig, text)
    edits = _card_refresh_edits(sig, live_px, _delivery_refs(sig["id"]))
    return notes, edits


def _payload_close(payload: dict) -> float:
    """Latest confirmed close price from the tracking payload (0.0 if absent)."""
    vals = payload.get("values") or []
    if vals and vals[-1].get("close"):
        try:
            return float(vals[-1]["close"])
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def seq_of(signal_id: int) -> int:
    """REAL sequential number — the SAME number the signals center displays.

    The center numbers signals chronologically via ROW_NUMBER (deleting any
    signal makes the following ones take the freed number). The rank of id X
    among all signals ordered by id equals COUNT(id <= X), so every alert can
    show the exact number the admin sees — never a stale internal id like the
    live «إشارة #12» complaint after deletions (v6.8.1 numbering integrity)."""
    try:
        with db.conn() as c:
            r = c.execute("SELECT COUNT(*) n FROM signals WHERE id<=?", (signal_id,)).fetchone()
        return int(r["n"]) if r else signal_id
    except Exception:
        return signal_id


def drift_pips(symbol: str, direction: str, entry: float, px: float) -> float:
    """Signed pips from entry — positive means IN the trade's favour.

    instruments.pips() is a bare absolute distance; a card that shows «+60
    pips» on a SELL trading ABOVE its entry lies to the user. Signed drift
    keeps every live line honest (the user compares against his real P/L)."""
    d = instruments.pips(symbol, entry, px)
    favourable = (px <= entry) if (direction or "").upper() == "SELL" else (px >= entry)
    return d if favourable else -d


def _delivery_refs(signal_id: int) -> list[dict]:
    """Deliveries that carry an editable original card (chat_id + message_id).
    Rows delivered before v6.7.0 have empty refs — nothing to edit for them."""
    with db.conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT user_id, chat_id, message_id FROM signal_deliveries "
            "WHERE signal_id=? AND message_id!=0 AND chat_id!=''", (signal_id,)).fetchall()]


REFRESH_PIPS = 3.0   # re-render the original card after this much price travel


def _should_refresh(sig: dict, live_px: float) -> bool:
    prev = float(sig.get("live_px") or 0)
    if prev <= 0:
        return True                                  # first pulse ever
    return abs(live_px - prev) >= REFRESH_PIPS * max(instruments.spec(sig["symbol"]).pip_size, 1e-9)


def _market_row(symbol: str):
    with db.conn() as c:
        r = c.execute("SELECT * FROM market_catalog WHERE symbol=?", (symbol,)).fetchone()
    return dict(r) if r else None


def _load_market_catalog_map() -> dict[str, dict]:
    """Batch-load market_catalog once per tracker pass (eliminates N+1 queries)."""
    with db.conn() as c:
        return {r["symbol"]: dict(r) for r in c.execute("SELECT * FROM market_catalog").fetchall()}


def _load_demo_accounts_map(uids: list[int]) -> dict[int, dict]:
    """Batch-load demo_accounts for a signal's recipients in 1 SQL query."""
    uniq = sorted({int(u) for u in uids if int(u or 0) > 0})
    if not uniq:
        return {}
    out: dict[int, dict] = {}
    with db.conn() as c:
        for i in range(0, len(uniq), 400):
            chunk = uniq[i:i + 400]
            ph = ",".join("?" * len(chunk))
            for r in c.execute(f"SELECT * FROM demo_accounts WHERE user_id IN ({ph})", tuple(chunk)).fetchall():
                out[int(r["user_id"])] = dict(r)
    return out


_EDIT_MARKUP: dict[tuple[str, int], object] = {}


def markup_for_edit(chat_id, message_id: int):
    """Return preserved interactive signal keyboard for live in-place card edits."""
    return _EDIT_MARKUP.pop((str(chat_id), int(message_id)), None)


def _live_tp_progress_bar(sig: dict, live_px: float) -> str:
    """Compact luxury visual progress bar from Entry -> TP3 (or SL) for live RUNNING cards."""
    entry = float(sig.get("entry") or 0.0)
    tp3 = float(sig.get("tp3") or sig.get("tp1") or 0.0)
    direction = str(sig.get("direction") or "BUY").upper()
    span = abs(tp3 - entry)
    if span <= 1e-9 or live_px <= 0:
        return ""
    move = (live_px - entry) if direction == "BUY" else (entry - live_px)
    pct = max(0, min(100, int(round((move / span) * 100))))
    filled = max(0, min(8, int(round(pct / 12.5))))
    blocks = "🟩" * filled + "⬜" * (8 - filled)
    hit_tp = int(sig.get("hit_tp") or 0)
    tp_flags = f"TP1 {'✅' if hit_tp >= 1 else '▫️'} · TP2 {'✅' if hit_tp >= 2 else '▫️'} · TP3 {'✅' if hit_tp >= 3 else '▫️'}"
    return f"\n▎📊 التقدم نحو الأهداف: {blocks} <b>{pct}%</b>\n▎🏁 {tp_flags}"


def _base_live_card_text(sig: dict, px: float, row=None) -> str:
    """Build the invariant portion of the live signal card ONCE per signal.

    v7.5.0 Luxury Live Board:
      * Clearly distinguishes ACTIVE (بانتظار لمس الدخول), RUNNING (مفعّلة قيد التنفيذ في السوق),
        TP1/TP2 secured runners (مؤمّنة على الدخول), and CLOSED final stamps ON THE SAME CARD.
      * Once CLOSED (including TP1/TP2 closed at breakeven), NEVER appends a drifting live price.
    """
    from fysb.theme import is_signal_closed
    from fysb.ui.cards import render_signal_card
    if row is None:
        row = _market_row(sig["symbol"])
    text = render_signal_card(sig, user_view=True, row=row)
    closed = is_signal_closed(sig)
    st = (sig.get("status") or "").upper()
    if closed:
        if st in ("TP1_HIT", "TP2_HIT"):
            banked = float(sig.get("pips_result") or 0.0)
            text += (
                f"\n\n<blockquote>🔒 <b>الصفقة مغلقة نهائياً على ربح محقق ({banked:+.1f} pips)</b> — "
                f"أُغلق الجزء المتبقي عند نقطة التأمين (الدخول) وانتهت متابعة هذه الإشارة؛ "
                f"المحرك يبحث الآن عن الفرص الجديدة.</blockquote>"
            )
        elif st == "TP3_HIT":
            banked = float(sig.get("pips_result") or 0.0)
            text += (
                f"\n\n<blockquote>👑 <b>صفقة مكتملة بجميع الأهداف ({banked:+.1f} pips)</b> — "
                f"تم إغلاق المتابعة بنجاح كامل.</blockquote>"
            )
        return text
    if px:
        entry = float(sig["entry"])
        drift = drift_pips(sig["symbol"], sig["direction"], entry, px)
        usd01 = instruments.usd_move(sig["symbol"], drift, 0.01, px=px)
        side = "أعلى الدخول" if px > entry else ("عند الدخول" if px == entry else "أدنى الدخول")
        px_fmt = instruments.fmt_price(sig["symbol"], px, row)
        if st == "ACTIVE":
            ribbon = (
                f"⏳ <b>الحالة الحية: بانتظار التنفيذ (لم يُلمس الدخول بعد)</b>\n"
                f"▎💰 <b>سعر السوق الآن:</b> <code>{px_fmt}</code> · {side} · "
                f"المسافة للدخول: <b>{abs(drift):.1f} pips</b>"
            )
        elif st == "RUNNING":
            mood = "📈 ربح عائم" if drift >= 0 else "📉 تراجع عائم"
            ribbon = (
                f"🚀 <b>الحالة الحية: مفعّلة — قيد التنفيذ في السوق الآن</b>\n"
                f"▎💰 <b>سعر السوق الآن:</b> <code>{px_fmt}</code> · {mood}: "
                f"<b>{drift:+.1f} pips</b> (<code>{usd01:+,.2f}$</code> / 0.01)"
                + _live_tp_progress_bar(sig, px)
            )
        elif st in ("TP1_HIT", "TP2_HIT"):
            ribbon = (
                f"🏁 <b>الحالة الحية: قيد السوق — هدف محقق ومؤمّنة على الدخول 🛡</b>\n"
                f"▎💰 <b>سعر السوق الآن:</b> <code>{px_fmt}</code> · "
                f"<b>{drift:+.1f} pips</b> (<code>{usd01:+,.2f}$</code> / 0.01)"
                + _live_tp_progress_bar(sig, px)
            )
        else:
            ribbon = (
                f"💰 <b>سعر السوق الآن:</b> <code>{px_fmt}</code>"
                f" · {side} · <b>{drift:+.1f} pips</b> من الدخول"
            )
        text += f"\n\n<blockquote>{ribbon}</blockquote>"
    return text


def _live_card_text(sig: dict, uid: int, px: float, row=None, acc=None, base_text: str | None = None) -> str:
    """Rebuild the EXACT luxury card the user first received — current status,
    fresh market pulse, personal block. This text REPLACES the original
    message body via edit_message_text, so the first card is the live board."""
    from fysb.services import user_trade
    if row is None:
        row = _market_row(sig["symbol"])
    text = base_text if base_text is not None else _base_live_card_text(sig, px, row=row)
    if int(uid or 0) > 0:
        personal = user_trade.personal_block(sig, uid, row=row, acc=acc)
        if personal:
            text += "\n\n<blockquote>" + personal + "</blockquote>"
    else:
        text += f"\n\n📡 <b>{config.BOT_SIGNATURE}</b>"
    return text


def _card_refresh_edits(sig: dict, live_px: float, refs: list[dict], market_row=None) -> list:
    """Edits for every delivered card — builds the base card ONCE and
    batch-loads all recipients' demo accounts in 1 SQL query (O(1) instead of 3N).
    Also preserves the interactive luxury action keyboard on every live edited user card."""
    if not refs:
        return []
    from fysb.ui import keyboards as _kb
    row = market_row if market_row is not None else _market_row(sig["symbol"])
    base_text = _base_live_card_text(sig, live_px, row=row)
    acc_map = _load_demo_accounts_map([r["user_id"] for r in refs])
    user_markup = _kb.signal_action_keyboard(int(sig["id"]))
    out = []
    for r in refs:
        uid = int(r["user_id"] or 0)
        mid = int(r["message_id"])
        if uid > 0:
            if len(_EDIT_MARKUP) > 4000:
                _EDIT_MARKUP.clear()
            _EDIT_MARKUP[(str(r["chat_id"]), mid)] = user_markup
        out.append((
            r["user_id"], r["chat_id"], mid,
            _live_card_text(sig, r["user_id"], live_px, row=row,
                            acc=acc_map.get(uid), base_text=base_text),
        ))
    return out


def _sl_touch_plausible(walked: list[dict], idx: int, touch_px: float,
                        direction: str, a: float) -> bool:
    """v8.13.5 — spike guard for stop-loss touches. A candle whose extreme
    blasts beyond the prior 5-bar range by >3x ATR is feed garbage (the #46
    incident: a futures-premium spike faked an SL touch the broker chart never
    showed). Such an isolated outlier must not kill the trade on its own —
    a real stop touch repeats on the next candle/next poll. With too little
    history or no usable ATR the touch is judged plausible (no blocking)."""
    if idx < 3 or a <= 0:
        return True
    ref_lo, ref_hi = [], []
    for c in walked[max(0, idx - 5):idx]:
        ref_lo.append(float(c["low"]))
        ref_hi.append(float(c["high"]))
    if not ref_lo:
        return True
    if direction == "SELL":
        return touch_px <= (max(ref_hi) + 3.0 * a)
    return touch_px >= (min(ref_lo) - 3.0 * a)


def _evaluate_signal(sig: dict, candles: list[dict], cutoff: str = "", live_px: float = 0.0,
                    lock_out: dict | None = None) -> str | None:
    """Return the next status if price data justifies it, else None.

    Only candles AT/AFTER the fill anchor are walked — `cutoff` (or the
    signal's filled_at, or its creation time as last resort). A retrace fill
    that arrives AFTER price already visited TP1 can never bank that stale
    touch: the visit happened before the trade existed.

    Chronological, order-honest walk:
      * A stop-loss touch BEFORE any target progress kills the trade ->
        SL_HIT immediately (a trade stopped out first must never be re-branded
        as a winner just because price later crossed a target).
      * Once a target is banked, the remaining position keeps running toward
        the next ones (best-progress semantics — unchanged from the royal
        baseline); later stop touches on the original stop do not downgrade a
        partially-secured trade.
      * Gap candles that span both levels resolve to the banked target of the
        conservative model already in place.
    """
    direction = sig["direction"]
    entry = float(sig["entry"])
    sl, tp1, tp2, tp3 = sig["stop"], sig["tp1"], sig["tp2"], sig["tp3"]
    hit_tp = int(sig["hit_tp"] or 0)
    symbol_key = sig["symbol"]

    cut = _utc_cutoff(cutoff or sig.get("filled_at") or sig.get("created_at") or "")
    walked = [c for c in candles if _utc_cutoff(c["datetime"]) >= cut]
    if not walked:
        return None
    # v8.0.0 (SIG-5): Per-asset TP confirmation buffer + realistic Bid/Ask spread
    # (for SELL orders, Bid-only charts underestimate Ask stops/exits by ~spread)
    pip = max(instruments.spec(sig["symbol"]).pip_size, 1e-9)
    buf = instruments.tp_confirm_pips(sig["symbol"]) * pip
    ask_spread = instruments.typical_spread_pips(sig["symbol"]) * pip * 0.5
    # v8.13.5 — ATR for the stop-touch spike guard (0.0 when history is short)
    try:
        from fysb.engines.analysis import atr as _atr
        a = _atr(walked) or _atr(candles or []) or 0.0
    except Exception:
        a = 0.0
    progress_tp = hit_tp
    # Track the bar index where the already-banked target (hit_tp) was reached
    # so the fill bar itself (at entry) never false-triggers a breakeven stop.
    banked_bar_idx = -1
    be_stopped = False
    # v8.14.10 — «القفل الملكي +50»: any open trade whose DOCUMENTED favorable
    # excursion reaches +$5 (0.01 lot — real usd_move, every market) is LOCKED:
    # from that closed-candle touch onward it can never close below +$5 — a
    # retrace into the original stop closes at the LOCKED level, not a loss.
    # Chronological: a stop touch on bars BEFORE the lock touch still kills
    # (pre-lock honesty unchanged); once any target banks, the existing BE
    # machinery governs (the lock only guards the unbanked trade).
    lock_on = honesty.lock50_enabled()
    # v8.14.17 — the owner's EDITABLE threshold (default 50 gold pips = $5 at
    # 0.01 lot; any value 20–500 via settings). USD-threshold stays uniform
    # across markets through the real usd_move per-pip equivalence.
    _lock_usd = honesty.lock_usd()
    _near_usd = max(_lock_usd - 1.0, 0.5)
    lock_pre_armed = bool(int(sig.get("profit_50_hit") or 0))
    lock_armed = lock_pre_armed
    locked_price = float(sig.get("locked_sl") or 0.0)
    lock_arm_idx = -1
    if lock_pre_armed and str(sig.get("profit_50_at") or ""):
        # the arming candle's datetime is persisted — never re-close a
        # pre-armed trade on the very bar that armed it
        _arm_cut = _utc_cutoff(str(sig["profit_50_at"]))
        for _i, _cc in enumerate(walked):
            if _utc_cutoff(_cc["datetime"]) >= _arm_cut:
                lock_arm_idx = _i
                break
    if lock_out is None:
        lock_out = {}
    lock_mrow = _market_row(sig["symbol"])
    lock_pip = pip
    for idx, c in enumerate(walked):
        hi, lo = c["high"], c["low"]
        if direction == "BUY":
            sl_now = lo <= sl
            be_now = lo <= entry
            if hit_tp == 1 and banked_bar_idx < 0 and hi >= tp1 + buf:
                banked_bar_idx = idx
            elif hit_tp == 2 and banked_bar_idx < 0 and hi >= tp2 + buf:
                banked_bar_idx = idx
            new_tp = 0
            if progress_tp == 0 and hi >= tp1 + buf:
                new_tp = 1
            if progress_tp <= 1 and hi >= tp2 + buf:
                new_tp = max(new_tp, 2)
            if progress_tp <= 2 and hi >= tp3 + buf:
                new_tp = max(new_tp, 3)
        else:
            sl_now = (hi + ask_spread) >= sl
            be_now = (hi + ask_spread) >= entry
            tp_eff_buf = max(buf, ask_spread)
            if hit_tp == 1 and banked_bar_idx < 0 and lo <= tp1 - tp_eff_buf:
                banked_bar_idx = idx
            elif hit_tp == 2 and banked_bar_idx < 0 and lo <= tp2 - tp_eff_buf:
                banked_bar_idx = idx
            new_tp = 0
            if progress_tp == 0 and lo <= tp1 - tp_eff_buf:
                new_tp = 1
            if progress_tp <= 1 and lo <= tp2 - tp_eff_buf:
                new_tp = max(new_tp, 2)
            if progress_tp <= 2 and lo <= tp3 - tp_eff_buf:
                new_tp = max(new_tp, 3)
        # 🏅 the royal +$5 lock (v8.14.10) — RETURN-CLOSE. Once armed (a prior
        # closed candle documented the +$5 touch), any later return into the
        # locked level closes the trade as a WIN. Checked BEFORE the stop and
        # BE rules: the locked level is nearer than both, so a retrace passes
        # through it first — chronologically certain, never a guess, and
        # never a loss after the documented touch.
        if lock_on and progress_tp == 0 and lock_armed and locked_price > 0 \
                and (idx > lock_arm_idx or lock_pre_armed):
            hit_lock = (lo <= locked_price) if direction == "BUY" \
                else ((hi + ask_spread) >= locked_price)
            if hit_lock:
                sig["locked_sl"] = locked_price
                sig["locked_pips"] = float(lock_out.get("locked_pips")
                                           or sig.get("locked_pips") or 0.0)
                return "LOCKED_50"
        # BE becomes effective on the bar AFTER a target was reached. Check
        # it BEFORE any new target on that bar (conservative intrabar order).
        # Crucially this applies to progress earned in THIS walk, not just the
        # persisted hit_tp from the previous polling cycle.
        if progress_tp in (1, 2) and be_now:
            known_after = banked_bar_idx >= 0 and idx > banked_bar_idx
            legacy_after = banked_bar_idx < 0 and _utc_cutoff(c["datetime"]) > cut
            if known_after or legacy_after:
                return f"TP{progress_tp}_BE"
        if sl_now and progress_tp == 0:
            # v8.13.5 — spike guard: an isolated outlier candle beyond 3x ATR of
            # the prior range must NOT fake a stop-out; a genuine touch repeats.
            touch_px = hi if direction == "SELL" else lo
            if _sl_touch_plausible(walked, idx, touch_px, direction, a):
                return "SL_HIT"
        if new_tp > progress_tp:
            progress_tp = new_tp
            banked_bar_idx = idx
            if progress_tp == 3:
                break
        # 🏅 arming — ONLY on a pure survival bar at loop tail: no stop touch
        # (the SL branch above returned on those; sl_now also covers
        # spike-guard-rejected outliers), no banked target (progress stays 0
        # or the branch is skipped). A bar that both banked $5 and slapped
        # the stop resolves to the STOP — same-bar chronology is unknowable,
        # pre-lock honesty unchanged. The documented touch must be a closed
        # candle the trade lived through; from the NEXT bar the lock guards.
        if lock_on and progress_tp == 0 and not lock_armed and not sl_now:
            # v8.28.5 — AUDIT FIX (fabricated profit): the excursion must be the
            # SIGNED favourable travel, never the bare absolute distance.
            # instruments.pips() is |entry−px|: a BUY 64 pips UNDER its entry
            # returned a positive «excursion», armed the lock ABOVE the entry,
            # and the next losing candle then closed LOCKED_50 at a fake +50
            # pips instead of the honest SL_HIT. A losing price can never arm
            # the lock (drift_pips is signed; clamped at zero).
            _exc_px = hi if direction == "BUY" else lo
            exc_pips = max(0.0, drift_pips(symbol_key, direction, entry, _exc_px))
            if exc_pips > 0:
                per_pip_usd = instruments.usd_move(symbol_key, 1.0, 0.01, lock_mrow,
                                                   px=float(c["close"]))
                if per_pip_usd > 0 and exc_pips * per_pip_usd >= _lock_usd:
                    lock_armed = True
                    lock_arm_idx = idx
                    sig["profit_50_at"] = c["datetime"]
                    p50 = _lock_usd / per_pip_usd
                    locked_price = (entry + p50 * lock_pip) if direction == "BUY" \
                        else (entry - p50 * lock_pip)
                    lock_out.update({"armed": True, "locked_sl": locked_price,
                                     "locked_pips": p50, "armed_iso": c["datetime"]})
                elif per_pip_usd > 0 and exc_pips * per_pip_usd >= _near_usd \
                        and not str(sig.get("near_50_at") or ""):
                    # v8.14.11 — the honest whisper: one documented touch at
                    # >=$4 (never >=$5 — that arms the full lock) on a pure
                    # survival bar, ONCE per signal's lifetime.
                    lock_out.update({"near": True, "near_iso": c["datetime"],
                                     "away_usd": _lock_usd - exc_pips * per_pip_usd})
    if progress_tp > hit_tp:
        if progress_tp == 3:
            return "TP3_HIT"
        return {1: "TP1_HIT", 2: "TP2_HIT", 3: "TP3_HIT"}[progress_tp]
    # Fallback live-quote breakeven check for already-banked TP1/TP2 runners:
    # if the current live price is already back at/past entry on the adverse side,
    # close immediately at breakeven so the trade NEVER hangs open.
    if not be_stopped and hit_tp in (1, 2) and live_px > 0:
        if (direction == "BUY" and live_px <= entry) or (direction == "SELL" and live_px >= entry):
            be_stopped = True
    if be_stopped and hit_tp in (1, 2):
        return f"TP{hit_tp}_BE"
    return None


_EARLY_WARNED_SIDS: set[int] = set()


def detect_pending_choch_invalidation(sig: dict, candles: list[dict]) -> tuple[bool, str]:
    """v6.25.0 (#8): Smart Pending CHoCH Auto-Invalidation.

    For an unfilled ACTIVE limit/pending signal, if a confirmed candle closes
    decisively beyond the planned Stop Loss (structure broken before fill),
    invalidate and cancel cleanly so traders are never pulled into a broken setup.
    """
    if not candles or sig.get("status") != "ACTIVE":
        return False, ""
    direction = (sig.get("direction") or "").upper()
    stop = float(sig.get("stop") or 0.0)
    if stop <= 0:
        return False, ""
    for c in candles:
        close_px = float(c.get("close") or 0.0)
        if close_px <= 0:
            continue
        if direction == "BUY" and close_px <= stop:
            return True, f"CHoCH هبوطي — إغلاق أسفل وقف الخسارة {stop:g} قبل تفعيل الدخول"
        if direction == "SELL" and close_px >= stop:
            return True, f"CHoCH صعودي — إغلاق أعلى وقف الخسارة {stop:g} قبل تفعيل الدخول"
    return False, ""


def dynamic_stop_advisory(sig: dict, hit_tp: int) -> str:
    """v6.25.0 (#9): Exact dynamic Break-Even (after TP1) & Lock-50% (after TP2) stop levels."""
    from fysb import instruments
    sym = sig["symbol"]
    if hit_tp == 1:
        be_px = instruments.fmt_price(sym, float(sig["entry"]))
        return (
            f"▎🛡 <b>الوقف الديناميكي (Break-Even):</b> انقل وقف الخسارة إلى نقطة الدخول "
            f"<code>{be_px}</code> (مخاطرة 0$) واترك الجزء المتبقي نحو TP2 وTP3.\n"
        )
    if hit_tp == 2:
        lock_px = instruments.fmt_price(sym, float(sig["tp1"]))
        # v8.28.5 — the banned «ربح مضمون» claim is gone: the advisory tells
        # the USER to move HIS broker stop — the wording says so honestly.
        return (
            f"▎🔒 <b>تأمين 50% ربح (Trailing Lock):</b> انقل وقف الخسارة لدى وسيطك الآن إلى TP1 "
            f"<code>{lock_px}</code> لتثبيت الربح المتحقق حتى لو انعكس السوق (التنفيذ بيدك لديك).\n"
        )
    return ""


def detect_early_invalidation(sig: dict, live_px: float, candles: list[dict]) -> tuple[bool, str]:
    """v6.25.0 (#10): One-time Early Invalidation Advisory for RUNNING trades.

    Triggers when live price has retraced >= 62% of the distance from entry to SL
    AND the most recent candle prints a strong adverse conviction body (>= 60% of range).
    """
    sid = int(sig.get("id") or 0)
    if sid <= 0 or sid in _EARLY_WARNED_SIDS:
        return False, ""
    if sig.get("status") != "RUNNING" or int(sig.get("hit_tp") or 0) > 0:
        return False, ""
    entry = float(sig.get("entry") or 0.0)
    stop = float(sig.get("stop") or 0.0)
    direction = (sig.get("direction") or "").upper()
    risk = abs(entry - stop)
    if risk <= 0 or live_px <= 0 or not candles:
        return False, ""

    adverse_move = (entry - live_px) if direction == "BUY" else (live_px - entry)
    ratio = adverse_move / risk
    if ratio < 0.62 or ratio >= 0.99:
        return False, ""

    last = candles[-1]
    o = float(last.get("open") or 0.0)
    h = float(last.get("high") or 0.0)
    l = float(last.get("low") or 0.0)
    c_px = float(last.get("close") or 0.0)
    rng = max(h - l, 1e-9)
    adverse_candle = (
        (direction == "BUY" and c_px < o and ((o - c_px) / rng) >= 0.60)
        or (direction == "SELL" and c_px > o and ((c_px - o) / rng) >= 0.60)
    )
    if not adverse_candle:
        return False, ""

    _EARLY_WARNED_SIDS.add(sid)
    from fysb import instruments
    from fysb.theme import dir_badge, esc, tf_name
    seq = seq_of(sid)
    cur_pips = drift_pips(sig["symbol"], direction, entry, live_px)
    txt = (
        f"⚠️ <b><u>تنبيه ضعف مبكر (Early Invalidation) — الإشارة #{seq}</u></b> "
        f"— {esc(sig['symbol'])} {dir_badge(direction)} ⏱ {tf_name(sig['timeframe'])}\n"
        f"<blockquote>"
        f"▎📉 السعر الحالي: <code>{instruments.fmt_price(sig['symbol'], live_px)}</code> "
        f"(<b>{cur_pips:+.1f} pips</b> · <b>{int(ratio * 100)}%</b> نحو الوقف)\n"
        f"▎⚡ رُصدت شمعة زخم معاكسة قوية (CHoCH محتمل) قبل ملامسة وقف الخسارة "
        f"<code>{instruments.fmt_price(sig['symbol'], stop)}</code>.\n"
        f"▎🛡 <b>تنبيه إداري:</b> يمكنك تقليص المخاطرة أو الخروج المبكر بخسارة أقل — القرار بيدك."
        f"</blockquote>"
    )
    return True, txt


def halfway_reached(sig: dict, candles: list[dict]) -> bool:
    """Did price already cover >=50% of the entry->TP1 distance (in trade
    direction) at any point AFTER the signal, without hitting SL?"""
    direction = sig["direction"]
    entry, tp1, sl = float(sig["entry"]), float(sig["tp1"]), float(sig["stop"])
    dist = abs(tp1 - entry)
    if dist <= 0:
        return False
    half = entry + (dist / 2.0) if direction == "BUY" else entry - (dist / 2.0)
    for c in candles:
        if direction == "BUY":
            if c["low"] <= sl:
                return False            # invalidated first — no celebration
            if c["high"] >= half:
                return True
        else:
            if c["high"] >= sl:
                return False
            if c["low"] <= half:
                return True
    return False


def _near_lock_text(sig: dict, away: float, lk_usd: float, lk_pips: float) -> str:
    """v8.14.11 near-lock whisper card (shared by the candle pass and the
    v8.20.0 tick pass — ONE card truth, no divergence)."""
    from fysb.theme import dir_badge, esc, tf_name
    seq = seq_of(int(sig["id"]))
    return (
        f"⏳ <b><u>على بُعد خطوة من التأمين 🏅</u></b> — {esc(sig['symbol'])} "
        f"{dir_badge(sig['direction'])} ⏱ {tf_name(sig['timeframe'])}\n"
        "<blockquote>"
        f"▎📌 إشارتك <b>#{seq}</b> لمست مبلغاً موثقاً بقيمة <b>{lk_usd - away:+.2f} $</b> بـ 0.01 لوت "
        f"— أنت على بُعد <b>{away:.2f} $</b> فقط من التأمين عند +{lk_pips} نقطة (+{lk_usd:.2f} $).\n"
        f"▎🛡 اللمسة القادمة إلى +{lk_usd:.2f} $ تُقفل الصفقة للأبد: لا خسارة ممكنة بعدها مهما ارتد السعر."
        "</blockquote>\n"
        "<i>لمسة حقيقية موثقة من بيانات السوق — تنبيه واحد صادق لا يُكرر.</i>"
    )


def _lock_arm_text(sig: dict, lp: float, lk_usd: float, lk_pips: float) -> str:
    """v8.14.10 lock-arm card (shared by both passes)."""
    from fysb.theme import dir_badge, esc, tf_name
    seq = seq_of(int(sig["id"]))
    return (
        f"🏅 <b><u>التأمين عند الربح — إشارتك مؤمّنة عند +{lk_pips} نقطة</u></b> — {esc(sig['symbol'])} "
        f"{dir_badge(sig['direction'])} ⏱ {tf_name(sig['timeframe'])}\n"
        "<blockquote>"
        f"▎🏆 إشارتك <b>#{seq}</b> لمست مبلغاً موثقاً بقيمة <b>+{lk_usd:.2f} $</b> بـ 0.01 لوت — "
        "أصبحت رابحة مؤسسياً بلا نقاش.\n"
        f"▎🛡 <b>التأمين فعّل عند المستوى</b> <code>{esc(instruments.fmt_price(sig['symbol'], lp))}</code> "
        f"— أي عودة بعدها تُغلق الصفقة على <b>+{lk_usd:.2f} $</b> لا على الخسارة أبداً.\n"
        "▎👑 الأهداف الأعلى (TP1/TP2/TP3) باقية كما هي — التأمين حماية لا سقف."
        "</blockquote>\n"
        "<i>لمسة حقيقية موثقة من بيانات السوق اللحظية.</i>"
    )


def _limit_approach_text(sig: dict, dist: float, px: float) -> str:
    """v8.21.0 — one-shot «السعر يقترب من منطقة الدخول» whisper for LIMIT
    signals on the live tick. Fires ONLY while the price is still approaching
    (dist > 0) — the moment the zone is touched the fill card fires instead,
    so the fill card stays FIRST, always (the v8.20.0 decree holds)."""
    from fysb.theme import dir_badge, esc, tf_name
    seq = seq_of(int(sig["id"]))
    return (
        f"🎯 <b><u>السعر يقترب من منطقة الدخول</u></b> — {esc(sig['symbol'])} "
        f"{dir_badge(sig['direction'])} ⏱ {tf_name(sig['timeframe'])}\n"
        "<blockquote>"
        f"▎📌 إشارتك المعلقة <b>#{seq}</b>: السعر الآن "
        f"<code>{esc(instruments.fmt_price(sig['symbol'], px))}</code> — يبعد "
        f"<b>{dist:.1f} pips</b> عن الدخول "
        f"<code>{esc(instruments.fmt_price(sig['symbol'], float(sig['entry'])))}</code>.\n"
        f"▎⚡ أول لمس للمنطقة يُنشئ بطاقة الدخول فوراً — بطاقة الدخول أولاً دائماً."
        "</blockquote>\n"
        "<i>تنبيه اقتراب واحد صادق لا يُكرر — بيانات السوق اللحظية.</i>"
    )


def _persist_near(sig: dict, near_iso: str) -> None:
    with db.conn() as c:
        c.execute("UPDATE signals SET near_50_at=? WHERE id=? AND near_50_at=''",
                  (str(near_iso), int(sig["id"])))
    sig["near_50_at"] = str(near_iso)


def _persist_lock_arm(sig: dict, locked_price: float, locked_pips: float,
                      armed_iso: str) -> bool:
    with db.conn() as c:
        cur = c.execute("""UPDATE signals SET profit_50_hit=1, profit_50_at=?, locked_sl=?,
                           locked_pips=? WHERE id=? AND profit_50_hit=0""",
                        (str(armed_iso), float(locked_price), float(locked_pips), int(sig["id"])))
    if cur.rowcount:
        sig["profit_50_hit"], sig["locked_sl"] = 1, float(locked_price)
        sig["locked_pips"] = float(locked_pips)
        sig["profit_50_at"] = str(armed_iso)
    return bool(cur.rowcount)


def _handle_lock_arm(sig: dict, lock_info: dict, transition: str | None,
                     payload: dict, live_px: float, notifications: list,
                     chart_event=None) -> None:
    """v8.14.10 — first documented +$5 touch on an unbanked signal: persist the
    royal lock (locked_sl/locked_pips/profit_50_hit) and send the luxury 🏅
    alert ONCE. LOCKED_50 closes are persisted by _apply_transition itself."""
    if transition == "LOCKED_50":
        return
    if not lock_info.get("armed") and not lock_info.get("near"):
        return
    _lk_usd = honesty.lock_usd()      # v8.14.17 — the editable threshold
    _lk_pips = honesty.lock_pips()
    near = lock_info.get("near")
    if near and not int(sig.get("profit_50_hit") or 0) \
            and not str(sig.get("near_50_at") or ""):
        # v8.14.11 — «قرب التأمين» — one-time royal whisper, persisted.
        try:
            away = float(lock_info.get("away_usd") or 1.0)
            _persist_near(sig, str(lock_info.get("near_iso") or config.now()))
            notifications.extend(_alert_targets(sig, _near_lock_text(sig, away, _lk_usd, _lk_pips)))
            _log(sig["symbol"], sig["timeframe"], "NEAR50",
                 f"signal #{sig['id']} touched +{_lk_usd - away:.2f}$ (away {away:.2f}$)")
        except Exception:
            pass
    if int(sig.get("profit_50_hit") or 0):
        return
    if not lock_info.get("armed"):
        # v8.14.11 — a near-only touch ($4 band) must NEVER take the full
        # lock path: the 🏅 arming alert fires at the documented +$5 only.
        return
    try:
        lp = float(lock_info.get("locked_sl") or 0.0)
        _persist_lock_arm(sig, lp, float(lock_info.get("locked_pips") or 0.0),
                          str(lock_info.get("armed_iso") or config.now()))
        notifications.extend(_alert_targets(sig, _lock_arm_text(sig, lp, _lk_usd, _lk_pips)))
        if chart_event is not None:
            chart_event(sig, "PROFIT_50", payload, live_px or 0.0,
                        float(lock_info.get("locked_pips") or 0.0), [])
        _log(sig["symbol"], sig["timeframe"], "LOCK50_ARMED",
             f"signal #{sig['id']} locked at {lp:.5f} (+{float(lock_info.get('locked_pips') or 0):.1f} pips = +5$)")
    except Exception:
        pass  # the lock itself is persisted in the walk; alerts never break tracking


def _tick_payload() -> dict:
    """A minimal payload for tick-born transitions: no candle history — the
    documented-extreme witnesses simply stay empty (honest absence), and
    data_time carries the tick moment."""
    return {"last_candle_iso": config.now(), "values": []}


def tick_tracking_events(api_key: str) -> dict:
    """v8.20.0 — «فورية التتبع» (owner decree): a fast live-tick pass over the
    open signals. The fill card, the near-lock whisper, the lock arming, the
    lock close and the halfway advisory ALL fire on the REAL current tick —
    never waiting for a candle close. Only the TP/SL settlement stays
    candle-confirmed in the 60s pass (the accounting truth, spike-guarded).

    Idempotent by construction: every action re-checks the persisted state
    (filled_at / near_50_at / profit_50_hit / closed_at) through guarded
    UPDATEs, so this loop and the candle pass can never double-fire.
    """
    stats = {"checked": 0, "events": 0, "errors": 0}
    notifications: list[tuple[int, str]] = []
    edits: list[tuple[int, str, int, str]] = []
    with db.conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM signals WHERE status IN ('ACTIVE','RUNNING','TP1_HIT','TP2_HIT') "
            "AND (closed_at IS NULL OR closed_at='') ORDER BY id").fetchall()]
    if not rows:
        return {"notifications": notifications, "edits": edits, "stats": stats}
    catalog_map = _load_market_catalog_map()
    lock_on = honesty.lock50_enabled()
    lk_usd, lk_pips = honesty.lock_usd(), honesty.lock_pips()
    near_usd = max(lk_usd - 1.0, 0.5)
    for sig in rows:
        stats["checked"] += 1
        symbol = sig["symbol"]
        mrow = catalog_map.get(symbol)
        prov_sym = (mrow["provider_symbol"] if mrow and mrow.get("provider_symbol") else symbol)
        try:
            px_row = market_data.fetch_price(prov_sym, api_key)
            px = float((px_row or {}).get("price") or 0.0)
        except Exception as exc:
            stats["errors"] += 1
            _log(symbol, sig["timeframe"], "TICK_SKIP", str(exc)[:120])
            continue
        if px <= 0:
            continue
        entry = float(sig["entry"])
        direction = sig["direction"]
        # ---------- ACTIVE: the tick fill — the fill card is FIRST, always ----
        if sig["status"] == "ACTIVE":
            filled = (px <= entry) if direction == "BUY" else (px >= entry)
            # v8.21.0 — the one-shot LIMIT approach whisper, ONLY when this
            # tick does NOT fill (a gap-through tick fills — the approach
            # whisper must NEVER precede the fill card: the v8.20.0 decree
            # «بطاقة الدخول أولاً» is preserved by construction).
            et_up = str(sig.get("entry_type") or "MARKET").upper()
            if (not filled and et_up == "LIMIT"
                    and not int(sig.get("approach_notified") or 0)):
                dist = instruments.pips(symbol, entry, px)
                thr = max(instruments.pips(symbol, entry, float(sig["stop"])) * 0.10, 2.0)
                if 0.0 < dist <= thr:
                    with db.conn() as c:
                        cur = c.execute(
                            "UPDATE signals SET approach_notified=1 "
                            "WHERE id=? AND approach_notified=0", (int(sig["id"]),))
                    if cur.rowcount:
                        notifications.extend(_alert_targets(
                            sig, _limit_approach_text(sig, dist, px)))
                        stats["events"] += 1
                        _log(symbol, sig["timeframe"], "LIMIT_APPROACH_TICK",
                             f"signal #{sig['id']} within {dist:.1f} pips of the "
                             f"entry (one-shot whisper)")
            if not filled:
                continue
            filled_at = config.now()
            notes, _, new_edits = _apply_transition(
                sig, "RUNNING", _tick_payload(), px, filled_at=filled_at)
            notifications.extend(notes)
            edits.extend(new_edits)
            sig["status"], sig["filled_at"] = "RUNNING", filled_at
            stats["events"] += 1
            _log(symbol, sig["timeframe"], "TICK_FILL",
                 f"signal #{sig['id']} filled on the live tick @ {px:.5g}")
            try:
                from fysb.services import user_trade as _ut
                notifications.extend(_ut.dispatch_demo_fills(sig))
            except Exception:
                pass
            continue
        # ---------- RUNNING (unbanked): the lock machinery on the tick --------
        if sig["status"] != "RUNNING" or int(sig.get("hit_tp") or 0) != 0:
            continue
        pip_sz = instruments.spec(symbol).pip_size
        # v8.28.5 — AUDIT FIX: SIGNED favourable excursion (see the candle-path
        # note) — a price underwater can never arm or close the lock.
        exc_pips = max(0.0, drift_pips(symbol, direction, entry, px))
        per_pip_usd = instruments.usd_move(symbol, 1.0, 0.01, mrow, px=px)
        if per_pip_usd <= 0 or exc_pips <= 0:
            continue
        exc_usd = exc_pips * per_pip_usd
        armed = bool(int(sig.get("profit_50_hit") or 0))
        armed_now = False
        if lock_on and not armed and exc_usd >= lk_usd:
            p50 = lk_usd / per_pip_usd
            locked_price = (entry + p50 * pip_sz) if direction == "BUY" \
                else (entry - p50 * pip_sz)
            if _persist_lock_arm(sig, locked_price, p50, config.now()):
                armed, armed_now = True, True
                stats["events"] += 1
                notifications.extend(_alert_targets(
                    sig, _lock_arm_text(sig, locked_price, lk_usd, lk_pips)))
                _log(symbol, sig["timeframe"], "LOCK50_TICK_ARMED",
                     f"signal #{sig['id']} armed on the live tick @ {px:.5g} "
                     f"(locked at {locked_price:.5g} = +{p50:.1f} pips)")
        if lock_on and not armed and exc_usd >= near_usd \
                and not str(sig.get("near_50_at") or ""):
            away = max(lk_usd - exc_usd, 0.0)
            _persist_near(sig, config.now())
            notifications.extend(_alert_targets(
                sig, _near_lock_text(sig, away, lk_usd, lk_pips)))
            stats["events"] += 1
            _log(symbol, sig["timeframe"], "NEAR50_TICK",
                 f"signal #{sig['id']} touched +{lk_usd - away:.2f}$ on the tick "
                 f"(away {away:.2f}$)")
        if armed and not armed_now:
            locked_price = float(sig.get("locked_sl") or 0.0)
            if locked_price > 0:
                returned = (px <= locked_price) if direction == "BUY" \
                    else (px >= locked_price)
                if returned:
                    notes, result_pips, new_edits = _apply_transition(
                        sig, "LOCKED_50", _tick_payload(), px)
                    notifications.extend(notes)
                    edits.extend(new_edits)
                    sig["status"] = "LOCKED_50"
                    stats["events"] += 1
                    _log(symbol, sig["timeframe"], "LOCK50_TICK_CLOSE",
                         f"signal #{sig['id']} returned to the locked level on the "
                         f"tick @ {px:.5g} — closed at +{result_pips:.1f} pips")
                    continue
        # ---------- the halfway advisory on the tick (advisory only) ----------
        if sig["status"] == "RUNNING" and not int(sig.get("half_notified") or 0):
            dist = abs(float(sig["tp1"]) - entry)
            if dist > 0:
                half = entry + dist / 2.0 if direction == "BUY" else entry - dist / 2.0
                reached = (px >= half) if direction == "BUY" else (px <= half)
                adverse = (px <= float(sig["stop"])) if direction == "BUY" \
                    else (px >= float(sig["stop"]))
                if reached and not adverse:
                    with db.conn() as c:
                        c.execute("UPDATE signals SET half_notified=1 WHERE id=? AND half_notified=0",
                                  (sig["id"],))
                    sig["half_notified"] = 1
                    tick_candle = {"datetime": config.now(), "open": px, "high": px,
                                   "low": px, "close": px}
                    h_notes, h_edits = _halfway_notes(sig, [tick_candle], px)
                    notifications.extend(h_notes)
                    edits.extend(h_edits or [])
                    stats["events"] += 1
                    _log(symbol, sig["timeframe"], "HALFWAY_TICK",
                         f"signal #{sig['id']} covered half the distance to TP1 on the tick @ {px:.5g}")
    return {"notifications": notifications, "edits": edits, "stats": stats}


def _apply_transition(sig: dict, new_status: str, payload: dict,
                      live_px: float = 0.0, filled_at: str = "") -> tuple[list[tuple[int, str]], float, list]:
    """Persist the transition (idempotent); return (notifications, pips_result,
    live-card edits). The caller sends/edits inside the bot's event loop.
    RUNNING transitions anchor `filled_at` (the fill candle's datetime) so all
    later target evaluation starts from the true fill moment."""
    from fysb.theme import dir_badge, esc, status_ar, strategy_name, tf_name
    is_be_close = new_status in ("TP1_BE", "TP2_BE")
    is_lock = new_status == "LOCKED_50"   # v8.14.10 🏅 locked at the owner's threshold
    status = {"TP1_BE": "TP1_HIT", "TP2_BE": "TP2_HIT"}.get(new_status, new_status)
    hit_tp = {"TP1_HIT": 1, "TP2_HIT": 2, "TP3_HIT": 3,
              "SL_HIT": int(sig["hit_tp"] or 0)}.get(status, int(sig["hit_tp"] or 0))
    pips_result = 0.0
    from fysb import instruments
    if status == "SL_HIT":
        pips_result = -instruments.pips(sig["symbol"], sig["entry"], sig["stop"])
    elif status == "LOCKED_50":
        # 🏅 the royal locked profit: the REAL documented +$5 excursion level —
        # never a loss, never fabricated: the level the market actually touched.
        pips_result = float(sig.get("locked_pips") or 0.0)
        if pips_result <= 0 and float(sig.get("locked_sl") or 0) > 0:
            if sig["direction"] == "BUY":
                pips_result = instruments.pips(sig["symbol"], float(sig["entry"]), float(sig["locked_sl"]))
            else:
                pips_result = instruments.pips(sig["symbol"], float(sig["locked_sl"]), float(sig["entry"]))
    elif status.startswith("TP"):
        tp_map = {1: sig["tp1"], 2: sig["tp2"], 3: sig["tp3"]}
        pips_result = instruments.pips(sig["symbol"], sig["entry"], tp_map[hit_tp])
    from fysb.engines.accounting import PARTIAL_MODEL, modeled_r
    if sig.get("accounting_model") == PARTIAL_MODEL and (status.startswith("TP") or status == "SL_HIT" or status == "LOCKED_50"):
        banked_r = modeled_r(sig, hit_tp=hit_tp, status=status)
        if banked_r is not None:
            pips_result = banked_r * instruments.pips(sig["symbol"], sig["entry"], sig["stop"])
    if status == "RUNNING":
        filled_at = filled_at or sig.get("filled_at") or config.now()
    closed_at = config.now() if (status in TERMINAL or is_be_close) else ""
    half_done = 1 if (status.startswith("TP") or status in TERMINAL or is_be_close) else int(sig.get("half_notified") or 0)
    # v8.28.5 — «التوثيق الملكي»: per-target hit documentation (time + price)
    # and the lifetime floating extremes ride EVERY settlement UPDATE.
    # Banked-target documentation is honest by construction: a candle that
    # banked TPn necessarily covered every nearer target's level in its
    # documented range, so intermediate targets record the banked candle's
    # datetime with their PLAN level (never an invented tick price).
    hit_iso = str(payload.get("last_candle_iso") or "")
    tp_doc = {}
    if status.startswith("TP") and hit_tp:
        for k in range(1, hit_tp + 1):
            tp_doc[f"tp{k}_hit_at"] = hit_iso
            tp_doc[f"tp{k}_hit_px"] = float(tp_map_src[k]) if (tp_map_src := {1: sig["tp1"], 2: sig["tp2"], 3: sig["tp3"]}) else 0.0
    sl_hit_px = float(sig["stop"]) if status == "SL_HIT" else 0.0
    try:
        _fav_px, _fav_p = _documented_extreme(sig, payload, adverse=False)
        _adv_px, _adv_p = _documented_extreme(sig, payload, adverse=True)
    except Exception:
        _fav_px = _fav_p = _adv_px = _adv_p = 0.0
    with db.tx(immediate=True) as c:
        r = c.execute("SELECT status, closed_at FROM signals WHERE id=?", (sig["id"],)).fetchone()
        if not r or r["status"] in TERMINAL or (r["closed_at"] or ""):
            return [], 0.0, []  # already closed/terminal — never double-update
        _EXT_SQL = (", max_fav_px=CASE WHEN ? > max_fav_pips THEN ? ELSE max_fav_px END, "
                    "max_fav_pips=MAX(max_fav_pips, ?), "
                    "max_adv_px=CASE WHEN ? > max_adv_pips THEN ? ELSE max_adv_px END, "
                    "max_adv_pips=MAX(max_adv_pips, ?)")
        _EXT_ARGS = (float(_fav_p), float(_fav_px), float(_fav_p),
                     float(_adv_p), float(_adv_px), float(_adv_p))
        if is_lock:
            # 🏅 the royal close persists the full lock record — same-eval
            # arm+close (no _handle_lock_arm pass) must still carry the
            # documented +$5 columns into the archive and accounting.
            updated = c.execute(f"""UPDATE signals SET status=?, hit_tp=?, closed_at=?, pips_result=?,
                         data_time=?, live_px=?, filled_at=?, half_notified=?,
                         profit_50_hit=1, profit_50_at=?, locked_sl=?, locked_pips=?{_EXT_SQL}
                         WHERE id=? AND status=? AND (closed_at IS NULL OR closed_at='')""",
                      (status, hit_tp, closed_at, pips_result, payload["last_candle_iso"],
                       live_px, filled_at or sig.get("filled_at") or "", half_done,
                       str(sig.get("profit_50_at") or payload.get("last_candle_iso") or ""),
                       float(sig.get("locked_sl") or 0.0),
                       float(sig.get("locked_pips") or 0.0), *_EXT_ARGS,
                       sig["id"], sig["status"]))
        else:
            updated = c.execute(f"""UPDATE signals SET status=?, hit_tp=?, closed_at=?, pips_result=?,
                         data_time=?, live_px=?, filled_at=?, half_notified=?{_EXT_SQL}
                         WHERE id=? AND status=? AND (closed_at IS NULL OR closed_at='')""",
                      (status, hit_tp, closed_at, pips_result, payload["last_candle_iso"],
                       live_px, filled_at or sig.get("filled_at") or "", half_done,
                       *_EXT_ARGS, sig["id"], sig["status"]))
            if updated.rowcount == 1 and tp_doc:
                # per-target documentation columns — additive, idempotent, and
                # NEVER overwriting an already-documented earlier hit (a
                # TP1→TP2 transition must keep TP1's original bank moment).
                c.execute(f"""UPDATE signals SET
                              tp1_hit_at=CASE WHEN COALESCE(tp1_hit_at,'')='' THEN ? ELSE tp1_hit_at END,
                              tp1_hit_px=CASE WHEN COALESCE(tp1_hit_px,0)=0 THEN ? ELSE tp1_hit_px END,
                              tp2_hit_at=CASE WHEN COALESCE(tp2_hit_at,'')='' THEN ? ELSE tp2_hit_at END,
                              tp2_hit_px=CASE WHEN COALESCE(tp2_hit_px,0)=0 THEN ? ELSE tp2_hit_px END,
                              tp3_hit_at=CASE WHEN COALESCE(tp3_hit_at,'')='' THEN ? ELSE tp3_hit_at END,
                              tp3_hit_px=CASE WHEN COALESCE(tp3_hit_px,0)=0 THEN ? ELSE tp3_hit_px END
                              WHERE id=?""",
                          (tp_doc.get("tp1_hit_at", ""), tp_doc.get("tp1_hit_px", 0.0),
                           tp_doc.get("tp2_hit_at", ""), tp_doc.get("tp2_hit_px", 0.0),
                           tp_doc.get("tp3_hit_at", ""), tp_doc.get("tp3_hit_px", 0.0),
                           sig["id"]))
            if updated.rowcount == 1 and status == "SL_HIT":
                c.execute("UPDATE signals SET max_adv_px=CASE WHEN ? > max_adv_pips THEN ? ELSE max_adv_px END, "
                          "max_adv_pips=MAX(max_adv_pips, ?) WHERE id=?",
                          (sl_hit_px and -instruments.pips(sig["symbol"], sig["entry"], float(sig["stop"])),
                           sl_hit_px, abs(-instruments.pips(sig["symbol"], sig["entry"], float(sig["stop"]))),
                           sig["id"]))
            # v8.14.26 — الخروج الملكي الكامل: the moment TP1 banks, the stop
            # is DECLARED at the entry price (locked_sl=entry, locked_pips=0)
            # — the breakeven floor becomes visible on every surface and the
            # insurance gate can read the secured state directly.
            be_declared = (status == "TP1_HIT" and honesty.tp1_be_default())
            if be_declared and updated:
                c.execute("""UPDATE signals SET locked_sl=?, locked_pips=0.0
                             WHERE id=? AND (closed_at IS NULL OR closed_at='')""",
                          (float(sig["entry"]), sig["id"]))
                sig["locked_sl"] = float(sig["entry"])
                sig["locked_pips"] = 0.0
        if updated.rowcount != 1:
            return [], 0.0, []
    _log(sig["symbol"], sig["timeframe"], f"TRANSITION:{new_status}",
         f"signal #{sig['id']} pips={pips_result:.1f} filled_at={filled_at or sig.get('filled_at') or '-'}")
    if status in ("TP1_HIT", "TP2_HIT", "TP3_HIT", "SL_HIT", "LOCKED_50"):
        try:
            from fysb.services import strategy_stats
            strategy_stats.invalidate_leaderboard_cache()
        except Exception:
            pass
    if status == "TP1_HIT":
        try:
            from fysb.services import auto_bridge as _ab
            _ab.dispatch_tp1_partial_be(dict(sig))
        except Exception:
            pass
    if closed_at:
        try:
            from fysb.services import auto_bridge as _ab
            _ab.mark_signal_bridge_orders_closed(int(sig["id"]))
        except Exception:
            pass

    # The card the user holds is re-rendered with the NEW status immediately —
    # «بانتظار التنفيذ» never outlives the candle that ended it.
    sig_now = dict(sig)
    sig_now.update(status=status, hit_tp=hit_tp, pips_result=pips_result,
                   closed_at=closed_at, data_time=payload["last_candle_iso"],
                   filled_at=filled_at or sig.get("filled_at") or "",
                   half_notified=half_done)
    edits = _card_refresh_edits(sig_now, live_px, _delivery_refs(sig["id"]))

    # v8.28.5 — «البطاقة الحسابية الموحدة»: the mandated unified math card.
    # Every number is computed from the signal row + documented candles —
    # never a hardcoded example. R is computed INDEPENDENTLY per target:
    # R_target = |target − entry| / |entry − stop| (the risk leg is never
    # reused as a profit). USD is labelled THEORETICAL (نظري) at 0.01 lot —
    # no broker-confirmed profit claim anywhere.
    seq = seq_of(sig["id"])
    risk_pips = instruments.pips(sig["symbol"], sig["entry"], sig["stop"])
    r_now = (pips_result / risk_pips) if risk_pips > 0 else 0.0
    tp_map = {1: sig["tp1"], 2: sig["tp2"], 3: sig["tp3"]}
    tpn = {1: "TP1", 2: "TP2", 3: "TP3"}[hit_tp] if hit_tp in (1, 2, 3) else ""

    def _n(px) -> str:
        return instruments.fmt_price(sig["symbol"], float(px), _market_row(sig["symbol"]))

    if status.startswith("TP"):
        tp_px = float(tp_map[hit_tp])
        usd_001 = instruments.usd_move(sig["symbol"], pips_result, 0.01, px=tp_px)
        ext_px, ext_pips = _documented_extreme(sig, payload, adverse=False)
        # NOTE: the «📌 الحالة» line is carried by the assembly's status_label —
        # never duplicated here.
        lines = [
            f"▎🎯 سعر الهدف: <code>{_n(tp_px)}</code>",
            f"▎💰 الربح السعري المحقق: <b>{pips_result:+.1f} Pips</b>",
        ]
        if risk_pips > 0:
            lines.append(f"▎⚖️ العائد المحقق: <b>{r_now:+.2f}R</b>")
        lines.append(f"▎💵 الربح النظري: <b>{usd_001:+,.2f}$ لكل 0.01 لوت</b>")
        if ext_px:
            lines.append(f"📈 أقصى سعر مسجل: <code>{_n(ext_px)}</code> · أقصى امتداد سعري: <b>{ext_pips:+.1f} Pips</b>")
        if is_be_close:
            lines.append(f"🛡 <b>عاد السعر إلى الدخول بعد الهدف:</b> أُغلقت متابعة الجزء المتبقي على "
                         f"التعادل الافتراضي داخل البوت ({pips_result:+.1f} Pips"
                         + (f" · {r_now:+.2f}R" if risk_pips > 0 else "") + ") — "
                           "أهداف أعلى لم تتحقق لم تُحتسب، وليس تنفيذاً لدى الوسيط.")
        elif status == "TP1_HIT" and honesty.tp1_be_default():
            lines.append(f"🔒 <b>إدارة الصفقة:</b> تم اعتماد نقطة الدخول <code>{_n(sig['entry'])}</code> "
                         "كوقف تعادل <b>افتراضي</b> للجزء المتبقي — داخل متابعة البوت فقط، "
                         "وليس تعديلاً فعلياً لدى الوسيط.")
        elif status == "TP2_HIT":
            lines.append(f"🔒 إدارة الصفقة: الوقف الافتراضي للمتابعة باقٍ عند الدخول "
                         f"<code>{_n(sig['entry'])}</code> (داخل البوت فقط).")
        dyn_adv = dynamic_stop_advisory(sig, hit_tp)
        if dyn_adv:
            lines.append(dyn_adv.strip())
        if status == "TP3_HIT":
            lines.append("👑 <b>صفقة مكتملة بكل الأهداف — أداء ممتاز.</b>")
        else:
            remain = [f"TP{k}: {_n(tp_map[k])}" for k in (2, 3) if k > hit_tp]
            if remain:
                lines.append(f"🏁 الأهداف المتبقية: {' · '.join(remain)}")
        detail = "\n".join(f"▎{l}" if not l.startswith("▎") else l for l in lines) + "\n"
        result_line = ""
    else:
        detail = ""
        result_line = f"▎📈 النتيجة النموذجية حتى الآن: <b>{pips_result:+.1f} pips</b>"
        ext_adverse = (status == "SL_HIT") or bool(is_be_close)
        ext_px, ext_pips = _documented_extreme(sig, payload, adverse=ext_adverse)
        if ext_px:
            ext_label = ("أقصى تلامس موثق بالاتجاه المعاكس" if ext_adverse
                         else "أقصى تلامس موثق في اتجاه الصفقة")
            result_line += (f" · {ext_label}: <code>{instruments.fmt_price(sig['symbol'], ext_px)}</code> "
                            f"({ext_pips:+.1f} pips)")
        result_line += "\n"
    if status == "RUNNING":
        detail = ("▎🚀 <b>عُبر سعر الدخول ببيانات سوق فعلية — الإشارة الآن قيد التنفيذ "
                  "وتُتابع لحظياً حتى الأهداف أو الوقف.</b>\n")
        if live_px:
            side_pips = drift_pips(sig["symbol"], sig["direction"], float(sig["entry"]), live_px)
            side = "أعلى الدخول" if live_px > float(sig["entry"]) else (
                "عند الدخول" if live_px == float(sig["entry"]) else "أدنى الدخول")
            result_line = (f"▎📍 السعر عند التفعيل: <code>{instruments.fmt_price(sig['symbol'], live_px)}</code>"
                           f" · {side} · <b>{side_pips:+.1f} pips</b> من الدخول"
                           + (f" · 💵 <b>{instruments.usd_move(sig['symbol'], side_pips, 0.01, px=live_px):+,.2f} $</b> بـ 0.01 لوت" if side_pips else "")
                           + "\n")
    elif status == "CANCELLED":
        detail = ("▎⛔ <b>فات الدخول:</b> لم يصل السعر إلى منطقة الدخول إطلاقاً وبلغ الهدف الأول دونها — "
                  "فكرة فات وقتها تُغلق بشرف: لا تُحتسب نتيجة ولا يُفتح ما لم يُنفّذ.\n")
        result_line = ""
    if is_lock:
        lock_px = float(sig.get("locked_sl") or 0.0)
        _lk_usd = honesty.lock_usd()
        detail = (
            f"▎🏅 <b>التأمين فعّل:</b> الصفقة لمست مبلغاً موثقاً بقيمة <b>+{_lk_usd:.2f} $</b> بـ 0.01 لوت "
            f"وأُقفل وقف المتابعة <b>افتراضياً</b> عند المستوى "
            f"<code>{instruments.fmt_price(sig['symbol'], lock_px) if lock_px else '—'}</code>.\n"
            f"▎👑 القفل <b>افتراضي للمتابعة داخل البوت فقط</b> — ليس تعديلاً فعلياً لدى الوسيط؛ "
            f"عودة السعر بعد اللمسة تُغلق المتابعة عند المستوى المؤمّن "
            f"<b>{pips_result:+.1f} نقطة"
            + (f" · {r_now:+.2f}R" if risk_pips > 0 else "")
            + f" (+{_lk_usd:.2f} $ بـ 0.01 لوت نظرياً)</b> — والأهداف الأعلى TP1/TP2/TP3 باقية كما هي.\n"
        )
    if status == "SL_HIT":
        usd_sl = instruments.usd_move(sig["symbol"], pips_result, 0.01, px=float(sig["stop"]))
        detail = (f"▎🛡 ضرب وقف الخسارة المخطط — الخسارة محدودة به"
                  + (f" · 💵 <b>{usd_sl:+,.2f} $</b> لكل 0.01 لوت نظرياً" if usd_sl else "")
                  + (f" · ⚖️ <b>{r_now:+.2f}R</b>" if risk_pips > 0 else "")
                  + " — التزم بإدارة المخاطر في الفكرة القادمة.\n")
    # v6.8.1 — numbering integrity: every alert shows the SAME sequential
    # number the signals center displays (after deletions the following
    # signals take the freed numbers), never the raw internal id.
    if is_lock:
        status_label = f"🏅 مؤمّنة عند +{honesty.lock_pips()} نقطة — قفل افتراضي للمتابعة"
    elif is_be_close:
        status_label = f"{status_ar(status)} · إغلاق تعادل افتراضي للجزء المتبقي 🛡"
    elif status.startswith("TP") and hit_tp in (1, 2, 3):
        status_label = f"{status_ar(status)} {tpn}"   # «تحقق الهدف الأول TP1» — the mandated code
    else:
        status_label = status_ar(status)
    _last_candle = str(payload.get("last_candle_iso") or "")
    text = (
        f"👑 <b><u>تحديث الإشارة #{seq}</u></b> — {esc(sig['symbol'])} {dir_badge(sig['direction'])} ⏱ {tf_name(sig['timeframe'])}\n"
        f"<blockquote>"
        f"▎📌 الحالة: <b>{status_label}</b>\n"
        f"{result_line}"
        f"{detail}"
        f"🧠 الاستراتيجية: <b>{strategy_name(sig['strategy'])}</b> · ⭐ الجودة عند الإصدار: <code>{int(sig['score'] or 0)}/100</code>\n"
        f"</blockquote>\n"
        f"⚠️ الأرباح المعروضة نموذجية قبل تكاليف التنفيذ، ولا تعني وجود تنفيذ أو تعديل فعلي لدى الوسيط.\n"
        f"<i>مصدر البيانات: شموع سوق موثقة — آخر تحديث {_last_candle or '—'} UTC · تتابع لحظي حتى الإغلاق.</i>"
    )
    notes = _alert_targets(sig, text)
    return notes, pips_result, edits


def expire_stale_signals() -> int:
    """Mark unbanked signals past their expiry window as EXPIRED, and close
    expired TP1_HIT/TP2_HIT trades while preserving their banked winning status.

    Two sweeps, both honest (no fabricated outcomes):
      * expires_at set and already passed;
      * expires_at EMPTY but the signal is older than the configured expiry
        window — legacy rows must never haunt the board as ACTIVE forever.
    """
    from datetime import datetime, timedelta, timezone
    hours = max(1, db.get_setting_int("signal_expiry_hours", 72))
    legacy_cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    now_iso = config.now()
    with db.conn() as c:
        # Preserve banked TP1/TP2 winners: stamp closed_at so tracking stops,
        # without erasing their winning status to EXPIRED.
        c.execute("""UPDATE signals SET closed_at=?
                     WHERE status IN ('TP1_HIT','TP2_HIT')
                     AND (closed_at IS NULL OR closed_at='')
                     AND ((expires_at!='' AND expires_at<=?)
                          OR (expires_at='' AND created_at<=?))""",
                  (now_iso, now_iso, legacy_cutoff))
        cur = c.execute("""UPDATE signals SET status='EXPIRED', closed_at=?
                           WHERE status IN ('ACTIVE','RUNNING')
                           AND ((expires_at!='' AND expires_at<=?)
                                OR (expires_at='' AND created_at<=?))""",
                        (now_iso, now_iso, legacy_cutoff))
        return cur.rowcount


def expire_with_alerts() -> tuple[int, list, list]:
    """The expiry sweep PLUS live-card edits AND push notifications (v6.20.0).

    A retired signal's original message stops claiming «بانتظار التنفيذ» AND
    every holder (users + channels + admin for non-private signals) receives
    an explicit EXPIRED push notification so no trade vanishes silently."""
    from datetime import datetime, timedelta, timezone
    from fysb.theme import dir_badge, esc, status_ar, strategy_name, tf_name
    hours = max(1, db.get_setting_int("signal_expiry_hours", 72))
    legacy_cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    now_iso = config.now()
    with db.conn() as c:
        rows = [dict(r) for r in c.execute(
            """SELECT * FROM signals WHERE status IN ('ACTIVE','RUNNING')
               AND ((expires_at!='' AND expires_at<=?)
                    OR (expires_at='' AND created_at<=?))""",
            (now_iso, legacy_cutoff)).fetchall()]
    edits: list = []
    notifications: list[tuple] = []
    for sig in rows:
        prev_status = sig["status"]
        sig["status"] = "EXPIRED"
        edits.extend(_card_refresh_edits(sig, 0.0, _delivery_refs(sig["id"])))
        seq = seq_of(sig["id"])
        why = ("لم يلمس السعر منطقة الدخول خلال نافذة الصلاحية."
               if prev_status == "ACTIVE"
               else "انتهت نافذة المتابعة الزمنية للإشارة دون بلوغ الأهداف أو الوقف.")
        text = (
            f"⌛ <b><u>انتهاء صلاحية الإشارة #{seq}</u></b> — {esc(sig['symbol'])} {dir_badge(sig['direction'])} ⏱ {tf_name(sig['timeframe'])}\n"
            f"<blockquote>"
            f"▎📌 الحالة النهائية: <b>{status_ar('EXPIRED')}</b>\n"
            f"▎📋 السبب: {why}\n"
            f"▎🧠 المنهجية: <b>{strategy_name(sig['strategy'])}</b>\n"
            f"▎🛡 <b>الإجراء:</b> أُغلقت المتابعة لهذه الفكرة؛ لا تدخل عليها بعد انتهاء الصلاحية."
            f"</blockquote>"
        )
        notifications.extend(_alert_targets(sig, text))
    with db.conn() as c:
        c.execute("""UPDATE signals SET closed_at=?
                     WHERE status IN ('TP1_HIT','TP2_HIT')
                     AND (closed_at IS NULL OR closed_at='')
                     AND ((expires_at!='' AND expires_at<=?)
                          OR (expires_at='' AND created_at<=?))""",
                  (now_iso, now_iso, legacy_cutoff))
        cur = c.execute("""UPDATE signals SET status='EXPIRED', closed_at=?
                           WHERE status IN ('ACTIVE','RUNNING')
                           AND ((expires_at!='' AND expires_at<=?)
                                OR (expires_at='' AND created_at<=?))""",
                        (now_iso, now_iso, legacy_cutoff))
    return max(cur.rowcount, 0), edits, notifications


def expire_with_card_edits() -> tuple[int, list]:
    """Backward-compatible 2-tuple wrapper around expire_with_alerts()."""
    count, edits, _notes = expire_with_alerts()
    return count, edits


def _log(symbol, tf, result, detail):
    with db.conn() as c:
        c.execute("INSERT INTO engine_runs(symbol,timeframe,result,detail,created_at) VALUES(?,?,?,?,?)",
                  (symbol, tf, result[:40], detail[:400], config.now()))


# --- v8.13.7 — إغلاق اليوم الملكي (royal end-of-day close) -------------------
EOD_MANDATORY_TEXT = (
    "🌙 <b>تنبيه إجباري — نهاية يوم التداول</b>\n"
    "<blockquote>"
    "▎🌙 <b>تُغلق جميع الصفقات قبل إغلاق السوق — يوم جديد، إشارات جديدة، ونظام جديد.</b>\n"
    "▎🛡 <b>الإجراء:</b> أغلق أي صفقة حقيقية مفتوحة لديك عند السعر الحالي قبل إغلاق السوق — "
    "لا تحمل مراكز عبر إغلاق السوق إلى اليوم التالي.\n"
    "▎🔍 البحث عن الفرص الجديدة يستأنف فوراً مع اليوم الجديد دون توقف."
    "</blockquote>"
)


def eod_close_all(reason_tag: str = "scheduled") -> tuple[int, list, list]:
    """v8.13.7 — royal end-of-day close: EVERY open signal ends with the day.

    Accounting mirrors the honest expiry sweep: ACTIVE/RUNNING -> EXPIRED with
    closed_at (no fabricated model result — the holder closes the real position
    at market); banked TP1_HIT/TP2_HIT winners KEEP their winning status, only
    their tracking stops. Every holder + admin receives the MANDATORY
    end-of-day notice (once per holder, board-wide — not per-signal spam).
    reason_tag: "scheduled" (daily clock) or "manual" (admin button)."""
    from fysb.theme import dir_badge, esc, status_ar, strategy_name, tf_name
    now_iso = config.now()
    today = now_iso[:10]
    with db.conn() as c:
        rows = [dict(r) for r in c.execute(
            """SELECT * FROM signals WHERE status IN ('ACTIVE','RUNNING')""").fetchall()]
    edits: list = []
    notifications: list[tuple] = []
    for sig in rows:
        prev_status = sig["status"]
        sig["status"] = "EXPIRED"
        sig["closed_at"] = now_iso
        edits.extend(_card_refresh_edits(sig, 0.0, _delivery_refs(sig["id"])))
        seq = seq_of(sig["id"])
        why = ("لم تُفعّل بعد — تُغلق مع نهاية اليوم دون نتيجة."
               if prev_status == "ACTIVE"
               else "تُغلق مع نهاية اليوم دون بلوغ الأهداف أو الوقف.")
        text = (
            f"🌙 <b><u>إغلاق يوم التداول — الإشارة #{seq}</u></b> — {esc(sig['symbol'])} "
            f"{dir_badge(sig['direction'])} ⏱ {tf_name(sig['timeframe'])}\n"
            f"<blockquote>"
            f"▎📌 الحالة النهائية: <b>{status_ar('EXPIRED')}</b>\n"
            f"▎📋 {why}\n"
            f"▎🧠 المنهجية: <b>{strategy_name(sig['strategy'])}</b>\n"
            f"▎🌙 <b>يوم جديد، إشارات جديدة، ونظام جديد.</b>"
            f"</blockquote>"
        )
        notifications.extend(_alert_targets(sig, text))
    with db.tx(immediate=True) as c:
        c.execute("""UPDATE signals SET status='EXPIRED', closed_at=?
                     WHERE status IN ('ACTIVE','RUNNING')""", (now_iso,))
        c.execute("""UPDATE signals SET closed_at=?
                     WHERE status IN ('TP1_HIT','TP2_HIT')
                     AND (closed_at IS NULL OR closed_at='')""", (now_iso,))
    # the board-wide mandatory notice — deduplicated per holder + admin
    holders = {t[0] for t in notifications if isinstance(t, tuple) and t} | {config.ADMIN_ID}
    notifications = [(uid, EOD_MANDATORY_TEXT) for uid in sorted(holders)] + notifications
    db.set_setting("eod_last_close_date", today)   # write-through: next read never stale
    _log("SYSTEM", "-", f"EOD_CLOSE:{reason_tag}", f"signals closed={len(rows)} day={today}")
    return len(rows), edits, notifications


# --- v8.13.8 — صفحة جديدة (royal fresh page) ---------------------------------
FRESH_PAGE_ORDER = ("signal_deliveries", "trade_journal", "exchange_orders",
                    "bridge_orders", "signals")


def fresh_page_counts() -> dict:
    """Pre-wipe warning numbers: total signals + still open + dependents."""
    out: dict = {}
    with db.conn() as c:
        out["signals_total"] = c.execute("SELECT COUNT(*) n FROM signals").fetchone()["n"]
        out["signals_open"] = c.execute(
            "SELECT COUNT(*) n FROM signals WHERE status IN ('ACTIVE','RUNNING')").fetchone()["n"]
        for t in ("signal_deliveries", "trade_journal", "exchange_orders", "bridge_orders"):
            out[t] = c.execute(f"SELECT COUNT(*) n FROM {t}").fetchone()["n"]
    return out


def fresh_page_holders() -> list[int]:
    """Distinct users who EVER received a signal + admin — the mandatory
    «يوم جديد إشارات جديدة ونظام جديد» notice audience."""
    with db.conn() as c:
        rows = c.execute("SELECT DISTINCT user_id FROM signal_deliveries").fetchall()
    return sorted({int(r["user_id"]) for r in rows} | {config.ADMIN_ID})


def fresh_page_wipe() -> dict:
    """v8.13.8 — royal fresh page: TOTAL wipe of the signals book and its
    dependents (owner's explicit decision: NO archive, signals-only scope).
    Order is FK-safe (dependents first). demo_positions / demo_trades /
    engine_runs / analysis_monitors are OUT of scope and untouched. The school
    race (leaderboard) reads from `signals`, so it restarts from a real zero;
    seq numbering is ROW_NUMBER-based, so the next signal is literally #1."""
    from fysb.services import strategy_stats
    counts: dict = {}
    with db.tx(immediate=True) as c:
        for t in FRESH_PAGE_ORDER:
            counts[t] = c.execute(f"DELETE FROM {t}").rowcount
    try:
        strategy_stats.invalidate_leaderboard_cache()
    except Exception:
        pass
    _log("SYSTEM", "-", "FRESH_PAGE", " ".join(f"{k}={v}" for k, v in counts.items()))
    return counts


def maybe_daily_close() -> tuple[bool, int, list, list]:
    """Scheduled end-of-day check, called every tracker tick (60s). Fires ONCE
    per UTC day at/after the configured `eod_close_utc` (default 21:30 — half
    an hour before the 22:00 UTC FX/metals close). Disabled by setting
    eod_close_enabled=0. Returns (triggered, closed_count, edits, notifications)."""
    if db.get_setting("eod_close_enabled", "1") != "1":
        return False, 0, [], []
    hhmm = (db.get_setting("eod_close_utc", "21:30") or "21:30").strip()
    try:
        h, m = (int(x) for x in hhmm.split(":")[:2])
    except Exception:
        h, m = 21, 30
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    if db.get_setting("eod_last_close_date", "") == now.strftime("%Y-%m-%d"):
        return False, 0, [], []
    if (now.hour, now.minute) < (max(0, h % 24), max(0, min(m, 59))):
        return False, 0, [], []
    count, edits, notes = eod_close_all("scheduled")
    return True, count, edits, notes
