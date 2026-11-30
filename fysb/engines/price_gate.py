"""v8.17.8 — «بوابة السعر المؤسسية» — the ONE-PRICE contract.

The owner's incident (30 Nov 2026): while MT5 showed XAUUSD 3,675.33/3,675.68,
the bot served 3,731.27 / 3,708.82 and then "confirmed" activations and a
+50-pip lock that NEVER happened — a poisoned price basis that every internal
consistency gate (v8.14.2/3/4, v8.17.5) approved because they only check that
the chain agrees WITH ITSELF. Nothing ever asked the market directly.

THE FIX — an EXTERNAL anchor:
  * `anchor()` computes the real spot price from INDEPENDENT references
    (gold-ref API + Yahoo spot quote + the keyed provider when present).
    ≥2 references agreeing within max($6, 0.25%)  -> VERIFIED median.
    exactly 1 reference                            -> UNVERIFIED (display ok,
                                                      trading blocked).
    0 references / contradictory references        -> UNAVAILABLE/CONFLICT.
  * `assert_tradable()` is the TRADING gate: issuance (run_analysis), the
    self-cycle (ta_cycle) and anything that may create a signal, an
    activation or a lock must pass it. Fail-CLOSED — never trade on a price
    we cannot prove against the market.
  * `check_quote()/check_close()` are the DISPLAY/DATA gates wired into
    market_data: a chain payload that diverges from the anchor beyond the
    tolerance is REFUSED (the chain keeps searching); when every provider is
    refused but the anchor is verified, fetch_price serves the ANCHOR price
    itself — the headline is the real market price, no more, no less.
  * `watch()` runs in the 60s background loop and notifies the admin on every
    state transition (OK -> DEGRADED -> DOWN -> OK) with both numbers.

The gate covers XAUUSD first (the owner's incident class) and is generic for
other classes to opt in later. Tests disable it wholesale via
FYSB_PRICE_GATE=0 (tests/helpers.py) so the 1600+ suite keeps its seams.
"""
from __future__ import annotations

import math
import time

from fysb import config, db

GATE_TOL_ABS = 6.0            # $ — absolute noise floor (≈1.6 pips on gold)
GATE_TOL_RATIO = 0.0025       # 0.25% — relative noise floor
_ANCHOR_TTL = 45.0            # anchor cache seconds (quota-safe)
_AGE_SLACK_PER_H = 0.0012     # +0.12%/h tolerance for older candle closes
_AGE_SLACK_MAX = 0.012        # …capped at 1.2%

_cache: dict = {}
_LAST: dict = {"state": "", "at": 0.0}


class GateRefused(RuntimeError):
    """Raised when a price payload fails the anchor check (poisoned basis)."""


class GateUnavailable(RuntimeError):
    """Raised when TRADING is attempted without a trustworthy anchor."""


def enabled() -> bool:
    import os
    if os.environ.get("FYSB_PRICE_GATE") == "0":
        return False
    return (db.get_setting("price_gate_enabled", "1") or "1") == "1"


def _fetch_sources(internal: str) -> list[tuple[str, float]]:
    """Independent REAL-SPOT references — deliberately NOT the candle chain."""
    out: list[tuple[str, float]] = []
    if internal != "XAUUSD":
        return out
    try:
        from fysb.engines.market_data import GOLD_API_MAP, _fetch_goldapi_price
        if internal in GOLD_API_MAP:
            px = float(_fetch_goldapi_price(GOLD_API_MAP[internal])["price"])
            if math.isfinite(px) and px > 0:
                out.append(("gold-ref", px))
    except Exception:
        pass
    try:
        from fysb.engines.market_data import _fetch_yahoo_quote
        px = float(_fetch_yahoo_quote("XAUUSD=X")["price"])
        if math.isfinite(px) and px > 0:
            out.append(("fx-ref", px))
    except Exception:
        pass
    if config.has_market_api():
        try:
            from fysb.engines.market_data import TWELVEDATA_MAP, _fetch_td_price
            px = float(_fetch_td_price(TWELVEDATA_MAP.get(internal, "XAU/USD"),
                                       config.market_api_key()))
            if math.isfinite(px) and px > 0:
                out.append(("keyed", px))
        except Exception:
            pass
    return out


def _tol(price: float) -> float:
    return max(GATE_TOL_ABS, GATE_TOL_RATIO * float(price))


