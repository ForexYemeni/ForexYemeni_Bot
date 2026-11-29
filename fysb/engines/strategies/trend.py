"""TREND — EMA9/21/50 stack, historical value visit, then resumption.

Require stack layers separated by0.25 entry ATR, agreeing bias EMA21/50
separated by0.1 entry ATR. One of SIX preceding bars must intersect the band
EMA21 +/-1 ATR computed using history through THAT bar (not today's EMA).
Latest directional candle closes past EMA9. Entry: close.
Stop: last-eight-bar extreme +/-0.5 ATR; targets2R/3R/5R.
Weights: stack14, HTF10, pullback12, resumption10, momentum6,
kill-zone6, volatility4, RR5 (total67). Minimum score58; minimum55 bars.

Checklist merit is normalized to42..95, NOT a win probability. Callers must
supply correctly labelled completed candles and enforce issuance/risk policy.
"""
from fysb.engines.analysis import adx, atr, atr_pct, ema, kill_zone
from fysb.engines.strategies.base import (
    diagnosis_record, diagnosis_refuse,
    Ctx, StrategyResult, cap_stop, ensure_min_tp_rr, normalized_score, checked_strategy,
)
from fysb.engines.strategies.zones import (
    build_zone, impulse_origin, limit_entry, structural_stop,
)

STACK_ATR = 0.25      # each EMA layer must be separated by >= 0.25 ATR —
                      # an EMAs-equal market is NOT a trend, never chase noise
PULLBACK_ATR = 1.0


def _stack(candles: list[dict]) -> tuple[float, float, float]:
    closes = [float(c["close"]) for c in candles]
    return ema(closes, 9), ema(closes, 21), ema(closes, 50)


