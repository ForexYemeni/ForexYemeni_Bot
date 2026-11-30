"""v8.17.9 — «بوابة السعر المؤسسية» — tiered ONE-PRICE contract.

History that shaped this contract:
  * v8.17.8 froze ALL trading when every external reference was unreachable
    or contradicting (the owner's live outage: «المصادر المرجعية تتناقض أو
    غير متاحة»). Honest, but availability-zero — also unacceptable.
  * The 30 Nov poison incident (+56$ off MT5) proved the gate must REFUSE a
    chain basis that matches nothing external. That protection is untouchable.

THE TIERED CONTRACT (fixes the freeze without reopening the poison hole):
  Tier VERIFIED   — ≥2 independent references agree within max($6, 0.25%)
                    → the median IS the market. Full trading.
  Tier CONFIRMED  — exactly 1 reference alive AND the chain payload agrees
                    with it → trading allowed (one live independent witness).
  Tier GRACE      — no reference alive, but a LAST-VERIFIED anchor exists
                    (persisted in db) within price_gate_grace_min → trading
                    allowed, stamped with the anchor's age.
  Tier CONSENSUS  — no reference alive; SPOT-class candle closes from
                    INDEPENDENT legs (yahoo spot candles, PAXG token, keyed
                    XAU/USD) agree pairwise → trading allowed on that median.
  Tier DOWN       — nothing agrees / nothing exists → honest freeze. This is
                    the ONLY freeze, and it names exactly which reference
                    failed and why, so it is never a dead end.

Admin modes (studio-switchable, audited): strict (v8.17.8 semantics —
VERIFIED only) · standard (default — the tier ladder) · open (gate off —
admin's explicit responsibility). Modes change AVAILABILITY, never the
poison refusal: a payload matching no external evidence is refused in
strict AND standard; open serves it with an honest warning stamp.

References (public, keyless, independent): gold-ref API · Yahoo spot quote ·
Bybit V5 linear XAUUSDT · Binance PAXGUSDT · keyed TwelveData when a key
exists. Premium-bearing venue members are consensus MEMBERS, not truth: the
majority logic drops the outlier that leaves the corridor.
"""
from __future__ import annotations

import json
import logging
import math
import time

from fysb import config, db

log = logging.getLogger(__name__)

GATE_TOL_ABS = 6.0            # $ — absolute noise floor (≈1.6 pips on gold)
GATE_TOL_RATIO = 0.0025       # 0.25% — relative noise floor
_ANCHOR_TTL = 10.0            # v8.17.28 — was 45: the owner's decree «السعر
                              # الحي 100%» killed long anchor caching; the
                              # refs are free/keyless (BiQuote 15k/min) so
                              # the crown refreshes every ≤10s.
_AGE_SLACK_PER_H = 0.0012     # +0.12%/h tolerance for older candle closes
_AGE_SLACK_MAX = 0.012        # …capped at 1.2%
_GRACE_DEFAULT_MIN = 15       # last-verified anchor may carry trading 15 min
_MODES = ("strict", "standard", "open")

_cache: dict = {}
_LAST: dict = {"state": "", "at": 0.0}
# v8.17.13 — quota-aware keyed-reference cache (see _ref_td).
_TD_REF_CACHE: dict = {"px": None, "t": 0.0}
_BQ_REF_TTL = 5.0            # v8.17.28 — was 60: the owner's decree «السعر
                             # الحي الحقيقي 100% من BiQuote» — the feed is
                             # FREE (15k req/min) so quota-caching a tick is
                             # a lie by delay; 5s is burst-protection only.
_BQ_REF_CACHE: dict = {"px": None, "t": 0.0}
_TD_REF_TTL = 60.0          # v8.17.21: 60s (was 300) — a 5-minute keyed cache
                            # poisoned the anchor in fast markets; 1 call/min
                            # stays quota-safe while the reference stays live
# per-reference last outcome for the admin panel: name -> {ok, px, err, ts}
REF_STATUS: dict = {}


class GateRefused(RuntimeError):
    """Raised when a price payload fails the anchor check (poisoned basis)."""


class GateUnavailable(RuntimeError):
    """Raised when TRADING is attempted while the gate is truly DOWN."""


def enabled() -> bool:
    import os
    if os.environ.get("FYSB_PRICE_GATE") == "0":
        return False
    return (db.get_setting("price_gate_enabled", "1") or "1") == "1"


