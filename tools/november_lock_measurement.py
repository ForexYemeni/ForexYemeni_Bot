"""November lock-50 measurement — owner decree (2026-11-26).

Question: does the +50-pip lock insurance change expectancy / max drawdown on
REAL XAUUSD November-2025 signals, all 18 strategies × all 8 timeframes,
capital $250, fixed 0.01 lot?

Method (pre-declared in docs/november_lock_measurement_protocol.md — rules
fixed BEFORE any run, never modified after seeing results):
  * candidates = the REAL production walk (backtest.run_backtest as shipped:
    18 strategies, consensus + quality + RR gates, structural targets,
    12-bar fill, real 2.5-pip spread) — captured with the SAME probe pattern
    as the proven style_policy harness (v8.19.0);
  * each captured candidate is re-simulated TWICE by one clone of
    backtest._simulate_trade semantics — the ONLY difference is the lock
    flag (50 pips, armed on a pure survival bar at hit_tp==0, closed at the
    locked level on later bars, lock-first conservative in armed bars);
  * November entry window only; exit horizon 720 bars or data end;
  * $ accounting: 0.01 lot gold = exactly $0.10 per pip; equity ordered by
    exit time from $250; no compounding.
"""
from __future__ import annotations

import csv
import json
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("BOT_TOKEN", "000:nov-dummy")
os.environ.setdefault("ADMIN_ID", "1")
os.environ.setdefault("FYSB_PRICE_GATE", "0")

DATA_DIR = Path(__file__).resolve().parent / "oos_data"

# tf → (file, warmup). W1 warmup 30 = the ONE disclosed deviation (data starts 2025-01-02).
TFS = {
    "M1": ("NOV25_XAUUSD_M1.csv", 60),
    "M5": ("NOV25_XAUUSD_M5.csv", 60),
    "M15": ("NOV25_XAUUSD_M15.csv", 60),
    "M30": ("NOV25_XAUUSD_M30.csv", 60),
    "H1": ("NOV25_XAUUSD_H1.csv", 60),
    "H4": ("NOV25_XAUUSD_H4.csv", 60),
    "D1": ("NOV25_XAUUSD_D1.csv", 60),
    "W1": ("NOV25_XAUUSD_W1.csv", 30),
}

ENTRY_A = datetime.fromisoformat(os.environ.get("NOV_ENTRY_A", "2025-11-01T00:00:00"))
ENTRY_B = datetime.fromisoformat(os.environ.get("NOV_ENTRY_B", "2025-12-01T00:00:00"))
HORIZON = 720          # bars after fill for the re-simulation (pre-declared)
LOCK_PIPS = 50.0       # the owner's insurance threshold
USD_PER_PIP = 0.10     # 0.01 lot gold: exactly $0.10 per 0.1 price pip
CAPITAL = 250.0


def _file_for(tf: str) -> str:
    import json as _json
    fmap = os.environ.get("NOV_FILE_MAP")
    if fmap:
        m = _json.loads(fmap)
        if tf in m:
            return m[tf]
    return TFS[tf][0]


def _warmup_for(tf: str) -> int:
    import json as _json
    wmap = os.environ.get("NOV_WARMUP_MAP")
    if wmap:
        m = _json.loads(wmap)
        if tf in m:
            return int(m[tf])
    return TFS[tf][1]


def load(tf: str) -> list[dict]:
    fn = _file_for(tf)
    out = []
    with (DATA_DIR / fn).open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            out.append({"datetime": r["datetime"].replace("T", " ").split("+")[0],
                        "open": float(r["open"]), "high": float(r["high"]),
                        "low": float(r["low"]), "close": float(r["close"]),
                        "volume": float(r["volume"] or 0)})
    return out


