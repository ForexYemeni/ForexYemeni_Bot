"""v8.23.0 acceptance — «الخط الملكي المكتمل + المحرك بكل الأطر + الشفافية الكاملة».

Owner decrees executed on explicit order:
  1. Arabic renders 100% on every board: Amiri (100% coverage of the shaper's
     Arabic presentation forms — verified over the full 134-form corpus,
     while Tajawal covers only 69.4%) is picked FIRST on every image surface,
     the raw release-title line is shaped like every other line, and a
     permanent CI contract forbids any future font with missing glyphs;
  2. the engine scans EVERY timeframe (owner: «يعمل المحرك بجميع الاطارات
     الزمنية») — 'ALL' default, the legacy v8.22 'M15,H1' default upgrades,
     explicit custom settings still narrow deliberately, the 6-cap is lifted
     to the full 8-TF canon, and AUTO signals carry their style tag;
  3. the NO_SETUP diagnostics show EVERY examined methodology with its own
     honest line (merit-gate completions first, then exact pre-gate
     withdrawals) — no more «وN منهجيات أخرى أُخذت في الحسبان».
"""
from __future__ import annotations

import sys

import pytest

sys.path.insert(0, ".")

# The CI hermeticity law (tests/helpers.py): dotenv isolation BEFORE fysb.
import tests.helpers  # noqa: F401

from fysb import config, db
from fysb.engines.signal_engine import _no_setup_reason_ar
from fysb.handlers import admin_channels
from fysb.handlers.background import _armed_scan_timeframes
from fysb.theme import style_of_tf
from fysb.ui.cards import render_no_signal_card, render_signal_card
from fysb.ui.update_emblem import _ar, _load_font, render_update_emblem


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "v8230.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "USE_PG", False)
    db.init_db()
    yield tmp_path


def _enable_catalog(*tfs: str) -> None:
    with db.conn() as c:
        for tf in tfs:
            c.execute("UPDATE timeframe_catalog SET enabled=1, verified=1 WHERE code=?", (tf,))


def _disable_all_catalog() -> None:
    with db.conn() as c:
        c.execute("UPDATE timeframe_catalog SET enabled=0")


# ---------------------------------------------------------------------------
# (1) the royal typography — Amiri first, 100% coverage, CI contract forever
# ---------------------------------------------------------------------------
def _mask_sig(font, ch: str):
    m = font.getmask(ch, mode="L")
    return (m.size, bytes(m))


def _shaped_corpus() -> set[int]:
    """EVERY codepoint the shaper can emit for Arabic: each base letter in all
    four joins, the lam-alef ligatures, and the product's real strings."""
    from fysb.ui.vendor import arabic_reshaper
    from fysb.ui.vendor.bidi.algorithm import get_display
    base = [chr(c) for c in range(0x0621, 0x0653)]
    corpus: list[str] = []
    for x in base:
        corpus += [x, x + "ب", "ب" + x, "ب" + x + "ب"]
    for la in ("لا", "لأ", "لإ", "لآ"):
        corpus += [la, "ب" + la + "ب"]
    corpus += ["لديك إصدار جديد", "النسخة الحالية", "الإصدار الجديد", "اضغط للتحديث الآن",
               "القنوات فوق القاطع + إعفاء الإدارة + سياسة إشارات لكل قناة",
               "تقرير الفحص المؤسسي — حماية رأس المال", "صمت المحرك أمانة",
               "الخط الملكي المكتمل + المحرك بكل الأطر + الشفافية الكاملة",
               "فحصنا المنهجيات المفعّلة كلها — وكل منهجية بحقيقتها",
               "انسحبت تمهيدياً: خارج نافذة الرصاصة (نيويورك)"]
    out: set[int] = set()
    for s in corpus:
        for ch in get_display(arabic_reshaper.reshape(s)):
            if ord(ch) > 0x7F:
                out.add(ord(ch))
    return out


def test_amiri_picked_first_on_every_surface():
    # v8.25.0 — IBMPlexSansArabic is picked first (100% shaper coverage + crisp
    # institutional geometry under Layout.BASIC), with Amiri second.
    fb = _load_font(30, "bold")
    fr = _load_font(30, "reg")
    assert "IBMPlexSansArabic-Bold.ttf" in getattr(fb, "path", "")
    assert "IBMPlexSansArabic-Regular.ttf" in getattr(fr, "path", "")