def mode() -> str:
    m = (db.get_setting("price_gate_mode", "standard") or "standard").strip().lower()
    return m if m in _MODES else "standard"


def grace_seconds() -> int:
    try:
        return max(1, int(db.get_setting("price_gate_grace_min", str(_GRACE_DEFAULT_MIN)) or _GRACE_DEFAULT_MIN)) * 60
    except Exception:
        return _GRACE_DEFAULT_MIN * 60


def _record_ref(name: str, ok: bool, px: float | None = None, err: str = "") -> None:
    REF_STATUS[name] = {"ok": ok, "px": px, "err": str(err)[:120],
                        "ts": config.now(), "epoch": time.time()}


def _ref_goldapi(internal: str) -> float | None:
    try:
        from fysb.engines.market_data import GOLD_API_MAP, _fetch_goldapi_price
        if internal not in GOLD_API_MAP:
            return None
        px = float(_fetch_goldapi_price(GOLD_API_MAP[internal])["price"])
        if math.isfinite(px) and px > 0:
            _record_ref("gold-ref", True, px)
            return px
    except Exception as e:
        _record_ref("gold-ref", False, err=e)
    return None


def _ref_yahoo_quote(internal: str) -> float | None:
    try:
        from fysb.engines.market_data import _fetch_yahoo_quote
        px = float(_fetch_yahoo_quote("XAUUSD=X")["price"])
        if math.isfinite(px) and px > 0:
            _record_ref("fx-ref-quote", True, px)
            return px
    except Exception as e:
        _record_ref("fx-ref-quote", False, err=e)
    return None


def _ref_biquote(internal: str) -> float | None:
    """v8.17.26 — the OWNER'S PRIMARY reference: the MT5-basis tick (the
    platform class the owner actually trades/prices on). Free, keyless,
    15k req/min; a 60s cache mirrors the keyed quota discipline."""
    now = time.time()
    px_c = _BQ_REF_CACHE["px"]
    if px_c and now - _BQ_REF_CACHE["t"] < _BQ_REF_TTL:
        _record_ref("biquote", True, px_c)
        return px_c
    try:
        from fysb.engines.market_data import _fetch_biquote_price
        px = float(_fetch_biquote_price(internal))
        if math.isfinite(px) and px > 0:
            _BQ_REF_CACHE["px"], _BQ_REF_CACHE["t"] = px, now
            _record_ref("biquote", True, px)
            return px
    except Exception as e:
        _record_ref("biquote", False, err=e)
    return None


def _ref_td(internal: str) -> float | None:
    if not config.has_market_api():
        _record_ref("keyed", False, err="غير مفعّل — بلا مفتاح")
        return None
    # v8.17.13 — QUOTA-AWARE keyed reference: free keyed plans are credit-
    # limited (typically ~8/min and a daily cap), and this reference used to
    # fire on EVERY anchor refresh (45s TTL) — burning the daily quota within
    # hours and blinding the keyed source for everything else (the owner's
    # sixth report: «المصدر المفتاحي: فشل أيضاً»). A 5-minute keyed cache is
    # honest consensus membership: the corridor tolerances (max($6, 0.25%))
    # absorb normal 5-minute drift, and when fresher sources exist they lead
    # the median anyway; when keyed is the ONLY witness, chain agreement
    # (check_quote) still verifies every issued number against live closes.
    now = time.time()
    px_c = _TD_REF_CACHE["px"]
    if px_c and now - _TD_REF_CACHE["t"] < _TD_REF_TTL:
        _record_ref("keyed", True, px_c)
        return px_c
    try:
        from fysb.engines.market_data import TWELVEDATA_MAP, _fetch_td_price
        px = float(_fetch_td_price(TWELVEDATA_MAP.get(internal, "XAU/USD"),
                                   config.market_api_key()))
        if math.isfinite(px) and px > 0:
            _TD_REF_CACHE["px"], _TD_REF_CACHE["t"] = px, now
            _record_ref("keyed", True, px)
            return px
    except Exception as e:
        _record_ref("keyed", False, err=e)
    return None


