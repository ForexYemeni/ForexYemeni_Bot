"""v8.17.0 — «البطاقات الملكية للتقارير» — the luxury royal report cards.

One house style for the REAL backtest card and the WATCHED-PAPER card:
double gold frame, dark royal panel, metric tiles, per-strategy rows,
Arabic shaped locally (Pillow + arabic_reshaper) — never an external service.

v8.17.4 — «التصميم المؤسسي الجديد» (the owner's decree: «أسوأ تصميم للباك
تست» is dead forever):
  * NO emoji inside the canvas — the system font has no such glyphs and they
    rendered as tofu boxes (□) on the owner's card;
  * 12 metric tiles in 3 royal rows of 4 (wider tiles, bigger numbers);
  * a real TABLE: gold header row, zebra body, PF/avgR colour-coded honestly
    (green ≥ 1 · soft red < 1 · muted when no trades);
  * the assumptions footer is WRAPPED and right-aligned — nothing is ever
    truncated or overlapped again; the height is computed from the content.
Every card carries the honesty footer: نتائج تاريخية ليست ضماناً للمستقبل —
الدرجة استيفاء شروط وليست احتمال فوز ولا ضمان ربح.
"""
from __future__ import annotations

import io

from fysb import config
from fysb.ui.update_emblem import (  # one style source
    BG_DARK, PANEL_BG, HEADER_BG, BORDER_GOLD, GOLD_SOFT, TEXT_LIGHT,
    TEXT_MUTED, GREEN, _load_font, _ar, PIL_AVAILABLE,
)

W = 1000
_GREEN = (22, 199, 132, 255)
_SOFT_RED = (232, 116, 116, 255)
_ZEBRA_A = (17, 22, 34, 255)
_ZEBRA_B = (13, 17, 26, 255)
_GRID = (38, 46, 64, 255)


def _fmt(x: float) -> str:
    try:
        v = float(x)
        return f"{v:g}"
    except (TypeError, ValueError):
        return str(x)


def _fit_line(draw, text: str, font, max_w: float) -> str:
    """One line, honestly ellipsized — never overflowing the card.
    v8.23.0 — measure the SHAPED string (what is actually drawn)."""
    if draw.textlength(_ar(text), font=font) <= max_w:
        return text
    out = text
    while out and draw.textlength(_ar(out + "…"), font=font) > max_w:
        out = out[:-1]
    return out + "…"


def _wrap_ar(draw, text: str, font, max_w: float) -> list[str]:
    """Wrap a (mostly Arabic) paragraph into lines that truly fit the card —
    the v8.17.0-era footer was one long line that got cut at the edge.
    v8.23.0 — measure the SHAPED candidate (_ar), because that is exactly what
    gets drawn: shaped width can differ from the raw string (Amiri metrics)."""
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


def _pf_color(pf, avg_r=None) -> tuple:
    """Honest colour semantics: green when the math is above water, soft red
    when below, muted when there is nothing to judge (no trades)."""
    try:
        pfv = float(pf)
    except (TypeError, ValueError):
        return TEXT_LIGHT
    if pfv <= 0 and (avg_r is None or float(avg_r or 0) == 0):
        return TEXT_MUTED
    return _GREEN if pfv >= 1.0 else _SOFT_RED


def _shell(title_ar: str, subtitle: str, tiles_rows: int, n_rows: int,
           footer_lines: int) -> tuple:
    """The double-gold royal shell with a height computed from the content —
    nothing is ever overlapped or cut."""
    from PIL import Image, ImageDraw
    tiles_h = tiles_rows * 92 + (10 if tiles_rows else 0)
    table_h = (44 if n_rows else 0) + n_rows * 46
    footer_h = footer_lines * 24 + 64
    H = 200 + tiles_h + 14 + table_h + 16 + footer_h
    img = Image.new("RGBA", (W, H), BG_DARK)
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([6, 6, W - 7, H - 7], radius=20, outline=(46, 56, 80, 255), width=2)
    draw.rounded_rectangle([10, 10, W - 11, H - 11], radius=16, outline=(212, 175, 55, 70), width=1)
    draw.rectangle([12, 12, W - 13, 86], fill=HEADER_BG)
    draw.line([(12, 12), (240, 12)], fill=BORDER_GOLD, width=3)
    draw.line([(W - 240, 12), (W - 13, 12)], fill=BORDER_GOLD, width=3)
    draw.line([(12, 86), (W - 13, 86)], fill=BORDER_GOLD, width=2)
    draw.text((28, 26), "FOREXYENI  REPORTS", fill=BORDER_GOLD,
              font=_load_font(20, "bold"))
    draw.text((28, 100), _ar(title_ar), fill=GOLD_SOFT, font=_load_font(38, "bold"))
    sub_f = _load_font(16, "reg")
    # shape the mixed Arabic/Latin line ONCE like everything else on the card —
    # raw Arabic in DejaVu renders disconnected and reversed (the owner's
    # «أسوأ تصميم» complaint included this line). Shaping twice would flip it.
    sub = _fit_line(draw, _ar(subtitle), sub_f, W - 56)
    draw.text((28, 158), sub, fill=TEXT_MUTED, font=sub_f)
    return img, draw, H


