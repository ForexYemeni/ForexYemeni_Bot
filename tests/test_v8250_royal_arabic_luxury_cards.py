"""v8.25.0 acceptance — «التايبوغرافيا الملكية الفاخرة وحل جذري للعربية في البطاقات المصوّرة».

Permanent regression suite locking in all 5 root-cause fixes across every PNG
card in FOREXYEMENI (`alert_cards`, `update_emblem`, `report_cards`, `charts`,
`share_cards`, and `academy`):

  1. `libraqm` double-reversal immunity: every TrueType font load across the UI
     and academy diploma engines pins `ImageFont.Layout.BASIC`, so Linux hosts
     with `libraqm`/`FriBidi`/`HarfBuzz` never reverse pre-shaped Arabic
     Presentation Forms (`U+FE70–U+FEFF`) a second time.
  2. Zero-tofu sanitizer + complete `IBMPlexSansArabic` glyph coverage: strips
     variation selectors (`U+FE0E/FE0F`), ZWJ (`U+200D`), and color emoji
     (`☀️`, `❄️`, `🏆`) while mapping geometric dingbats (`▲▼◆★✗`) to supported
     glyphs (`↑↓•×✓`) and drawing luxury 2x-supersampled vector icons.
  3. True RTL mixed-paragraph BiDi ordering (`_ar(..., rtl=True)`): Arabic
     lines beginning with tickers or version tags (`XAUUSD · M15 · كل ...`,
     `v8.25.0 — ...`) keep natural Right-to-Left reading order.
  4. RGBA-to-RGB wash-out immunity (`_tint_fill` + `save_luxury_png`): pill
     badges retain dark-tinted contrast instead of flattening to solid gold.
  5. Full luxury coverage across all 6 PNG surfaces + Arabic student names on
     Academy diplomas + zero `"FOREXYENI"` typos anywhere in `fysb/`.
"""
from __future__ import annotations

import io
import re
import sys
from pathlib import Path

sys.path.insert(0, ".")

from PIL import Image, ImageDraw, ImageFont

import tests.helpers  # noqa: F401 — CI dotenv isolation law

from fysb.services import academy
from fysb.ui import alert_cards, charts, report_cards, share_cards, update_emblem
from fysb.ui.update_emblem import _ar, _load_font, _strip_canvas_tofu


def _mask_sig(font, ch: str) -> tuple:
    m = font.getmask(ch)
    return (m.size, bytes(m))


# ---------------------------------------------------------------------------
# 1) Root-cause #1: Layout.BASIC libraqm double-reversal immunity
# ---------------------------------------------------------------------------
def test_every_font_loader_pins_layout_basic():
    basic = getattr(getattr(ImageFont, "Layout", None), "BASIC", None)
    assert basic is not None, "Pillow must expose ImageFont.Layout.BASIC"

    fonts = [
        update_emblem._load_font(28, "bold"),
        update_emblem._load_font(22, "semi"),
        update_emblem._load_font(18, "med"),
        update_emblem._load_font(18, "reg"),
        update_emblem._load_font(18, "mono"),
        charts._load_font(24, "bold"),
        charts._load_font(16, "reg"),
        charts._load_font(14, "mono"),
        share_cards._font(24, "bold"),
        share_cards._font(18, "reg"),
        share_cards._font(22, "mono"),
        academy._font(32, bold=True),
        academy._font(20, bold=False),
    ]
    for f in fonts:
        assert getattr(f, "layout_engine", None) == basic, (
            f"Font {getattr(f, 'path', f)} was loaded without Layout.BASIC — "
            "libraqm will double-reverse pre-shaped Arabic!"
        )


