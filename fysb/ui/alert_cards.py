"""«بطاقات التنبيهات الملكية» — v8.24.0, the luxury market-alert PNG cards.

Owner decree: «بطاقة فاخرة جداً لبداية اليوم الجديد وافتتاح السوق» telling
everyone to preserve capital and manage risks. Every card is generated 100%
locally with the v8.23.0 royal typography (Amiri — full Arabic presentation
coverage) and the house style source (update_emblem). Never an external
service; None when Pillow is missing — the text caption still ships.
"""
from __future__ import annotations

import io

from fysb.ui.update_emblem import (
    BG_DARK, BORDER_GOLD, GREEN, HEADER_BG, GOLD_SOFT, PIL_AVAILABLE,
    TEXT_LIGHT, TEXT_MUTED, _ar, _load_font,
)

try:
    from PIL import Image, ImageDraw
except Exception:                                    # pragma: no cover
    PIL_AVAILABLE = False

_AMBER = (232, 168, 56, 255)
_PANEL = (16, 21, 34, 255)
_MUTED_PANEL = (30, 42, 62, 255)

_KIND_ACCENT = {
    "open": GREEN,
    "close": _AMBER,
    "weekly_open": GREEN,
    "weekly_close": _AMBER,
    "daily_capital": GOLD_SOFT,
}


def _wrap(draw, text: str, font, max_w: float) -> list[str]:
    words = str(text).split()
    lines: list[str] = []
    cur = ""
    for w_ in words:
        cand = (cur + " " + w_).strip()
        if draw.textlength(_ar(cand), font=font) <= max_w or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w_
    if cur:
        lines.append(cur)
    return lines or [""]


def render_market_alert_card(*, kind: str = "open", headline: str, center: str = "",
                             mecca_line: str = "", dst_note: str = "",
                             body_lines: tuple[str, ...] = (), footer: str = "") -> bytes | None:
    """One flexible luxury card for every alert kind — 1000×560, royal frame,
    the accent colour follows the honour (green opens, amber closes, gold
    daily). Returns None when Pillow is missing (the caption still ships)."""
    if not PIL_AVAILABLE:
        return None
    W, H = 1000, 560
    accent = _KIND_ACCENT.get(str(kind or "").lower(), GREEN)
    img = Image.new("RGBA", (W, H), BG_DARK)
    draw = ImageDraw.Draw(img)

    # the house frame (same voice as the update emblem)
    draw.rounded_rectangle([6, 6, W - 7, H - 7], radius=20, outline=(46, 56, 80, 255), width=2)
    draw.rounded_rectangle([10, 10, W - 11, H - 11], radius=16, outline=(212, 175, 55, 70), width=1)
    draw.rectangle([12, 12, W - 13, 92], fill=HEADER_BG)
    draw.line([(12, 12), (240, 12)], fill=BORDER_GOLD, width=3)
    draw.line([(W - 240, 12), (W - 13, 12)], fill=BORDER_GOLD, width=3)
    draw.line([(12, 92), (W - 13, 92)], fill=BORDER_GOLD, width=2)

    f_brand = _load_font(22, "bold")
    f_head = _load_font(46, "bold")
    f_sub = _load_font(20, "reg")
    f_body = _load_font(24, "bold")
    f_note = _load_font(17, "reg")

    draw.text((28, 26), "FOREXYEMENI  ·  ROYAL  MARKET  ALERTS", fill=BORDER_GOLD, font=f_brand)
    draw.text((28, 112), _ar(headline), fill=accent, font=f_head)

    y = 196
    if center:
        label = _ar(center)
        bbox = draw.textbbox((0, 0), label, font=f_sub)
        pw = bbox[2] - bbox[0]
        draw.rounded_rectangle([28, y, 28 + pw + 44, y + 44], radius=12,
                               fill=_MUTED_PANEL, outline=accent, width=2)
        draw.text((50, y + 10), label, fill=TEXT_LIGHT, font=f_sub)
        y += 62
    if mecca_line:
        draw.text((28, y), _ar(mecca_line), fill=GOLD_SOFT, font=f_body)
        y += 44
    if dst_note:
        draw.text((28, y), _ar(dst_note), fill=TEXT_MUTED, font=f_note)
        y += 34

    y += 12
    f_body_lines = _load_font(21, "reg")
    for ln in body_lines:
        for piece in _wrap(draw, ln, f_body_lines, W - 96):
            if y > H - 130:                       # v8.25.0 (A5): never collide with the footer
                break
            draw.text((28, y), _ar(piece), fill=TEXT_LIGHT, font=f_body_lines)
            y += 32
        if y > H - 130:
            break
        y += 6

    if footer:
        # v8.24.1 polish — brand in gold, the royal tail muted (never twice)
        f_foot = _load_font(17, "reg")
        pieces = footer.split("·")
        brand_txt = pieces[0].strip()
        tail_txt = "·".join(pieces[1:]).strip()
        draw.text((28, H - 72), _ar(brand_txt), fill=BORDER_GOLD, font=f_foot)
        if tail_txt:
            wrapped_tail = _wrap(draw, tail_txt, f_foot, W - 96)
            draw.text((28, H - 44), _ar(wrapped_tail[0]), fill=TEXT_MUTED, font=f_foot)

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()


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
        footer = "FOREXYEMENI · ROYAL MARKET ALERTS · " + dst
    elif code == "weekly_close":
        headline = "إغلاق السوق الأسبوعي"
        center = "الأسواق العالمية — راحة نهاية الأسبوع"
        body = ("أُغلقت صفقات الأسبوع وفق الخطة — راجع أداءك بأرقام لا بمشاعر",
                "السوق يلتفت أنفاسه حتى الافتتاح الأسبوعي القادم")
        footer = "FOREXYEMENI · ROYAL MARKET ALERTS · " + dst
    elif code == "daily_capital":
        headline = "بداية يوم تداول جديد"
        center = "أول جلسة اليوم — سيدني تفتح يوم التداول"
        body = _DAILY_BODY
        footer = _DAILY_FOOTER
    else:
        center_key = code.rsplit("_", 1)[0]
        is_open = code.endswith("_open")
        headline = f"{'افتتاح' if is_open else 'إغلاق'} جلسة {ar.split()[-1] if ar else ''}".strip()
        center = f"{ev.get('ar', '')} — {'بدأت الآن' if is_open else 'أُغلقت الآن'}"
        body = (f"{mecca} — التوقيت الحقيقي للمركز عبر قاعدة المناطق الزمنية",
                "التزم خطة اليوم: لا دخول بلا نموذج مكتمل 100%")
        footer = "FOREXYEMENI · ROYAL MARKET ALERTS · " + dst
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