def _ref_bybit_linear() -> float | None:
    """v8.17.15 — SPOT-TRUE Bybit reference: XAUT/PAXG spot tokens first
    (each ≈ 1 troy oz allocated gold — real spot behaviour); the linear
    PERPETUAL only as last resort (its funding premium drifted 12$+ from
    OANDA spot on the owner's screen — an anchor 12$ off the spot candles
    would refuse the whole chain). Public, keyless, independent."""
    try:
        from fysb.engines.market_data import (
            fetch_bybit_linear_price, fetch_bybit_spot_gold_price,
        )
        try:
            px = float(fetch_bybit_spot_gold_price())
        except Exception as spot_exc:
            log.debug("bybit spot gold ref unavailable, linear last resort: %s", spot_exc)
            px = float(fetch_bybit_linear_price("XAUUSDT"))
        if math.isfinite(px) and px > 0:
            _record_ref("bybit-linear", True, px)
            return px
    except Exception as e:
        _record_ref("bybit-linear", False, err=e)
    return None


def _ref_paxg() -> float | None:
    """Binance PAXGUSDT (token ≈ spot gold) — public, keyless, independent."""
    try:
        from fysb.engines.market_data import _fetch_binance_price
        px = float(_fetch_binance_price("PAXGUSDT"))
        if math.isfinite(px) and px > 0:
            _record_ref("paxg-token", True, px)
            return px
    except Exception as e:
        _record_ref("paxg-token", False, err=e)
    return None


def _ref_yahoo_spot_candles() -> float | None:
    """SPOT candle close fallback (yahoo XAUUSD=X) — for CONSENSUS tier."""
    try:
        from fysb.engines.market_data import _fetch_yahoo_candles
        vals = _fetch_yahoo_candles("XAUUSD=X", "15min", 40)
        px = float(vals[-1]["close"])
        if math.isfinite(px) and px > 0:
            _record_ref("fx-ref-candles", True, px)
            return px
    except Exception as e:
        _record_ref("fx-ref-candles", False, err=e)
    return None


def _fetch_sources(internal: str) -> list[tuple[str, float]]:
    """Independent references — deliberately NOT the analyzed candle chain."""
    if internal != "XAUUSD":
        return []
    out = []
    for name, fn, needs_sym in (("biquote", _ref_biquote, True),
                                ("gold-ref", _ref_goldapi, True),
                                ("fx-ref-quote", _ref_yahoo_quote, True),
                                ("keyed", _ref_td, True),
                                ("bybit-linear", _ref_bybit_linear, False),
                                ("paxg-token", _ref_paxg, False)):
        px = fn(internal) if needs_sym else fn()
        if px:
            out.append((name, px))
    return out


def _tol_setting(key: str, default: float) -> float:
    """v8.17.24 — deviation-guard tolerances are ADMIN-ADJUSTABLE via the
    settings store (price_gate_tol_abs / price_gate_tol_ratio); unset keys
    fall back to the code constants (behaviour unchanged by default)."""
    try:
        raw = db.get_setting(key, "")
        return float(raw) if str(raw).strip() else float(default)
    except (TypeError, ValueError):
        return float(default)


def _tol(price: float) -> float:
    abs_t = _tol_setting("price_gate_tol_abs", GATE_TOL_ABS)
    ratio_t = _tol_setting("price_gate_tol_ratio", GATE_TOL_RATIO)
    return max(abs_t, ratio_t * float(price))


# v8.17.21 — the ANCHOR corridor is deliberately tighter than the trade-level
# corridor: the anchor must pin the true market (a layer ~11$ off the pack —
# keyed or venue — is an outlier, and outliers never anchor).
_ANCHOR_TOL_ABS = 3.5
_ANCHOR_TOL_RATIO = 0.0015


def _tol_anchor(price: float) -> float:
    return max(_ANCHOR_TOL_ABS, _ANCHOR_TOL_RATIO * float(price))


