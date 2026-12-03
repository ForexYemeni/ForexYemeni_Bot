"""v8.17.4 / v8.25.0 — Institutional Report Cards (Backtest & Watched Paper)."""
from __future__ import annotations

from fysb import config
from fysb.ui.update_emblem import (
    BG_DARK,
    BORDER_GOLD,
    GOLD_SOFT,
    GREEN,
    HEADER_BG,
    PANEL_BG,
    PIL_AVAILABLE,
    TEXT_LIGHT,
    TEXT_MUTED,
    _ar,
    _load_font,
    _tint_fill,
    build_luxury_backdrop,
    draw_text_center,
    draw_text_rtl,
    fit_ar_line,
    paste_royal_crest,
    save_luxury_png,
    wrap_ar_lines,
)

W = 1000
_GREEN = (22, 199, 132, 255)
_SOFT_RED = (232, 116, 116, 255)
_ZEBRA_A = (17, 23, 36, 255)
_ZEBRA_B = (13, 18, 28, 255)
_GRID = (42, 54, 78, 255)


def _fmt(x: float) -> str:
    try:
        v = float(x)
        return f"{v:g}"
    except (TypeError, ValueError):
        return str(x)


def _fit_line(draw, text: str, font, max_w: float, *, rtl: bool = False) -> str:
    return fit_ar_line(draw, text, font, max_w, rtl=rtl)


def _wrap_ar(draw, text: str, font, max_w: float) -> list[str]:
    return wrap_ar_lines(draw, text, font, max_w, rtl=True)


def _pf_color(pf, avg_r=None) -> tuple:
    """Honest colour semantics: green when >= 1.0, soft red when below, muted when no trades."""
    try:
        pfv = float(pf)
    except (TypeError, ValueError):
        return TEXT_LIGHT
    if pfv <= 0 and (avg_r is None or float(avg_r or 0) == 0):
        return TEXT_MUTED
    return _GREEN if pfv >= 1.0 else _SOFT_RED


def _shell(title_ar: str, subtitle: str, tiles_rows: int, n_rows: int,
           footer_lines: int) -> tuple:
    """Luxury obsidian gradient shell with dynamic height so nothing ever clips."""
    from PIL import ImageDraw
    tiles_h = tiles_rows * 96 + (10 if tiles_rows else 0)
    table_h = (46 if n_rows else 0) + n_rows * 46
    footer_h = footer_lines * 26 + 72
    H = 208 + tiles_h + 16 + table_h + 18 + footer_h
    img, draw = build_luxury_backdrop(W, H, accent_rgb=(212, 175, 55))

    # Top Masthead Band
    draw.rounded_rectangle([16, 16, W - 17, 92], radius=14, fill=HEADER_BG)
    draw.line([(28, 16), (310, 16)], fill=BORDER_GOLD, width=3)
    draw.line([(W - 310, 16), (W - 28, 16)], fill=BORDER_GOLD, width=3)
    draw.line([(16, 92), (W - 17, 92)], fill=BORDER_GOLD, width=2)

    paste_royal_crest(img, 52, 54, size=44)
    draw = ImageDraw.Draw(img)

    draw.text((86, 28), "FOREXYEMENI  ·  INSTITUTIONAL  REPORTS",
              fill=BORDER_GOLD, font=_load_font(20, "bold"))
    draw.text((87, 56), f"VERIFIED QUANTITATIVE ANALYTICS  ·  {config.BOT_SIGNATURE}",
              fill=TEXT_MUTED, font=_load_font(12, "reg"))

    badge_sh = _ar("تقرير مؤسسي موثق")
    f_b = _load_font(14, "semi")
    bw = draw.textlength(badge_sh, font=f_b)
    bx0 = int(W - 36 - bw - 32)
    draw.rounded_rectangle([bx0, 34, W - 36, 74], radius=11,
                           fill=_tint_fill(BORDER_GOLD, 0.14), outline=BORDER_GOLD, width=1)
    draw.text((bx0 + 16, 42), badge_sh, fill=GOLD_SOFT, font=f_b)

    # Right-aligned Arabic Hero Title + True RTL Mixed Subtitle
    rx = W - 32
    draw_text_rtl(draw, rx, 104, title_ar, font=_load_font(38, "bold"),
                  fill=GOLD_SOFT, rtl=True, shadow=True)
    sub_f = _load_font(16, "med")
    sub_clean = fit_ar_line(draw, subtitle, sub_f, W - 64, rtl=True)
    draw_text_rtl(draw, rx, 160, sub_clean, font=sub_f, fill=TEXT_MUTED, rtl=True)
    draw.line([(28, 196), (W - 28, 196)], fill=_GRID, width=1)
    return img, draw, H


