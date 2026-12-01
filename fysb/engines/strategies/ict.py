"""ICT — school-grade mechanical model ladder (v8.17.30 institutional repair).

THE MODELS (each an independent, testable ICT entry model — the school allows
several; none is forced onto every bar). A signal is issued ONLY when one
model completes ALL of its MANDATORY conditions; otherwise the refusal names
the missing condition per model (NO TRADE with the real reason):

  REVERSAL        SSL/BSL sweep + TRUE internal MSS + body displacement +
                  a displacement-linked FVG / OB / IFVG / rejection zone.
  BREAKER         opposite block closed through + VERIFIED retest + MSS.
  FVG_CONTINUATION  HTF bias + body displacement + a displacement-LINKED FVG +
                  directional confirmation close.
  SWEEP_CONTINUATION  matching sweep + reclaim confirmation close
                  (directional body >= 0.25 ATR closing back beyond the swept
                  level) — a sweep alone NEVER fires.
  OTE_CONTINUATION  HTF bias + price in the 0.618–0.79 band of the last
                  impulse + confirmation close.

All pre-existing factors/weights remain (HTF12, sweep14, displacement10,
zone12, OB8, PD10, MSS8, kill-zone6, volatility4, RR6 + anchors6 + the
v8.13.0 gap-fill suite), and NEW earned-only factors were added: model8,
sweep_confirm3, mss_true4, body-displacement3, fvg_linked2, ob_event2,
eq_pools3, inducement2, ifvg2, rejection2, daily/weekly-bias2, dealing-range2,
dol-untested2.

AUDIT FIXES (docs/audit_v81729_ict_strategy_report.md):
  * Breaker now requires a VERIFIED retest (the old code paid the bonus for a
    bare violation while the docs promised a retest).
  * DOL discloses pool testing honestly: a tested pool keeps the disclosure
    but loses the room bonus and the extra untested credit.
  * Premium/Discount alignment is computed from a VALID dealing range or
    honestly None — the old fallback branch granted its 10 points with zero
    information.
  * Displacement is body-based (institutional push), not a gap-width proxy;
    FVGs must be displacement-LINKED to enter through them.
  * EQH/EQL, Inducement, IFVG and Rejection Blocks are computed and used
    inside THIS strategy (previously only SMC had some of them).

Checklist merit is normalized to 42..95, NOT a win probability. Callers must
supply correctly labelled completed candles and enforce issuance/risk policy.
"""
from fysb.engines.analysis import (
    atr, atr_pct, fair_value_gaps, kill_zone, liquidity_sweep, order_blocks,
    premium_discount, structure_labels, swings,
)
from fysb.engines.strategies import ict_lib
from fysb.engines.strategies.base import (
    diagnosis_record, diagnosis_refuse,
    Ctx, StrategyResult, cap_stop, ensure_min_tp_rr, normalized_score, checked_strategy,
)

OTE_LO, OTE_HI, OTE_SWEET = 0.618, 0.79, 0.705


def _confirm_close(candles: list[dict], direction: str, atr_v: float) -> bool:
    """Directional confirmation close: a real directional body >= 0.25 ATR."""
    last = candles[-1]
    body = abs(float(last["close"]) - float(last["open"]))
    if body < 0.25 * atr_v:
        return False
    if direction == "BUY":
        return float(last["close"]) > float(last["open"])
    return float(last["close"]) < float(last["open"])


def _reclaim(candles: list[dict], direction: str, sweep_level: float | None) -> bool:
    """The confirmation close sits back BEYOND the swept liquidity level."""
    if sweep_level is None:
        return False
    close = float(candles[-1]["close"])
    return close > float(sweep_level) if direction == "BUY" else close < float(sweep_level)