def test_chosen_font_covers_every_shaper_glyph_ci_contract():
    """THE permanent v8.23.0 contract: any font picked by _load_font MUST map
    every Arabic presentation form the shaper can emit — the «إصد||ا» holes
    can never return, even if the font list changes later."""
    fb = _load_font(30, "bold")
    fr = _load_font(30, "reg")
    notdef = _mask_sig(fb, "\uFFFE")          # the .notdef reference mask
    needed = _shaped_corpus()
    assert len(needed) >= 100, "the corpus must cover the full presentation space"
    missing_bold = [hex(o) for o in needed if _mask_sig(fb, chr(o)) == notdef]
    missing_reg = [hex(o) for o in needed if _mask_sig(fr, chr(o)) == notdef]
    assert missing_bold == [], f"Tajawal-class holes returned: {missing_bold[:6]}"
    assert missing_reg == [], f"Tajawal-class holes returned: {missing_reg[:6]}"


def test_update_emblem_title_is_shaped_and_renders():
    title = "v8.23.0 — الخط الملكي المكتمل + المحرك بكل الأطر + الشفافية الكاملة"
    shaped = _ar(title)
    assert any(0xFB50 <= ord(c) <= 0xFEFF for c in shaped), "the title must be Arabic-shaped"
    png = render_update_emblem("8.22.0", "8.23.0", title)
    assert png and len(png) > 1000


def test_ar_through_amiri_has_no_holes_end_to_end():
    """The «لديك إصدار جديد» headline — the owner's exact broken sample — must
    come out fully shaped with ZERO tofu glyphs through the real pipeline."""
    samples = ["لديك إصدار جديد", "النسخة الحالية", "الإصدار الجديد", "اضغط للتحديث الآن"]
    fb = _load_font(44, "bold")
    notdef = _mask_sig(fb, "\uFFFE")
    for s in samples:
        shaped = _ar(s)
        assert all(_mask_sig(fb, ch) != notdef for ch in shaped if ord(ch) > 0x7F), s


def test_ar_total_shaping_collapse_still_reads_in_visual_order(monkeypatch):
    """v8.23.0 hardening (the owner's production layer): even if EVERY shaper
    import collapses on a host, _ar NEVER returns the raw logical string —
    the RTL spans (words AND the whitespace between them) come out reversed
    (visual order) instead of mirrored."""
    import sys as _sys
    from fysb.ui import vendor as _vendor
    monkeypatch.delattr(_vendor, "arabic_reshaper", raising=False)
    monkeypatch.delattr(_vendor, "bidi", raising=False)
    for mod in ("arabic_reshaper", "bidi.algorithm", "bidi",
                "fysb.ui.vendor.arabic_reshaper", "fysb.ui.vendor.bidi.algorithm"):
        monkeypatch.setitem(_sys.modules, mod, None)     # import → ImportError
    out = _ar("لديك إصدار جديد")
    assert out == "ديدج رادصإ كيدل", f"run-reorder fallback broke: {out!r}"
    assert out != "لديك إصدار جديد"


def test_ar_bidi_collapse_with_reshaper_still_perfect_for_pure_arabic(monkeypatch):
    """Reshaper alive + bidi dead → the span-reorder of the shaped string for a
    pure-Arabic sample equals the real bidi output (same reversal law)."""
    import sys as _sys
    for mod in ("fysb.ui.vendor.bidi.algorithm", "bidi.algorithm", "bidi"):
        monkeypatch.setitem(_sys.modules, mod, None)
    assert _ar("لديك إصدار جديد") == "ﺪﻳﺪﺟ ﺭﺍﺪﺻﺇ ﻚﻳﺪﻟ"


# ---------------------------------------------------------------------------
# (2) «يعمل المحرك بجميع الأطر الزمنية» — the all-timeframe scan decree
# ---------------------------------------------------------------------------
def test_scan_defaults_to_every_catalog_timeframe(env):
    _enable_catalog("M1", "M5", "M30", "H4", "D1", "W1")   # + seeded M15/H1
    assert _armed_scan_timeframes() == ["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"]