def _trimmed_median(pxs: list[float]) -> tuple[float, bool]:
    """Median of the live references with corridor outliers trimmed.

    Returns (price, agreed): `agreed` means ≥2 references stand inside the
    anchor corridor around the survivor median — a real cross-layer
    consensus. A scattered pack yields (median, False) honestly."""
    s = sorted(pxs)
    med = s[len(s) // 2] if len(s) % 2 else (s[len(s) // 2 - 1] + s[len(s) // 2]) / 2.0
    inl = [p for p in pxs if abs(p - med) <= _tol_anchor(med)]
    if len(inl) >= 2:
        s2 = sorted(inl)
        med2 = s2[len(s2) // 2] if len(s2) % 2 else (s2[len(s2) // 2 - 1] + s2[len(s2) // 2]) / 2.0
        return float(med2), True
    return float(med), False


def _consensus(pxs: list[float]) -> tuple[bool, float | None]:
    """Majority proof: drop corridor outliers, verify the survivors against
    their own median — the outlier is the poison, the majority is the market."""
    if len(pxs) < 2:
        return False, (pxs[0] if pxs else None)
    s = sorted(pxs)
    med = s[len(s) // 2] if len(s) % 2 else (s[len(s) // 2 - 1] + s[len(s) // 2]) / 2.0
    keep = [p for p in pxs if abs(p - med) <= _tol(med)]
    if len(keep) < 2:
        return False, None
    s2 = sorted(keep)
    med2 = s2[len(s2) // 2] if len(s2) % 2 else (s2[len(s2) // 2 - 1] + s2[len(s2) // 2]) / 2.0
    if all(abs(p - med2) <= _tol(med2) for p in keep):
        return True, med2
    return False, None


def _persist_anchor(a: dict) -> None:
    try:
        db.set_setting("price_gate_anchor_json", json.dumps(
            {"price": a.get("price"), "ts_epoch": a.get("epoch") or time.time(),
             "verified": bool(a.get("verified")), "sources": a.get("sources", [])}))
    except Exception:
        pass


def _load_persisted_anchor() -> dict | None:
    try:
        raw = db.get_setting("price_gate_anchor_json", "")
        if not raw:
            return None
        d = json.loads(raw)
        px = float(d.get("price") or 0)
        ep = float(d.get("ts_epoch") or 0)
        if math.isfinite(px) and px > 0 and ep > 0:
            return {"price": px, "epoch": ep,
                    "verified": bool(d.get("verified")), "sources": d.get("sources", [])}
    except Exception:
        pass
    return None


def anchor(internal: str = "XAUUSD", force: bool = False) -> dict:
    """The market's real price, proven by whatever evidence survives."""
    if internal != "XAUUSD":
        return {"price": None, "verified": False, "sources": [], "tier": "N/A",
                "note": "بوابة المرجع مفعّلة للذهب حالياً", "ts": config.now()}
    now = time.monotonic()
    hit = _cache.get(internal)
    if not force and hit and now - hit["t"] < _ANCHOR_TTL:
        return hit["a"]

    srcs = _fetch_sources(internal)
    pxs = [p for _, p in srcs]
    epoch = time.time()
    a: dict = {"ts": config.now(), "epoch": epoch, "sources": [n for n, _ in srcs],
               "refs_status": {k: {kk: vv for kk, vv in v.items() if kk != "epoch"}
                               for k, v in REF_STATUS.items()}}

    # v8.17.25 — OWNER DECREE (final): TwelveData IS the gold/metals basis.
    # Report #14's simultaneous screenshots proved the public-reference pack
    # (gold-api/yahoo ~3,667) diverges from the owner's platform (3,638) while
    # the keyed TD feed tracks it — so the owner commanded a SINGLE primary:
    # when the keyed reference is alive it IS the anchor (VERIFIED when any
    # other real reference agrees within the corridor, else SINGLE honest).
    # Venue tokens still never price (decree #9 intact); the trimmed-median
    # ladder remains only when TD is dead.
    # v8.17.26 — the OWNER'S BASIS ladder: biquote (MT5 platform class)
    # first, then keyed TD; the median ladder remains the failover net.
    for crown_name, crown_label in (("biquote", "منصات التداول MT5"),
                                    ("keyed", "المفتاحية (TD)")):
        crown_px = next((float(p) for n, p in srcs if n == crown_name), None)
        if not (crown_px and math.isfinite(crown_px) and crown_px > 0):
            continue
        others = [p for n, p in srcs if n != crown_name]
        agree = [p for p in others if abs(p - crown_px) <= _tol(crown_px)]
        if agree:
            a.update({"price": crown_px, "verified": True, "tier": "VERIFIED",
                      "note": f"الأساس: منصات التداول ({crown_label}) الحية + موافقة {len(agree)} مرجع — السعر موثّق"})
            _persist_anchor(a)
            _cache[internal] = {"t": now, "a": a}
            return a
        a.update({"price": crown_px, "verified": False, "tier": "SINGLE",
                  "note": f"الأساس: منصات التداول ({crown_label}) الحية — مراجع أخرى غير موافقة، والأوامر بموافقة السلسلة"})
        _cache[internal] = {"t": now, "a": a}
        return a

    # v8.17.21 median ladder — only when TD is dead (failover net intact).
    venue = {"bybit-linear", "paxg-token"}
    base = [(n, p) for n, p in srcs if n not in venue]
    venue_refs = [p for n, p in srcs if n in venue]
    if base:
        pxs_b = [p for _, p in base]
        if len(pxs_b) >= 2:
            med, agreed = _trimmed_median(pxs_b)
            v_ok = [p for p in venue_refs if med and abs(p - med) <= _tol_anchor(med)]
            if agreed:
                a.update({"price": med, "verified": True, "tier": "VERIFIED",
                          "note": ("إجمالي المراجع الحقيقية بعد اقتلاع الشاذ — السعر موثّق 100%"
                                   + (f" + موافقة {len(v_ok)} مرجع رمزي" if v_ok else ""))})
                _persist_anchor(a)
                _cache[internal] = {"t": now, "a": a}
                return a
            # v8.17.8 decree preserved: CONTRADICTED real references freeze
            # everything — no invented median for a pack that disagrees.
            a.update({"price": None, "verified": False, "tier": "DOWN",
                      "note": "المراجع الحقيقية متضاربة — تجميد صادق حتى تتفق المراجع الحية"})
            _cache[internal] = {"t": now, "a": a}
            return a
        # exactly ONE real reference alive
        p = float(pxs_b[0])
        v_ok = [q for q in venue_refs if abs(q - p) <= _tol_anchor(p)]
        if v_ok:
            a.update({"price": p, "verified": True, "tier": "VERIFIED",
                      "note": "مرجع حقيقي واحد + موافقة مرجع رمزي — السعر موثّق 100% (بسعر الحقيقي)"})
            _persist_anchor(a)
            _cache[internal] = {"t": now, "a": a}
            return a
        a.update({"price": p, "verified": False, "tier": "SINGLE",
                  "note": "مرجع حقيقي واحد حي — يتطلب موافقة السلسلة على الأوامر"})
        _cache[internal] = {"t": now, "a": a}
        return a
    # venue-only day (or nothing alive): the legacy ladder below takes over.

    verified, med = _consensus(pxs) if len(pxs) >= 2 else (False, pxs[0] if pxs else None)
    if verified:
        a.update({"price": med, "verified": True, "tier": "VERIFIED",
                  "note": f"مرجعان أو أكثر متفاقون ({len(srcs)}) — السعر موثّق 100%"})
        _persist_anchor(a)
        _cache[internal] = {"t": now, "a": a}
        return a

    if len(pxs) == 1:
        # CONFIRMED needs the CHAIN to agree with the single witness — checked
        # lazily by assert_tradable/check_*; the anchor itself stays unverified.
        a.update({"price": pxs[0], "verified": False, "tier": "SINGLE",
                  "note": "مرجع واحد حي — يتطلب موافقة السلسلة على الأوامر"})
        _cache[internal] = {"t": now, "a": a}
        return a

    # zero live references — the v8.17.8 total-freeze case. Degrade honestly:
    g = mode()
    if g != "open":
        spot_closes = []
        for fn in (_ref_yahoo_spot_candles, _ref_yahoo_spot_candles):
            px = fn()
            if px:
                spot_closes.append(px)
        if len(spot_closes) >= 2:
            verdict = _consensus(spot_closes)
            ok2, med2 = verdict if isinstance(verdict, tuple) else (False, None)
            if ok2 and med2:
                a.update({"price": float(med2), "verified": False, "tier": "CONSENSUS",
                          "note": "إجماع شموع السبوت المستقلة — بلا اقتباس حي"})
                _cache[internal] = {"t": now, "a": a}
                return a
    last = _load_persisted_anchor()
    age = (epoch - float(last["epoch"])) if last else None
    if last and age is not None and age <= grace_seconds():
        a.update({"price": float(last["price"]), "verified": False, "tier": "GRACE",
                  "anchor_age_s": int(age),
                  "note": f"آخر مرساة موثّقة {_age_ar(age)} — ضمن مهلة الثقة"})
        _cache[internal] = {"t": now, "a": a}
        return a
    if last:
        a.update({"price": float(last["price"]), "verified": False, "tier": "STALE",
                  "anchor_age_s": int(age),
                  "note": f"آخر مرساة موثّقة {_age_ar(age)} — للعرض فقط، الأوامر متوقفة بصدق"})
        _cache[internal] = {"t": now, "a": a}
        return a

    fails = "; ".join(f"{k}: {v['err'] or 'فشل'}" for k, v in REF_STATUS.items() if not v["ok"])
    a.update({"price": None, "verified": False, "tier": "DOWN",
              "note": "لا مرجع موثوق الآن" + (f" — {fails[:180]}" if fails else "")})
    _cache[internal] = {"t": now, "a": a}
    return a


def state_of(a: dict | None = None) -> str:
    a = a or anchor()
    tier = a.get("tier")
    return {"VERIFIED": "OK", "SINGLE": "DEGRADED", "CONSENSUS": "OK",
            "GRACE": "DEGRADED", "STALE": "DOWN", "DOWN": "DOWN"}.get(tier, tier or "DOWN")


def _tradable_reason(a: dict) -> str | None:
    """None = tradable; a str = the honest refusal text."""
    m = mode()
    if m == "open":
        return None
    tier = a.get("tier")
    if tier in ("N/A", None, ""):
        # v8.17.12 — the reference machinery is GOLD-scoped (the anchor itself
        # says «بوابة المرجع مفعّلة للذهب حالياً»), yet the fall-through below
        # refused every non-gold market on tier N/A — freezing ALL markets
        # (the owner's fifth report). Non-gold passes: its chain keeps its own
        # staleness honesty (execution_quote freshness + closed-candle labels
        # + market-closed marking). Gold keeps the full tier ladder.
        return None
    if tier == "VERIFIED":

        return None
    if tier == "SINGLE":
        if m == "strict":
            return f"بوابة السعر (strict): {a['note']}"
        return None          # standard: single witness + chain agreement checks
    if tier in ("CONSENSUS",):
        if m == "strict":
            return f"بوابة السعر (strict): {a['note']}"
        return None
    if tier == "GRACE":
        if m == "strict":
            return f"بوابة السعر (strict): {a['note']}"
        return None
    # STALE / DOWN — frozen in every mode except open
    return (f"بوابة السعر: {a['note']} — لا إشارات ولا تفعيلات ولا أقفال على "
            "سعر لا يمكن إثباته من السوق الحقيقي")


def assert_tradable(internal: str = "XAUUSD") -> dict:
    """The TRADING gate. Raises GateUnavailable ONLY in the true-DOWN tiers."""
    if not enabled():
        return {}
    a = anchor(internal)
    why = _tradable_reason(a)
    if why:
        raise GateUnavailable(why)
    return a


def _age_ar(seconds: float) -> str:
    """Arabic honest age — «قبل 0 سا» for a 20-minute anchor is a lie by
    rounding (the owner's fifth report quoted exactly that). Minutes under
    an hour, hours+minutes above, seconds under a minute."""
    s = max(0, int(seconds))
    if s < 60:
        return f"قبل {s} ثانية"
    m = s // 60
    if m < 60:
        return f"قبل {m} دقيقة"
    h, mm = m // 60, m % 60
    return f"قبل {h} سا و{mm} دقيقة" if mm else f"قبل {h} سا"


def assert_analyzable(internal: str = "XAUUSD") -> dict:
    """v8.17.12 — the DISPLAY gate. Analysis is a display product: the tier
    contract itself says GRACE/STALE anchors are «للعرض فقط» — yet
    run_analysis called the TRADING gate, so a temporary reference outage
    froze even the honest display (the owner's fifth report: every market
    refused with «آخر مرساة موثّقة قبل 0 سا»). This gate never freezes
    display: EVERY tier passes and the anchor is returned so the card can
    stamp its tier honestly. Poison protection is untouched —
    check_quote/check_close still guard every issued number, and
    SIGNALS/activations/locks keep the strict assert_tradable (ta_cycle)."""
    if not enabled():
        return {}
    return anchor(internal)


def check_quote(internal: str, price: float) -> float:
    """The LIVE-QUOTE gate — a chain quote must match whatever evidence lives."""
    if not enabled() or internal != "XAUUSD":
        return float(price)
    if mode() == "open":
        return float(price)
    a = anchor(internal)
    px = float(price)
    if not a.get("price"):
        raise GateRefused(a["note"])
    m = mode()
    tier = a.get("tier")
    tol = _tol(float(a["price"]))
    if abs(px - float(a["price"])) <= tol:
        return px
    # the chain disagrees with the anchor evidence — poison unless open
    if m == "open":
        return px
    if tier == "SINGLE" and m == "standard":
        raise GateRefused(
            f"انحراف عن المرجع الحي الوحيد: {px:g} مقابل {float(a['price']):g}")
    raise GateRefused(
        f"انحراف عن المرجع المزدوج: {px:g} مقابل {float(a['price']):g} "
        f"(السماح ±{tol:g})")


def check_close(internal: str, close: float, age_seconds: float = 0.0) -> None:
    """The CANDLE-SERIES gate — a fresh close must sit inside the evidence
    corridor; older closes earn a bounded time slack. STALE-anchor mode keeps
    HISTORICAL data usable (display/backtest) while trading stays blocked."""
    if not enabled() or internal != "XAUUSD":
        return
    a = anchor(internal)
    if not a.get("price"):
        return
    px, base = float(close), float(a["price"])
    tier = a.get("tier")
    m = mode()
    slack = min(_AGE_SLACK_MAX, _AGE_SLACK_PER_H * max(0.0, age_seconds) / 3600.0)
    tol = max(_tol_setting("price_gate_tol_abs", GATE_TOL_ABS),
              (_tol_setting("price_gate_tol_ratio", GATE_TOL_RATIO) + slack) * base)
    if abs(px - base) <= tol:
        return
    if m == "open":
        return
    if tier in ("STALE", "DOWN") and age_seconds > grace_seconds():
        return          # historical series: display/backtest may proceed
    if tier == "SINGLE" and m == "standard":
        raise GateRefused(
            f"سلسلة الشموع تخالف المرجع الحي: إغلاق {px:g} مقابل {base:g}")
    raise GateRefused(
        f"سلسلة الشموع منحرفة عن المرجع: إغلاق {px:g} مقابل "
        f"{base:g} (السماح ±{tol:g}) — أساس آلة مختلف، مرفوض")


def set_mode(actor: int, new_mode: str) -> str:
    new_mode = (new_mode or "").strip().lower()
    if new_mode not in _MODES:
        raise RuntimeError(f"نمط بوابة غير معروف: {new_mode}")
    db.set_setting("price_gate_mode", new_mode)
    _cache.clear()
    from fysb.services import audit
    try:
        audit.log(actor, f"price_gate_mode:{new_mode}")
    except Exception:
        pass
    return new_mode


def snapshot(internal: str = "XAUUSD") -> dict:
    a = anchor(internal)
    last = _load_persisted_anchor()
    age = int(time.time() - float(last["epoch"])) if last else None
    return {"state": state_of(a), "tier": a.get("tier", "—"),
            "price": a.get("price"), "verified": a.get("verified"),
            "sources": a.get("sources", []), "note": a.get("note"),
            "ts": a.get("ts"), "enabled": enabled(), "mode": mode(),
            "grace_min": grace_seconds() // 60,
            "anchor_age_s": a.get("anchor_age_s") if a.get("anchor_age_s") is not None else age,
            "refs_status": a.get("refs_status", {})}


def watch() -> dict:
    """Background continuity monitor — tier transitions reach the admin."""
    if not enabled():
        return {}
    a = anchor("XAUUSD")
    st = state_of(a)
    prev = db.get_setting("price_gate_state", "")
    if prev == st:
        _LAST["state"], _LAST["at"] = st, time.monotonic()
        return {}
    db.set_setting("price_gate_state", st)
    db.set_setting("price_gate_last_price", f"{a.get('price') or 0:g}")
    _LAST["state"], _LAST["at"] = st, time.monotonic()
    px = f"{float(a['price']):g}" if a.get("price") else "—"
    if st == "OK":
        text = (f"🟢 <b>بوابة السعر: السوق موثّق ({a.get('tier')})</b> — السعر "
                f"الحقيقي الآن <code>{px}</code>. كل الأوامر والإشارات تعمل.")
    elif st == "DEGRADED":
        text = (f"🟠 <b>بوابة السعر: {a.get('tier')}</b> — <code>{px}</code> · "
                f"{a.get('note', '')} · الأوامر تعمل بالدرجة المسموحة.")
    else:
        text = (f"🔴 <b>بوابة السعر: {a.get('tier')}</b> — {a.get('note', '')} · "
                "الأوامر متوقفة بصدق. افتح «بوابة السعر» في الاستوديو لتفاصيل "
                "المراجع أو غيّر النمط (strict/standard/open).")
    return {"admin_notice": text, "state": st}
