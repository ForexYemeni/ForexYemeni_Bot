"""Style-policy measurement harness — v8.19.0 (owner decree: strategic AND
computational plan, 100% measured).

Question: do per-STYLE exit policies (SCALP fast ladder / SWING wide ladder)
beat the as-shipped structural ladder, using the SAME real engine entries?
Controlled experiment: one walk-forward pass per asset window captures every
candidate the production engines produce (run_backtest = the live path), then
each captured entry is re-simulated under three exit policies — identical
entry/stop/fill rules, ONLY the exit differs (see the PRE-DECLARED decision
rules in docs/style_policies_v8190_workplan.md §3; rules were fixed BEFORE
any run and are not modified after seeing results).

Folds = chronological quarters of each series (analysis-only slicing, no
tuning). Costs = real per-market spread inside the simulator; the engine
stays spread-only (same disclosure as Phase 0). Raw results land in
tools/oos_data/style_policies_results.json (git-ignored); final tables go
into the workplan document.
"""
from __future__ import annotations

import csv
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("BOT_TOKEN", "000:sp-dummy")
os.environ.setdefault("ADMIN_ID", "1")
os.environ.setdefault("FYSB_PRICE_GATE", "0")

DATA_DIR = Path(__file__).resolve().parent / "oos_data"

ASSETS = {
    "XAUUSD_M15": ("XAUUSD", "M15", DATA_DIR / "XAUUSD_15m.csv"),
    "XAUUSD_H1": ("XAUUSD", "H1", DATA_DIR / "XAUUSD_1h.csv"),
    "BTCUSD_M15": ("BTCUSD", "M15", DATA_DIR / "BTCUSD_15m.csv"),
}

