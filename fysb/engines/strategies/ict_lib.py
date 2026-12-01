"""ICT primitives library — measurable, auditable building blocks (v8.17.30).

Every function here is a PURE function of the supplied confirmed candles:
no network, no clock, no hidden state — identical inputs always produce
identical outputs (lookahead-free by construction; the caller supplies
correctly-labelled completed series and the HTF series it owns).

Purpose: give the ICT strategy REAL school-grade conditions instead of
name-only factors:
  * internal vs external structure separation,
  * a true Market Structure Shift (internal-trend shift, not BOS/CHOCH alias),
  * body-based displacement (institutional push, not a gap-width proxy),
  * displacement-linked FVGs (the gap must belong to the push),
  * event-bound order blocks,
  * EQH/EQL pools, measurable inducement, IFVG inversion zones,
  * rejection (wick) blocks, a valid dealing range,
  * breaker blocks WITH verified retest, and untested-pool honesty for DOL.
"""
from __future__ import annotations


def _body(c) -> float:
    return abs(float(c["close"]) - float(c["open"]))


def _dir(c) -> str:
    return "up" if float(c["close"]) > float(c["open"]) else ("down" if float(c["close"]) < float(c["open"]) else "")


def internal_pivots(candles: list[dict]) -> tuple[list[dict], list[dict]]:
    """Light fractal pivots (lookback=1): the INTERNAL structure layer.

    External structure uses lookback=3 (the shared `swings`); internal pivots
    are the minor highs/lows the school reads MSS from.
    """
    highs, lows = [], []
    n = len(candles)
    for i in range(1, n - 1):
        if (float(candles[i]["high"]) > float(candles[i - 1]["high"])
                and float(candles[i]["high"]) > float(candles[i + 1]["high"])):
            highs.append({"price": float(candles[i]["high"]), "index": i})
        if (float(candles[i]["low"]) < float(candles[i - 1]["low"])
                and float(candles[i]["low"]) < float(candles[i + 1]["low"])):
            lows.append({"price": float(candles[i]["low"]), "index": i})
    return highs, lows


def internal_trend(highs: list[dict], lows: list[dict]) -> str:
    """Internal trend from the last two internal pivots of each side."""
    if len(highs) >= 2 and len(lows) >= 2:
        up = highs[-1]["price"] > highs[-2]["price"] and lows[-1]["price"] > lows[-2]["price"]
        down = highs[-1]["price"] < highs[-2]["price"] and lows[-1]["price"] < lows[-2]["price"]
        if up:
            return "up"
        if down:
            return "down"
        # the only school-meaningful range case: lower highs AND higher lows
        if highs[-1]["price"] < highs[-2]["price"] and lows[-1]["price"] > lows[-2]["price"]:
            return "contracting"
    return "range"


def detect_mss(candles: list[dict]) -> dict:
    """True Market Structure Shift — a break of INTERNAL structure against the
    prevailing INTERNAL trend (the school's definition), NOT the BOS/CHOCH
    alias of the external structure labels.

    MSS up  = internal trend was down (or contracting) and the latest close is
              beyond the LAST internal pivot high.
    MSS down = mirror.
    Returns {"mss": bool, "dir": "up"|"down"|"", "pivot": float|None,
             "index": int|None, "internal_trend": str}
    """
    highs, lows = internal_pivots(candles)
    trend = internal_trend(highs, lows)
    out = {"mss": False, "dir": "", "pivot": None, "index": None,
           "internal_trend": trend}
    close = float(candles[-1]["close"])
    if trend in ("down", "contracting") and highs:
        pivot = highs[-1]
        if close > pivot["price"]:
            out.update(mss=True, dir="up", pivot=pivot["price"], index=pivot["index"])
        return out
    if trend == "up" and lows:
        pivot = lows[-1]
        if close < pivot["price"]:
            out.update(mss=True, dir="down", pivot=pivot["price"], index=pivot["index"])
    return out


def displacement_read(candles: list[dict], atr_v: float, lookback: int = 8) -> dict:
    """Body-based institutional displacement inside the last `lookback` bars.

    A candle is a displacement push when its directional BODY is a real
    multiple of ATR (>=1.0 fires, >=1.25 graded strong); a two-candle same-dir
    sequence with combined body >= 1.25 ATR also qualifies (the school accepts
    multi-candle displacement). This REPLACES the old gap-width proxy.
    Returns {"present": bool, "dir": "up"|"down"|"", "strength": float,
             "index": int|None}  (index = the strongest push candle).
    """
    out = {"present": False, "dir": "", "strength": 0.0, "index": None}
    if atr_v <= 0 or len(candles) < 3:
        return out
    n = len(candles)
    best = 0.0
    for i in range(max(1, n - lookback), n):
        c = candles[i]
        d = _dir(c)
        if not d:
            continue
        s = _body(c) / atr_v
        if s >= 1.0 and s > best:
            best = s
            out.update(present=True, dir=d, strength=round(s, 3), index=i)
    if out["present"]:
        return out
    # multi-candle push: two same-direction bodies summing >= 1.25 ATR
    for i in range(max(1, n - lookback), n - 1):
        d1, d2 = _dir(candles[i]), _dir(candles[i + 1])
        if d1 and d1 == d2:
            comb = (_body(candles[i]) + _body(candles[i + 1])) / atr_v
            if comb >= 1.25:
                out.update(present=True, dir=d1, strength=round(comb, 3), index=i + 1)
                break
    return out


