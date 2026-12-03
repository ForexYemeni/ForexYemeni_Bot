"""Zone Lifecycle Registry (v8.18.0) — the shared protection-engine layer.

The external audit's confirmed shared gap: «لا يوجد سجل موحد كامل لدورة حياة
كل منطقة سعرية». This module is the unified lifecycle + importance registry
for entry zones, consumed by the signal-issuance protection gate (LIMIT
signals) — it NEVER changes a strategy's methodology: strategies keep
deciding as they always have; the gate only verifies EXECUTION viability of
the zone a limit signal would be born from (is the zone still alive, fresh
enough, and structurally important?).

Pure functions of the supplied confirmed candles: no clock, no network, no
hidden state — identical inputs always produce identical outputs.
"""
from __future__ import annotations

def _zone_origin(candles: list[dict], band: tuple[float, float],
                 direction: str, atr_v: float, lookback: int = 60) -> int:
    """The candle that LAST formed the zone's structural edge.

    BUY demand  — a candle whose LOW sits at/inside the floor (within
                  0.15 ATR) and whose close did NOT mitigate the zone.
    SELL supply — mirrored on the HIGH/ceiling.
    Scanned newest-first; -1 when nothing plausible exists (the caller then
    treats the whole visible history as post-origin — conservative).
    """
    z_lo, z_hi = float(band[0]), float(band[1])
    tol = max(0.15 * atr_v, 1e-12) if atr_v > 0 else 1e-12
    n = len(candles)
    lo = max(0, n - 1 - lookback)
    is_demand = (str(direction).upper() == "BUY")
    for i in range(n - 1, lo - 1, -1):
        c = candles[i]
        hi, low, cl = float(c["high"]), float(c["low"]), float(c["close"])
        if is_demand:
            if (z_lo - tol) <= low <= z_hi and cl >= z_lo:
                return i
        else:
            if z_lo <= hi <= (z_hi + tol) and cl <= z_hi:   # v8.28.2 — `hi`, not `high` (the SELL branch was a NameError: the gate silently skipped every SELL limit)
                return i
    return -1


def zone_lifecycle(candles: list[dict], zone: tuple[float, float],
                   origin_index: int, direction: str = "BUY") -> dict:
    """Full lifecycle of `zone` since `origin_index` (the candle that formed it).

    Returns:
      age_bars        — bars since formation
      partial_visits  — candles whose wick entered the band after formation
      full_breaks     — candles whose CLOSE passed the far edge (mitigation hits)
      mitigated       — True when at least one close-through happened
      last_touch_idx  — index of the most recent partial visit (-1 when none)
    The zone is alive when NOT mitigated; freshness decays with every visit.
    """
    z_lo, z_hi = float(zone[0]), float(zone[1])
    n = len(candles)
    origin = int(origin_index) if origin_index is not None and origin_index >= 0 else -1
    if z_hi <= z_lo or not candles:
        return {"age_bars": 0, "partial_visits": 0, "full_breaks": 0,
                "mitigated": False, "last_touch_idx": -1, "origin_index": origin}
    # Direction decides the mitigation edge: a demand zone (BUY, below price)
    # dies on a close BELOW its floor; a supply zone (SELL, above price) dies
    # on a close ABOVE its ceiling. Rides on the far side are just distance.
    is_demand = (str(direction).upper() == "BUY")
    visits, breaks, last_touch = 0, 0, -1
    start = origin + 1 if origin >= 0 else 0
    for i in range(max(start, 1), n):
        c = candles[i]
        hi, lo, cl = float(c["high"]), float(c["low"]), float(c["close"])
        if lo <= z_hi and hi >= z_lo:            # the bar traded inside the band
            visits += 1
            last_touch = i
        if (is_demand and cl < z_lo - 1e-12) or (not is_demand and cl > z_hi + 1e-12):
            breaks += 1
    return {"age_bars": max(0, n - 1 - origin) if origin >= 0 else 0,
            "partial_visits": visits, "full_breaks": breaks,
            "mitigated": breaks > 0, "last_touch_idx": last_touch,
            "origin_index": origin}