# The three policies (pre-declared in the workplan §2 — do not tune after runs).
POLICIES = {
    "SCALP": {"ladder_r": (1.0, 1.5, 2.0), "max_hold": 16},
    "INTRADAY": {"ladder_r": None, "max_hold": 48},   # None = candidate's own structural ladder (as-shipped)
    "SWING": {"ladder_r": (3.0, 4.5, 6.5), "max_hold": 96},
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


def policy_simulate(direction: str, entry: float, stop: float,
                    tp1: float, tp2: float, tp3: float,
                    future: list[dict], max_hold: int) -> dict:
    """Faithful clone of backtest._simulate_trade with parameterized ladder
    and max-hold. SL-first, BE stop-out the bar after TP1/TP2, 0.50/0.25/0.25
    weights, TIME_EXIT marks the remaining weight at the close. Spread added
    by the caller inside entry/stop/tp levels? NO — identical to production:
    the caller passes levels already; here we apply spread to crossings the
    same way production does (spread argument below)."""
    risk = abs(entry - stop)
    if risk <= 1e-9 or not future:
        return {"filled": False, "outcome": "UNFILLED", "r": 0.0, "dur": 0}
    fill_offset = -1
    for k, bar in enumerate(future[:12]):
        hi, lo = float(bar["high"]), float(bar["low"])
        if lo <= entry <= hi:
            fill_offset = k
            break
    if fill_offset < 0:
        return {"filled": False, "outcome": "UNFILLED", "r": 0.0, "dur": 0}
    tp1_r = abs(tp1 - entry) / risk
    tp2_r = abs(tp2 - entry) / risk
    tp3_r = abs(tp3 - entry) / risk
    realized_r, rem_weight, hit_tp, tp_hit_bar = 0.0, 1.0, 0, -1
    outcome, exit_offset = "TIME_EXIT", min(len(future) - 1, fill_offset + max(1, max_hold))
    end = min(len(future), fill_offset + max(1, max_hold) + 1)
    for k in range(fill_offset, end):
        bar = future[k]
        hi, lo = float(bar["high"]), float(bar["low"])
        if direction == "BUY":
            sl_hit, be_hit = lo <= stop, lo <= entry
            t1_hit, t2_hit, t3_hit = hi >= tp1, hi >= tp2, hi >= tp3
        else:
            sl_hit, be_hit = hi >= stop, hi >= entry
            t1_hit, t2_hit, t3_hit = lo <= tp1, lo <= tp2, lo <= tp3
        if hit_tp == 0 and sl_hit:
            outcome, exit_offset = "SL_HIT", k
            break
        if hit_tp in (1, 2) and be_hit and k > tp_hit_bar:
            outcome, exit_offset = f"TP{hit_tp}_BE", k
            break
        if hit_tp == 0 and t1_hit:
            realized_r += 0.50 * tp1_r; rem_weight = 0.50; hit_tp = 1; tp_hit_bar = k
        if hit_tp == 1 and t2_hit:
            realized_r += 0.25 * tp2_r; rem_weight = 0.25; hit_tp = 2; tp_hit_bar = k
        if hit_tp == 2 and t3_hit:
            realized_r += 0.25 * tp3_r; rem_weight = 0.0; hit_tp = 3
            outcome, exit_offset = "TP3_HIT", k
            break
    if outcome == "TIME_EXIT":
        last_close = float(future[exit_offset]["close"])
        signed = (last_close - entry) if direction == "BUY" else (entry - last_close)
        realized_r += rem_weight * (signed / risk)
    return {"filled": True, "outcome": outcome, "r": round(realized_r, 3),
            "dur": exit_offset - fill_offset}


def measure(asset: str) -> dict:
    from fysb import config, db
    config.DB_PATH = os.environ.get("DB_PATH", "/tmp/sp_harness.db")
    config.DATABASE_URL = ""
    config.USE_PG = False
    db.init_db()

    from fysb.engines import backtest
    from fysb import instruments

    symbol, tf, _ = ASSETS[asset]
    candles = load(asset)
    spread_pips = float(instruments.typical_spread_pips(symbol))

    captured: list[dict] = []
    future_by_idx: dict[int, list[dict]] = {}   # shared slice per start_idx (memory)
    orig_sim = backtest._simulate_trade

    def sim_probe(sym, cand, future, start_idx, spread_pips=0.5):
        tr = orig_sim(sym, cand, future, start_idx, spread_pips=spread_pips)
        future_by_idx.setdefault(start_idx, [dict(b) for b in future])
        captured.append({
            "code": cand.code, "direction": cand.direction,
            "entry": float(cand.entry), "stop": float(cand.stop),
            "tp1": float(cand.tp1), "tp2": float(cand.tp2), "tp3": float(cand.tp3),
            "rr": float(cand.rr), "score": int(cand.score),
            "entry_dt": candles[start_idx]["datetime"],
            "start_idx": start_idx, "future_len": len(future),
            "baseline_r": float(tr.r_result), "baseline_outcome": tr.outcome,
        })
        return tr

    backtest._simulate_trade = sim_probe
    try:
        rep = backtest.run_backtest(symbol, tf, candles=candles, spread_pips=spread_pips)
    finally:
        backtest._simulate_trade = orig_sim

    n_total = len(candles)
    for pol, cfg in POLICIES.items():
        for cap in captured:
            if cfg["ladder_r"] is None:
                tp1, tp2, tp3 = cap["tp1"], cap["tp2"], cap["tp3"]
            else:
                risk = abs(cap["entry"] - cap["stop"])
                d = 1 if cap["direction"] == "BUY" else -1
                tp1 = cap["entry"] + d * cfg["ladder_r"][0] * risk
                tp2 = cap["entry"] + d * cfg["ladder_r"][1] * risk
                tp3 = cap["entry"] + d * cfg["ladder_r"][2] * risk
            res = policy_simulate(cap["direction"], cap["entry"], cap["stop"],
                                  tp1, tp2, tp3, future_by_idx[cap["start_idx"]],
                                  cfg["max_hold"])
            cap[f"{pol}_r"] = res["r"]
            cap[f"{pol}_outcome"] = res["outcome"]
            cap[f"{pol}_dur"] = res["dur"]
            cap[f"{pol}_filled"] = res["filled"]

    # folds = chronological quarters by entry index
    def fold_of(idx: int) -> int:
        return min(3, int(4 * idx / max(1, n_total)))

    def metrics(policy: str) -> dict:
        filled = [c for c in captured if c[f"{policy}_filled"]]
        rs = [c[f"{policy}_r"] for c in filled]
        wins = [r for r in rs if r > 0]
        losses = [r for r in rs if r <= 0]
        gross_w, gross_l = sum(wins), abs(sum(losses))
        # max drawdown on cumulative R (chronological)
        cum, peak, dd = 0.0, 0.0, 0.0
        for r in rs:
            cum += r
            peak = max(peak, cum)
            dd = max(dd, peak - cum)
        folds = {}
        for i in range(4):
            frs = [c[f"{policy}_r"] for c in filled if fold_of(c["start_idx"]) == i]
            folds[f"f{i+1}"] = {"n": len(frs),
                                "exp_r": round(sum(frs) / len(frs), 3) if frs else None,
                                "net_r": round(sum(frs), 2)}
        return {
            "candidates": len(captured), "filled": len(filled),
            "fill_rate": round(len(filled) / len(captured), 3) if captured else 0.0,
            "wr": round(len(wins) / len(rs), 3) if rs else None,
            "pf": round(gross_w / gross_l, 2) if gross_l > 0 else None,
            "exp_r": round(sum(rs) / len(rs), 3) if rs else None,
            "net_r": round(sum(rs), 2),
            "avg_win_r": round(gross_w / len(wins), 3) if wins else None,
            "avg_loss_r": round(-gross_l / len(losses), 3) if losses else None,
            "max_dd_r": round(dd, 2),
            "time_exit_share": round(
                sum(1 for c in filled if c[f"{policy}_outcome"] == "TIME_EXIT") / len(filled), 3)
                if filled else None,
            "median_dur_bars": sorted(c[f"{policy}_dur"] for c in filled)[len(filled) // 2] if filled else None,
            "folds": folds,
        }

    return {"asset": asset, "symbol": symbol, "timeframe": tf,
            "candles": n_total, "window": [candles[0]["datetime"], candles[-1]["datetime"]],
            "spread_pips": spread_pips,
            "policies": {p: metrics(p) for p in POLICIES},
            "records": captured}


def main() -> None:
    # --asset=XAUUSD_M15,BTCUSD_M15 → parallel-friendly per-process runs
    # (same walk semantics per asset; results merged by the aggregator).
    wanted = os.environ.get("SP_ASSETS", "")
    assets = [a for a in (wanted.split(",") if wanted else []) if a in ASSETS] or list(ASSETS)
    single = len(assets) == 1
    out = {}
    for asset in assets:
        print(f"=== {asset}: walk-forward + 3 policies ===", flush=True)
        out[asset] = measure(asset)
        for pol, m in out[asset]["policies"].items():
            print(f"  {pol:9s} cand={m['candidates']:4d} filled={m['filled']:4d} "
                  f"PF={m['pf']} exp={m['exp_r']}R net={m['net_r']}R "
                  f"WR={m['wr']} DD={m['max_dd_r']}R", flush=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if single:
        path = DATA_DIR / f"style_policies_results_{assets[0]}.json"
    else:
        path = DATA_DIR / "style_policies_results.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"saved → {path.name}")


if __name__ == "__main__":
    main()
