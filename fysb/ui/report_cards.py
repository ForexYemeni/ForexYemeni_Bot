"""v8.17.0 — «البطاقات الملكية للتقارير» — the luxury royal report cards.

One house style for the REAL backtest card and the WATCHED-PAPER card:
double gold frame, dark royal panel, metric tiles, per-strategy rows,
Arabic shaped locally (Pillow + arabic_reshaper) — never an external service.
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
_TILE_W = 180
_LINE = 46


def _fmt(x: float) -> str:
    try:
        v = float(x)
        return f"{v:g}"
    except (TypeError, ValueError):
        return str(x)


def _card_shell(title_ar: str, subtitle: str, rows_extra: int = 0) -> tuple:
    H = 330 + rows_extra * _LINE
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (W, H), BG_DARK)
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([6, 6, W - 7, H - 7], radius=20, outline=(46, 56, 80, 255), width=2)
    draw.rounded_rectangle([10, 10, W - 11, H - 11], radius=16, outline=(212, 175, 55, 70), width=1)
    draw.rectangle([12, 12, W - 13, 86], fill=HEADER_BG)
    draw.line([(12, 12), (240, 12)], fill=BORDER_GOLD, width=3)
    draw.line([(W - 240, 12), (W - 13, 12)], fill=BORDER_GOLD, width=3)
    draw.line([(12, 86), (W - 13, 86)], fill=BORDER_GOLD, width=2)
    draw.text((28, 26), "FOREXYEMENI  ROYAL  REPORTS", fill=BORDER_GOLD,
              font=_load_font(20, "bold"))
    draw.text((28, 100), _ar(title_ar), fill=GOLD_SOFT, font=_load_font(40, "bold"))
    draw.text((28, 158), subtitle, fill=TEXT_MUTED, font=_load_font(17, "reg"))
    return img, draw, H


def _tiles(draw, y: int, tiles: list[tuple[str, str]]) -> int:
    """Metric tiles in rows of 5 — value big, label small. Returns next y."""
    f_val = _load_font(30, "bold")
    f_lab = _load_font(13, "reg")
    per_row = 5
    for i, (val, lab) in enumerate(tiles):
        col, row = i % per_row, i // per_row
        x0 = 24 + col * (_TILE_W + 8)
        y0 = y + row * 92
        from PIL import ImageDraw
        draw.rounded_rectangle([x0, y0, x0 + _TILE_W, y0 + 84], radius=12,
                               fill=PANEL_BG, outline=(46, 56, 80, 255), width=2)
        draw.text((x0 + 14, y0 + 12), val, fill=TEXT_LIGHT, font=f_val)
        draw.text((x0 + 14, y0 + 52), _ar(lab), fill=TEXT_MUTED, font=f_lab)
    return y + ((len(tiles) + per_row - 1) // per_row) * 92 + 6


def _rows(draw, y: int, rows: list[tuple[str, str, str]]) -> int:
    """(left, middle, right) rows — per-strategy / per-direction tables."""
    f_l = _load_font(16, "bold")
    f_m = _load_font(15, "reg")
    f_r = _load_font(16, "bold")
    for left, mid, right in rows:
        draw.rounded_rectangle([24, y, W - 24, y + 40], radius=8,
                               fill=(17, 22, 34, 255), outline=(46, 56, 80, 255), width=1)
        draw.text((38, y + 10), left, fill=GOLD_SOFT, font=f_l)
        draw.text((300, y + 11), _ar(mid), fill=TEXT_LIGHT, font=f_m)
        draw.text((W - 220, y + 10), right, fill=TEXT_LIGHT, font=f_r)
        y += _LINE
    return y


def _footer(draw, y: int, assumptions: str) -> None:
    f_s = _load_font(13, "reg")
    f_f = _load_font(12, "reg")
    draw.text((28, y), _ar(assumptions), fill=TEXT_MUTED, font=f_s)
    draw.text((34, y + 40), f"FOREXYEMENI · ROYAL REPORTS · {config.BOT_SIGNATURE}",
              fill=BORDER_GOLD, font=f_f)


def _render(title_ar: str, params_line: str, tiles: list, rows: list,
            assumptions: str) -> bytes | None:
    if not PIL_AVAILABLE:
        return None
    rows_extra = max(0, len(rows)) + 3
    img, draw, H = _card_shell(title_ar, params_line, rows_extra=rows_extra)
    y = _tiles(draw, 200, tiles)
    y = _rows(draw, y, rows)
    _footer(draw, H - 78, assumptions)
    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_backtest_card(params: dict, suite: dict) -> bytes | None:
    """The REAL backtest card — aggregate tiles + per-strategy rows."""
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
        (f"{agg.get('max_consec_losses', 0):g}", "أقصى خسائر متتالية"),
    ]
    rows = []
    per = suite.get("per_strategy") or {}
    if len(per) > 1:
        for code, m in per.items():
            rows.append((str(code),
                         f"{m.get('trades', 0)} صفقة · لمس هدف {m.get('win_rate', 0):g}%",
                         f"{m.get('avg_r', 0):g}R · PF {m.get('pf', 0):g}"))
    else:
        for d in ("BUY", "SELL"):
            b = (agg.get("by_direction") or {}).get(d) or {}
            rows.append((d, f"{b.get('trades', 0)} صفقة · نجاح هدف {b.get('win_rate', 0):g}%",
                         f"{b.get('avg_r', 0):g}R"))
    assumptions = ("نموذج صادق: شموع حقيقية مغلقة بلا أي نظرة مستقبلية · غموض الشمعة يُحسم لصالح الوقف (أسوأ حالة) · "
                   "سلّم الخروج الملكي: ثلث عند كل هدف والتوقف للتعادل بعد TP1 · لا رسوم ولا سبريد مُختلق · "
                   "نتائج تاريخية ليست ضماناً للمستقبل — الدرجة استيفاء شروط وليست احتمال فوز ولا ضمان ربح.")
    return _render("🧪 الباك-تست الملكي الحقيقي", params_line, tiles, rows, assumptions)


def render_paper_card(params: dict, stats: dict) -> bytes | None:
    """The WATCHED-PAPER card — what the engine actually issued and how it went."""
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
    rows = []
    for code, m in (stats.get("by_strategy") or {}).items():
        rows.append((str(code), f"{m['trades']} إشارة · هدف {m['win_rate']:g}%",
                     f"{m['avg_r']:g}R"))
    if not rows:
        rows.append(("—", "لا إشارات آلية في هذه النافذة بعد", "0R"))
    assumptions = ("ورقي مراقب صادق: يتابع الإشارات الآلية الحقيقية للمحرك بحياة كاملة (TP1→تعادل · "
                   "LOCKED_50) من قاعدة الإشارات نفسها — لا محاكاة ولا اختلاق · R محسوب من الدخول/الوقف/الأهداف "
                   "لكل إشارة · نتائج سابقة ليست ضماناً — الدرجة استيفاء شروط وليست احتمال فوز ولا ضمان ربح.")
    return _render("📄 الورقي المراقب الملكي", params_line, tiles, rows, assumptions)