def _tiles(draw, y: int, tiles: list[tuple[str, str]]) -> int:
    """Metric tiles in ROYAL ROWS OF 4 — bigger tiles, bigger numbers."""
    f_val = _load_font(32, "bold")
    f_lab = _load_font(13, "reg")
    per_row, tw, gap = 4, 229, 10
    for i, (val, lab) in enumerate(tiles):
        col, row = i % per_row, i // per_row
        x0 = 24 + col * (tw + gap)
        y0 = y + row * 92
        draw.rounded_rectangle([x0, y0, x0 + tw, y0 + 84], radius=12,
                               fill=PANEL_BG, outline=(46, 56, 80, 255), width=2)
        draw.text((x0 + 16, y0 + 10), _fit_line(draw, str(val), f_val, tw - 32),
                  fill=TEXT_LIGHT, font=f_val)
        draw.text((x0 + 16, y0 + 54), _ar(_fit_line(draw, lab, f_lab, tw - 32)),
                  fill=TEXT_MUTED, font=f_lab)
    return y + ((len(tiles) + per_row - 1) // per_row) * 92


def _table(draw, y: int, rows: list[tuple[str, str, str, tuple]]) -> int:
    """A real royal TABLE: gold header + zebra body + colour-coded numbers.
    Each row: (code, middle_ar, right_values, right_color)."""
    f_h = _load_font(14, "bold")
    f_l = _load_font(16, "bold")
    f_m = _load_font(15, "reg")
    f_r = _load_font(16, "bold")
    # header
    draw.rounded_rectangle([24, y, W - 24, y + 40], radius=8,
                           fill=(24, 30, 46, 255), outline=BORDER_GOLD, width=1)
    draw.text((38, y + 11), _ar("الاستراتيجية"), fill=GOLD_SOFT, font=f_h)
    draw.text((320, y + 11), _ar("الصفقات · الوصول لهدف"), fill=GOLD_SOFT, font=f_h)
    hdr_r = _ar("متوسط R · PF")
    draw.text((W - 38 - draw.textlength(hdr_r, font=f_h), y + 11), hdr_r,
              fill=GOLD_SOFT, font=f_h)
    y += 44
    for i, (code, mid, right, color) in enumerate(rows):
        fill = _ZEBRA_A if i % 2 == 0 else _ZEBRA_B
        draw.rounded_rectangle([24, y, W - 24, y + 40], radius=8,
                               fill=fill, outline=_GRID, width=1)
        draw.text((38, y + 10), code, fill=GOLD_SOFT, font=f_l)
        draw.text((320, y + 11), _ar(mid), fill=TEXT_LIGHT, font=f_m)
        draw.text((W - 38 - draw.textlength(right, font=f_r), y + 10), right,
                  fill=color, font=f_r)
        y += 46
    return y


def _footer(draw, y: int, assumptions: str) -> None:
    """Wrapped + right-aligned honesty footer — every word visible, forever."""
    f_s = _load_font(13, "reg")
    f_f = _load_font(12, "reg")
    lines = _wrap_ar(draw, assumptions, f_s, W - 56)
    ly = y
    for ln in lines:
        draw.text((W - 28 - draw.textlength(_ar(ln), font=f_s), ly), _ar(ln),
                  fill=TEXT_MUTED, font=f_s)
        ly += 24
    draw.text((28, ly + 8), f"FOREXYEMENI · INSTITUTIONAL REPORTS · {config.BOT_SIGNATURE}",
              fill=BORDER_GOLD, font=f_f)


def _render(title_ar: str, params_line: str, tiles: list,
            rows: list, assumptions: str) -> bytes | None:
    if not PIL_AVAILABLE:
        return None
    from PIL import Image, ImageDraw
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    n_lines = len(_wrap_ar(probe, assumptions, _load_font(13, "reg"), W - 56))
    tiles_rows = (len(tiles) + 3) // 4
    img, draw, H = _shell(title_ar, params_line, tiles_rows, len(rows), n_lines)
    y = _tiles(draw, 200, tiles)
    y = _table(draw, y + 14, rows)
    _footer(draw, y + 16, assumptions)
    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_backtest_card(params: dict, suite: dict) -> bytes | None:
    """The REAL backtest card — the royal v8.17.4 redesign."""
    agg = suite.get("aggregate") or {}
    if agg.get("trades") == 0 and all((m.get("trades") or 0) == 0
                                      for m in suite.get("per_strategy", {}).values()):
        raise RuntimeError("لا إشارات مؤهلة في هذه النافذة — الباك-تست الصادق لا يختلق نتائج.")
    p = params or (suite.get("params") or {})
    params_line = (f"{p.get('symbol')} · {p.get('tf')} · "
                   f"{'كل الاستراتيجيات' if p.get('code') == 'ALL' else p.get('code')} · "
                   f"آخر {p.get('days')} يوم · {p.get('bars')} شمعة حقيقية · "
                   f"الانحياز {p.get('bias_tf')}")
    tiles = [
        (str(agg.get("trades", 0)), "صفقة مُحاكاة"),
        (f"{agg.get('win_rate', 0):g}%", "نسبة الوصول لهدف"),
        (f"{agg.get('avg_r', 0):g}R", "متوسط R"),
        (f"{agg.get('pf', 0):g}", "معامل الربح PF"),
        (f"{agg.get('total_r', 0):g}R", "مجموع R"),
        (f"{agg.get('tp1_pct', 0):g}%", "لمس TP1"),
        (f"{agg.get('tp2_pct', 0):g}%", "لمس TP2"),
        (f"{agg.get('tp3_pct', 0):g}%", "لمس TP3"),
        (f"{agg.get('sl_pct', 0):g}%", "وقف قبل هدف"),
        (f"{agg.get('be_pct', 0):g}%", "حماية التعادل بعد TP1"),
        (str(agg.get("max_consec_losses", 0)), "أقصى خسائر متتالية"),
        (f"{agg.get('avg_mae_r', 0):g}R", "أقصى تراجع MAE متوسط"),
    ]
    rows: list[tuple[str, str, str, tuple]] = []
    per = suite.get("per_strategy") or {}
    if len(per) > 1:
        for code, m in per.items():
            color = (_pf_color(m.get("pf"), m.get("avg_r"))
                     if not m.get("error") else TEXT_MUTED)
            mid = (f"{m.get('trades', 0)} صفقة · لمس هدف {m.get('win_rate', 0):g}%"
                   if not m.get("error") else "تعذّر حسابها — لا اختلاق")
            right = (f"{m.get('avg_r', 0):g}R · PF {m.get('pf', 0):g}"
                     if not m.get("error") else "—")
            rows.append((str(code), mid, right, color))
    else:
        for d in ("BUY", "SELL"):
            b = (agg.get("by_direction") or {}).get(d) or {}
            rows.append((d, f"{b.get('trades', 0)} صفقة · نجاح هدف {b.get('win_rate', 0):g}%",
                         f"{b.get('avg_r', 0):g}R",
                         _GREEN if float(b.get("avg_r") or 0) >= 0 else _SOFT_RED))
    assumptions = ("نموذج صادق: شموع حقيقية مغلقة بلا أي نظرة مستقبلية · غموض الشمعة يُحسم لصالح الوقف (أسوأ حالة) · "
                   "سلّم الخروج المؤسسي: ثلث عند كل هدف والتوقف للتعادل بعد TP1 · لا رسوم ولا سبريد مُختلق · "
                   "نتائج تاريخية ليست ضماناً للمستقبل — الدرجة استيفاء شروط وليست احتمال فوز ولا ضمان ربح.")
    return _render("الباك-تست الحقيقي", params_line, tiles, rows, assumptions)


def render_paper_card(params: dict, stats: dict) -> bytes | None:
    """The WATCHED-PAPER card — the royal v8.17.4 redesign."""
    params_line = (f"{params.get('symbol', 'كل الأسواق')} · {params.get('tf', 'كل الأطر')} · "
                   f"آخر {params.get('days', 7)} يوم · "
                   f"{'نشط' if params.get('active') else 'مراقبة فقط'}")
    tiles = [
        (str(stats.get("total", 0)), "إشارة آلية"),
        (f"{stats.get('win_rate', 0):g}%", "وصلت لهدف"),
        (f"{stats.get('avg_r', 0):g}R", "متوسط R محقق"),
        (f"{stats.get('total_r', 0):g}R", "مجموع R"),
        (f"{stats.get('pf', 0):g}", "معامل الربح PF"),
        (f"{stats.get('tp3_pct', 0):g}%", "لمست TP3"),
        (f"{stats.get('sl_pct', 0):g}%", "وقف قبل هدف"),
        (f"{stats.get('be_pct', 0):g}%", "حُميت بعد TP1"),
        (str(stats.get("open_n", 0)), "لا تزال مفتوحة"),
        (str(stats.get("expired_n", 0)), "انتهت صلاحية"),
    ]
    rows: list[tuple[str, str, str, tuple]] = []
    for code, m in (stats.get("by_strategy") or {}).items():
        rows.append((str(code), f"{m['trades']} إشارة · هدف {m['win_rate']:g}%",
                     f"{m['avg_r']:g}R", _pf_color(m.get("pf"), m.get("avg_r"))))
    if not rows:
        rows.append(("—", "لا إشارات آلية في هذه النافذة بعد", "0R", TEXT_MUTED))
    assumptions = ("ورقي مراقب صادق: يتابع الإشارات الآلية الحقيقية للمحرك بحياة كاملة (TP1→تعادل · "
                   "LOCKED_50) من قاعدة الإشارات نفسها — لا محاكاة ولا اختلاق · R محسوب من الدخول/الوقف/الأهداف "
                   "لكل إشارة · نتائج سابقة ليست ضماناً — الدرجة استيفاء شروط وليست احتمال فوز ولا ضمان ربح.")
    return _render("الورقي المراقب", params_line, tiles, rows, assumptions)
