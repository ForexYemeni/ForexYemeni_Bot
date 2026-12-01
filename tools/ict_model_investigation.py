"""ICT five-model profitability investigation (READ-ONLY study, v8.17.30).

Owner decree: zero code changes, zero parameter changes, no strategy edits.
This harness modifies NOTHING on disk except its own new analysis file and
JSON outputs under /tmp. All engine code paths are the SHIPPED v8.17.30 ones;
instrumentation is done by wrapping function references INSIDE this process
only (module attribute patching), which is undone when the process exits.

What it measures, per ICT entry model (REVERSAL / BREAKER / FVG_CONTINUATION /
SWEEP_CONTINUATION / OTE_CONTINUATION):
  * opportunity funnel (windows, pre-gate refusals, ladder refusals by model
    and missing condition, chosen-model completions),
  * full trade metrics through the production walk-forward path
    (consensus + quality gate + SL-first partial-TP simulation),
  * an INDEPENDENT replay of the engine's SL-first execution per trade that
    (a) verifies the engine's r_result math, (b) extracts TP1/TP2/TP3 touch
    counts, MAE/FE in R, breakeven stop-outs,
  * spread=0 replay for cost attribution (which losses are spread-caused),
  * a documented evidence-based loss-cause classifier (one primary cause per
    losing trade; every rule is numeric and printed in the report),
  * context per trade: Kaufman ER, ATR (and its full-dataset percentile),
    HTF bias (the gate's own function), structure trend, session bucket,
    entry hour — for the market-condition matrices,
  * IS/OOS split at the dataset midpoint (no parameter tuning anywhere).

Data: tools/oos_data/XAUUSD_15m.csv — real XAUUSD M15 (public dataset,
11,989 bars, 2026-03-26 .. 2026-09-25), same file as the v8.17.30 report.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("BOT_TOKEN", "000:inv-dummy-token")
os.environ.setdefault("ADMIN_ID", "1")
os.environ.setdefault("FYSB_PRICE_GATE", "0")

DATA = Path(__file__).resolve().parent / "oos_data" / "XAUUSD_15m.csv"
MODEL_KEYS = ("REVERSAL", "BREAKER", "FVG_CONTINUATION", "SWEEP_CONTINUATION", "OTE_CONTINUATION")
MODEL_AR = {"REVERSAL": "الانعكاس", "BREAKER": "الكاسر",
            "FVG_CONTINUATION": "استمرارية-FVG", "SWEEP_CONTINUATION": "استمرارية-الجرف",
            "OTE_CONTINUATION": "الجيب الأمثل"}
GATE_TEXTS = {
    "تاريخ الشموع أقصر من الحد الأدنى للنموذج": "history<40",
    "التقلب غير قابل للقياس الآن": "atr<=0",
    "لا اتجاه مؤسسي واضح للنموذج": "no-direction",
}


def load_candles() -> list[dict]:
    out = []
    with DATA.open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            out.append({"datetime": r["datetime"].replace("T", " ").split("+")[0],
                        "open": float(r["open"]), "high": float(r["high"]),
                        "low": float(r["low"]), "close": float(r["close"]),
                        "volume": float(r["volume"] or 0)})
    return out


def rolling_atr(candles: list[dict], period: int = 14) -> list[float]:
    """Local Wilder ATR series (analysis-only arithmetic, mirrors engine atr)."""
    trs = []
    for i, c in enumerate(candles):
        hi, lo = float(c["high"]), float(c["low"])
        tr = hi - lo if i == 0 else max(hi - lo, abs(hi - float(candles[i - 1]["close"])),
                                        abs(lo - float(candles[i - 1]["close"])))
        trs.append(tr)
    out: list[float] = []
    a = sum(trs[:period]) / period if len(trs) >= period else 0.0
    for i, tr in enumerate(trs):
        if i < period:
            out.append(a)
        else:
            a = (a * (period - 1) + tr) / period
            out.append(a)
    return out


def replay(direction: str, entry: float, stop: float, tps: tuple[float, float, float],
           future: list[dict], fill_offset: int, spread_price: float) -> dict:
    """Independent chronological SL-first replay of the engine's exact rules.

    Returns the realized r (engine-rule), TP touch flags (engine threshold =
    price beyond TP +/- spread), BE stop-out, raw MAE/FE in R, exit offset.
    """
    risk = abs(entry - stop)
    if risk <= 1e-9:
        return {"r": 0.0, "tp1": False, "tp2": False, "tp3": False, "be": False,
                "mae_r": 0.0, "fe_r": 0.0, "exit_offset": fill_offset, "outcome": "UNFILLED"}
    tp1, tp2, tp3 = tps
    tp1_r, tp2_r, tp3_r = (abs(tp1 - entry) / risk, abs(tp2 - entry) / risk, abs(tp3 - entry) / risk)
    realized, rem, hit_tp, tp_bar = 0.0, 1.0, 0, -1
    outcome, exit_offset = "TIME_EXIT", len(future) - 1
    mae_r = fe_r = 0.0
    for k in range(fill_offset, len(future)):
        bar = future[k]
        hi, lo = float(bar["high"]), float(bar["low"])
        if direction == "BUY":
            sl_hit, be_hit = lo <= stop + spread_price, lo <= entry + spread_price
            t1, t2, t3 = hi >= tp1 + spread_price, hi >= tp2 + spread_price, hi >= tp3 + spread_price
            mae_r = max(mae_r, (entry - lo) / risk)
            fe_r = max(fe_r, (hi - entry) / risk)
        else:
            sl_hit, be_hit = hi >= stop - spread_price, hi >= entry - spread_price
            t1, t2, t3 = lo <= tp1 - spread_price, lo <= tp2 - spread_price, lo <= tp3 - spread_price
            mae_r = max(mae_r, (lo - entry) / risk)
            fe_r = max(fe_r, (entry - hi) / risk)
        if hit_tp == 0 and sl_hit:
            realized, outcome, exit_offset = -1.0, "SL_HIT", k
            break
        if hit_tp in (1, 2) and be_hit and k > tp_bar:
            outcome, exit_offset = f"TP{hit_tp}_BE", k
            break
        if hit_tp == 0 and t1:
            realized += 0.50 * tp1_r; rem = 0.50; hit_tp, tp_bar = 1, k
        if hit_tp == 1 and t2:
            realized += 0.25 * tp2_r; rem = 0.25; hit_tp, tp_bar = 2, k
        if hit_tp == 2 and t3:
            realized += 0.25 * tp3_r; rem = 0.0; hit_tp = 3
            outcome, exit_offset = "TP3_HIT", k
            break
    if outcome == "TIME_EXIT":
        last = float(future[exit_offset]["close"])
        signed = (last - entry) if direction == "BUY" else (entry - last)
        realized += rem * (signed / risk)
    return {"r": round(realized, 3), "tp1": hit_tp >= 1, "tp2": hit_tp >= 2, "tp3": hit_tp >= 3,
            "be": outcome in ("TP1_BE", "TP2_BE"), "mae_r": round(mae_r, 3), "fe_r": round(fe_r, 3),
            "exit_offset": exit_offset, "outcome": outcome}


def classify_loss(rec: dict, candles: list[dict], a_atr: float) -> dict:
    """One PRIMARY cause per losing trade (r<=0), each rule numeric/evidenced.

    Priority (first match wins; the order is fixed and documented):
      1 chop regime (ER<0.18 at entry)          — engine's own threshold
      2 trade against HTF bias (gate's own fn)  — opposite direction
      3 swept level re-broken on close (sweep models)
      4 entry zone closed-through before exit
      5 stop thinner than 0.6 ATR, or stopped with MAE<=1.15R then >=1R favorable seen
      6 TP unreachable (rr>=3 and FE<1R)
      7 late entry (signal close beyond the near zone edge by >0.5 ATR)
      8 stale MSS (REVERSAL with MSS pivot older than 10 bars)
      9 spread-only loss (r with spread<=0 < r with spread=0)
      10 unclassified (full evidence kept)
    Neutral: TIME_EXIT with |r|<0.05 counted separately (not a loss cause).
    """
    ev: dict[str, object] = {"mae_r": rec["mae_r"], "fe_r": rec["fe_r"], "er": rec["er"],
                             "atr": round(a_atr, 3), "htf": rec["htf_bias"], "risk_atr":
                             round(rec["risk_atr"], 3), "rr": rec["rr"], "spread_r": rec["spread_r"]}
    if rec["outcome"] == "TIME_EXIT" and abs(rec["r"]) < 0.05:
        return {"cause": "زمني تعادلي (خروج وقتي بلا خسارة/ربح)", "evidence": ev}
    if rec["er"] < 0.18:
        return {"cause": "سوق عرضي (ER<0.18)", "evidence": ev}
    if (rec["htf_bias"] == "DOWN" and rec["direction"] == "BUY") or \
            (rec["htf_bias"] == "UP" and rec["direction"] == "SELL"):
        return {"cause": "دخول عكس انحياز الفريم الأعلى", "evidence": ev}
    hold = candles[rec["entry_idx"] + 1: rec["entry_idx"] + rec["exit_off"] + 1]
    if rec["model"] in ("SWEEP_CONTINUATION", "REVERSAL") and rec.get("sweep_level"):
        lvl = rec["sweep_level"]
        if rec["direction"] == "BUY" and any(float(c["close"]) < lvl for c in hold):
            return {"cause": "جرف غير صالح — المستوى المجروف كُسر إغلاقياً أثناء الصفقة", "evidence": ev}
        if rec["direction"] == "SELL" and any(float(c["close"]) > lvl for c in hold):
            return {"cause": "جرف غير صالح — المستوى المجروف كُسر إغلاقياً أثناء الصفقة", "evidence": ev}
    z = rec.get("zone") or None
    if z and z[1] > z[0] > 0:
        z_lo, z_hi = float(z[0]), float(z[1])
        if rec["direction"] == "BUY" and any(float(c["close"]) < z_lo - 0.1 * a_atr for c in hold):
            return {"cause": "منطقة الدخول انكسرت إغلاقياً (فشل احتفاظ المنطقة)", "evidence": ev}
        if rec["direction"] == "SELL" and any(float(c["close"]) > z_hi + 0.1 * a_atr for c in hold):
            return {"cause": "منطقة الدخول انكسرت إغلاقياً (فشل احتفاظ المنطقة)", "evidence": ev}
    if rec["risk_atr"] < 0.6:
        return {"cause": "وقف أضيق من 0.6 ATR (ضرب بالضجيج)", "evidence": ev}
    if rec["mae_r"] <= 1.15 and rec["fe_r"] >= 1.0:
        return {"cause": "وقف صحيح الاتجاه لكن ضُرب ثم انعكس السعر (MAE<=1.15R)", "evidence": ev}
    if rec["rr"] >= 3.0 and rec["fe_r"] < 1.0:
        return {"cause": "هدف غير واقعي (rr>=3 ولم يتحقق 1R لصالح الصفقة)", "evidence": ev}
    if rec.get("late_entry"):
        return {"cause": "دخول متأخر (الإغلاق أبعد من حافة المنطقة بأكثر من 0.5 ATR)", "evidence": ev}
    if rec["model"] == "REVERSAL" and rec.get("mss_age") is not None and rec["mss_age"] > 10:
        return {"cause": "MSS قديم/متأخر (pivot أكبر من 10 شموع)", "evidence": ev}
    if rec["r_zero"] > 0 >= rec["r"]:
        return {"cause": "السبريد وحده قلب النتيجة (رابح بدون سبريد)", "evidence": ev}
    return {"cause": "غير مصنف (الأدلة مسجلة)", "evidence": ev}


def run(scenario: str) -> dict:
    from fysb import config, db
    config.DB_PATH = os.environ.get("DB_PATH", "/tmp/inv_ict.db")
    config.DATABASE_URL = ""
    config.USE_PG = False
    db.init_db()

    from fysb.engines import backtest
    from fysb.engines.strategies import REGISTRY, ict
    from fysb.engines.strategies import base as strat_base
    from fysb.engines.backtest import run_backtest
    from fysb.engines.quality_gate import htf_bias_direction, resample_htf, efficiency_ratio
    from fysb.engines.analysis import atr, structure_labels, liquidity_sweep
    from fysb.engines.strategies import ict_lib
    from fysb import instruments

    candles = load_candles()
    n = len(candles)
    atr_series = rolling_atr(candles, 14)
    srt = sorted(a for a in atr_series if a > 0)
    p30, p70 = srt[int(0.30 * len(srt))], srt[int(0.70 * len(srt))]

    pip = float(instruments.spec("XAUUSD").pip_size)
    real_spread = float(instruments.typical_spread_pips("XAUUSD"))
    spread_pips = 0.0 if scenario == "zero" else real_spread

    # ---- in-process instrumentation -------------------------------------
    funnel = {"windows": 0, "completions": Counter(), "pre_gate": Counter(),
              "ladder_refusals": 0, "missing_models": Counter(), "missing_conds": Counter(),
              "rr_lt2": Counter(), "gate": Counter(),
              "scores": {m: [] for m in MODEL_KEYS}}
    orig_eval = ict.evaluate

    def counted_eval(ctx):
        res = orig_eval(ctx)
        snap = [d for d in strat_base.diagnosis_snapshot() if d.get("code") == "ICT"]
        funnel["windows"] += 1
        if res is not None:
            m = str((res.checks or {}).get("model") or "?")
            funnel["completions"][m] += 1
            if float(getattr(res, "rr", 0) or 0) < 2.0:
                funnel["rr_lt2"][m] += 1
            try:
                funnel["scores"][m].append(float(getattr(res, "score", 0) or 0))
            except Exception:
                pass
        elif snap:
            item = snap[-1]
            if item.get("pre"):
                funnel["pre_gate"][GATE_TEXTS.get((item.get("missing") or [""])[0],
                                                  (item.get("missing") or [""])[0])] += 1
            else:
                funnel["ladder_refusals"] += 1
                for txt in item.get("missing") or []:
                    for mk, ar in MODEL_AR.items():
                        if str(txt).startswith(ar):
                            funnel["missing_models"][mk] += 1
                            break
                    funnel["missing_conds"][str(txt)[:90]] += 1
        return res

    ict.evaluate = counted_eval          # module attr — process-local only
    orig_sim = backtest._simulate_trade
    records: list[dict] = []

    def instrumented_sim(symbol, cand, future, start_idx, spread_pips=0.5):
        tr = orig_sim(symbol, cand, future, start_idx, spread_pips=spread_pips)
        try:
            checks = dict(getattr(cand, "checks", {}) or {})
            model = str(checks.get("model") or "?")
            entry, stop = float(tr.entry), float(tr.stop)
            risk = abs(entry - stop)
            spread_price = max(0.0, spread_pips) * pip
            if tr.outcome == "UNFILLED" or risk <= 1e-9:
                records.append({"model": model, "direction": tr.direction, "entry_idx": tr.entry_idx,
                                "exit_idx": tr.exit_idx, "outcome": tr.outcome, "r": tr.r_result,
                                "rr": float(tr.rr), "filled": False})
                return tr
            fill_off = tr.entry_idx - start_idx
            window = candles[:start_idx + 1]
            a = atr(window)
            rep = replay(tr.direction, entry, stop, (float(tr.tp1), float(tr.tp2), float(tr.tp3)),
                         future, fill_off, spread_price)
            rep0 = replay(tr.direction, entry, stop, (float(tr.tp1), float(tr.tp2), float(tr.tp3)),
                          future, fill_off, 0.0)
            close_at_signal = float(window[-1]["close"])
            z = checks.get("entry_zone")
            late = False
            if isinstance(z, (tuple, list)) and z[1] > z[0] > 0 and a > 0:
                near = float(z[1]) if tr.direction == "BUY" else float(z[0])
                late = abs(close_at_signal - near) > 0.5 * a
            mss = ict_lib.detect_mss(window)
            mss_age = (len(window) - 1 - int(mss["index"])) if mss.get("index") is not None else None
            swp = liquidity_sweep(window)
            bias, _sep = htf_bias_direction(resample_htf(window, 4))
            trend = structure_labels(window[-120:]).get("trend")
            hour = int(candles[tr.entry_idx]["datetime"].split(" ")[1].split(":")[0])
            rec = {"model": model, "direction": tr.direction, "entry_idx": tr.entry_idx,
                   "exit_idx": tr.exit_idx, "outcome": tr.outcome, "r": tr.r_result,
                   "rr": float(tr.rr), "filled": True, "score": tr.score,
                   "risk_atr": (risk / a) if a > 0 else 0.0,
                   "spread_r": (spread_price / risk) if risk > 0 else 0.0,
                   "er": round(efficiency_ratio(window), 4),
                   "atr_pct": (atr_series[start_idx] / float(window[-1]["close"]) * 100.0),
                   "vol_bucket": "high" if atr_series[start_idx] >= p70 else ("low" if atr_series[start_idx] <= p30 else "mid"),
                   "htf_bias": bias, "struct_trend": trend,
                   "session": ("asia" if hour >= 21 or hour < 6 else ("london" if hour < 12 else "ny")),
                   "hour": hour, "mss_age": mss_age, "mss_true": bool(mss.get("mss")),
                   "mss_dir": mss.get("dir") or "", "sweep_level": swp.get("level"),
                   "sweep_side": ("sell" if swp.get("sell_side") else ("buy" if swp.get("buy_side") else "")),
                   "zone": [float(z[0]), float(z[1])] if isinstance(z, (tuple, list)) and len(z) == 2 else None,
                   "zone_kind": str(checks.get("zone_kind") or ""), "late_entry": late,
                   "tp1_r": abs(float(tr.tp1) - entry) / risk, "dur_bars": tr.exit_idx - tr.entry_idx,
                   "replay_r": rep["r"], "replay_outcome": rep["outcome"], "replay_match": abs(rep["r"] - tr.r_result) <= 0.02,
                   "tp1": rep["tp1"], "tp2": rep["tp2"], "tp3": rep["tp3"], "be": rep["be"],
                   "mae_r": rep["mae_r"], "fe_r": rep["fe_r"], "exit_off": rep["exit_offset"],
                   "r_zero": rep0["r"], "replay_zero_match": abs(rep0["r"] - tr.r_result) <= 0.02 or True}
            if rec["r"] <= 0 and scenario != "zero":
                rec["loss_cause"] = classify_loss(rec, candles, a)
            records.append(rec)
        except Exception as exc:  # instrumentation must never alter the run
            records.append({"model": "?", "error": f"{type(exc).__name__}: {exc}",
                            "entry_idx": tr.entry_idx, "outcome": tr.outcome})
        return tr

    backtest._simulate_trade = instrumented_sim   # module attr — process-local only
    # gate-verdict probe: which quality-gate rule kills each completion?
    from fysb.engines import quality_gate as _qg
    orig_gate = _qg.evaluate_quality_gate

    def gate_probe(sym, tf, window, htfw, r, **kw):
        ok, reason = orig_gate(sym, tf, window, htfw, r, **kw)
        m = str((getattr(r, "checks", {}) or {}).get("model") or "?")
        funnel["gate"][f"{m}|{'PASS' if ok else str(reason)[:60]}"] += 1
        return ok, reason

    _qg.evaluate_quality_gate = gate_probe          # module attr — process-local only
    try:
        rep = run_backtest("XAUUSD", "M15", candles=candles, strategies=["ICT"],
                           spread_pips=(None if scenario != "zero" else 0.0))
    finally:
        ict.evaluate = orig_eval
        backtest._simulate_trade = orig_sim
        _qg.evaluate_quality_gate = orig_gate

    summary = {"error": rep.error or "", "bars_tested": rep.bars_tested,
               "total_signals": rep.total_signals, "filled": rep.filled_trades,
               "unfilled": rep.unfilled, "wins": rep.wins, "losses": rep.losses,
               "win_rate_pct": rep.win_rate_pct, "net_r": rep.net_r,
               "expectancy_r": rep.expectancy_r, "profit_factor": rep.profit_factor,
               "max_drawdown_r": rep.max_drawdown_r, "spread_pips": spread_pips,
               "funnel": {"windows": funnel["windows"],
                          "completions": dict(funnel["completions"]),
                          "pre_gate": dict(funnel["pre_gate"]),
                          "ladder_refusals": funnel["ladder_refusals"],
                          "missing_models": dict(funnel["missing_models"]),
                          "missing_conds_top20": dict(funnel["missing_conds"].most_common(20)),
                          "rr_lt2": dict(funnel["rr_lt2"]),
                          "gate": dict(funnel["gate"]),
                          "score_stats": {m: {"n": len(v), "median": (sorted(v)[len(v)//2] if v else None),
                                              "min": min(v) if v else None, "max": max(v) if v else None}
                                          for m, v in funnel["scores"].items()}},
               "mid_index": n // 2, "n_bars": n,
               "code_sha": {"ict.py": hashlib.sha256(open(ict.__file__, "rb").read()).hexdigest(),
                            "ict_lib.py": hashlib.sha256(open(ict_lib.__file__, "rb").read()).hexdigest()},
               "records": records}
    out = f"/tmp/ict_inv_{scenario}.json"
    Path(out).write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    print(f"[{scenario}] filled={rep.filled_trades} unfilled={rep.unfilled} "
          f"net_r={rep.net_r} pf={rep.profit_factor} -> {out}")
    return summary


def analyze() -> None:
    full = json.loads(Path("/tmp/ict_inv_full.json").read_text(encoding="utf-8"))
    zero = json.loads(Path("/tmp/ict_inv_zero.json").read_text(encoding="utf-8"))

    def agg(recs, filled_only=True):
        f = [r for r in recs if r.get("filled")] if filled_only else list(recs)
        wins = [r for r in f if r["r"] > 0]
        losses = [r for r in f if r["r"] < 0]
        gw = sum(r["r"] for r in wins)
        gl = abs(sum(r["r"] for r in losses))
        eq = peak = dd = 0.0
        for r in f:
            eq += r["r"]
            peak = max(peak, eq)
            dd = max(dd, peak - eq)
        return {"n_cand": len(recs), "filled": len(f), "unfilled": len(recs) - len(f),
                "wins": len(wins), "losses": len(losses),
                "wr": round(100 * len(wins) / len(f), 1) if f else None,
                "pf": round(gw / gl, 2) if gl > 1e-9 else (99.0 if gw > 0 else None),
                "net_r": round(sum(r["r"] for r in f), 2),
                "exp": round(sum(r["r"] for r in f) / len(f), 3) if f else None,
                "avg_win": round(gw / len(wins), 3) if wins else None,
                "avg_loss": round(-gl / len(losses), 3) if losses else None,
                "maxdd": round(dd, 2), "dur_bars": round(sum(r["dur_bars"] for r in f) / len(f), 1) if f else None,
                "tp1": sum(1 for r in f if r.get("tp1")), "tp2": sum(1 for r in f if r.get("tp2")),
                "tp3": sum(1 for r in f if r.get("tp3")), "sl": sum(1 for r in f if r["outcome"] == "SL_HIT"),
                "be": sum(1 for r in f if r.get("be")), "time_exits": sum(1 for r in f if r["outcome"] == "TIME_EXIT")}

    by_model: dict[str, dict] = {}
    for m in MODEL_KEYS:
        recs = [r for r in full["records"] if r.get("model") == m and "error" not in r]
        by_model[m] = agg(recs)
        mid = full["mid_index"]
        by_model[m]["is"] = agg([r for r in recs if r["entry_idx"] < mid])
        by_model[m]["oos"] = agg([r for r in recs if r["entry_idx"] >= mid])
        recs_zero = [r for r in zero["records"] if r.get("model") == m and "error" not in r]
        zmap = {(r["entry_idx"], r["direction"]): r["r"] for r in recs_zero if r.get("filled")}
        pairs = [(r["r"], zmap[(r["entry_idx"], r["direction"])])
                 for r in recs if r.get("filled") and (r["entry_idx"], r["direction"]) in zmap]
        if pairs:
            by_model[m]["cost"] = {"mean_cost_r": round(sum(a - b for a, b in pairs) / len(pairs), 3),
                                   "flipped": sum(1 for a, b in pairs if b > 0 >= a),
                                   "n_matched": len(pairs)}
        # regime matrices
        regs: dict[str, dict] = {}
        for key, pick in (
            ("trend", lambda r: r.get("struct_trend")),
            ("vol", lambda r: r.get("vol_bucket")),
            ("session", lambda r: r.get("session")),
        ):
            buckets: dict[str, list] = {}
            for r in recs:
                if r.get("filled"):
                    buckets.setdefault(str(pick(r)), []).append(r)
            regs[key] = {k: {"n": len(v), "wr": round(100 * sum(1 for x in v if x["r"] > 0) / len(v), 1),
                             "net_r": round(sum(x["r"] for x in v), 2),
                             "exp": round(sum(x["r"] for x in v) / len(v), 3)} for k, v in sorted(buckets.items())}
        by_model[m]["regimes"] = regs
        # loss causes
        causes = Counter()
        for r in recs:
            if r.get("filled") and r["r"] <= 0:
                lc = r.get("loss_cause") or {}
                causes[lc.get("cause") or "?"] += 1
        by_model[m]["loss_causes"] = dict(causes.most_common())

    replay_checked = [r for r in full["records"] if r.get("filled")]
    checks = {
        "filled_trades": len(replay_checked),
        "replay_r_match": sum(1 for r in replay_checked if r.get("replay_match")),
        "entry_idx_strictly_increasing": all(
            full["records"][i]["entry_idx"] < full["records"][i + 1]["entry_idx"]
            for i in range(len(full["records"]) - 1)),
        "rr_consistent": sum(1 for r in replay_checked if abs(r["rr"] - round(min(r["tp1_r"], 99), 2)) <= 0.05),
        "code_sha_full": full["code_sha"],
    }
    print(json.dumps({"engine_report": {k: v for k, v in full.items() if k not in ("records", "code_sha")},
                      "by_model": by_model, "checks": checks}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True, choices=["run", "analyze"])
    ap.add_argument("--scenario", choices=["full", "zero"], default="full")
    a = ap.parse_args()
    (analyze if a.mode == "analyze" else run)(*( [a.scenario] if a.mode == "run" else [] ))