def simulate(direction: str, entry: float, stop: float, tp1: float, tp2: float,
             tp3: float, future: list[dict], spread: float,
             lock_pips: float | None) -> dict:
    """Exact clone of backtest._simulate_trade semantics (+ the lock block).
    The lock is the ONLY difference between the two arms."""
    pip_den = abs(entry - stop)
    if pip_den <= 1e-9 or not future:
        return {"filled": False, "outcome": "UNFILLED", "r": 0.0, "dur": 0}
    fill_offset = -1
    for k, bar in enumerate(future[:12]):
        hi, lo = float(bar["high"]), float(bar["low"])
        if lo <= entry <= hi:
            fill_offset = k
            break
    if fill_offset < 0:
        return {"filled": False, "outcome": "UNFILLED", "r": 0.0, "dur": 0}

    tp1_r = abs(tp1 - entry) / pip_den
    tp2_r = abs(tp2 - entry) / pip_den
    tp3_r = abs(tp3 - entry) / pip_den
    realized_r, rem_weight, hit_tp, tp_hit_bar = 0.0, 1.0, 0, -1
    outcome, exit_offset = "TIME_EXIT", len(future) - 1
    armed, locked_sl = False, 0.0

    for k in range(fill_offset, len(future)):
        bar = future[k]
        hi, lo = float(bar["high"]), float(bar["low"])
        if direction == "BUY":
            sl_hit = lo <= stop + spread
            be_hit = lo <= entry + spread
            t1_hit, t2_hit, t3_hit = hi >= tp1 + spread, hi >= tp2 + spread, hi >= tp3 + spread
        else:
            sl_hit = hi >= stop - spread
            be_hit = hi >= entry - spread
            t1_hit, t2_hit, t3_hit = lo <= tp1 - spread, lo <= tp2 - spread, lo <= tp3 - spread

        # --- the lock close (armed trades): protective level FIRST ----------
        if armed:
            lock_touch = (lo <= locked_sl) if direction == "BUY" else (hi >= locked_sl)
            if lock_touch:
                # +50 pips on the remaining weight: price distance = pips × 0.1
                realized_r += rem_weight * ((LOCK_PIPS * 0.1) / pip_den)
                outcome, exit_offset = "LOCKED_50", k
                break

        # Conservative SL-first BEFORE any TP is banked (the original stop is
        # dead once the lock is armed — the locked level replaced it).
        if not armed and hit_tp == 0 and sl_hit:
            realized_r = -1.0
            outcome, exit_offset = "SL_HIT", k
            break

        # Breakeven stop-out on a subsequent bar after TP1/TP2 (lock checked
        # above; for BUY locked_sl sits ABOVE entry so the lock returns first).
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

        # --- the lock arm: ONLY on a pure survival bar at hit_tp==0 ---------
        if lock_pips and not armed and hit_tp == 0 and not sl_hit:
            fav = ((hi - entry) if direction == "BUY" else (entry - lo))
            if fav >= lock_pips * 0.1:
                armed = True
                locked_sl = (entry + lock_pips * 0.1) if direction == "BUY" \
                    else (entry - lock_pips * 0.1)

    if outcome == "TIME_EXIT":
        last_close = float(future[exit_offset]["close"])
        signed = (last_close - entry) if direction == "BUY" else (entry - last_close)
        realized_r += rem_weight * (signed / pip_den)
    return {"filled": True, "outcome": outcome, "r": round(realized_r, 3),
            "dur": exit_offset - fill_offset, "fill_off": fill_offset,
            "armed": armed}


def _clean_r(x: float) -> float:
    return round(x, 6)


def measure_tf(tf: str) -> dict:
    from fysb import config, db
    config.DB_PATH = os.environ.get("DB_PATH", "/tmp/nov_lock.db")
    config.DATABASE_URL = ""
    config.USE_PG = False
    db.init_db()

    from fysb.engines import backtest
    from fysb import instruments

    candles = load(tf)
    warmup = _warmup_for(tf)
    spread_pips = float(instruments.typical_spread_pips("XAUUSD"))
    n_total = len(candles)

    captured: list[dict] = []
    orig_sim = backtest._simulate_trade

    def sim_probe(sym, cand, future, start_idx, spread_pips=0.5):
        tr = orig_sim(sym, cand, future, start_idx, spread_pips=spread_pips)
        dt = datetime.fromisoformat(candles[start_idx]["datetime"])
        if ENTRY_A <= dt < ENTRY_B:
            captured.append({
                "code": cand.code, "direction": cand.direction,
                "entry": float(cand.entry), "stop": float(cand.stop),
                "tp1": float(cand.tp1), "tp2": float(cand.tp2), "tp3": float(cand.tp3),
                "rr": float(cand.rr), "score": int(getattr(cand, "score", 0) or 0),
                "entry_dt": candles[start_idx]["datetime"], "start_idx": start_idx,
            })
        return tr

    backtest._simulate_trade = sim_probe
    try:
        rep = backtest.run_backtest("XAUUSD", tf, candles=candles,
                                    spread_pips=spread_pips, warmup=warmup)
    finally:
        backtest._simulate_trade = orig_sim

    spread = spread_pips * 0.1
    for cap in captured:
        i = cap["start_idx"]
        future = candles[i + 1: min(n_total, i + 2 + HORIZON)]
        off = simulate(cap["direction"], cap["entry"], cap["stop"], cap["tp1"],
                       cap["tp2"], cap["tp3"], future, spread, None)
        on = simulate(cap["direction"], cap["entry"], cap["stop"], cap["tp1"],
                      cap["tp2"], cap["tp3"], future, spread, LOCK_PIPS)
        cap["off"], cap["on"] = off, on

    return {"tf": tf, "candles": n_total,
            "window": [candles[0]["datetime"], candles[-1]["datetime"]],
            "spread_pips": spread_pips, "warmup": warmup,
            "candidates": len(captured), "records": captured}


