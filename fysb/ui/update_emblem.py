"""v8.15.3 / v8.25.0 — «الشعار الملكي للتحديث + محرك التايبوغرافيا الملكية».

Single canonical Arabic typography & luxury canvas engine for every Pillow PNG
surface in FOREXYEMENI (`alert_cards`, `report_cards`, `charts`, `share_cards`,
`academy`, and `update_emblem`):

  1. Root-cause `libraqm` immunity (`_truetype_basic`): forces Pillow's
     `ImageFont.Layout.BASIC` engine on every TrueType load so hosts with
     `libraqm` / `FriBidi` / `HarfBuzz` installed NEVER apply a second BiDi
     pass on pre-shaped Arabic Presentation Forms (`U+FE70–U+FEFF`).
  2. Royal Modern Fintech Typography (`IBMPlexSansArabic` Bold / SemiBold /
     Medium / Regular): 100% coverage of all 134+ Arabic presentation forms
     (zero `إصد||ا` holes) with razor-sharp geometric institutional strokes.
  3. Zero-Tofu Canvas Sanitizer (`_strip_canvas_tofu`): strips emoji, variation
     selectors (`U+FE0E/FE0F`), and unsupported dingbats before shaping so `▯`
     boxes are structurally impossible on any PNG surface.
  4. True RTL Layout & Supersampled Vector Ornaments: right-aligned Arabic
     composition, obsidian gradients, radial atmospheric glows, and crisp 2x
     anti-aliased vector emblems.
"""
from __future__ import annotations

import io
import logging
import math
import re
import threading
from pathlib import Path

from fysb import config

_log = logging.getLogger("fysb.ui")

try:
    from PIL import Image, ImageDraw, ImageFont
    PIL_AVAILABLE = True
except Exception:  # pragma: no cover - Pillow is a declared dependency
    PIL_AVAILABLE = False

BG_DARK = (9, 13, 22, 255)
BG_TOP = (7, 10, 18, 255)
BG_BOT = (13, 19, 32, 255)
PANEL_BG = (16, 22, 35, 255)
HEADER_BG = (12, 17, 28, 255)
BORDER_GOLD = (212, 175, 55, 255)
GOLD_SOFT = (246, 204, 82, 255)
GOLD_DIM = (126, 101, 36, 255)
TEXT_LIGHT = (241, 245, 251, 255)
TEXT_MUTED = (152, 166, 190, 255)
GREEN = (22, 199, 132, 255)

_ASSETS = Path(__file__).resolve().parent / "assets" / "fonts"

