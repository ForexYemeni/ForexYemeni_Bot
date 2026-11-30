"""TRUE_LIVE_PRICE_ENGINE — v8.17.24 (the owner's engineering commission).

THE single reference for «what is the verified market price and how much
can it be trusted». It does NOT replace the proven machinery — it UNIFIES
it under one named contract with an explicit status taxonomy, exactly as
the commission requires:

    LIVE        — VERIFIED/CONSENSUS anchor: cross-layer consensus after
                  outlier trimming; fresh and provable.
    DELAYED     — GRACE: the last-verified anchor is carrying trading
                  within its trust window (stamped with its age).
    STALE       — STALE tier: display only, trading blocked.
    UNVERIFIED  — SINGLE: one live witness, chain agreement required for
                  tradability (assert_tradable).
    REJECTED    — a quote refused by check_quote/check_close (poisoned
                  basis) — logged where it happens, surfaced here.
    OFFLINE     — DOWN: no live evidence at all → NO VERIFIED PRICE →
                  signals stop (drip_data > signals, always).

INSTRUMENT honesty: everything this engine returns is SPOT-class evidence
(public real references + the keyed institutional feed). Venue tokens
(XAUT/PAXG/linear) may only AGREE — they never price (owner decree #9).
Bid/Ask are NOT available from the public gold references — the engine
says so instead of fabricating a spread; price_type is always «last».

Informational-only helper `cfd_approx_price` (venue derivative/token)
stays in market_data — it may NEVER enter this engine's verdicts.
"""
from __future__ import annotations

import time

TIER_TO_STATUS = {
    "VERIFIED": "LIVE",
    "CONSENSUS": "LIVE",
    "SINGLE": "UNVERIFIED",
    "GRACE": "DELAYED",
    "STALE": "STALE",
    "DOWN": "OFFLINE",
}

STATUS_WORDS = {
    "LIVE": "حي موثَّق",
    "DELAYED": "متأخر (ضمن مهلة الثقة)",
    "STALE": "قديم — للعرض فقط",
    "UNVERIFIED": "غير متحقق — يتطلب موافقة السلسلة",
    "REJECTED": "مرفوض (أساس مسموم)",
    "OFFLINE": "غير متاح — NO VERIFIED PRICE",
}


def status_of_tier(tier: str | None) -> str:
    """Map a price-gate tier to the engine's status taxonomy."""
    return TIER_TO_STATUS.get(str(tier or "").upper(), "OFFLINE")


def word_of(status: str | None) -> str:
    """Arabic display word for a status (cards/captions)."""
    return STATUS_WORDS.get(str(status or "").upper(), "غير معروف")


def verified_quote(symbol: str = "XAUUSD", force: bool = False) -> dict:
    """The engine's verdict for `symbol`: the verified spot price + full
    identification metadata. NEVER a venue derivative; NEVER a fabricated
    bid/ask; status follows the taxonomy above."""
    if str(symbol).upper().startswith("XAU"):
        internal = "XAUUSD"
    else:
        # non-gold classes keep their own chains; the engine reports the
        # chain-observed truth without a gold-style anchor taxonomy.
        internal = str(symbol).upper()

    if internal != "XAUUSD":
        from fysb.engines import market_data as _md
        try:
            q = _md.execution_quote(str(symbol))
        except Exception:
            q = {}
        px = float(q.get("price") or 0.0)
        ok = bool(q.get("ok")) and px > 0
        return {
            "symbol": str(symbol).upper(), "price": px if ok else None,
            "status": "LIVE" if ok else "UNVERIFIED",
            "instrument": "SPOT", "price_type": "last",
            "bid": None, "ask": None,
            "bid_ask_note": "Bid/Ask غير متوفرين من المراجع العامة — Last فقط",
            "observed_at": str(q.get("observed_at") or ""),
            "age_s": q.get("observation_age_seconds"),
            "source": str(q.get("provider") or q.get("source") or ""),
            "note": "" if ok else "لا اقتباس حي مؤهل الآن",
        }

    from fysb.engines import price_gate as _pgate
    a = _pgate.anchor(internal, force=force)
    tier = str(a.get("tier") or "")
    status = status_of_tier(tier)
    px = a.get("price")
    epoch = a.get("epoch")
    age_s = (time.time() - float(epoch)) if epoch else None
    return {
        "symbol": internal,
        "price": float(px) if px else None,
        "status": status,
        "word": word_of(status),
        "tier": tier,
        "instrument": "SPOT",
        "price_type": "last",
        "bid": None,
        "ask": None,
        "bid_ask_note": "Bid/Ask غير متوفرين من المراجع العامة — Last فقط",
        "observed_at": str(a.get("ts") or ""),
        "age_s": age_s,
        "source": "gate-anchor",
        "sources": list(a.get("sources") or []),
        "note": str(a.get("note") or ""),
    }


def tradable(symbol: str = "XAUUSD") -> dict:
    """The STRICT trading verdict (assert_tradable) — signals/entries only.
    The gate RAISES GateUnavailable on DOWN (NO VERIFIED PRICE → NO TRADE);
    the engine surfaces that as ok=False + the honest reason."""
    from fysb.engines import price_gate as _pgate
    try:
        res = _pgate.assert_tradable(symbol)
    except _pgate.GateUnavailable as e:
        return {"ok": False, "reason": str(e), "status": "OFFLINE"}
    ok = bool(res.get("ok", res.get("price") is not None))
    return {"ok": ok, "raw": res}