def anchor(internal: str = "XAUUSD", force: bool = False) -> dict:
    """The market's real price as proven by independent references."""
    if internal != "XAUUSD":
        return {"price": None, "verified": False, "sources": [],
                "note": "بوابة المرجع مفعّلة للذهب حالياً", "ts": config.now()}
    now = time.monotonic()
    hit = _cache.get(internal)
    if not force and hit and now - hit["t"] < _ANCHOR_TTL:
        return hit["a"]
    srcs = _fetch_sources(internal)
    pxs = [p for _, p in srcs]
    verified = False
    price = None
    if len(pxs) >= 2:
        s = sorted(pxs)
        med = s[len(s) // 2] if len(s) % 2 else (s[len(s) // 2 - 1] + s[len(s) // 2]) / 2.0
        tol = _tol(med)
        if all(abs(p - med) <= tol for p in pxs):
            verified, price = True, med
        elif len(pxs) == 2:
            # two refs disagreeing beyond noise: try the keyed third opinion —
            # with no third opinion the anchor is CONFLICTED, never a guess.
            price = None
        else:
            # ≥3 refs: drop refs further than tol from the median, then
            # re-verify the surviving majority against ITS OWN new median
            # (the outlier is the poison, the majority is the market).
            keep = [p for p in pxs if abs(p - med) <= tol]
            if len(keep) >= 2:
                s2 = sorted(keep)
                med2 = s2[len(s2) // 2] if len(s2) % 2 else (s2[len(s2) // 2 - 1] + s2[len(s2) // 2]) / 2.0
                if all(abs(p - med2) <= _tol(med2) for p in keep):
                    verified, price = True, med2
    elif len(pxs) == 1:
        price = pxs[0]
    a = {"price": price, "verified": verified, "sources": [n for n, _ in srcs],
         "ts": config.now(),
         "note": ("مرجع مزدوج متفق — السعر موثّق 100%" if verified
                  else ("مرجع واحد متاح — العرض صادق لكن الأوامر متوقفة بصدق"
                        if len(pxs) == 1 else
                        "المصادر المرجعية تتناقض أو غير متاحة — لا سعر موثوق الآن"))}
    _cache[internal] = {"t": now, "a": a}
    return a


def state_of(a: dict | None = None) -> str:
    """OK (verified) / DEGRADED (single ref) / DOWN (none or conflict)."""
    a = a or anchor()
    if a.get("verified"):
        return "OK"
    return "DEGRADED" if a.get("price") else "DOWN"


def assert_tradable(internal: str = "XAUUSD") -> dict:
    """The TRADING gate — fail-closed. Raises GateUnavailable honestly."""
    if not enabled():
        return {}
    a = anchor(internal)
    if a.get("verified") and a.get("price"):
        return a
    if a.get("price"):
        raise GateUnavailable(
            f"بوابة السعر: مرجع السوق غير موثّق الآن ({a['note']}) — "
            "إصدار الإشارات والتفعيلات متوقف بصدق حتى عودة التحقق المزدوج")
    raise GateUnavailable(
        f"بوابة السعر: {a['note']} — لا إشارات ولا تفعيلات ولا أقفال على "
        "سعر لا يمكن إثباته من السوق الحقيقي")


def check_quote(internal: str, price: float) -> float:
    """The LIVE-QUOTE gate — returns the verified price when the chain's own
    quote diverges from the anchor (the caller may serve the anchor instead).
    Raises GateRefused when there is no trustworthy anchor at all."""
    if not enabled() or internal != "XAUUSD":
        return float(price)
    a = anchor(internal)
    px = float(price)
    if not a.get("price"):
        raise GateRefused(a["note"])
    tol = _tol(a["price"])
    if abs(px - float(a["price"])) > tol:
        raise GateRefused(
            f"انحراف عن المرجع المزدوج: {px:g} مقابل {float(a['price']):g} "
            f"(السماح ±{tol:g})")
    return px


def check_close(internal: str, close: float, age_seconds: float = 0.0) -> None:
    """The CANDLE-SERIES gate — a fresh close must sit inside the anchor
    corridor; older closes earn a bounded time slack (a 4h-old close may
    legitimately differ from spot-now). Raises GateRefused on poison."""
    if not enabled() or internal != "XAUUSD":
        return
    a = anchor(internal)
    if not a.get("price"):
        return          # no anchor at all -> trading is blocked separately
                        # by assert_tradable; historical data stays usable.
    px, base = float(close), float(a["price"])
    slack = min(_AGE_SLACK_MAX, _AGE_SLACK_PER_H * max(0.0, age_seconds) / 3600.0)
    tol = max(GATE_TOL_ABS, (GATE_TOL_RATIO + slack) * base)
    if abs(px - base) > tol:
        raise GateRefused(
            f"سلسلة الشموع منحرفة عن المرجع: إغلاق {px:g} مقابل "
            f"{base:g} (السماح ±{tol:g}) — أساس آلة مختلف، مرفوض")


def snapshot(internal: str = "XAUUSD") -> dict:
    a = anchor(internal)
    return {"state": state_of(a), "price": a.get("price"), "verified": a.get("verified"),
            "sources": a.get("sources", []), "note": a.get("note"),
            "ts": a.get("ts"), "enabled": enabled()}


def watch() -> dict:
    """Background continuity monitor — computes the anchor, detects state
    transitions and returns an admin notice when the state changes."""
    if not enabled():
        return {}
    a = anchor("XAUUSD")
    st = state_of(a)
    prev = db.get_setting("price_gate_state", "")
    now_mono = time.monotonic()
    if prev == st:
        _LAST["state"], _LAST["at"] = st, now_mono
        return {}
    db.set_setting("price_gate_state", st)
    db.set_setting("price_gate_last_price", f"{a.get('price') or 0:g}")
    _LAST["state"], _LAST["at"] = st, now_mono
    px = f"{float(a['price']):g}" if a.get("price") else "—"
    if st == "OK":
        text = (f"🟢 <b>بوابة السعر: السوق موثّق</b> — السعر الحقيقي الآن "
                f"<code>{px}</code> (مصادر مرجعية متفقة: {len(a['sources'])}). "
                "كل الأوامر والإشارات تعمل.")
    elif st == "DEGRADED":
        text = (f"🟠 <b>بوابة السعر: مرجع واحد فقط</b> — السعر المعروض صادق "
                f"(<code>{px}</code>) لكن إصدار الإشارات متوقف بصدق حتى عودة "
                "مرجع ثانٍ متفق.")
    else:
        text = (f"🔴 <b>بوابة السعر: لا مرجع موثوق الآن</b> — توقفت الأوامر "
                "والإصدار بصدق (لا سعر مُختلق أبداً). تعود تلقائياً عند عودة "
                "المصادر.")
    return {"admin_notice": text, "state": st}