def _equity_curve(records: list[dict], arm: str) -> tuple[float, float, float]:
    """(net_$, maxDD_$, final_equity) — exit-time ordered, no compounding."""
    exits = []
    for c in records:
        a = c[arm]
        if a["filled"]:
            exits.append((c["start_idx"] + max(0, a["dur"]),
                          a["r"] * (abs(c["entry"] - c["stop"]) / 0.1) * USD_PER_PIP))
    exits.sort(key=lambda x: x[0])
    equity, peak, dd, net = CAPITAL, 0.0, 0.0, 0.0
    for _t, usd in exits:
        net += usd
        equity = CAPITAL + net
        peak = max(peak, equity)
        dd = max(dd, peak - equity)
    return round(net, 2), round(dd, 2), round(CAPITAL + net, 2)


def metrics(records: list[dict], arm: str) -> dict:
    filled = [c for c in records if c[arm]["filled"]]
    rs = [c[arm]["r"] for c in filled]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    gross_w, gross_l = sum(wins), abs(sum(losses))
    net_usd, dd_usd, final_eq = _equity_curve(records, arm)
    return {
        "n": len(filled),
        "wr": round(len(wins) / len(rs), 3) if rs else None,
        "pf": round(gross_w / gross_l, 2) if gross_l > 0 else None,
        "exp_r": round(sum(rs) / len(rs), 3) if rs else None,
        "net_r": round(sum(rs), 2),
        "net_usd": net_usd,
        "max_dd_usd": dd_usd,
        "final_equity": final_eq,
        "lock_close_share": round(
            sum(1 for c in filled if c[arm]["outcome"] == "LOCKED_50") / len(filled), 3)
            if filled and arm == "on" else None,
    }


def main() -> None:
    wanted = [a for a in sys.argv[1:] if a.upper() in TFS] or list(TFS)
    out = {}
    for tf in wanted:
        print(f"=== XAUUSD {tf}: production walk + lock A/B ===", flush=True)
        res = measure_tf(tf)
        res["off_metrics"] = metrics(res["records"], "off")
        res["on_metrics"] = metrics(res["records"], "on")
        mo, mn = res["off_metrics"], res["on_metrics"]
        print(f"  cand={res['candidates']:3d}  OFF n={mo['n']} exp={mo['exp_r']}R "
              f"PF={mo['pf']} net=${mo['net_usd']} DD=${mo['max_dd_usd']}", flush=True)
        print(f"            ON  n={mn['n']} exp={mn['exp_r']}R "
              f"PF={mn['pf']} net=${mn['net_usd']} DD=${mn['max_dd_usd']} "
              f"lockCloses={mn['lock_close_share']}", flush=True)
        for rec in res["records"]:
            rec.pop("_future", None)
        out[tf] = res
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if os.environ.get("NOV_OUT"):
        path = DATA_DIR / os.environ["NOV_OUT"]
    elif len(wanted) == 1:
        path = DATA_DIR / f"nov25_lock_results_{wanted[0]}.json"
    else:
        path = DATA_DIR / "nov25_lock_results.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"saved → {path.name}")


if __name__ == "__main__":
    main()