def test_no_raw_truetype_calls_outside_canonical_loader():
    """Static guard: no PNG renderer may call `ImageFont.truetype(...)` directly
    without `layout_engine=` — all loads must route through `_truetype_basic`."""
    targets = (
        "fysb/ui/update_emblem.py",
        "fysb/ui/alert_cards.py",
        "fysb/ui/report_cards.py",
        "fysb/ui/charts.py",
        "fysb/ui/share_cards.py",
        "fysb/services/academy.py",
    )
    for rel in targets:
        src = Path(rel).read_text(encoding="utf-8")
        for lineno, line in enumerate(src.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if "ImageFont.truetype(" in line and rel != "fysb/ui/update_emblem.py":
                raise AssertionError(
                    f"{rel}:{lineno} calls ImageFont.truetype directly instead of _truetype_basic: {stripped}"
                )


def test_visual_arabic_word_order_not_double_reversed():
    """Render two distinct words ('بداية' vs 'ااااا') and verify 'بداية' sits on
    the RIGHT half of the rendered ink when drawn with _ar + _load_font."""
    f = _load_font(44, "bold")
    phrase = _ar("بداية .")
    # '.' must be at index 0 (visual leftmost) and Arabic Presentation Forms on the right
    assert phrase[0] == "."
    assert any(0xFE70 <= ord(c) <= 0xFEFC for c in phrase)

    img = Image.new("L", (500, 90), 0)
    d = ImageDraw.Draw(img)
    d.text((20, 15), phrase, fill=255, font=f)
    # Leftmost ink should be the tiny period around x~20..35; heavy Arabic ink to its right
    left_dot_mass = sum(img.crop((18, 10, 42, 80)).tobytes())
    right_word_mass = sum(img.crop((45, 10, 260, 80)).tobytes())
    assert right_word_mass > left_dot_mass * 8


# ---------------------------------------------------------------------------
# 2) Root-cause #2: Zero-tofu emoji, variation selector & dingbat immunity
# ---------------------------------------------------------------------------
def test_emoji_and_dingbats_never_produce_notdef_tofu():
    fb = _load_font(26, "bold")
    fr = _load_font(22, "reg")
    notdef_b = _mask_sig(fb, "\uFFFE")
    notdef_r = _mask_sig(fr, "\uFFFE")

    torture_inputs = [
        "☀️ التوقيت الصيفي مفعّل في المركز",
        "❄️ التوقيت الشتوي مفعّل في المركز",
        "🏆 WEEKLY REPORT • ★ ROYAL MEMBER",
        "▲ BUY LONG · ▼ SELL SHORT · ◆ NEUTRAL · ✓ OK · ✗ NO",
        "بداية يوم تداول جديد — حماية رأس المال أولاً",
        "شهادة إتمام واجتياز معتمدة — أحمد عبدالله اليماني",
    ]
    for raw in torture_inputs:
        shaped = _ar(raw, rtl=True)
        assert shaped, f"Empty output for {raw!r}"
        for ch in shaped:
            if ch == " ":
                continue
            assert _mask_sig(fb, ch) != notdef_b, f"Bold tofu on {ch!r} ({hex(ord(ch))}) from {raw!r}"
            assert _mask_sig(fr, ch) != notdef_r, f"Reg tofu on {ch!r} ({hex(ord(ch))}) from {raw!r}"
        # Idempotency preserved even after sanitization + rtl=True
        assert _ar(shaped, rtl=True) == shaped
        assert _ar(shaped) == shaped


def test_strip_canvas_tofu_cleans_leading_emoji_without_double_spaces():
    assert _strip_canvas_tofu("☀️ التوقيت الصيفي مفعّل") == "التوقيت الصيفي مفعّل"
    assert _strip_canvas_tofu("❄️  التوقيت   الشتوي") == "التوقيت الشتوي"


# ---------------------------------------------------------------------------
# 3) Root-cause #3: True RTL BiDi base direction for mixed ticker/Arabic lines
# ---------------------------------------------------------------------------
def test_rtl_paragraph_mode_orders_mixed_latin_arabic_right_to_left():
    sub = "XAUUSD · M15 · كل الاستراتيجيات · الانحياز H4"
    vis = _ar(sub, rtl=True)
    # In visual LTR string order for a true RTL line:
    # leftmost end is 'H4' (end of sentence) and rightmost end is 'XAUUSD' (start of sentence)!
    assert vis.index("H4") < vis.index("XAUUSD")

    rel_title = "v8.25.0 — التايبوغرافيا الملكية الفاخرة"
    vis_rel = _ar(rel_title, rtl=True)
    assert vis_rel.endswith("v8.25.0")


# ---------------------------------------------------------------------------
# 4) Root-cause #4 & #5: All 6 luxury PNG surfaces + RGBA contrast + zero typos
# ---------------------------------------------------------------------------
def test_alert_cards_hd_luxury_and_pill_not_washed_out():
    for code in ("daily_capital", "weekly_open", "weekly_close", "london_open", "newyork_close"):
        png, cap = alert_cards.render_preview(code)
        assert png and png[:8] == b"\x89PNG\r\n\x1a\n"
        im = Image.open(io.BytesIO(png))
        assert im.size == (1200, 680)
        assert cap

    # Verify top-right category pill interior has dark tinted background (not solid gold wash-out)
    png_dc, _ = alert_cards.render_preview("daily_capital")
    im_dc = Image.open(io.BytesIO(png_dc)).convert("RGB")
    # Sample top-left corner inside the pill [W - 60, 44] (above/outside text strokes)
    r, g, b = im_dc.getpixel((1148, 42))
    assert r < 110 and g < 100 and b < 90, f"Top-right pill washed out to bright solid color: {(r, g, b)}"


def test_academy_certificate_supports_arabic_student_names():
    png_ar = academy.render_certificate_png(778899, "أحمد عبدالله اليماني", "PAID")
    png_fallback = academy.render_certificate_png(778899, "", "PAID")
    assert png_ar and png_fallback
    im_ar = Image.open(io.BytesIO(png_ar))
    assert im_ar.size == (1400, 900)
    # Arabic name must NOT collapse to the generic fallback image!
    assert png_ar != png_fallback


def test_all_upgraded_surfaces_render_valid_pngs():
    # Update emblem
    up = update_emblem.render_update_emblem("8.24.0", "v8.25.0", "v8.25.0 — التايبوغرافيا الملكية")
    assert Image.open(io.BytesIO(up)).size == (1000, 520)

    # Share & Digest cards with Arabic strategy + slice
    sp = share_cards.render_pnl_share_card({
        "kind": "signal", "symbol": "XAUUSD", "direction": "SELL",
        "strategy": "قناص السيولة", "timeframe": "M15",
        "entry": 2660.0, "exit_price": 2635.0, "tp3": 2635.0,
        "tp_label": "تحقق الهدف", "pips": 250.0, "rr": 3.0, "score": 90,
    })
    assert Image.open(io.BytesIO(sp)).size == (1200, 680)

    dg = share_cards.render_performance_digest_card({
        "days": 7, "slice_ar": "الذهب فقط", "total": 10, "decided": 10,
        "wins": 7, "losses": 3, "open": 0, "win_rate": 70.0,
        "net_r": 8.5, "profit_factor": 2.3, "net_usd_001": 85.0,
        "top_strategies": [{"strategy": "قناص السيولة", "win_rate": 70.0, "net_r": 8.5, "total": 10}],
        "top_symbols": [{"symbol": "XAUUSD", "pips": 250.0, "net_r": 8.5, "total": 10}],
    })
    assert Image.open(io.BytesIO(dg)).size == (1200, 760)


def test_zero_forexyeni_typo_and_alert_cards_included_in_arabic_guard():
    for py in Path("fysb").rglob("*.py"):
        txt = py.read_text(encoding="utf-8")
        assert "FOREXYENI" not in txt, f"Brand typo FOREXYENI found in {py}"

    ar_lit = re.compile(r"""\.text\([^#\n]*["'][^"'\n]*[\u0600-\u06FF]""")
    for rel in (
        "fysb/ui/alert_cards.py",
        "fysb/ui/update_emblem.py",
        "fysb/ui/report_cards.py",
        "fysb/ui/charts.py",
        "fysb/ui/share_cards.py",
        "fysb/services/academy.py",
    ):
        for lineno, line in enumerate(Path(rel).read_text(encoding="utf-8").splitlines(), 1):
            if ar_lit.search(line):
                assert "_ar(" in line, f"{rel}:{lineno} draws unshaped Arabic literal: {line.strip()}"