# v8.25.0 — «الخط المؤسسي الفاخر» (IBM Plex Sans Arabic FIRST, Amiri second):
# Both cover 100% of the shaper's 134+ Arabic presentation forms (0 missing
# glyphs), while IBM Plex Sans Arabic delivers crisp modern fintech legibility
# designed specifically for high-contrast UI boards under Layout.BASIC.
_FONT_CANDIDATES_BOLD = (
    str(_ASSETS / "IBMPlexSansArabic-Bold.ttf"),
    str(_ASSETS / "Amiri-Bold.ttf"),
    str(_ASSETS / "IBMPlexSansArabic-SemiBold.ttf"),
    str(_ASSETS / "Amiri-Regular.ttf"),
    str(_ASSETS / "Tajawal-Bold.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/system/fonts/Roboto-Bold.ttf",
)
_FONT_CANDIDATES_SEMI = (
    str(_ASSETS / "IBMPlexSansArabic-SemiBold.ttf"),
    str(_ASSETS / "IBMPlexSansArabic-Bold.ttf"),
    str(_ASSETS / "Amiri-Bold.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)
_FONT_CANDIDATES_MED = (
    str(_ASSETS / "IBMPlexSansArabic-Medium.ttf"),
    str(_ASSETS / "IBMPlexSansArabic-Regular.ttf"),
    str(_ASSETS / "Amiri-Regular.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)
_FONT_CANDIDATES_REG = (
    str(_ASSETS / "IBMPlexSansArabic-Regular.ttf"),
    str(_ASSETS / "Amiri-Regular.ttf"),
    str(_ASSETS / "Tajawal-Regular.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/system/fonts/Roboto-Regular.ttf",
)
_FONT_CANDIDATES_MONO = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    str(_ASSETS / "IBMPlexSansArabic-SemiBold.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)

_CACHE: dict = {"data": None, "at": 0.0}
_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 240.0          # seconds — opening the panel never spams GitHub

_DINGBAT_FALLBACKS = str.maketrans({
    "★": "•",
    "☆": "•",
    "✦": "•",
    "✧": "•",
    "◆": "•",
    "◇": "•",
    "▲": "↑",
    "▼": "↓",
    "✗": "×",
    "✘": "×",
    "✔": "✓",
})
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


def _truetype_basic(path: str, size: int):
    """Load a TrueType font with `Layout.BASIC` explicitly pinned.

    Prevents `libraqm` / `FriBidi` on Linux hosts from reversing pre-shaped
    Arabic Presentation Forms a second time.
    """
    layout = getattr(getattr(ImageFont, "Layout", None), "BASIC", None)
    if layout is not None:
        return ImageFont.truetype(path, size, layout_engine=layout)
    return ImageFont.truetype(path, size)


def _load_font(size: int, kind: str = "bold"):
    if not PIL_AVAILABLE:
        return None
    cands = {
        "bold": _FONT_CANDIDATES_BOLD,
        "semi": _FONT_CANDIDATES_SEMI,
        "med": _FONT_CANDIDATES_MED,
        "reg": _FONT_CANDIDATES_REG,
        "mono": _FONT_CANDIDATES_MONO,
    }.get(kind, _FONT_CANDIDATES_BOLD)
    for p in cands:
        if Path(p).exists():
            try:
                return _truetype_basic(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _strip_canvas_tofu(raw: str) -> str:
    """Remove invisible variation selectors, ZWJ, and unsupported color emoji
    so no Pillow canvas ever renders `▯` tofu boxes."""
    if not raw:
        return ""
    s = str(raw).translate(_DINGBAT_FALLBACKS)
    out: list[str] = []
    changed = False
    for ch in s:
        o = ord(ch)
        # Variation selectors, zero-width joiners, directional isolates/marks
        if (0xFE00 <= o <= 0xFE0F) or (0xE0100 <= o <= 0xE01EF) or o in (
            0x200B, 0x200C, 0x200D, 0xFEFF,
        ):
            changed = True
            continue
        # Supplementary plane pictographs / color emoji (U+1F000..U+1FFFF)
        if o >= 0x10000:
            changed = True
            continue
        # Miscellaneous symbols & dingbats lacking glyphs in text TTFs (☀️, ❄️, ⚡...)
        if (0x2600 <= o <= 0x27BF and ch != "✓") or (0x2300 <= o <= 0x23FF) or (0x2B00 <= o <= 0x2BFF):
            changed = True
            continue
        out.append(ch)
    if not changed:
        return s
    cleaned = "".join(out)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def _rtl_run_reorder(raw: str) -> str:
    """v8.23.0 — last-resort pure-Python direction guard if both vendored and
    pip bidi modules are forcibly blocked."""
    _RTL = ((0x0590, 0x05FF), (0x0600, 0x06FF), (0x0700, 0x074F), (0x0750, 0x077F),
            (0x08A0, 0x08FF), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF))
    chars = list(str(raw))

    def _is_rtl(ch: str) -> bool:
        o = ord(ch)
        return any(lo <= o <= hi for lo, hi in _RTL)

    out, run = [], []
    i, n = 0, len(chars)
    while i < n:
        ch = chars[i]
        if _is_rtl(ch):
            run.append(ch)
            i += 1
        elif ch in " \t\u00A0" and run:
            j = i
            while j < n and chars[j] in " \t\u00A0":
                j += 1
            if j < n and _is_rtl(chars[j]):
                run.extend(chars[i:j])
                i = j
            else:
                out.append("".join(reversed(run)))
                run = []
                out.append(ch)
                i += 1
        else:
            if run:
                out.append("".join(reversed(run)))
                run = []
            out.append(ch)
            i += 1
    if run:
        out.append("".join(reversed(run)))
    return "".join(out)


def _ar(txt: str, *, rtl: bool = False) -> str:
    """Shape Arabic for Pillow (`Layout.BASIC`): contextual forms + visual BiDi.

    * Strips unsupported emoji/variation selectors first (zero `▯` tofu).
    * Idempotent: already-shaped strings (carrying Presentation Forms with no
      raw `U+0600–U+06FF`) pass straight through without double-reversal.
    * When `rtl=True`, forces RTL paragraph base direction (`base_dir='R'`) so
      Arabic sentences that begin with a version/symbol (`v8.25.0 — ...` or
      `XAUUSD · M15 · كل الاستراتيجيات...`) read naturally right-to-left.
    """
    raw = _strip_canvas_tofu(str(txt))
    if not any(0x0600 <= ord(ch) <= 0x06FF for ch in raw):
        return raw
    try:
        from fysb.ui.vendor import arabic_reshaper as _vreshaper
        shaped = _vreshaper.reshape(raw)
    except Exception:
        try:
            import arabic_reshaper
            shaped = arabic_reshaper.reshape(raw)
        except Exception:
            _log.warning("arabic shaping unavailable on this host — RTL run-reorder fallback")
            return _rtl_run_reorder(raw)
    bdir = "R" if rtl else None
    try:
        from fysb.ui.vendor.bidi.algorithm import get_display as _vd
        return _vd(shaped, base_dir=bdir) if bdir else _vd(shaped)
    except Exception:
        pass
    try:
        from bidi.algorithm import get_display
        return get_display(shaped, base_dir=bdir) if bdir else get_display(shaped)
    except Exception:
        return _rtl_run_reorder(shaped)


# ---------------------------------------------------------------------------
# Luxury Canvas & Vector Ornament Primitives (shared across Royal PNG cards)
# ---------------------------------------------------------------------------

def _tint_fill(rgb: tuple, weight: float = 0.14, base: tuple = (12, 17, 28)) -> tuple[int, int, int, int]:
    """Opaque pre-blended dark-tinted RGBA fill safe on `ImageDraw.Draw(RGBA)`."""
    r = int(base[0] * (1.0 - weight) + rgb[0] * weight)
    g = int(base[1] * (1.0 - weight) + rgb[1] * weight)
    b = int(base[2] * (1.0 - weight) + rgb[2] * weight)
    return (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)), 255)


def save_luxury_png(img: "Image.Image") -> bytes:
    """Composite RGBA cleanly onto opaque obsidian before PNG export."""
    flat = Image.alpha_composite(Image.new("RGBA", img.size, BG_DARK), img)
    out = io.BytesIO()
    flat.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()


def draw_text_rtl(draw, right_x: float, y: float, text: str, *, font, fill,
                  rtl: bool = True, shadow: bool = False) -> float:
    """Shape `text` and draw it flush-right at `right_x`. Returns shaped width."""
    shaped = _ar(text, rtl=rtl)
    tw = draw.textlength(shaped, font=font)
    x0 = right_x - tw
    if shadow:
        draw.text((x0, y + 2), shaped, fill=(0, 0, 0, 130), font=font)
    draw.text((x0, y), shaped, fill=fill, font=font)
    return tw


def draw_text_center(draw, cx: float, y: float, text: str, *, font, fill,
                     rtl: bool = True, shadow: bool = False) -> float:
    """Shape `text` and draw it horizontally centered around `cx`."""
    shaped = _ar(text, rtl=rtl)
    tw = draw.textlength(shaped, font=font)
    x0 = cx - tw / 2.0
    if shadow:
        draw.text((x0, y + 2), shaped, fill=(0, 0, 0, 130), font=font)
    draw.text((x0, y), shaped, fill=fill, font=font)
    return tw


def wrap_ar_lines(draw, text: str, font, max_w: float, *, rtl: bool = True) -> list[str]:
    """Word-wrap an Arabic/mixed paragraph using exact shaped glyph metrics."""
    cleaned = _strip_canvas_tofu(str(text))
    words = cleaned.split()
    lines: list[str] = []
    cur = ""
    for w_ in words:
        cand = (cur + " " + w_).strip()
        if draw.textlength(_ar(cand, rtl=rtl), font=font) <= max_w or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w_
    if cur:
        lines.append(cur)
    return lines or [""]


def fit_ar_line(draw, text: str, font, max_w: float, *, rtl: bool = True) -> str:
    """Ellipsize a logical string BEFORE shaping so RTL order stays intact."""
    cleaned = _strip_canvas_tofu(str(text))
    if draw.textlength(_ar(cleaned, rtl=rtl), font=font) <= max_w:
        return cleaned
    out = cleaned
    while out and draw.textlength(_ar(out + "…", rtl=rtl), font=font) > max_w:
        out = out[:-1].rstrip()
    return (out + "…") if out else "…"


def build_luxury_backdrop(
    w: int,
    h: int,
    *,
    accent_rgb: tuple[int, int, int] = (212, 175, 55),
    grid_step: int = 56,
) -> tuple["Image.Image", "ImageDraw.ImageDraw"]:
    """Create a deep-obsidian gradient canvas with radial atmospheric glows,
    subtle architectural grid, and double bevelled Royal Gold framing."""
    img = Image.new("RGBA", (w, h), BG_TOP)
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        r = int(BG_TOP[0] + (BG_BOT[0] - BG_TOP[0]) * t)
        g = int(BG_TOP[1] + (BG_BOT[1] - BG_TOP[1]) * t)
        b = int(BG_TOP[2] + (BG_BOT[2] - BG_TOP[2]) * t)
        draw.line([(0, y), (w, y)], fill=(r, g, b, 255))

    # Dual radial atmospheric glows (warm gold top-right + accent bottom-left)
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for cx, cy, rad, rgb, peak in (
        (int(w * 0.84), int(h * 0.24), int(min(w, h) * 0.56), (212, 175, 55), 34),
        (int(w * 0.18), int(h * 0.80), int(min(w, h) * 0.50), accent_rgb, 28),
    ):
        steps = 18
        for i in range(steps, 0, -1):
            rr = int(rad * (i / steps))
            al = int(peak * ((1.0 - (i - 1) / steps) ** 1.85))
            gd.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(rgb[0], rgb[1], rgb[2], al))
    # Subtle architectural micro-grid
    for x in range(40, w - 20, grid_step):
        gd.line([(x, 16), (x, h - 16)], fill=(255, 255, 255, 5), width=1)
    for y in range(40, h - 20, grid_step):
        gd.line([(16, y), (w - 16, y)], fill=(255, 255, 255, 5), width=1)
    img.alpha_composite(glow)

    draw = ImageDraw.Draw(img)
    # Double bevelled Royal Gold outer frame + corner diamonds
    draw.rounded_rectangle([8, 8, w - 9, h - 9], radius=22, outline=(52, 66, 94, 220), width=2)
    draw.rounded_rectangle([14, 14, w - 15, h - 15], radius=18, outline=(212, 175, 55, 130), width=1)
    for dx, dy in ((24, 14), (w - 25, 14), (24, h - 15), (w - 25, h - 15)):
        draw.polygon([(dx, dy - 4), (dx + 4, dy), (dx, dy + 4), (dx - 4, dy)], fill=BORDER_GOLD)
    return img, draw


def paste_royal_crest(img: "Image.Image", cx: int, cy: int, size: int = 52) -> None:
    """2x-supersampled anti-aliased Royal Gold Shield + Crown + Spark crest."""
    scale = 2
    pad = 6
    box = (size + pad * 2) * scale
    patch = Image.new("RGBA", (box, box), (0, 0, 0, 0))
    d = ImageDraw.Draw(patch)
    ox = oy = box // 2
    r = (size * scale) // 2
    outer = [
        (ox, oy - r),
        (ox + int(r * 0.88), oy - int(r * 0.56)),
        (ox + int(r * 0.78), oy + int(r * 0.32)),
        (ox, oy + r),
        (ox - int(r * 0.78), oy + int(r * 0.32)),
        (ox - int(r * 0.88), oy - int(r * 0.56)),
    ]
    inner = [
        (ox, oy - int(r * 0.83)),
        (ox + int(r * 0.72), oy - int(r * 0.45)),
        (ox + int(r * 0.63), oy + int(r * 0.25)),
        (ox, oy + int(r * 0.82)),
        (ox - int(r * 0.63), oy + int(r * 0.25)),
        (ox - int(r * 0.72), oy - int(r * 0.45)),
    ]
    d.polygon(outer, fill=(212, 175, 55, 255), outline=(255, 228, 132, 255))
    d.polygon(inner, fill=(11, 16, 28, 255), outline=(168, 134, 38, 255))
    cr_y = oy - int(r * 0.12)
    crown = [
        (ox - int(r * 0.42), cr_y),
        (ox - int(r * 0.48), cr_y - int(r * 0.34)),
        (ox - int(r * 0.18), cr_y - int(r * 0.14)),
        (ox, cr_y - int(r * 0.46)),
        (ox + int(r * 0.18), cr_y - int(r * 0.14)),
        (ox + int(r * 0.48), cr_y - int(r * 0.34)),
        (ox + int(r * 0.42), cr_y),
    ]
    d.polygon(crown, fill=GOLD_SOFT)
    d.rectangle([ox - int(r * 0.42), cr_y + 2, ox + int(r * 0.42), cr_y + max(4, int(r * 0.11))],
                fill=BORDER_GOLD)
    # Upward bullish chevron inside lower shield
    d.line([
        (ox - int(r * 0.34), oy + int(r * 0.38)),
        (ox, oy + int(r * 0.12)),
        (ox + int(r * 0.34), oy + int(r * 0.38)),
    ], fill=GOLD_SOFT, width=max(3, r // 7))
    resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
    smooth = patch.resize((size + pad * 2, size + pad * 2), resample=resample)
    img.alpha_composite(smooth, (cx - (size // 2) - pad, cy - (size // 2) - pad))


def paste_vector_icon(img: "Image.Image", kind: str, cx: int, cy: int,
                      size: int = 22, color: tuple = GOLD_SOFT) -> None:
    """2x-supersampled crisp vector icon (`sun`, `winter`, `clock`, `diamond`, `shield`)."""
    scale = 2
    box = (size + 8) * scale
    patch = Image.new("RGBA", (box, box), (0, 0, 0, 0))
    d = ImageDraw.Draw(patch)
    ox = oy = box // 2
    r = (size * scale) // 2
    c_rgba = (color[0], color[1], color[2], 255)
    w_stroke = max(3, r // 4)

    if kind == "sun":
        cr = int(r * 0.46)
        d.ellipse([ox - cr, oy - cr, ox + cr, oy + cr], fill=c_rgba)
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            x1, y1 = ox + int(math.cos(rad) * r * 0.64), oy + int(math.sin(rad) * r * 0.64)
            x2, y2 = ox + int(math.cos(rad) * r * 0.96), oy + int(math.sin(rad) * r * 0.96)
            d.line([(x1, y1), (x2, y2)], fill=c_rgba, width=w_stroke)
    elif kind == "winter":
        for deg in (0, 60, 120):
            rad = math.radians(deg)
            dx, dy = int(math.cos(rad) * r * 0.92), int(math.sin(rad) * r * 0.92)
            d.line([(ox - dx, oy - dy), (ox + dx, oy + dy)], fill=c_rgba, width=w_stroke)
        d.ellipse([ox - 4, oy - 4, ox + 4, oy + 4], fill=c_rgba)
    elif kind == "clock":
        d.ellipse([ox - r, oy - r, ox + r, oy + r], outline=c_rgba, width=w_stroke)
        d.line([(ox, oy), (ox, oy - int(r * 0.56))], fill=c_rgba, width=w_stroke)
        d.line([(ox, oy), (ox + int(r * 0.44), oy + int(r * 0.22))], fill=c_rgba, width=w_stroke)
    else:  # diamond
        dr = int(r * 0.68)
        d.polygon([(ox, oy - dr), (ox + dr, oy), (ox, oy + dr), (ox - dr, oy)], fill=c_rgba)

    resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
    smooth = patch.resize((size + 8, size + 8), resample=resample)
    img.alpha_composite(smooth, (cx - (size + 8) // 2, cy - (size + 8) // 2))


def latest_remote_release() -> dict | None:
    """{tag,title} of the newest published GitHub release that IS newer than
    the running version — or None (up-to-date / offline / rate-limited)."""
    import time
    now = time.monotonic()
    with _CACHE_LOCK:
        if _CACHE["data"] is not None and now - _CACHE["at"] < _CACHE_TTL:
            return _CACHE["data"]
    try:
        import updater
        rel = updater.latest_release()
        tag = str((rel or {}).get("tag") or "")
        if tag and updater.is_newer(tag, config.VERSION):
            data = {"tag": tag, "title": str((rel or {}).get("title") or "")}
        else:
            data = None
    except Exception:
        data = None
    with _CACHE_LOCK:
        _CACHE["data"] = data
        _CACHE["at"] = now
    return data


def reset_cache() -> None:
    with _CACHE_LOCK:
        _CACHE["data"] = None
        _CACHE["at"] = 0.0


def render_update_emblem(local_version: str, remote_tag: str, remote_title: str = "") -> bytes | None:
    """The ultra-luxury «لديك إصدار جديد — اضغط للتحديث» banner (1000×520 PNG)."""
    if not PIL_AVAILABLE:
        return None
    W, H = 1000, 520
    img, draw = build_luxury_backdrop(W, H, accent_rgb=(22, 199, 132))

    f_brand = _load_font(19, "bold")
    f_tag = _load_font(15, "semi")
    f_big = _load_font(44, "bold")
    f_ver = _load_font(28, "bold")
    f_sub = _load_font(17, "med")
    f_foot = _load_font(14, "reg")
    f_badge = _load_font(20, "bold")

    # Header band inside royal frame
    draw.rounded_rectangle([16, 16, W - 17, 88], radius=14, fill=(12, 17, 28, 235))
    draw.line([(26, 16), (280, 16)], fill=BORDER_GOLD, width=3)
    draw.line([(W - 280, 16), (W - 26, 16)], fill=BORDER_GOLD, width=3)
    draw.line([(16, 88), (W - 17, 88)], fill=(212, 175, 55, 160), width=2)

    paste_royal_crest(img, 50, 52, size=42)
    draw = ImageDraw.Draw(img)
    draw.text((82, 30), "FOREXYEMENI  ·  ROYAL  UPDATE", fill=BORDER_GOLD, font=f_brand)
    draw.text((83, 56), "INSTITUTIONAL SELF-UPDATE ENGINE", fill=TEXT_MUTED, font=_load_font(12, "reg"))

    pill_hdr = _ar("تحديث رسمي موثق")
    ph_w = draw.textlength(pill_hdr, font=f_tag)
    draw.rounded_rectangle([W - 44 - ph_w - 28, 32, W - 36, 72], radius=12,
                           fill=_tint_fill(GREEN, 0.14), outline=GREEN, width=2)
    draw.text((W - 40 - ph_w - 10, 39), pill_hdr, fill=GREEN, font=f_tag)

    # Centered Arabic Hero Headline
    draw_text_center(draw, W / 2, 102, "لديك إصدار جديد", font=f_big, fill=GOLD_SOFT, shadow=True)

    # Two luxury version medallions (RTL flow: Current on right -> New on left, or symmetrical center)
    mw, mh, my = 310, 104, 184
    mx_left = 128
    mx_right = W - 128 - mw

    # Left medallion: New Release (highlighted in Royal Gold)
    draw.rounded_rectangle([mx_left, my, mx_left + mw, my + mh], radius=16,
                           fill=(24, 34, 52, 245), outline=BORDER_GOLD, width=2)
    draw_text_center(draw, mx_left + mw / 2, my + 14, "الإصدار الجديد", font=f_sub, fill=GOLD_SOFT)
    new_v = f"v{str(remote_tag).lstrip('vV')}"
    draw_text_center(draw, mx_left + mw / 2, my + 48, new_v, font=f_ver, fill=GOLD_SOFT, rtl=False)

    # Center RTL upgrade arrow (Right -> Left, matching Arabic flow from Current to New)
    ay = my + mh // 2
    ax_r = mx_right - 22
    ax_l = mx_left + mw + 22
    draw.line([(ax_r, ay), (ax_l + 18, ay)], fill=BORDER_GOLD, width=4)
    draw.polygon([(ax_l + 22, ay - 11), (ax_l + 22, ay + 11), (ax_l, ay)], fill=GOLD_SOFT)

    # Right medallion: Current Local Version
    draw.rounded_rectangle([mx_right, my, mx_right + mw, my + mh], radius=16,
                           fill=(16, 22, 35, 240), outline=(56, 70, 98, 255), width=2)
    draw_text_center(draw, mx_right + mw / 2, my + 14, "النسخة الحالية", font=f_sub, fill=TEXT_MUTED)
    cur_v = f"v{str(local_version).lstrip('vV')}"
    draw_text_center(draw, mx_right + mw / 2, my + 48, cur_v, font=f_ver, fill=TEXT_LIGHT, rtl=False)

    # Royal Emerald CTA Pill
    pill = _ar("اضغط للتحديث الآن")
    pw = draw.textlength(pill, font=f_badge)
    px0 = int((W - pw - 72) // 2)
    draw.rounded_rectangle([px0, 318, int(px0 + pw + 72), 376], radius=16,
                           fill=GREEN, outline=(180, 255, 220, 180), width=2)
    draw.text((px0 + 36, 332), pill, fill=(8, 18, 14, 255), font=f_badge)

    # Release Title (fitted BEFORE shaping, centered cleanly)
    title_txt = str(remote_title or "").strip()
    if title_txt:
        fitted = fit_ar_line(draw, title_txt, f_sub, W - 96, rtl=True)
        draw_text_center(draw, W / 2, 398, fitted, font=f_sub, fill=TEXT_LIGHT, rtl=True)

    # Bottom luxury signature strip
    draw.line([(36, H - 56), (W - 36, H - 56)], fill=(212, 175, 55, 70), width=1)
    draw.text((38, H - 42), f"FOREXYEMENI  ·  ROYAL UPDATE CHANNEL  ·  {config.BOT_SIGNATURE}",
              fill=BORDER_GOLD, font=f_foot)
    draw_text_rtl(draw, W - 38, H - 44, "تحديث آمن وموثق مباشرة من المستودع الرسمي",
                  font=f_foot, fill=TEXT_MUTED)

    return save_luxury_png(img)


async def admin_update_banner() -> tuple[str, bytes | None]:
    """(text_line, png|None) for the admin home card."""
    rel = await __import__("fysb.handlers.common", fromlist=["afn"]).afn.run(
        latest_remote_release)
    if not rel:
        return "", None
    tag = str(rel["tag"]).lstrip("vV")
    line = (f"🚨 <b>لديك إصدار جديد:</b> <code>v{tag}</code> — "
            "اضغط للتحديث من لوحة التحديثات بالأسفل")
    try:
        png = await __import__("fysb.handlers.common", fromlist=["afn"]).afn.run(
            render_update_emblem, config.VERSION, str(rel["tag"]), rel.get("title") or "")
    except Exception:
        png = None
    return line, png
