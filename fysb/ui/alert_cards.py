"""«بطاقات التنبيهات الملكية» — v8.24.0 / v8.25.0, ultra-luxury market-alert PNGs.

Every card is generated 100% locally with the v8.25.0 Royal Typography Engine
(`IBMPlexSansArabic` + `Layout.BASIC` libraqm-immunity + zero-tofu sanitizer +
true right-to-left Arabic hierarchy + 2x-supersampled vector emblems).
Never an external service; returns None only when Pillow is unavailable.
"""
from __future__ import annotations

import io

from fysb import config
from fysb.ui.update_emblem import (
    BORDER_GOLD,
    GOLD_SOFT,
    GREEN,
    PIL_AVAILABLE,
    TEXT_LIGHT,
    TEXT_MUTED,
    _ar,
    _load_font,
    _strip_canvas_tofu,
    _tint_fill,
    build_luxury_backdrop,
    draw_text_rtl,
    fit_ar_line,
    paste_royal_crest,
    paste_vector_icon,
    save_luxury_png,
    wrap_ar_lines,
)

try:
    from PIL import Image, ImageDraw
except Exception:                                    # pragma: no cover
    PIL_AVAILABLE = False

_AMBER = (240, 176, 62, 255)
_GLASS_PANEL = (14, 20, 34, 232)
_PILL_BG = (22, 31, 49, 242)

_KIND_ACCENT = {
    "open": GREEN,
    "close": _AMBER,
    "weekly_open": GREEN,
    "weekly_close": _AMBER,
    "daily_capital": GOLD_SOFT,
}

_KIND_TAG_AR = {
    "daily_capital": "ميثاق حماية رأس المال",
    "weekly_open": "افتتاح الأسبوع التداولي",
    "weekly_close": "ختام الأسبوع التداولي",
    "open": "افتتاح جلسة عالمية",
    "close": "إغلاق جلسة عالمية",
}


def _wrap(draw, text: str, font, max_w: float) -> list[str]:
    return wrap_ar_lines(draw, text, font, max_w, rtl=True)


def _draw_ambient_seal(img: "Image.Image", cx: int, cy: int, accent: tuple) -> None:
    """Subtle luxury geometric seal on the left side to balance the RTL hero."""
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    rgb = (accent[0], accent[1], accent[2])
    for r, al, w in ((108, 22, 2), (82, 32, 1), (56, 26, 1)):
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(rgb[0], rgb[1], rgb[2], al), width=w)
    # 8-point subtle geometric star outline
    s1, s2 = 66, 46
    d.rectangle([cx - s2, cy - s2, cx + s2, cy + s2], outline=(212, 175, 55, 22), width=1)
    d.polygon([(cx, cy - s1), (cx + s1, cy), (cx, cy + s1), (cx - s1, cy)],
              outline=(212, 175, 55, 28))
    img.alpha_composite(overlay)
    paste_royal_crest(img, cx, cy, size=58)