def displacement_linked_fvgs(candles: list[dict], fvgs: list[dict], disp: dict,
                             atr_v: float, max_age: int = 12) -> list[dict]:
    """FVGs that BELONG to a displacement push: same direction, formed within
    `max_age` bars, and the gap's MIDDLE candle carries a directional body
    >= 0.6 ATR (the candle that actually left the gap pushed)."""
    out = []
    if not disp.get("present"):
        return out
    n = len(candles)
    for f in fvgs or []:
        dir_ok = (f["kind"] == "bullish" and disp["dir"] == "up") or \
                 (f["kind"] == "bearish" and disp["dir"] == "down")
        if not dir_ok:
            continue
        idx3 = int(f.get("index") or 0)
        if idx3 < 2 or (n - 1 - idx3) > max_age:
            continue
        mid = candles[idx3 - 1]
        if _body(mid) < 0.6 * atr_v:
            continue
        if (_dir(mid) == "up") != (f["kind"] == "bullish"):
            continue
        out.append(f)
    return out


def ob_event_linked(obs: list[dict], disp: dict) -> bool:
    """True when an order block's displacement candidate sits within 2 bars of
    the measured displacement push (the block is bound to THAT event)."""
    if not disp.get("present") or disp.get("index") is None:
        return False
    for ob in obs or []:
        if abs(int(ob.get("index") or 0) + 1 - int(disp["index"])) <= 2:
            return True
    return False


def eq_pools(candles: list[dict], atr_v: float, tol_mult: float = 0.15,
             lookback: int = 60) -> dict:
    """EQH/EQL pools (clustered equal extremes) — reused platform arithmetic.
    Returns {"eqh": [levels], "eql": [levels]}."""
    from fysb.engines.analysis import equal_extremes
    return equal_extremes(candles, atr_v, tol_mult=tol_mult, lookback=lookback)


def pool_untested(candles: list[dict], level: float, swing_index: int,
                  atr_v: float, tol_mult: float = 0.25) -> bool:
    """DOL honesty: the swing pool above/below is UNTESTED when NO candle after
    the swing traded within tol*ATR of the level (a touch = mitigation)."""
    tol = max(tol_mult * atr_v, 1e-12)
    for c in candles[swing_index + 1:]:
        if abs(float(c["high"]) - level) <= tol or abs(float(c["low"]) - level) <= tol:
            return False
    return True


def inducement_read(candles: list[dict], direction: str, zone: tuple | None,
                    atr_v: float) -> dict:
    """Measurable inducement: the latest INTERNAL pivot sitting between the
    current close and the entry zone — the minor liquidity price must sweep on
    its way into the zone.
    present+unswept = the magnet is still ahead (favors a limit entry)."""
    out = {"present": False, "level": None, "swept": None}
    if not zone:
        return out
    z_lo, z_hi = float(zone[0]), float(zone[1])
    highs, lows = internal_pivots(candles)
    close = float(candles[-1]["close"])
    pivots = lows if direction == "BUY" else highs
    for p in reversed(pivots):
        if direction == "BUY" and z_lo < p["price"] < close:
            swept = any(float(c["low"]) < p["price"] for c in candles[p["index"] + 1:])
            out.update(present=True, level=p["price"], swept=swept)
            return out
        if direction == "SELL" and close < p["price"] < z_hi:
            swept = any(float(c["high"]) > p["price"] for c in candles[p["index"] + 1:])
            out.update(present=True, level=p["price"], swept=swept)
            return out
    return out


def inversion_fvgs(candles: list[dict], fvgs: list[dict], max_age: int = 15) -> list[dict]:
    """IFVG — a FVG whose zone was decisively CLOSED THROUGH flips sides:
      bullish FVG closed BELOW its low  -> bearish IFVG (supply),
      bearish FVG closed ABOVE its high -> bullish IFVG (demand).
    Only recent inversions (within `max_age` bars) are live."""
    out = []
    n = len(candles)
    for f in fvgs or []:
        idx3 = int(f.get("index") or 0)
        for j in range(idx3 + 1, n):
            c = candles[j]
            if (n - 1 - j) > max_age:
                break
            if f["kind"] == "bullish" and float(c["close"]) < float(f["lo"]):
                out.append({"kind": "bearish_ifvg", "lo": float(f["lo"]),
                            "hi": float(f["hi"]), "index": idx3, "inv_index": j})
                break
            if f["kind"] == "bearish" and float(c["close"]) > float(f["hi"]):
                out.append({"kind": "bullish_ifvg", "lo": float(f["lo"]),
                            "hi": float(f["hi"]), "index": idx3, "inv_index": j})
                break
    return out


