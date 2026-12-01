"""Phase 0 measurement harness — per-model INDEPENDENT measurement (owner rule 3).

Owner decree for Phase 0: foundation & measurement ONLY. Zero production-code
changes; the 18 strategies untouched; results per ICT model independently;
XAUUSD separated from other assets; IS/VAL/OOS/Walk-Forward folds per model;
sample sizes and statistical limits disclosed; NO model is deleted/disabled.

Method — forced-selection runs (in-memory only, always restored in `finally`):
The shipped ladder picks the FIRST complete model. To measure each model
INDEPENDENTLY (its trade whenever ITS OWN mandatory conditions complete),
run k suppresses (via module-attribute wrappers, process-local) the UNIQUE
mandatory conditions of every HIGHER-priority model — never model k's own
conditions:
  REVERSAL-force: breaker_verified=False (kills BREAKER), liquidity_sweep
                  level=None (kills SWEEP only — match_sweep sides intact),
                  displacement_linked_fvgs=[] (kills FVG; REVERSAL falls back
                  to generic zone candidates — identical zones[0] priority).
  BREAKER-force:  displacement_read=present False (kills REVERSAL+FVG),
                  liquidity_sweep level=None (kills SWEEP).
  FVG-force:      detect_mss=mss False (kills REVERSAL+BREAKER; FVG does not
                  use MSS), liquidity_sweep level=None (kills SWEEP).
  SWEEP-force:    detect_mss=mss False, displacement_linked_fvgs=[].
  OTE-force:      displacement_read=False, breaker_verified=False,
                  liquidity_sweep level=None.
A baseline run (no patches) records the as-shipped behaviour. Everything runs
through backtest.run_backtest — the production walk-forward path unchanged.

Folds are chronological quarters of each series (analysis-only slicing of a
causally walk-forward run; NO tuning happens anywhere in Phase 0).
Cost overlay (commission+slippage) is a measurement-layer sensitivity ONLY —
assumptions documented in tools/oos_data/PROVENANCE.md; the engine itself
stays spread-only.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("BOT_TOKEN", "000:p0-dummy")
os.environ.setdefault("ADMIN_ID", "1")
os.environ.setdefault("FYSB_PRICE_GATE", "0")

DATA_DIR = Path(__file__).resolve().parent / "oos_data"
MODEL_KEYS = ("REVERSAL", "BREAKER", "FVG_CONTINUATION", "SWEEP_CONTINUATION", "OTE_CONTINUATION")
MODEL_AR = {"REVERSAL": "الانعكاس", "BREAKER": "الكاسر",
            "FVG_CONTINUATION": "استمرارية-FVG", "SWEEP_CONTINUATION": "استمرارية-الجرف",
            "OTE_CONTINUATION": "الجيب الأمثل"}

ASSETS = {
    "XAUUSD_M15": ("XAUUSD", "M15", DATA_DIR / "XAUUSD_15m.csv"),
    "XAUUSD_H1": ("XAUUSD", "H1", DATA_DIR / "XAUUSD_1h.csv"),
    "BTCUSD_M15": ("BTCUSD", "M15", DATA_DIR / "BTCUSD_15m.csv"),
}


def load(asset: str) -> list[dict]:
    out = []
    with ASSETS[asset][2].open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            out.append({"datetime": r["datetime"].replace("T", " ").split("+")[0],
                        "open": float(r["open"]), "high": float(r["high"]),
                        "low": float(r["low"]), "close": float(r["close"]),
                        "volume": float(r["volume"] or 0)})
    return out


def run_variant(asset: str, variant: str) -> dict:
    """variant: 'baseline' or a MODEL_KEYS member (forced-selection run)."""
    from fysb import config, db
    config.DB_PATH = os.environ.get("DB_PATH", "/tmp/p0_harness.db")
    config.DATABASE_URL = ""
    config.USE_PG = False
    db.init_db()

    import fysb.engines.strategies.ict_lib as ict_lib
    from fysb.engines import backtest
    from fysb.engines.backtest import run_backtest
    from fysb.engines.quality_gate import htf_bias_direction, resample_htf, efficiency_ratio
    from fysb.engines.analysis import atr, structure_labels, liquidity_sweep
    from fysb.engines.strategies import ict, ict_lib as _lib
    from fysb.engines.strategies import base as strat_base
    from fysb import instruments

    symbol, tf, _ = ASSETS[asset]
    candles = load(asset)
    pip = float(instruments.spec(symbol).pip_size)
    spread_pips = float(instruments.typical_spread_pips(symbol))

    funnel = {"windows": 0, "completions": Counter(), "pre_gate": Counter()}
    records: list[dict] = []
    orig_eval = ict.evaluate
    orig_sim = backtest._simulate_trade
    GATE_TEXTS = {"تاريخ الشموع أقصر من الحد الأدنى للنموذج": "history<40",
                  "التقلب غير قابل للقياس الآن": "atr<=0",
                  "لا اتجاه مؤسسي واضح للنموذج": "no-direction"}

    def eval_probe(ctx):
        res = orig_eval(ctx)
        funnel["windows"] += 1
        snap = [d for d in strat_base.diagnosis_snapshot() if d.get("code") == "ICT"]
        if res is not None:
            funnel["completions"][str((res.checks or {}).get("model") or "?")] += 1
        elif snap:
            item = snap[-1]
            key = GATE_TEXTS.get((item.get("missing") or [""])[0], "ladder-refusal") if item.get("pre") else "ladder-refusal"
            funnel["pre_gate"][key] += 1
        return res

    ict.evaluate = eval_probe

    def sim_probe(sym, cand, future, start_idx, spread_pips=0.5):
        tr = orig_sim(sym, cand, future, start_idx, spread_pips=spread_pips)
        try:
            checks = dict(getattr(cand, "checks", {}) or {})
            model = str(checks.get("model") or "?")
            entry, stop = float(tr.entry), float(tr.stop)
            risk = abs(entry - stop)
            window = candles[:start_idx + 1]
            a = atr(window)
            z = checks.get("entry_zone")
            close_sig = float(window[-1]["close"])
            late = False
            if isinstance(z, (tuple, list)) and z[1] > z[0] > 0 and a > 0:
                near = float(z[1]) if tr.direction == "BUY" else float(z[0])
                late = abs(close_sig - near) > 0.5 * a
            mss = ict_lib.detect_mss(window)
            mss_age = (len(window) - 1 - int(mss["index"])) if mss.get("index") is not None else None
            swp = liquidity_sweep(window)
            bias, _ = htf_bias_direction(resample_htf(window, 4 if tf == "M15" else 4))
            trend = structure_labels(window[-120:]).get("trend")
            hour = int(candles[tr.entry_idx]["datetime"].split(" ")[1].split(":")[0])
            spread_price = max(0.0, spread_pips) * pip
            rec = {"model": model, "direction": tr.direction, "entry_idx": tr.entry_idx,
                   "exit_idx": tr.exit_idx, "outcome": tr.outcome, "r": tr.r_result,
                   "rr": float(tr.rr), "filled": tr.outcome != "UNFILLED",
                   "risk_atr": (risk / a) if a > 0 else 0.0,
                   "er": round(efficiency_ratio(window), 4),
                   "vol_bucket": "NA",
                   "htf_bias": bias, "struct_trend": trend,
                   "session": ("asia" if hour >= 21 or hour < 6 else ("london" if hour < 12 else "ny")),
                   "hour": hour, "mss_age": mss_age, "sweep_level": swp.get("level"),
                   "zone": [float(z[0]), float(z[1])] if isinstance(z, (tuple, list)) and len(z) == 2 else None,
                   "zone_kind": str(checks.get("zone_kind") or ""), "late_entry": late,
                   "dur_bars": tr.exit_idx - tr.entry_idx, "score": tr.score}
            records.append(rec)
        except Exception as exc:
            records.append({"model": "?", "error": f"{type(exc).__name__}: {exc}", "entry_idx": tr.entry_idx})
        return tr

    backtest._simulate_trade = sim_probe
    patches = []
    orig_fns = {}

    def P(mod, name, fn):
        orig_fns[(mod.__name__, name)] = getattr(mod, name)
        setattr(mod, name, fn)
        patches.append((mod, name))

    if variant != "baseline":
        orig_bs = ict_lib.breaker_verified
        orig_mss = ict_lib.detect_mss
        orig_disp = ict_lib.displacement_read
        orig_link = ict_lib.displacement_linked_fvgs

        def no_breaker(cs, obs, direction, a):
            return (False, None)

        def no_mss(cs):
            out = dict(orig_mss(cs))
            out.update(mss=False, dir="")
            return out

        def no_disp(cs, a, lookback=8):
            return {"present": False, "dir": "", "strength": 0.0, "index": None}

        def no_linked(cs, fvgs, disp, a, max_age=12):
            return []

        def no_reclaim(cs, direction, level):
            return False

        if variant == "REVERSAL":
            P(ict_lib, "breaker_verified", no_breaker)
            P(ict, "_reclaim", no_reclaim)
            P(ict_lib, "displacement_linked_fvgs", no_linked)
        elif variant == "BREAKER":
            P(ict_lib, "displacement_read", no_disp)
            P(ict, "_reclaim", no_reclaim)
        elif variant == "FVG_CONTINUATION":
            P(ict_lib, "detect_mss", no_mss)
            P(ict, "_reclaim", no_reclaim)
        elif variant == "SWEEP_CONTINUATION":
            P(ict_lib, "detect_mss", no_mss)
            P(ict_lib, "displacement_linked_fvgs", no_linked)
        elif variant == "OTE_CONTINUATION":
            P(ict_lib, "displacement_read", no_disp)
            P(ict_lib, "breaker_verified", no_breaker)
            P(ict, "_reclaim", no_reclaim)

    try:
        rep = run_backtest(symbol, tf, candles=candles, strategies=["ICT"])
    finally:
        backtest._simulate_trade = orig_sim
        ict.evaluate = orig_eval
        for mod, name in patches:
            setattr(mod, name, orig_fns[(mod.__name__, name)])

    out = {"asset": asset, "variant": variant, "bars": len(candles), "spread_pips": spread_pips,
           "engine": {"error": rep.error or "", "bars_tested": rep.bars_tested,
                      "total_signals": rep.total_signals, "filled": rep.filled_trades,
                      "unfilled": rep.unfilled, "wins": rep.wins, "losses": rep.losses,
                      "win_rate_pct": rep.win_rate_pct, "net_r": rep.net_r,
                      "expectancy_r": rep.expectancy_r, "profit_factor": rep.profit_factor,
                      "max_drawdown_r": rep.max_drawdown_r},
           "funnel": {"windows": funnel["windows"], "completions": dict(funnel["completions"]),
                      "pre_gate": dict(funnel["pre_gate"])},
           "records": records}
    dst = DATA_DIR / "p0_runs" / f"{asset}__{variant}.json"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"[{asset}/{variant}] filled={rep.filled_trades} net_r={rep.net_r} pf={rep.profit_factor} -> {dst}")
    return out


def aggregate(assets: list[str]) -> None:
    from fysb import instruments
    FOLD_FRAC = ((0.00, 0.25, "IS1"), (0.25, 0.50, "VAL"), (0.50, 0.75, "OOS1"), (0.75, 1.00, "OOS2"))
    COSTS = {"XAUUSD": {"comm_pips": 0.3, "slip_pips": 0.5}, "BTCUSD": {"comm_pips": 2.0, "slip_pips": 5.0}}

    def fold_of(idx, n):
        f = idx / max(n, 1)
        for lo, hi, name in FOLD_FRAC:
            if lo <= f < hi or (name == "OOS2" and f >= hi):
                return name
        return "OOS2"

    def cell(recs):
        f = [r for r in recs if r.get("filled") and "error" not in r]
        wins = [r for r in f if r["r"] > 0]
        losses = [r for r in f if r["r"] < 0]
        gw = sum(r["r"] for r in wins)
        gl = abs(sum(r["r"] for r in losses))
        eq = peak = dd = 0.0
        for r in f:
            eq += r["r"]; peak = max(peak, eq); dd = max(dd, peak - eq)
        return {"n": len(f), "unfilled": len(recs) - len(f),
                "wins": len(wins), "losses": len(losses),
                "wr": round(100 * len(wins) / len(f), 1) if f else None,
                "pf": round(gw / gl, 2) if gl > 1e-9 else (99.0 if gw > 0 else None),
                "net_r": round(sum(r["r"] for r in f), 2),
                "exp": round(sum(r["r"] for r in f) / len(f), 3) if f else None,
                "avg_win": round(gw / len(wins), 3) if wins else None,
                "avg_loss": round(-gl / len(losses), 3) if losses else None,
                "maxdd": round(dd, 2),
                "dur": round(sum(r["dur_bars"] for r in f) / len(f), 1) if f else None,
                "tp1": sum(1 for r in f if r["outcome"] in ("TP1_BE", "TP2_BE", "TP3_HIT")),
                "tp2": sum(1 for r in f if r["outcome"] in ("TP2_BE", "TP3_HIT")),
                "tp3": sum(1 for r in f if r["outcome"] == "TP3_HIT"),
                "sl": sum(1 for r in f if r["outcome"] == "SL_HIT"),
                "be": sum(1 for r in f if r["outcome"] in ("TP1_BE", "TP2_BE")),
                "time_exits": sum(1 for r in f if r["outcome"] == "TIME_EXIT"),
                "unjudgeable": len(f) < 30}

    result: dict[str, dict] = {}
    for asset in assets:
        symbol, tf, _ = ASSETS[asset]
        runs = {}
        for variant in ("baseline",) + MODEL_KEYS:
            p = DATA_DIR / "p0_runs" / f"{asset}__{variant}.json"
            runs[variant] = json.loads(p.read_text(encoding="utf-8"))
        n_bars = runs["baseline"]["bars"]
        result[asset] = {"bars": n_bars, "spread_pips": runs["baseline"]["spread_pips"],
                         "baseline": {}, "independent": {}}
        # baseline: fold stats per SELECTED model + overall
        base_recs = [r for r in runs["baseline"]["records"] if "error" not in r]
        overall = cell(base_recs)
        ov = {k: v for k, v in overall.items()}
        ov["folds"] = {}
        for lo, hi, name in FOLD_FRAC:
            ov["folds"][name] = cell([r for r in base_recs if fold_of(r["entry_idx"], n_bars) == name])
        result[asset]["baseline"]["ALL"] = ov
        for m in MODEL_KEYS:
            cm = cell([r for r in base_recs if r.get("model") == m])
            cm["folds"] = {name: cell([r for r in base_recs if r.get("model") == m and fold_of(r["entry_idx"], n_bars) == name])
                           for _, _, name in FOLD_FRAC}
            result[asset]["baseline"][m] = cm
        # independent per-model (forced runs)
        for m in MODEL_KEYS:
            recs = [r for r in runs[m]["records"] if "error" not in r]
            indep = cell(recs)
            indep["folds"] = {name: cell([r for r in recs if fold_of(r["entry_idx"], n_bars) == name])
                              for _, _, name in FOLD_FRAC}
            indep["unfilled_detail"] = {"cand": runs[m]["engine"]["total_signals"]}
            # completion counts from forced run funnel (records include unfilled candidates)
            result[asset]["independent"][m] = indep
        # opportunity counts: windows where the model's mandatory conditions COMPLETED
        result[asset]["completions"] = {v: runs[v]["funnel"]["completions"] for v in runs}
        result[asset]["pre_gate"] = runs["baseline"]["funnel"]["pre_gate"]
        result[asset]["windows"] = runs["baseline"]["funnel"]["windows"]

    blob = json.dumps(result, ensure_ascii=False, indent=1)
    (DATA_DIR / "p0_runs" / "aggregate.json").write_text(blob, encoding="utf-8")
    print(json.dumps({a: {"baseline_ALL": result[a]["baseline"]["ALL"],
                          "independent": {m: {k: result[a]["independent"][m][k] for k in ("n", "wr", "pf", "exp", "net_r", "maxdd")}
                                           for m in MODEL_KEYS}}
                         for a in result}, ensure_ascii=False, indent=1)[:4000])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True, choices=["run", "aggregate"])
    ap.add_argument("--asset", default="XAUUSD_M15", choices=list(ASSETS.keys()))
    ap.add_argument("--variant", default="baseline", choices=["baseline"] + list(MODEL_KEYS))
    ap.add_argument("--assets", default="XAUUSD_M15,XAUUSD_H1,BTCUSD_M15")
    ap.add_argument("--limit", type=int, default=0, help="smoke-test: truncate series to N bars")
    a = ap.parse_args()
    if a.mode == "run":
        if a.limit:
            # smoke only: shrink the in-memory series (never written to disk data)
            import fysb.engines.backtest as _bt
            orig_load = load
            def limited(asset):
                return orig_load(asset)[:a.limit]
            load = limited
            ASSETS[a.asset] = (ASSETS[a.asset][0], ASSETS[a.asset][1], ASSETS[a.asset][2])
        run_variant(a.asset, a.variant)
    else:
        aggregate(a.assets.split(","))