def render_market_alert_card(*, kind: str = "open", headline: str, center: str = "",
                             mecca_line: str = "", dst_note: str = "",
                             body_lines: tuple[str, ...] = (), footer: str = "") -> bytes | None:
    """Ultra-luxury 1200×680 HD Arabic Market Alert Card (100% RTL hierarchy)."""
    if not PIL_AVAILABLE:
        return None

    W, H = 1200, 680
    k_key = str(kind or "open").lower()
    accent = _KIND_ACCENT.get(k_key, GREEN)
    accent_rgb = (accent[0], accent[1], accent[2])
    tag_ar = _KIND_TAG_AR.get(k_key, _KIND_TAG_AR["open"])

    img, draw = build_luxury_backdrop(W, H, accent_rgb=accent_rgb)

    # ---- Top Royal Masthead (y = 18..102) ----
    draw.rounded_rectangle([18, 18, W - 19, 102], radius=16, fill=(11, 16, 27, 238))
    draw.line([(30, 18), (340, 18)], fill=BORDER_GOLD, width=3)
    draw.line([(W - 340, 18), (W - 30, 18)], fill=BORDER_GOLD, width=3)
    draw.line([(18, 102), (W - 19, 102)], fill=(212, 175, 55, 165), width=2)

    paste_royal_crest(img, 58, 60, size=48)
    draw = ImageDraw.Draw(img)

    f_brand = _load_font(21, "bold")
    f_brand_sub = _load_font(12, "reg")
    f_tag = _load_font(16, "semi")
    f_head = _load_font(48, "bold")
    f_center = _load_font(21, "semi")
    f_clock = _load_font(20, "semi")
    f_dst = _load_font(17, "med")
    f_body = _load_font(22, "med")
    f_foot_b = _load_font(17, "bold")
    f_foot = _load_font(17, "semi")

    draw.text((94, 34), "FOREXYEMENI  ·  ROYAL  MARKET  ALERTS", fill=BORDER_GOLD, font=f_brand)
    draw.text((95, 65), f"INSTITUTIONAL SESSION & RISK DESK  ·  {config.BOT_SIGNATURE}",
              fill=TEXT_MUTED, font=f_brand_sub)

    # Top-right Arabic category pill
    tag_shaped = _ar(tag_ar)
    tag_w = draw.textlength(tag_shaped, font=f_tag)
    tp_x0 = int(W - 44 - tag_w - 36)
    draw.rounded_rectangle([tp_x0, 38, W - 44, 82], radius=13,
                           fill=_tint_fill(accent, 0.14),
                           outline=accent, width=2)
    draw.text((tp_x0 + 18, 46), tag_shaped, fill=accent, font=f_tag)

    # Subtle decorative geometric seal on the far left of the hero zone
    _draw_ambient_seal(img, 148, 224, accent)
    draw = ImageDraw.Draw(img)

    # ---- Right-Aligned RTL Hero Block ----
    rx = W - 52
    head_clean = fit_ar_line(draw, headline, f_head, W - 310, rtl=True)
    draw_text_rtl(draw, rx, 118, head_clean, font=f_head, fill=accent, rtl=True, shadow=True)

    y = 200
    if center:
        c_clean = fit_ar_line(draw, center, f_center, W - 320, rtl=True)
        c_shaped = _ar(c_clean, rtl=True)
        cw = draw.textlength(c_shaped, font=f_center)
        px0 = int(rx - cw - 54)
        draw.rounded_rectangle([px0, y, rx, y + 48], radius=14,
                               fill=_PILL_BG, outline=accent, width=2)
        # Luminous status indicator orb on the right of the RTL pill
        draw.ellipse([rx - 26, y + 18, rx - 14, y + 30], fill=accent)
        draw.text((px0 + 20, y + 9), c_shaped, fill=TEXT_LIGHT, font=f_center)
        y += 62

    # ---- Mecca Clock & DST Twin Badges Row (100% Vector Icons, Zero Tofu) ----
    badge_right = rx
    if mecca_line:
        m_shaped = _ar(mecca_line, rtl=True)
        mw = draw.textlength(m_shaped, font=f_clock)
        bx0 = int(badge_right - mw - 56)
        draw.rounded_rectangle([bx0, y, badge_right, y + 44], radius=12,
                               fill=(24, 31, 46, 240), outline=(212, 175, 55, 145), width=1)
        paste_vector_icon(img, "clock", badge_right - 22, y + 22, size=18, color=GOLD_SOFT)
        draw = ImageDraw.Draw(img)
        draw.text((bx0 + 18, y + 8), m_shaped, fill=GOLD_SOFT, font=f_clock)
        badge_right = bx0 - 14

    if dst_note:
        is_winter = ("شتو" in dst_note) or ("❄️" in dst_note)
        dst_clean = _strip_canvas_tofu(dst_note)
        if dst_clean:
            d_shaped = _ar(dst_clean, rtl=True)
            dw = draw.textlength(d_shaped, font=f_dst)
            dx0 = int(badge_right - dw - 52)
            if dx0 >= 250:
                draw.rounded_rectangle([dx0, y + 2, badge_right, y + 42], radius=11,
                                       fill=(18, 25, 40, 225), outline=(64, 82, 114, 180), width=1)
                ico_kind = "winter" if is_winter else "sun"
                ico_col = (125, 211, 252, 255) if is_winter else GOLD_SOFT
                paste_vector_icon(img, ico_kind, badge_right - 20, y + 22, size=17, color=ico_col)
                draw = ImageDraw.Draw(img)
                draw.text((dx0 + 16, y + 9), d_shaped, fill=TEXT_MUTED, font=f_dst)

    # ---- Institutional Principles Glass Panel (Body Lines) ----
    panel_top = max(y + 58, 326)
    panel_bot = H - 94
    draw.rounded_rectangle([48, panel_top, W - 48, panel_bot], radius=18,
                           fill=(13, 19, 32, 255), outline=(54, 70, 100, 255), width=1)
    # Subtle royal gold corner accents on the left side of the panel
    draw.line([(62, panel_top), (132, panel_top)], fill=BORDER_GOLD, width=2)
    draw.line([(62, panel_bot), (132, panel_bot)], fill=BORDER_GOLD, width=2)
    # Right-edge luminous RTL accent bar
    draw.rounded_rectangle([W - 54, panel_top + 16, W - 48, panel_bot - 16],
                           radius=3, fill=accent)

    wrapped_blocks: list[list[str]] = []
    max_body_w = W - 164
    for ln in body_lines:
        if str(ln).strip():
            wrapped_blocks.append(_wrap(draw, ln, f_body, max_body_w))

    total_lines = sum(len(b) for b in wrapped_blocks)
    line_step = 36 if total_lines <= 4 else 31
    group_gap = 12 if total_lines <= 4 else 6
    content_h = total_lines * line_step + max(0, len(wrapped_blocks) - 1) * group_gap
    avail_h = (panel_bot - panel_top) - 28
    by = panel_top + 14 + max(0, (avail_h - content_h) // 2)

    for block in wrapped_blocks:
        for li, piece in enumerate(block):
            if by + 28 > panel_bot - 8:
                break
            if li == 0:
                paste_vector_icon(img, "diamond", W - 74, by + 16, size=12, color=accent)
                draw = ImageDraw.Draw(img)
            draw_text_rtl(draw, W - 94, by, piece, font=f_body, fill=TEXT_LIGHT, rtl=True)
            by += line_step
        by += group_gap

    # ---- Bottom Luxury Signature Bar ----
    foot_y = H - 74
    draw.line([(48, foot_y), (W - 48, foot_y)], fill=(212, 175, 55, 85), width=1)

    pieces = [p.strip() for p in str(footer or "").split("·") if p.strip()]
    brand_txt = pieces[0] if pieces else config.BRAND
    tail_txt = "  ·  ".join(pieces[1:]) if len(pieces) > 1 else ""

    # Left: Brand + handle
    b_clean = _strip_canvas_tofu(brand_txt)
    if any(0x0600 <= ord(c) <= 0x06FF for c in b_clean):
        draw_text_rtl(draw, rx, foot_y + 20, footer, font=f_foot, fill=GOLD_SOFT, rtl=True)
    else:
        left_sig = f"{b_clean}  ·  {config.BOT_SIGNATURE}"
        draw.text((52, foot_y + 22), left_sig, fill=BORDER_GOLD, font=f_foot_b)
        if tail_txt:
            fitted_tail = fit_ar_line(draw, tail_txt, f_foot, W - 470, rtl=True)
            draw_text_rtl(draw, rx, foot_y + 20, fitted_tail, font=f_foot, fill=GOLD_SOFT, rtl=True)

    return save_luxury_png(img)


def _caption(headline: str, center: str, mecca_line: str, dst_note: str,
             body: tuple[str, ...]) -> str:
    parts = [f"👑 <b><u>{headline}</u></b>"]
    if center:
        parts.append(f"▎🏛 <b>{center}</b>")
    if mecca_line:
        parts.append(f"▎🕒 {mecca_line}")
    if dst_note:
        parts.append(f"▎{dst_note}")
    for b in body:
        parts.append(f"▎{b}")
    return "\n".join(parts)


_DAILY_BODY = (
    "يوم تداول جديد يبدأ — القرار المؤسسي الأول هو حماية رأس المال",
    "حدّد مخاطرك قبل فرصك: لا صفقة تتجاوز مخاطرة باقتك المقررة",
    "الصمت أمام الفرص غير المكتملة هو أرقى ما يمتلكه المحترف",
)
_DAILY_FOOTER = "FOREXYEMENI · إدارة المخاطر أولاً · البقاء أغلى من أي فرصة"


def card_for_event(ev: dict) -> tuple[bytes | None, str]:
    """(png|None, html_caption) for one due event dict from market_clock."""
    code = str(ev.get("code") or "")
    ar = str(ev.get("ar") or "")
    mecca = str(ev.get("mecca") or "")
    dst = str(ev.get("dst") or "")
    kind = "close" if code.endswith("_close") or code == "weekly_close" else "open"
    if code == "weekly_open":
        headline = "افتتاح السوق الأسبوعي"
        center = "الأسواق العالمية — أسبوع تداول جديد"
        body = ("جلسة سيدني تفتح الأسبوع أولاً ثم تتوالى الجلسات: طوكيو · لندن · نيويورك",
                "ابدأ أسبوعك بخطة محكمة — المخاطرة المضبوطة قبل الطموح")
        footer = "FOREXYEMENI · خطة مدروسة ومخاطرة منضبطة · توقيت مكة الرسمي"
    elif code == "weekly_close":
        headline = "إغلاق السوق الأسبوعي"
        center = "الأسواق العالمية — راحة نهاية الأسبوع"
        body = ("أُغلقت صفقات الأسبوع وفق الخطة — راجع أداءك بأرقام لا بمشاعر",
                "السوق يلتقط أنفاسه حتى الافتتاح الأسبوعي القادم")
        footer = "FOREXYEMENI · مراجعة الأداء بأرقام لا بمشاعر · توقيت مكة الرسمي"
    elif code == "daily_capital":
        headline = "بداية يوم تداول جديد"
        center = "أول جلسة اليوم — سيدني تفتح يوم التداول"
        body = _DAILY_BODY
        footer = _DAILY_FOOTER
    else:
        is_open = code.endswith("_open")
        headline = f"{'افتتاح' if is_open else 'إغلاق'} جلسة {ar.split()[-1] if ar else ''}".strip()
        center = f"{ev.get('ar', '')} — {'بدأت الآن' if is_open else 'أُغلقت الآن'}"
        body = (f"{mecca} — التوقيت الحقيقي للمركز عبر قاعدة المناطق الزمنية",
                "التزم خطة اليوم: لا دخول بلا نموذج مكتمل 100%")
        footer = "FOREXYEMENI · الانضباط المؤسسي قبل كل قرار · توقيت مكة الرسمي"
    png = render_market_alert_card(kind=code if code in ("weekly_open", "weekly_close", "daily_capital") else kind,
                                   headline=headline, center=center, mecca_line=mecca,
                                   dst_note=dst, body_lines=body, footer=footer)
    cap = _caption(headline, center, mecca, dst, body)
    return png, cap


def render_preview(kind: str, mecca_line: str = "الأحد 22:00 بتوقيت مكة") -> tuple[bytes | None, str]:
    """The admin centre's one-tap preview cards (the exact production render)."""
    ev = {"code": kind, "ar": kind, "mecca": mecca_line,
          "dst": "☀️ التوقيت الصيفي مفعّل في المركز"}
    return card_for_event(ev)
