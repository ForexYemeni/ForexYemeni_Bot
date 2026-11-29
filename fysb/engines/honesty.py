"""v8.14.9 — «مفتاحا الصدق الملكيان» (the owner-controlled honesty laws).

Two institutional laws protect every generated signal:
  ⚖️ بوابة حد الصدق (القِدم)  — refuse any snapshot older than the frame's
     honesty limit (3× interval). THE owner decree: an archaeologically old
     provider failure is never served.
  🧊 قانون عدم إعادة الرسم    — compute strictly on CLOSED candles; the
     still-forming bar never enters indicators, gates or geometry.

Both laws default ON — the institutional contract is unchanged out of the box
(UPE: no silent behavior change). The OWNER may disarm either from
«النظام والأمان ← الإعدادات العامة»; every change is audit-logged, and every
disarmed bypass is stamped honestly on the user surface and logged STALE_BYPASS
in engine_runs for the owner alone. Nothing becomes silent, nothing fake.
"""
from __future__ import annotations

from fysb import db

STALE_GATE_KEY = "honesty_stale_gate"        # "1" = law active (default)
CLOSED_ONLY_KEY = "no_repaint_closed_only"   # "1" = law active (default)
LOCK50_KEY = "lock_50_enabled"               # "1" = royal lock armed (default)
LOCK_PIPS_KEY = "lock_pips"                  # v8.14.17 — the owner's editable threshold
TP1_BE_KEY = "tp1_be_default"                # v8.14.26 — الخروج الملكي الكامل (default ON)


def lock_pips() -> int:
    """🏅 v8.14.17 — the owner's editable lock threshold in GOLD pips.

    Default 50 (the v8.14.10 contract: 50 gold pips = $5 at 0.01 lot). The
    owner may set any value 20–500 from the settings page; the USD threshold
    follows the same per-pip equivalence the lock has always used
    ($0.1 per gold pip at 0.01 lot → 70 pips = $7). Existing open signals
    keep their persisted arm state; only the threshold is dynamic."""
    try:
        v = int(float(db.get_setting(LOCK_PIPS_KEY, "50") or "50"))
    except Exception:
        return 50
    return 50 if v < 20 or v > 500 else v


def lock_usd() -> float:
    """The lock threshold in USD at 0.01 lot (gold equivalence: $0.1/pip)."""
    return round(lock_pips() * 0.1, 2)


def lock50_enabled() -> bool:
    """🏅 the royal lock (0.01 lot, every market) — ON by default: any
    open signal whose documented favorable excursion reaches the lock USD
    threshold at 0.01 lot is LOCKED — it can never close below it, whatever
    the retrace."""
    return (db.get_setting(LOCK50_KEY, "1") or "1") == "1"


def tp1_be_default() -> bool:
    """v8.14.26 — الخروج الملكي الكامل: the moment TP1 banks, the stop is
    DECLARED live at the entry price (the breakeven floor becomes visible on
    every surface). ON by default — the measured TP1-bank floor of the Royal
    Scale is exactly this construction; the return-to-entry close machinery
    (never a loss after TP1) always governs regardless of this flag."""
    return (db.get_setting(TP1_BE_KEY, "1") or "1") == "1"


def stale_gate_enabled() -> bool:
    """⚖️ the age honesty gate — ON by default (the institutional contract)."""
    return (db.get_setting(STALE_GATE_KEY, "1") or "1") == "1"


def closed_candles_only() -> bool:
    """🧊 the closed-candles-only (no-repaint) law — ON by default."""
    return (db.get_setting(CLOSED_ONLY_KEY, "1") or "1") == "1"


def stale_bypass_note(payload: dict) -> str:
    """The royal honest stamp carried on every signal born on a snapshot that
    missed the honesty limit (deferred-honesty mode or owner force). Zero
    counters — the raw age lives in engine_runs for the owner alone."""
    if payload.get("feed_frozen"):
        return ("⚠️ وضع المؤجل الصادق: التغذية جامدة — الإشارة تتطلب تأكيد "
                "كوت حي قبل التنفيذ")
    return ("⚠️ وضع المؤجل الصادق: محسوبة على تغذية تجاوزت حد الصدق — الإشارة "
            "تتطلب تأكيد كوت حي قبل التنفيذ")


def states() -> dict[str, bool]:
    """Both laws' current state (settings page + health surfaces)."""
    return {STALE_GATE_KEY: stale_gate_enabled(),
            CLOSED_ONLY_KEY: closed_candles_only()}