def _tiles(draw, y: int, tiles: list[tuple[str, str]]) -> int:
    """Metric tiles in rows of 4 (ordered right-to-left for Arabic readers)."""
    f_val = _load_font(30, "bold")
    f_lab = _load_font(14, "med")
    per_row, tw, gap = 4, 229, 10
    for i, (val, lab) in enumerate(tiles):
        col, row = i % per_row, i // per_row
        rtl_col = (per_row - 1) - col
        x0 = 26 + rtl_col * (tw + gap)
        y0 = y + row * 96
        draw.rounded_rectangle([x0, y0, x0 + tw, y0 + 86], radius=13,
                               fill=PANEL_BG, outline=_GRID, width=1)
        draw.line([(x0 + 20, y0 + 1), (x0 + tw - 20, y0 + 1)], fill=BORDER_GOLD, width=2)
        v_fit = fit_ar_line(draw, str(val), f_val, tw - 24, rtl=False)
        draw_text_center(draw, x0 + tw / 2, y0 + 10, v_fit, font=f_val, fill=TEXT_LIGHT, rtl=False)
        l_fit = fit_ar_line(draw, lab, f_lab, tw - 20, rtl=True)
        draw_text_center(draw, x0 + tw / 2, y0 + 53, l_fit, font=f_lab, fill=TEXT_MUTED, rtl=True)
    return y + ((len(tiles) + per_row - 1) // per_row) * 96


def _table(draw, y: int, rows: list[tuple[str, str, str, tuple]]) -> int:
    """Institutional table: gold header + zebra body + colour-coded PF/R metrics."""
    f_h = _load_font(14, "bold")
    f_l = _load_font(16, "bold")
    f_m = _load_font(15, "med")
    f_r = _load_font(16, "bold")

    draw.rounded_rectangle([26, y, W - 26, y + 42], radius=10,
                           fill=(22, 30, 48, 255), outline=BORDER_GOLD, width=1)
    draw.text((40, y + 10), _ar("الاستراتيجية"), fill=GOLD_SOFT, font=f_h)
    draw_text_center(draw, 510, y + 10, "الصفقات · الوصول لهدف", font=f_h, fill=GOLD_SOFT, rtl=True)
    draw_text_rtl(draw, W - 40, y + 10, "متوسط R · PF", font=f_h, fill=GOLD_SOFT, rtl=True)
    y += 46
    for i, (code, mid, right, color) in enumerate(rows):
        fill = _ZEBRA_A if i % 2 == 0 else _ZEBRA_B
        draw.rounded_rectangle([26, y, W - 26, y + 40], radius=8,
                               fill=fill, outline=_GRID, width=1)
        draw.text((40, y + 8), _ar(str(code), rtl=False), fill=GOLD_SOFT, font=f_l)
        draw_text_center(draw, 510, y + 9, mid, font=f_m, fill=TEXT_LIGHT, rtl=True)
        r_sh = _ar(str(right), rtl=False)
        draw.text((W - 40 - draw.textlength(r_sh, font=f_r), y + 8), r_sh,
                  fill=color, font=f_r)
        y += 46
    return y


def _footer(draw, y: int, assumptions: str) -> None:
    """Wrapped + right-aligned honesty footer."""
    f_s = _load_font(13, "reg")
    f_f = _load_font(13, "bold")
    lines = _wrap_ar(draw, assumptions, f_s, W - 64)
    ly = y
    for ln in lines:
        draw_text_rtl(draw, W - 32, ly, ln, font=f_s, fill=TEXT_MUTED, rtl=True)
        ly += 25
    draw.line([(28, ly + 8), (W - 28, ly + 8)], fill=_GRID, width=1)
    draw.text((32, ly + 20), f"FOREXYEMENI  ·  INSTITUTIONAL REPORTS  ·  {config.BOT_SIGNATURE}",
              fill=BORDER_GOLD, font=f_f)


def _render(title_ar: str, params_line: str, tiles: list,
            rows: list, assumptions: str) -> bytes | None:
    if not PIL_AVAILABLE:
        return None
    from PIL import Image, ImageDraw
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    n_lines = len(_wrap_ar(probe, assumptions, _load_font(13, "reg"), W - 64))
    tiles_rows = (len(tiles) + 3) // 4
    img, draw, _ = _shell(title_ar, params_line, tiles_rows, len(rows), n_lines)
    y = _tiles(draw, 208, tiles)
    y = _table(draw, y + 16, rows)
    _footer(draw, y + 18, assumptions)
    return save_luxury_png(img)


def render_backtest_card(params: dict, suite: dict) -> bytes | None:
    """Institutional real-candle backtest report card."""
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
    """Institutional watched-paper live monitoring card."""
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