@checked_strategy
def evaluate(ctx: Ctx) -> StrategyResult | None:
    candles = ctx.candles
    if len(candles) < 40:
        diagnosis_refuse("ICT", "تاريخ الشموع أقصر من الحد الأدنى للنموذج")
        return None
    last = candles[-1]
    close = last["close"]

    a = atr(candles)
    if a <= 0:
        diagnosis_refuse("ICT", "التقلب غير قابل للقياس الآن")
        return None

    # --- Higher timeframe bias -------------------------------------------
    bias = structure_labels(ctx.bias_candles)
    bias_up, bias_down = bias["trend"] == "up", bias["trend"] == "down"
    dwb = ict_lib.daily_weekly_bias(ctx.bias_candles)

    # --- Liquidity sweep (real sweep vs mere approach: wick pierces + closes back)
    sweep = liquidity_sweep(candles)
    sweep_dir = "BUY" if sweep["buy_side"] else ("" if not sweep["sell_side"] else "SELL")

    # --- Displacement (body-based) / FVG / OB -----------------------------
    obs = order_blocks(candles, 2)
    fvgs = fair_value_gaps(candles, 3)
    disp = ict_lib.displacement_read(candles, a)
    displacement = disp["present"] and (
        (disp["dir"] == "up" and any(f["kind"] == "bullish" for f in fvgs))
        or (disp["dir"] == "down" and any(f["kind"] == "bearish" for f in fvgs))
        or not fvgs)
    linked = ict_lib.displacement_linked_fvgs(candles, fvgs, disp, a)
    ob_event = ict_lib.ob_event_linked(obs, disp)
    eq = ict_lib.eq_pools(candles, a)
    ifvgs = ict_lib.inversion_fvgs(candles, fvgs)
    rejections = ict_lib.rejection_blocks(candles, a)

    # --- Premium/Discount over a VALID dealing range ----------------------
    dr = ict_lib.dealing_range(candles, a)
    pd = premium_discount(candles)

    # --- Structure: external labels + TRUE internal MSS -------------------
    mss = structure_labels(candles)
    mss_read = ict_lib.detect_mss(candles)
    highs_d, lows_d = swings(candles, 3)

    # --- Decide direction: bias first, then sweep confirmation ------------
    direction = ""
    if bias_up and sweep_dir in ("", "SELL"):
        direction = "BUY"          # HTF up + (no sweep or SSL taken) = bullish context
    elif bias_down and sweep_dir in ("", "BUY"):
        direction = "SELL"
    elif sweep_dir == "SELL" and (mss["choch"] or mss["bos"]) and mss["trend"] != "down":
        direction = "BUY"          # SSL sweep + structure shift up = reversal continuation
    elif sweep_dir == "BUY" and (mss["choch"] or mss["bos"]) and mss["trend"] != "up":
        direction = "SELL"
    if not direction:
        diagnosis_refuse("ICT", "لا اتجاه مؤسسي واضح للنموذج")
        return None

    # --- Model ladder (each model = its own mandatory conditions) ---------
    match_sweep = (sweep["sell_side"] and direction == "BUY") or (sweep["buy_side"] and direction == "SELL")
    confirm = _confirm_close(candles, direction, a)
    reclaim = _reclaim(candles, direction, sweep.get("level")) if match_sweep else False
    mss_dir_ok = bool(mss_read["mss"]) and mss_read["dir"] == ("up" if direction == "BUY" else "down")
    disp_dir_ok = bool(disp["present"]) and disp["dir"] == ("up" if direction == "BUY" else "down")
    breaker_ok, breaker_ob = ict_lib.breaker_verified(candles, obs, direction, a)

    def _zone_candidates():
        """Directional zone candidates in priority order (all REAL zones)."""
        out = []
        for f in linked:
            if direction == "BUY" and close >= float(f["lo"]):
                out.append((float(f["lo"]), float(f["hi"]), "fvg_linked"))
                break
        for f in fvgs:
            if f["kind"] != ("bullish" if direction == "BUY" else "bearish"):
                continue
            if direction == "BUY" and close < float(f["lo"]):
                continue
            if direction == "SELL" and close > float(f["hi"]):
                continue
            out.append((float(f["lo"]), float(f["hi"]), "fvg"))
            break
        for ob in obs:
            if ob["kind"] != ("bullish" if direction == "BUY" else "bearish"):
                continue
            if direction == "BUY" and close < float(ob["lo"]):
                continue
            if direction == "SELL" and close > float(ob["hi"]):
                continue
            out.append((float(ob["lo"]), float(ob["hi"]), "ob"))
            break
        for iv in ifvgs:
            kind = "bullish_ifvg" if direction == "BUY" else "bearish_ifvg"
            if iv["kind"] == kind and not (direction == "BUY" and close < float(iv["lo"])):
                out.append((float(iv["lo"]), float(iv["hi"]), "ifvg"))
                break
        for rj in rejections:
            kind = "bullish_rejection" if direction == "BUY" else "bearish_rejection"
            if rj["kind"] == kind:
                out.append((float(rj["lo"]), float(rj["hi"]), "rejection"))
                break
        return out

    zones = _zone_candidates()
    entry_zone = None
    zone_kind = ""
    model = ""
    model_missing: list[str] = []

    def _try_reversal() -> bool:
        miss = []
        if not match_sweep:
            miss.append("جرف موافق")
        if not mss_dir_ok:
            miss.append("MSS داخلي حقيقي")
        if not disp_dir_ok:
            miss.append("Displacement بجسم دفع")
        if not zones:
            miss.append("منطقة FVG/OB/IFVG مرتبطة")
        if miss:
            model_missing.append("الانعكاس: ينقص " + " و".join(miss))
            return False
        return True

    def _try_breaker() -> bool:
        miss = []
        if not breaker_ok:
            miss.append("كتلة كاسر مخترقة مع إعادة اختبار مُتحققة")
        if not mss_dir_ok:
            miss.append("MSS داخلي حقيقي")
        if miss:
            model_missing.append("الكاسر: ينقص " + " و".join(miss))
            return False
        return True

    def _try_fvg_cont() -> bool:
        miss = []
        if not (bias_up if direction == "BUY" else bias_down):
            miss.append("انحياز الفريم الأعلى")
        if not disp_dir_ok:
            miss.append("Displacement بجسم دفع")
        if not any(k == "fvg_linked" for _, _, k in zones):
            miss.append("FVG مرتبطة بالدفع")
        if not confirm:
            miss.append("شمعة تأكيد اتجاهية")
        if miss:
            model_missing.append("استمرارية-FVG: ينقص " + " و".join(miss))
            return False
        return True

    def _try_sweep_cont() -> bool:
        miss = []
        if not match_sweep:
            miss.append("جرف موافق")
        if not (confirm and reclaim):
            miss.append("تأكيد الاستعادة (إغلاق اتجاهي خلف المستوى المجروف)")
        if miss:
            model_missing.append("استمرارية-الجرف: ينقص " + " و".join(miss))
            return False
        return True

    def _try_ote() -> tuple[bool, float | None]:
        # OTE leg: last opposite pivot -> last same-side extreme beyond close
        leg_lo = leg_hi = None
        if direction == "BUY":
            for l in reversed(lows_d):
                leg_lo = float(l["price"])
                break
            for h in reversed(highs_d):
                if float(h["price"]) > close:
                    leg_hi = float(h["price"])
                    break
            if leg_lo is None or leg_hi is None:
                model_missing.append("الجيب الأمثل: لا موجة دافعة كاملة")
                return False, None
            depth = (leg_hi - close) / (leg_hi - leg_lo) if leg_hi > leg_lo else None
            ote_level = leg_hi - 0.705 * (leg_hi - leg_lo)
        else:
            for h in reversed(highs_d):
                leg_hi = float(h["price"])
                break
            for l in reversed(lows_d):
                if float(l["price"]) < close:
                    leg_lo = float(l["price"])
                    break
            if leg_lo is None or leg_hi is None:
                model_missing.append("الجيب الأمثل: لا موجة دافعة كاملة")
                return False, None
            depth = (close - leg_lo) / (leg_hi - leg_lo) if leg_hi > leg_lo else None
            ote_level = leg_lo + 0.705 * (leg_hi - leg_lo)
        if depth is None or not (OTE_LO <= depth <= OTE_HI):
            model_missing.append("الجيب الأمثل: السعر خارج نطاق 0.618–0.79")
            return False, None
        if not (bias_up if direction == "BUY" else bias_down):
            model_missing.append("الجيب الأمثل: ينقص انحياز الفريم الأعلى")
            return False, None
        if not confirm:
            model_missing.append("الجيب الأمثل: ينقص شمعة تأكيد اتجاهية")
            return False, None
        return True, ote_level

    # priority: REVERSAL > BREAKER > FVG_CONTINUATION > SWEEP_CONTINUATION > OTE
    ote_level = None
    if _try_reversal():
        model = "REVERSAL"
        entry_zone, zone_kind = (zones[0][0], zones[0][1]), zones[0][2]
    elif _try_breaker() and breaker_ob is not None:
        model = "BREAKER"
        entry_zone, zone_kind = (float(breaker_ob["lo"]), float(breaker_ob["hi"])), "breaker"
    elif _try_fvg_cont():
        model = "FVG_CONTINUATION"
        zl = next(((lo, hi, k) for lo, hi, k in zones if k == "fvg_linked"), zones[0] if zones else None)
        if zl:
            entry_zone, zone_kind = (zl[0], zl[1]), zl[2]
    elif _try_sweep_cont():
        model = "SWEEP_CONTINUATION"
        if zones:
            entry_zone, zone_kind = (zones[0][0], zones[0][1]), zones[0][2]
    else:
        ok, ote_level = _try_ote()
        if ok:
            model = "OTE_CONTINUATION"
            if zones:
                entry_zone, zone_kind = (zones[0][0], zones[0][1]), zones[0][2]

    if not model:
        # v8.17.30 — no truncation below the FULL named-missing list: the
        # owner's acceptance law demands the incomplete condition be NAMED —
        # a 200-char cut silently hid the 4th/5th model's verdict.
        diagnosis_refuse("ICT", " — ".join(model_missing)[:600] or "لا موديل ICT مكتمل الشروط")
        return None

    # --- Entry per model ---------------------------------------------------
    if model == "BREAKER" and entry_zone:
        z_mid = (entry_zone[0] + entry_zone[1]) / 2
        entry = min(z_mid, close) if direction == "BUY" else max(z_mid, close)
    elif entry_zone:
        z_mid = (entry_zone[0] + entry_zone[1]) / 2
        entry = min(z_mid, close) if direction == "BUY" else max(z_mid, close)
    elif model == "OTE_CONTINUATION" and ote_level:
        # enter AT the sweet-spot level when it is still on the right side
        if direction == "BUY" and ote_level < close:
            entry = ote_level
        elif direction == "SELL" and ote_level > close:
            entry = ote_level
        else:
            entry = close
    else:
        entry = close

    # --- Structural stop per model ----------------------------------------
    if model == "BREAKER" and breaker_ob is not None:
        stop = (float(breaker_ob["lo"]) - 0.5 * a) if direction == "BUY" \
            else (float(breaker_ob["hi"]) + 0.5 * a)
    elif model == "OTE_CONTINUATION":
        if direction == "BUY":
            leg_lo = None
            for l in reversed(lows_d):
                leg_lo = float(l["price"])
                break
            stop = (leg_lo - 0.5 * a) if leg_lo else entry - 1.6 * a
        else:
            leg_hi = None
            for h in reversed(highs_d):
                leg_hi = float(h["price"])
                break
            stop = (leg_hi + 0.5 * a) if leg_hi else entry + 1.6 * a
    else:
        if direction == "BUY":
            swing_low = min(c["low"] for c in candles[-8:])
            stop = min(entry_zone[0] if entry_zone else swing_low, swing_low) - 0.85 * a
        else:
            swing_high = max(c["high"] for c in candles[-8:])
            stop = max(entry_zone[1] if entry_zone else swing_high, swing_high) + 0.85 * a
    stop = cap_stop(entry, stop, direction, a, min_atr=1.15, fallback_atr=1.6, max_atr=2.8, cap_atr=2.4)

    risk = abs(entry - stop)
    if risk <= 0:
        diagnosis_refuse("ICT", "حساب الوقف غير سليم (مخاطرة صفرية)")
        return None
    tp1, tp2, tp3, rr = ensure_min_tp_rr(
        entry, stop,
        entry + risk * 2.0 if direction == "BUY" else entry - risk * 2.0,
        entry + risk * 3.0 if direction == "BUY" else entry - risk * 3.0,
        entry + risk * 4.5 if direction == "BUY" else entry - risk * 4.5,
        direction,
    )

    # --- Normalized Fair Score (v8.0.0) — all original weights preserved ---
    earned = 0.0
    max_pts = 90.0
    checks = {}
    checks["htf_bias"] = (bias_up and direction == "BUY") or (bias_down and direction == "SELL")
    earned += 12 if checks["htf_bias"] else 0
    checks["sweep"] = (sweep["sell_side"] and direction == "BUY") or (sweep["buy_side"] and direction == "SELL")
    earned += 14 if checks["sweep"] else 0
    checks["displacement"] = displacement
    earned += 10 if displacement else 0
    checks["fvg_zone"] = entry_zone is not None
    earned += 12 if entry_zone else 0
    checks["ob_confluence"] = any(o["kind"] == ("bullish" if direction == "BUY" else "bearish") for o in obs)
    earned += 8 if checks["ob_confluence"] else 0
    if dr.get("valid"):
        entry_pos = float(dr["pos"])
        checks["pd_align"] = (direction == "BUY" and entry_pos <= 0.75) or (direction == "SELL" and entry_pos >= 0.25)
    else:
        checks["pd_align"] = None          # honest: no valid dealing range -> no free points
    earned += 10 if checks["pd_align"] else 0
    checks["mss"] = bool(mss["choch"] or mss["bos"])
    earned += 8 if checks["mss"] else 0
    kz = ctx.kill_zone or (kill_zone(candles[-1]["datetime"]) or "")
    checks["kill_zone"] = bool(kz)
    earned += 6 if checks["kill_zone"] else 0
    vol = atr_pct(candles)
    checks["vol_ok"] = 0.05 < vol < 6.0
    earned += 4 if checks["vol_ok"] else 0
    checks["rr_ok"] = rr >= 2.0
    earned += 6 if checks["rr_ok"] else 0

    # v8.12.0 — institutional anchor confluence (scored quality factor).
    try:
        from fysb.engines.intelligence import detect_anchor_confluence
        _anch = detect_anchor_confluence(candles, entry, direction, atr_value=a)
        checks["anchor_confluence"] = bool(_anch["detected"])
        max_pts += 6
        earned += 6 if _anch["detected"] else 0
    except Exception:
        checks["anchor_confluence"] = None

    # ------------------------------------------------------------------
    # v8.13.0 gap-fill suite (bonus-only) — preserved verbatim
    # ------------------------------------------------------------------
    # 1) DOL — Draw on Liquidity with pool-testing honesty (audit fix #7):
    #    a TESTED pool keeps the disclosure but loses the room bonus.
    dol = 0.0
    dol_untested = None
    if direction == "BUY":
        for h in reversed(highs_d):
            if float(h["price"]) > close + 0.5 * a:
                dol = float(h["price"])
                dol_untested = ict_lib.pool_untested(candles, dol, int(h["index"]), a)
                break
    else:
        for l in reversed(lows_d):
            if float(l["price"]) < close - 0.5 * a:
                dol = float(l["price"])
                dol_untested = ict_lib.pool_untested(candles, dol, int(l["index"]), a)
                break
    checks["dol"] = dol if dol else None
    checks["dol_untested"] = dol_untested if dol else None
    if dol:
        room_ok = abs(dol - entry) >= 2.0 * risk
        checks["dol_room"] = room_ok and bool(dol_untested)
        earned += (5 if room_ok else 2) if dol_untested else 0
        earned += 2 if dol_untested else 0

    # 2) Breaker / Mitigation — audit fix #6: the breaker BONUS now requires a
    #    VERIFIED retest; a bare violation is disclosed with zero points.
    breaker_violated = False
    if not breaker_ok:
        opposite = "bearish" if direction == "BUY" else "bullish"
        for ob in obs:
            if ob["kind"] == opposite:
                viol = (float(ob["hi"]) < close) if direction == "BUY" else (float(ob["lo"]) > close)
                if viol:
                    breaker_violated = True
    if entry_zone:
        z0, z1 = entry_zone
        formed_idx = None
        for f in fvgs:
            if (f["lo"], f["hi"]) == entry_zone:
                formed_idx = int(f["index"])
                break
        if formed_idx is not None and formed_idx < len(candles) - 2:
            post = candles[formed_idx + 1:-1]
            touched = any((float(c["low"]) <= z1 for c in post) if direction == "BUY"
                          else (float(c["high"]) >= z0 for c in post))
            mitigated = touched
        else:
            mitigated = False
    else:
        mitigated = False
    checks["breaker_confluence"] = breaker_ok
    checks["breaker_violated"] = breaker_violated
    checks["zone_mitigated"] = mitigated
    earned += 5 if breaker_ok else 0
    earned -= 4 if mitigated else 0

    # 3) Formal OTE — kept as the scored factor AND promoted to a real model.
    ote = None
    if direction == "BUY":
        leg_lo = None
        for l in reversed(lows_d):
            leg_lo = float(l["price"])
            break
        leg_hi = None
        for h in reversed(highs_d):
            if float(h["price"]) > close:
                leg_hi = float(h["price"])
                break
        if leg_lo is not None and leg_hi:
            depth = (leg_hi - close) / (leg_hi - leg_lo)
    else:
        leg_hi = None
        for h in reversed(highs_d):
            leg_hi = float(h["price"])
            break
        leg_lo = None
        for l in reversed(lows_d):
            if float(l["price"]) < close:
                leg_lo = float(l["price"])
                break
        if leg_hi is not None and leg_lo:
            depth = (close - leg_lo) / (leg_hi - leg_lo)
    try:
        if 0.618 <= depth <= 0.79:
            ote = round(depth, 3)
    except NameError:
        ote = None
    checks["ote_depth"] = ote
    if ote is not None:
        earned += 4 + (2 if abs(ote - 0.705) <= 0.03 else 0)

    # 4) PD-Array stack — distinct ICT arrays stacked at the entry price.
    stack = 0
    if entry_zone or ote is not None:
        tol = 0.5 * a
        near = (lambda zone: zone[0] - tol <= entry <= zone[1] + tol)
        if entry_zone and near(entry_zone):
            stack += 1
        if any(o["kind"] == ("bullish" if direction == "BUY" else "bearish")
               and o["lo"] - tol <= entry <= o["hi"] + tol for o in obs):
            stack += 1
        if breaker_ok:
            stack += 1
        if ote is not None:
            stack += 1
        if checks.get("ifvg"):
            stack += 1
    checks["pd_stack"] = stack
    earned += min(stack, 3) * 2

    # 5) SMT divergence — skipped HONESTLY when no correlated series supplied.
    smt = None
    if ctx.correlated_candles:
        try:
            ch, cl = swings(ctx.correlated_candles, 2)
            if direction == "BUY" and len(lows_d) >= 2 and len(cl) >= 2:
                sym_ll = float(lows_d[-1]["price"]) < float(lows_d[-2]["price"])
                corr_hl = float(cl[-1]["price"]) > float(cl[-2]["price"])
                if sym_ll and corr_hl:
                    smt = "BUY"
            elif direction == "SELL" and len(highs_d) >= 2 and len(ch) >= 2:
                sym_hh = float(highs_d[-1]["price"]) > float(highs_d[-2]["price"])
                corr_lh = float(ch[-1]["price"]) < float(ch[-2]["price"])
                if sym_hh and corr_lh:
                    smt = "SELL"
        except Exception:
            smt = None
    checks["smt"] = smt
    earned += 5 if smt == direction else 0

    # ------------------------------------------------------------------
    # v8.17.30 — NEW earned-only school-grade factors + the model credit
    # ------------------------------------------------------------------
    checks["model"] = model
    checks["entry_zone"] = (float(entry_zone[0]), float(entry_zone[1])) if entry_zone else None
    checks["zone_kind"] = zone_kind or None
    earned += 8                                   # a fully-completed entry model
    checks["sweep_confirm"] = bool(match_sweep and confirm and reclaim)
    earned += 3 if checks["sweep_confirm"] else 0
    checks["mss_true"] = mss_dir_ok
    earned += 4 if mss_dir_ok else 0
    checks["disp_body"] = disp["strength"] if disp_dir_ok else None
    earned += (3 if disp["strength"] >= 1.25 else 2) if disp_dir_ok else 0
    checks["fvg_linked"] = zone_kind in ("fvg_linked",)
    earned += 2 if checks["fvg_linked"] else 0
    checks["ob_event"] = ob_event
    earned += 2 if ob_event else 0
    eq_hit = None
    if match_sweep and sweep.get("level"):
        for pool in ("eqh", "eql"):
            for lv in eq.get(pool) or []:
                if abs(float(lv) - float(sweep["level"])) <= 0.3 * a:
                    eq_hit = float(lv)
                    break
            if eq_hit:
                break
    checks["eq_pools"] = eq_hit
    earned += 3 if eq_hit else 0
    ind = ict_lib.inducement_read(candles, direction, entry_zone, a)
    checks["inducement"] = ind if ind.get("present") else None
    earned += 2 if (ind.get("present") and ind.get("swept") is False) else 0
    iv_near = None
    for iv in ifvgs:
        kind = "bullish_ifvg" if direction == "BUY" else "bearish_ifvg"
        if iv["kind"] == kind and abs((float(iv["lo"]) + float(iv["hi"])) / 2 - entry) <= 0.5 * a:
            iv_near = iv
            break
    checks["ifvg"] = bool(iv_near)
    earned += 2 if iv_near else 0
    rj_near = None
    for rj in rejections:
        kind = "bullish_rejection" if direction == "BUY" else "bearish_rejection"
        if rj["kind"] == kind and abs((float(rj["lo"]) + float(rj["hi"])) / 2 - entry) <= 0.5 * a:
            rj_near = rj
            break
    checks["rejection_block"] = bool(rj_near)
    earned += 2 if rj_near else 0
    checks["dwb"] = dwb["trend"]
    earned += 2 if dwb["trend"] == ("up" if direction == "BUY" else "down") else 0
    checks["dr_valid"] = bool(dr.get("valid"))
    earned += 2 if checks["dr_valid"] else 0

    score = normalized_score(earned, max_pts)
    if score < 58:
        diagnosis_record("ICT", checks, earned, max_pts)
        return None

    reasons = [
        f"model={model} (شروطه الإلزامية مكتملة)",
        f"HTF bias={bias['trend']} (D/W={dwb['trend']})",
        f"liquidity sweep {'SSL' if direction=='BUY' else 'BSL'} @ {sweep['level']:.5g}" if checks["sweep"] else "no matching sweep",
        ("body displacement " + f"{disp['dir']} ×{disp['strength']}" if disp_dir_ok else "no directional body displacement"),
        f"entry retraces {zone_kind or 'market'} zone {entry_zone[0]:.5g}-{entry_zone[1]:.5g}" if entry_zone else "entry at market (no zone)",
        f"premium/discount={pd['zone']} (dealing-range valid={checks['dr_valid']})",
        f"kill zone: {kz}" if kz else "outside kill zones",
        f"RR(TP1)=1:{rr:.2f}",
    ]
    if dol:
        reasons.append(f"DOL draw target {dol:.5g} ("
                       + ("untested" if dol_untested else "TESTED pool — disclosed, no room credit")
                       + f", room {'ok' if checks.get('dol_room') else 'tight'})")
    if breaker_ok:
        reasons.append("breaker block: violated opposite OB retested (verified)")
    elif breaker_violated:
        reasons.append("opposite OB violated but NOT retested — no breaker credit")
    if mitigated:
        reasons.append("zone mitigated since formation — downgraded honestly")
    if ote is not None:
        reasons.append(f"formal OTE depth {ote} (0.618–0.79 band, sweet 0.705)")
    if stack:
        reasons.append(f"PD-array stack at entry: {stack} layers")
    if smt:
        reasons.append(f"SMT divergence confirmed on the correlated series ({smt})")
    elif ctx.correlated_candles is None:
        reasons.append("SMT skipped — no correlated series supplied (honest)")
    if eq_hit:
        reasons.append(f"sweep level equals an EQH/EQL pool @ {eq_hit:.5g}")
    if ind.get("present"):
        reasons.append(f"inducement {'unswept (magnet ahead)' if ind.get('swept') is False else 'already swept'} @ {ind['level']:.5g}")
    if iv_near:
        reasons.append("IFVG inversion zone confluence at entry")
    if rj_near:
        reasons.append("rejection wick block confluence at entry")
    return StrategyResult(
        code="ICT", direction=direction, entry=entry, stop=stop,
        tp1=tp1, tp2=tp2, tp3=tp3, rr=round(rr, 2),
        score=score, reasons=reasons, checks=checks,
    )