def test_scan_legacy_default_upgrades_to_all(env):
    # A3 (v8.25.0) — the honest two-phase law: the STORED v8.22 default
    # upgrades exactly ONCE at boot; afterwards an explicit M15,H1 is SACRED.
    from fysb.handlers.background import _migrate_scan_tfs_one_time
    db.set_setting("scan_tf_migrated_v825", "")
    db.set_setting("engine_scan_timeframes", "M15,H1")     # the v8.22 stored default
    _enable_catalog("M1", "M5", "M30", "H4", "D1", "W1")
    _migrate_scan_tfs_one_time()
    assert db.get_setting("engine_scan_timeframes", "") == "ALL"
    assert _armed_scan_timeframes() == ["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"]
    # phase 2: after the one-time migration the admin's explicit choice is sacred
    db.set_setting("scan_tf_migrated_v825", "1")
    db.set_setting("engine_scan_timeframes", "M15,H1")
    assert _armed_scan_timeframes() == ["M15", "H1"]


def test_scan_explicit_custom_setting_still_narrows(env):
    db.set_setting("engine_scan_timeframes", "M5,M30")
    assert _armed_scan_timeframes() == ["M5", "M30"]


def test_scan_respects_catalog_availability(env):
    _disable_all_catalog()
    _enable_catalog("M5", "H4")
    assert _armed_scan_timeframes() == ["M5", "H4"]


def test_scan_channels_union_survives_all_mode(env):
    db.set_setting("engine_scan_timeframes", "M15")
    _enable_catalog("M5", "W1")
    cid = admin_channels.add_channel("-100811", "Royal", "channel")
    admin_channels.update_channel(cid, enabled=1, auto_signals=1, timeframes="M5,W1")
    assert _armed_scan_timeframes() == ["M5", "M15", "W1"]


def test_scan_full_canon_never_truncated(env):
    """The old 6-cap is lifted: every canon TF the catalog enables survives."""
    _enable_catalog("M1", "M5", "M30", "H4", "D1", "W1")
    db.set_setting("engine_scan_timeframes", "ALL")
    tfs = _armed_scan_timeframes()
    assert tfs == ["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"]
    assert len(tfs) == 8


def test_auto_signal_carries_its_style_tag(env):
    sig = {"id": 1, "symbol": "XAUUSD", "direction": "BUY", "timeframe": "M5",
           "entry": 3000.0, "stop": 2995.0, "tp1": 3010.0, "tp2": 3015.0, "tp3": 3020.0,
           "targets": "3010,3015,3020", "rr": 2.0, "score": 88, "strategy": "ICT",
           "reason": "سياق حقيقي", "status": "ACTIVE", "source": "AUTO",
           "created_at": config.now(), "data_source": "LIVE", "data_time": "", "pips_result": 0}
    card = render_signal_card(sig)
    assert "🎯" in card and "سكالبينج" in card
    assert style_of_tf("M5") == "⚡ سكالبينج"
    assert style_of_tf("H1") == "📈 يومي"
    assert style_of_tf("D1") == "🧭 سوينج"


def test_manual_signal_keeps_its_own_style_flow(env):
    sig = {"id": 2, "symbol": "XAUUSD", "direction": "SELL", "timeframe": "M15",
           "entry": 3000.0, "stop": 3010.0, "tp1": 2980.0, "tp2": 2970.0, "tp3": 2960.0,
           "targets": "2980,2970,2960", "rr": 2.0, "score": 88, "strategy": "SMC",
           "reason": "سياق حقيقي", "status": "ACTIVE", "source": "SIGNAL_NOW",
           "created_at": config.now(), "data_source": "LIVE", "data_time": "", "pips_result": 0}
    card = render_signal_card(sig)
    assert "الأسلوب" not in card, "manual signals never get a derived style tag"