@checked_strategy
def evaluate(ctx: Ctx) -> StrategyResult | None:
    candles = ctx.candles
    if len(candles) < 55:
        diagnosis_refuse("TREND", "تاريخ الشموع أقصر من الحد الأدنى للنموذج")
        return None
    a = atr(candles)
    if a <= 0:
        diagnosis_refuse("TREND", "التقلب غير قابل للقياس الآن")
        return None
    last = candles[-1]
    close = float(last["close"])

    e9, e21, e50 = _stack(candles)
    checks: dict = {}
    earned = 0.0
    max_pts = 67.0

    direction = ""
    if e9 > e21 + STACK_ATR * a and e21 > e50 + STACK_ATR * a:
        direction = "BUY"
    elif e9 < e21 - STACK_ATR * a and e21 < e50 - STACK_ATR * a:
        direction = "SELL"
    checks["stack"] = bool(direction)
    if not direction:
        diagnosis_refuse("TREND", "لا اتجاه مؤسسي واضح للنموذج")
        return None
    earned += 14

    b9, b21, b50 = _stack(ctx.bias_candles)
    bias_ok = (direction == "BUY" and b21 > b50 + 0.1 * a) or (direction == "SELL" and b21 < b50 - 0.1 * a)
    checks["htf_bias"] = bias_ok
    if not bias_ok:
        diagnosis_refuse("TREND", "اتجاه الفريم الأعلى يعاكس النموذج")
        return None
    earned += 10

    visited = False
    # Six bars BEFORE resumption. Compare each bar with the EMA/ATR known at
    # that time; today's EMA must not rewrite an earlier pullback location.
    for i in range(max(21, len(candles) - 7), len(candles) - 1):
        history = candles[:i + 1]
        historical_ema = ema([float(c["close"]) for c in history], 21)
        historical_atr = atr(history)
        c = candles[i]
        band = PULLBACK_ATR * historical_atr
        if float(c["low"]) <= historical_ema + band and float(c["high"]) >= historical_ema - band:
            visited = True
            break
    checks["pullback"] = visited
    if not visited:
        diagnosis_refuse("TREND", "لا ارتداد تصحيحي إلى منطقة القيمة")
        return None
    earned += 12

    resumed = (close > e9 and float(last["close"]) > float(last["open"])) if direction == "BUY" \
        else (close < e9 and float(last["close"]) < float(last["open"]))
    checks["resumption"] = resumed
    if not resumed:
        diagnosis_refuse("TREND", "لا استئناف اتجاهي مؤكد بالإغلاق")
        return None
    earned += 10

    momentum = abs(close - e21) >= 0.25 * a
    checks["momentum"] = momentum
    earned += 6 if momentum else 0

    kz = ctx.kill_zone or (kill_zone(last["datetime"]) or "")
    checks["kill_zone"] = bool(kz)
    earned += 6 if kz else 0
    vol = atr_pct(candles)
    checks["vol_ok"] = 0.05 < vol < 6.0
    earned += 4 if checks["vol_ok"] else 0

    recent = candles[-8:]
    raw_stop = (min(float(c["low"]) for c in recent) - 0.5 * a) if direction == "BUY" \
        else (max(float(c["high"]) for c in recent) + 0.5 * a)
    # v8.15.3 — «المنطقة البنيوية الملكية»: the pullback ORIGIN (the confirmed
    # swing the resumption launched from) is the REAL tested zone — the entry
    # waits at its edge as a limit order; the confirmed close itself when the
    # price is already inside. Proximity guard (2 ATR): a retest farther than
    # that is a different trade — fall back to the close, never a stale bid.
    # The stop stays behind the DEEPER of (recent extremes, structural origin)
    # — never pulled inward.
    zone_lo = zone_hi = 0.0
    entry = close
    o_px, o_idx = impulse_origin(candles, direction)
    if o_px > 0 and o_idx >= 0:
        z = build_zone(candles, direction, origin_px=o_px, origin_idx=o_idx,
                       atr_val=a, provenance="أصل الارتداد المؤكد")
        if z is not None:
            z_entry = limit_entry(z, direction, close)
            if abs(close - z_entry) <= 2.0 * a:
                entry = z_entry
            zone_lo, zone_hi = z.lo, z.hi
            structural = structural_stop(z, direction, a, buffer_atr=0.5)
            raw_stop = (min(raw_stop, structural) if direction == "BUY"
                        else max(raw_stop, structural))
    stop = cap_stop(entry, raw_stop, direction, a, min_atr=0.8, fallback_atr=1.5, max_atr=2.8, cap_atr=2.4)
    risk = abs(entry - stop)
    if risk <= 0:
        diagnosis_refuse("TREND", "حساب الوقف غير سليم (مخاطرة صفرية)")
        return None

    tp1, tp2, tp3, rr = ensure_min_tp_rr(
        entry, stop,
        entry + risk * 2.0 if direction == "BUY" else entry - risk * 2.0,
        entry + risk * 3.0 if direction == "BUY" else entry - risk * 3.0,
        entry + risk * 5.0 if direction == "BUY" else entry - risk * 5.0,
        direction,
    )
    checks["rr_ok"] = rr >= 2.0
    earned += 5 if checks["rr_ok"] else 0

    # ------------------------------------------------------------------
    # v8.13.0 — gap-fill suite (bonus-only)
    # ------------------------------------------------------------------
    # 1) Wilder ADX(14): true trend-strength arithmetic — >=25 strong, >=20
    # acceptable, below that the "trend" label earns no strength bonus.
    adx_val = adx(candles)
    checks["adx"] = round(adx_val, 1)
    checks["adx_strong"] = adx_val >= 25.0
    earned += 4 if adx_val >= 25.0 else (2 if adx_val >= 20.0 else 0)

    # 2) expansion vs compression phase: rank of the current EMA9/21 spread
    # within its own history — expanding spread = mature trend phase.
    spread_now = abs(e9 - e21)
    spreads = []
    for end in range(30, len(candles) + 1):
        w = [float(c["close"]) for c in candles[:end]]
        spreads.append(abs(ema(w, 9) - ema(w, 21)))
    if spreads:
        below = sum(1 for s in spreads if s <= spread_now)
        rank = below / len(spreads)
        expanding = rank >= 0.6
    else:
        expanding = False
    checks["phase_expanding"] = expanding
    earned += 3 if expanding else 0

    score = normalized_score(earned, max_pts)
    if score < 58:
        diagnosis_record("TREND", checks, earned, max_pts)
        return None

    reasons = [
        f"EMA stack aligned ({e9:.5g}/{e21:.5g}/{e50:.5g}) — {direction} trend",
        f"HTF bias confirms ({b21:.5g} vs {b50:.5g})",
        f"pullback visited the EMA21 value zone within {PULLBACK_ATR} ATR",
        "resumption candle closed back in trend direction",
        f"stop beyond pullback extreme = {stop:.5g}",
        (f"الدخول البنيوي: إعادة اختبار أصل الارتداد المؤكد "
         f"(المنطقة {zone_lo:.5g}–{zone_hi:.5g})" if zone_hi else
         "entry at confirmed close (no qualifying structural zone this bar)"),
        f"targets 2R/3R/5R = {tp1:.5g} / {tp2:.5g} / {tp3:.5g}",
        f"kill zone: {kz}" if kz else "outside kill zones",
        f"RR(TP1)=1:{rr:.2f}",
    ]
    reasons.append(f"ADX(14)={adx_val:.1f} ({'strong' if adx_val >= 25 else 'acceptable' if adx_val >= 20 else 'weak'} trend strength)")
    reasons.append("phase: expanding EMA spread" if expanding else "phase: compressed EMA spread")
    return StrategyResult(
        code="TREND", direction=direction, entry=entry, stop=stop,
        tp1=tp1, tp2=tp2, tp3=tp3, rr=rr,
        score=score, reasons=reasons, checks=checks,
        entry_zone_lo=zone_lo, entry_zone_hi=zone_hi,
    )
