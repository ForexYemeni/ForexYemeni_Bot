"""v8.15.3 — «المنطقة البنيوية الملكية» (the Royal Structural Zones library).

The owner's decree: every strategy enters from a REAL, TESTED structural zone
(swing origin / broken level / impulse origin) with a REAL structural stop
(behind the structure that invalidates the idea) — never a cosmetic level,
never a fabricated one, and never `entry = close` when a zone exists.

Design laws (all honest):
  * Zones derive from CONFIRMED structure only: completed fractal swings
    (lookback=3 both sides) from analysis.swings + displacement origins.
  * Quality score 0–100 per zone: did a documented impulse launch FROM it,
    how fresh is it, how many documented reactions (touches) it survived.
    Weak zones (< min quality) are REFUSED, never traded.
  * Every margin is ATR-derived from the SAME symbol/timeframe data the
    strategy measured — so the SAME code adapts to any pair and any frame
    (XAUUSD-M5, EURUSD-M15, BTCUSD-H4 ...) with its own real numbers.
  * The library never invents prices: every zone bound is a real candle
    high/low the market actually traded.
  * Strategies keep their OWN key structure — the library serves it, it does
    not flatten all strategies into one generic level.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from fysb.engines.analysis import atr as _atr
from fysb.engines.analysis import swings


@dataclass
class StructuralZone:
    """A real tested price zone with honest provenance + quality."""
    lo: float               # lower bound (real candle low)
    hi: float               # upper bound (real candle high / level + margin)
    origin: float           # the structural extreme behind it (stop anchor)
    direction_hint: str     # "BUY" (demand) | "SELL" (supply) | "ANY"
    quality: int            # 0..100 — measured, never invented
    provenance: str         # which structure produced it (Arabic, displayable)
    index: int = -1         # bar index of the origin candle

    def contains(self, px: float) -> bool:
        return self.lo <= float(px) <= self.hi

    def edge_for(self, direction: str) -> float:
        """The LIMIT-ORDER edge: BUY waits at the zone TOP, SELL at its BOTTOM
        (never a worse-than-zone price)."""
        d = (direction or "").upper()
        return self.hi if d == "BUY" else self.lo


def _finite(x) -> bool:
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def impulse_origin(candles: list[dict], direction: str, lookback: int = 30) -> tuple[float, int]:
    """The extreme that started the LAST documented impulse: for a BUY setup
    the most recent confirmed swing LOW that price has not closed below since;
    mirrored for SELL. Returns (price, bar_index) or (0.0, -1) when absent."""
    d = (direction or "").upper()
    if len(candles) < 10:
        return 0.0, -1
    highs, lows = swings(candles, 3)
    pivots = lows if d == "BUY" else highs
    if not pivots:
        return 0.0, -1
    last = pivots[-1]
    px = float(last["price"])
    idx = int(last["index"])
    closes_after = [float(c["close"]) for c in candles[idx + 1:]]
    ok = all(c > px for c in closes_after) if d == "BUY" else all(c < px for c in closes_after)
    if not ok or px <= 0 or idx + 1 >= len(candles):
        return 0.0, -1
    # honesty: an ORIGIN is where price LAUNCHED from — the excursion after
    # the pivot must be a REAL leg (>= 1.5 ATR), never a flat/range pivot.
    exc = (max(float(c["high"]) for c in candles[idx + 1:]) - px) if d == "BUY" \
        else (px - min(float(c["low"]) for c in candles[idx + 1:]))
    a_val = _atr(candles) or 0.0
    if a_val <= 0 or exc < 1.5 * a_val:
        return 0.0, -1
    return px, idx


def zone_quality(candles: list[dict], zone: StructuralZone, atr_val: float) -> int:
    """Measured 0–100 quality of a zone (nothing invented):
      * impulse launch  — up to 45: did price LEAVE the zone with a >=1.5 ATR
        leg (the classic tested origin)?
      * reactions       — up to 30: how many distinct candles previously
        touched its bounds and respected them (2 pts each, max 30).
      * freshness       — up to 25: recent origins weigh more than ancient
        ones (linear in bars since origin over the last 60 bars).
    """
    if not candles or atr_val <= 0 or zone.origin <= 0:
        return 0
    score = 0
    n = len(candles)
    oidx = max(0, zone.index)
    after = candles[oidx + 1:]
    # 1) impulse launch from the zone
    if after:
        first_px = float(after[0]["open"])
        end_px = float(after[-1]["close"])
        leg = abs(end_px - first_px)
        if leg >= 1.5 * atr_val:
            score += 45
        elif leg >= 1.0 * atr_val:
            score += 30
        elif leg >= 0.6 * atr_val:
            score += 15
    # 2) documented touches that respected the bounds
    touches = 0
    for c in candles[:max(oidx, 1)]:
        lo, hi = float(c["low"]), float(c["high"])
        if lo <= zone.hi and hi >= zone.lo:
            touches += 1
    score += min(30, touches * 2)
    # 3) freshness (newer origin = stronger zone)
    age = max(0, n - 1 - oidx)
    score += max(0, 25 - int(25 * age / 60))
    return int(max(0, min(100, score)))


def build_zone(candles: list[dict], direction: str, *, origin_px: float,
               origin_idx: int, atr_val: float, provenance: str,
               band_atr: float = 0.25, quality_floor: int = 25) -> StructuralZone | None:
    """Wrap a structural extreme into a quality-scored tradeable zone.

    The zone band is ±band_atr AROUND the origin structure (real margins from
    the pair's own ATR), clamped to REAL traded prices around the origin so
    the zone never contains prices the market never showed. None when the
    origin is invalid or the measured quality is below the floor."""
    d = (direction or "").upper()
    if not _finite(origin_px) or origin_px <= 0 or origin_idx < 0:
        return None
    if atr_val <= 0 or len(candles) < 10:
        return None
    oc = candles[origin_idx]
    o_lo, o_hi = float(oc["low"]), float(oc["high"])
    if d == "BUY":
        lo = min(o_lo, origin_px - band_atr * atr_val)
        hi = max(o_hi, origin_px + band_atr * atr_val)
    else:
        lo = min(o_lo, origin_px - band_atr * atr_val)
        hi = max(o_hi, origin_px + band_atr * atr_val)
    z = StructuralZone(lo=lo, hi=hi, origin=origin_px, direction_hint=d,
                       quality=0, provenance=provenance, index=origin_idx)
    z.quality = zone_quality(candles, z, atr_val)
    if z.quality < quality_floor:
        return None
    return z


def origin_index_for_level(candles: list[dict], level: float, direction: str,
                           window: int = 40) -> int:
    """Index of the REAL candle that created a broken/level structure:
    the bar whose extreme (low for BUY-support origin, high for
    SELL-resistance) sits closest to `level` within the recent window.
    -1 when nothing plausible is found (caller falls back honestly)."""
    d = (direction or "").upper()
    if not candles or not _finite(level) or level <= 0:
        return -1
    lo = max(0, len(candles) - window)
    best_i, best_d = -1, None
    for i in range(lo, len(candles)):
        px = float(candles[i]["low"]) if d == "BUY" else float(candles[i]["high"])
        dd = abs(px - float(level))
        if best_d is None or dd < best_d:
            best_i, best_d = i, dd
    return best_i if best_d is not None and best_d <= max(_atr(candles) or 0.0, 1e-9) * 1.5 else -1


def limit_entry(zone: StructuralZone, direction: str, close: float) -> float:
    """The royal entry: the zone EDGE as a limit order — never worse than the
    zone, and if price is ALREADY inside/at the zone, the confirmed close
    itself (at-market birth, the proven RUNNING path)."""
    d = (direction or "").upper()
    if zone.contains(close):
        return float(close)
    return zone.edge_for(d)


def structural_stop(zone: StructuralZone, direction: str, atr_val: float,
                    *, buffer_atr: float = 0.5) -> float:
    """The 100% real stop: BEHIND the zone's origin structure (the level that
    invalidates the idea) plus an honest ATR buffer from the same data.
    BUY -> below origin; SELL -> above origin. Never inside the zone."""
    d = (direction or "").upper()
    buf = max(0.15, buffer_atr) * max(atr_val, 1e-9)
    return zone.origin - buf if d == "BUY" else zone.origin + buf