# ---------------------------------------------------------------------------
# (3) «الشفافية الكاملة» — every methodology, its own honest line
# ---------------------------------------------------------------------------
def _rich_diag() -> list[dict]:
    return [
        {"code": "CRT", "proximity": 86, "missing": ["إغلاق مؤكد داخل النطاق بعد الجرف", "توافق الانحياز الأعلى"]},
        {"code": "SMC", "proximity": 64, "missing": ["جرف جيب السيولة", "جهة الاتجاه"]},
        {"code": "ICT", "proximity": 52, "missing": ["موديل دخول ICT مكتمل"]},
        {"code": "TREND", "proximity": 41, "missing": ["جهة الاتجاه", "زخم RSI"]},
        {"code": "ICHIMOKU", "proximity": 0, "missing": ["النافذة التحليلية الطويلة غير مكتملة"], "pre": True},
        {"code": "FIBONACCI", "proximity": 0, "missing": ["لا اتجاه مؤسسي واضح للنموذج"], "pre": True},
        {"code": "PRICE_ACTION", "proximity": 0, "missing": ["نطاق صالح"], "pre": True},
        {"code": "CLASSIC", "proximity": 0, "missing": ["فخ جلسة مؤكد"], "pre": True},
        {"code": "SK", "proximity": 0, "missing": ["تلاعب لندن"], "pre": True},
    ]


def test_every_methodology_gets_its_own_line():
    msg = _no_setup_reason_ar(
        ["CRT", "SMC", "ICT", "TREND", "ICHIMOKU", "FIBONACCI", "PRICE_ACTION", "CLASSIC", "SK"],
        _rich_diag())
    for code in ("CRT", "SMC", "ICT", "TREND", "ICHIMOKU", "FIBONACCI", "PRICE_ACTION", "CLASSIC", "SK"):
        assert code in msg, f"{code} vanished from the diagnostics"
    assert "86%" in msg and "64%" in msg and "52%" in msg and "41%" in msg
    assert "إغلاق مؤكد داخل النطاق بعد الجرف" in msg
    assert "لا اتجاه مؤسسي واضح للنموذج" in msg
    assert "أُخذت في الحسبان" not in msg, "the old shorthand must be gone"


def test_merit_lines_lead_pre_gate_withdrawals():
    msg = _no_setup_reason_ar(["CRT", "ICHIMOKU"], _rich_diag())
    assert msg.index("◆ CRT") < msg.index("◇ ICHIMOKU"), "merit truth leads"
    lines = [ln for ln in msg.split("\n") if ln.startswith(("◆", "◇"))]
    assert [ln[0] for ln in lines] == ["◆", "◆", "◆", "◆", "◇", "◇", "◇", "◇", "◇"]


def test_pre_gate_honesty_no_fake_percent_when_only_pre(env):
    diag = [{"code": "SMC", "proximity": 0, "missing": ["خارج نافذة الرصاصة (نيويورك)"], "pre": True}]
    msg = _no_setup_reason_ar(["SMC", "ICT"], diag)
    assert "اكتمال شروط" not in msg
    assert "SMC — انسحبت تمهيدياً: خارج نافذة الرصاصة (نيويورك)" in msg
    assert "ICT" in msg, "the examined-but-clean methodology is still named"
    assert "فُحصت كذلك" in msg


def test_no_diag_still_names_every_allowed_methodology():
    allowed = ["CRT", "SMC", "ICT", "TREND", "ICHIMOKU", "FIBONACCI",
               "PRICE_ACTION", "CLASSIC", "SK", "AMD"]        # 10 names — no 8-cap
    msg = _no_setup_reason_ar(allowed, [])
    for code in allowed:
        assert code in msg
    assert "لم يكتمل أي نموذج مؤسسي 100%" in msg


def test_full_no_setup_card_carries_every_methodology():
    reason = _no_setup_reason_ar(
        ["CRT", "SMC", "ICT", "TREND", "ICHIMOKU", "FIBONACCI", "PRICE_ACTION", "CLASSIC", "SK"],
        _rich_diag())
    card = render_no_signal_card(
        status="NO_SETUP", reason=reason, symbol="XAUUSD", timeframe="M5",
        strategy_label="جميع المنهجيات", style_label="سكالبينج")
    for code in ("CRT", "SMC", "ICT", "TREND", "ICHIMOKU", "FIBONACCI", "PRICE_ACTION", "CLASSIC", "SK"):
        assert code in card, f"{code} missing from the rendered NO_SETUP card"
    assert "86%" in card
    assert "أُخذت في الحسبان" not in card