def zone_importance(candles: list[dict], zone: tuple[float, float],
                    origin_index: int, atr_v: float, direction: str = "BUY") -> dict:
    """Structural importance of the zone, 0..100, from measurable evidence:
      * pre-formation touches of the band (rejections) — each 15 pts, cap 45
      * the zone band includes a confirmed swing pivot extreme — 24 pts
      * freshness: zero post-formation visits — 18 pts (1-2 visits — 9)
      * sane age (10..120 bars) — 8 pts (very fresh <10 — 4)
      * band width sane (0.15..1.2 ATR) — 5 pts
    Intentionally conservative: a brand-new random band scores ~12-30; a
    repeatedly-rejected swing zone with no visits scores 70+.
    """
    z_lo, z_hi = float(zone[0]), float(zone[1])
    n = len(candles)
    origin = int(origin_index) if origin_index is not None and origin_index >= 0 else n - 1
    score = 0
    evidence: dict[str, object] = {"pre_touches": 0, "pivot_at_zone": False,
                                   "visits": None, "age_bars": None, "width_atr": None}
    # pre-formation touches (the band acted BEFORE it became the entry zone)
    touches = 0
    lo_scan = max(0, origin - 60)
    for i in range(lo_scan, max(origin, 0)):
        c = candles[i]
        if float(c["low"]) <= z_hi and float(c["high"]) >= z_lo:
            touches += 1
    evidence["pre_touches"] = touches
    score += min(45, touches * 15)
    # the origin candle is a local extreme (the zone sits on a swing)
    if 0 < origin < n - 1:
        c = candles[origin]
        hi, lo = float(c["high"]), float(c["low"])
        if (hi <= z_hi + 0.1 * atr_v and hi >= z_lo) or (lo >= z_lo - 0.1 * atr_v and lo <= z_hi):
            score += 24
            evidence["pivot_at_zone"] = True
    # lifecycle freshness + age
    life = zone_lifecycle(candles, zone, origin, direction)
    evidence["visits"] = life["partial_visits"]
    evidence["age_bars"] = life["age_bars"]
    if life["partial_visits"] == 0:
        score += 18
    elif life["partial_visits"] <= 2:
        score += 9
    if 10 <= life["age_bars"] <= 120:
        score += 8
    elif life["age_bars"] < 10:
        score += 4
    if atr_v > 0:
        width_atr = (z_hi - z_lo) / atr_v
        evidence["width_atr"] = round(width_atr, 3)
        if 0.15 <= width_atr <= 1.2:
            score += 5
    return {"score": int(min(100, score)), "lifecycle": life, "evidence": evidence}


def limit_zone_viable(candles: list[dict], zone: tuple[float, float] | None,
                      direction: str, atr_v: float, level: float | None = None,
                      *, min_importance: int = 55, max_age_bars: int = 240,
                      min_importance_fallback: int = 40) -> tuple[bool, str, dict]:
    """The LIMIT-issuance viability gate (protection engine, NOT a strategy rule).

    `zone` is the strategy's own entry band when it declares one (e.g. ICT
    checks["entry_zone"]); otherwise `level` (the limit entry price) becomes a
    corridor band of ±0.25 ATR and its origin is located honestly via
    origin_index_for_level.

    Returns (ok, arabic_reason, info):
      ok=True  — the zone is alive, fresh enough, and structurally important.
      ok=False — the zone is mitigated (close-through), stale beyond
                 max_age_bars, or scores below the importance floor.
    """
    d = (direction or "").upper()
    if d not in ("BUY", "SELL"):
        return False, "اتجاه غير سليم لفحص المنطقة", {"reason_code": "bad_direction"}
    if zone and float(zone[1]) > float(zone[0]) > 0:
        band = (float(zone[0]), float(zone[1]))
        origin = _zone_origin(candles, band, d, atr_v)
    elif level and float(level) > 0 and atr_v > 0:
        lv = float(level)
        band = (lv - 0.25 * atr_v, lv + 0.25 * atr_v)
        origin = _zone_origin(candles, band, d, atr_v)
    else:
        return False, "لا توجد منطقة دخول قابلة للفحص", {"reason_code": "no_zone"}

    life = zone_lifecycle(candles, band, origin, d)
    imp = zone_importance(candles, band, origin, atr_v, d)
    info = {"band": [band[0], band[1]], "origin_index": origin,
            "importance": imp["score"], "evidence": imp["evidence"],
            "lifecycle": {k: v for k, v in life.items()}}
    if life["mitigated"]:
        return False, f"المنطقة مُستهلَكة — كسرها إغلاقياً {life['full_breaks']} مرة بعد تكوينها", info
    if life["age_bars"] > max_age_bars:
        return False, f"المنطقة عفا زمنياً ({life['age_bars']} شمعة منذ تكوينها)", info
    floor = min_importance if life["partial_visits"] == 0 else min_importance_fallback
    if imp["score"] < floor:
        return False, (f"أهمية المنطقة أدنى من الحد ({imp['score']} < {floor}) — "
                       "لا أوامر ليميت من مناطق بلا براهين بنيوية"), info
    return True, "المنطقة حية ومهمة", info