def rejection_blocks(candles: list[dict], atr_v: float, lookback: int = 10,
                     limit: int = 2) -> list[dict]:
    """Rejection (wick) blocks: a candle whose wick (>=55% of its range and
    >=0.5 ATR) swept the previous candle's extreme and closed back beyond it.
    The wick band is the zone: supply [body_top, high], demand [low, body_bot]."""
    out = []
    n = len(candles)
    for i in range(max(1, n - lookback), n):
        c, p = candles[i], candles[i - 1]
        rng = float(c["high"]) - float(c["low"])
        if rng <= 0:
            continue
        up_w = float(c["high"]) - max(float(c["open"]), float(c["close"]))
        lo_w = min(float(c["open"]), float(c["close"])) - float(c["low"])
        if up_w >= 0.55 * rng and up_w >= 0.5 * atr_v and \
                float(c["high"]) > float(p["high"]) and float(c["close"]) < float(p["high"]):
            out.append({"kind": "bearish_rejection", "lo": max(float(c["open"]), float(c["close"])),
                        "hi": float(c["high"]), "index": i})
        elif lo_w >= 0.55 * rng and lo_w >= 0.5 * atr_v and \
                float(c["low"]) < float(p["low"]) and float(c["close"]) > float(p["low"]):
            out.append({"kind": "bullish_rejection", "lo": float(c["low"]),
                        "hi": min(float(c["open"]), float(c["close"])), "index": i})
        if len(out) >= limit:
            break
    return out


def breaker_verified(candles: list[dict], obs: list[dict], direction: str,
                     atr_v: float, tol_mult: float = 0.3) -> tuple[bool, dict | None]:
    """Breaker block WITH VERIFIED RETEST (fixes the audit gap #6):
      1) violation: an opposite-side OB was closed through (close beyond its
         far edge) AFTER its formation;
      2) retest: price RETURNED into/toward the block band afterwards and held
         beyond the near edge (no close back through it).
    Returns (verified, block_dict|None)."""
    tol = max(tol_mult * atr_v, 1e-12)
    n = len(candles)
    opposite = "bearish" if direction == "BUY" else "bullish"
    for ob in obs or []:
        if ob.get("kind") != opposite:
            continue
        base_idx = int(ob.get("index") or 0)
        if direction == "BUY":
            viol_idx = None
            for j in range(base_idx + 1, n):
                if float(candles[j]["close"]) > float(ob["hi"]):
                    viol_idx = j
                    break
            if viol_idx is None:
                continue
            for k in range(viol_idx, n):
                if float(candles[k]["low"]) <= float(ob["hi"]) + tol:
                    return True, ob
        else:
            viol_idx = None
            for j in range(base_idx + 1, n):
                if float(candles[j]["close"]) < float(ob["lo"]):
                    viol_idx = j
                    break
            if viol_idx is None:
                continue
            for k in range(viol_idx, n):
                if float(candles[k]["high"]) >= float(ob["lo"]) - tol:
                    return True, ob
    return False, None


def dealing_range(candles: list[dict], atr_v: float) -> dict:
    """The school's dealing range: the last two EXTERNAL swing highs/lows.
    valid only when both exist and hi > lo; pos drives Premium/Discount."""
    from fysb.engines.analysis import swings
    highs, lows = swings(candles, 3)
    if len(highs) < 1 or len(lows) < 1:
        return {"valid": False, "zone": "unknown", "pos": 0.5}
    hi = max(float(h["price"]) for h in highs[-2:])
    lo = min(float(l["price"]) for l in lows[-2:])
    close = float(candles[-1]["close"])
    if hi <= lo:
        return {"valid": False, "zone": "unknown", "pos": 0.5}
    pos = (close - lo) / (hi - lo)
    zone = "premium" if pos > 0.55 else ("discount" if pos < 0.45 else "equilibrium")
    return {"valid": True, "high": hi, "low": lo, "pos": pos, "zone": zone,
            "width_atr": round((hi - lo) / atr_v, 3) if atr_v > 0 else 0.0}


def daily_weekly_bias(bias_candles: list[dict]) -> dict:
    """HTF bias for the ICT daily/weekly protocol — computed ONLY from the
    confirmed series the caller supplies (zero lookahead: no future bars exist
    in the input by contract). Combines structure trend with an EMA50 slope."""
    from fysb.engines.analysis import structure_labels
    struct = structure_labels(bias_candles or [])
    closes = [float(c["close"]) for c in (bias_candles or [])]
    slope = ""
    if len(closes) >= 20:
        from fysb.engines.analysis import ema
        e_now = ema(closes, 50)
        e_prev = ema(closes[:-6], 50)
        if e_now > e_prev:
            slope = "up"
        elif e_now < e_prev:
            slope = "down"
    return {"trend": str(struct.get("trend") or "range"), "ema50_slope": slope}
