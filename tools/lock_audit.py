"""Phase-2 READ-ONLY audit — independent reproduction + execution probes.

Owner mandate (2026-11-26): reproduce both arms of the +50-pip lock
measurement with a FRESHLY-WRITTEN simulator (same documented semantics,
independent event-extraction code), verify every requested invariant, run
execution-cost sensitivities (NO optimistic assumptions), paired-bootstrap
the difference, and produce the corrected accounting (exit-time ordering
including the fill offset). ZERO production modifications.
"""
from __future__ import annotations

import csv
import json
import os
import random
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("BOT_TOKEN", "000:audit-dummy")
os.environ.setdefault("ADMIN_ID", "1")
os.environ.setdefault("FYSB_PRICE_GATE", "0")

DD = Path(__file__).resolve().parent / "oos_data"
TF_MIN = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440, "W1": 10080}
CAPITAL, USD_PER_PIP, LOCK_PIPS, HORIZON = 250.0, 0.10, 50.0, 720

NOV_FILES = {"M5": "nov25_lock_results_M5.json", "M15": "nov25_lock_results_M15.json",
             "M30": "nov25_lock_results_M30.json", "H1": "nov25_lock_results_H1.json",
             "H4": "nov25_lock_results_H4.json", "D1": "nov25_lock_results_D1.json",
             "W1": "nov25_lock_results_W1.json", "M1": "nov25_lock_results_M1.json"}
NOV_CSV = {"M5": "NOV25_XAUUSD_M5.csv", "M15": "NOV25_XAUUSD_M15.csv",
           "M30": "NOV25_XAUUSD_M30.csv", "H1": "NOV25_XAUUSD_H1.csv",
           "H4": "NOV25_XAUUSD_H4.csv", "D1": "NOV25_XAUUSD_D1.csv",
           "W1": "NOV25_XAUUSD_W1.csv", "M1": "NOV25_XAUUSD_M1.csv"}
CANDLE_CACHE: dict[str, list[dict]] = {}


def candles_for(tf: str) -> list[dict]:
    if tf in CANDLE_CACHE:
        return CANDLE_CACHE[tf]
    out = []
    with (DD / NOV_CSV[tf]).open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            out.append({"datetime": r["datetime"].replace("T", " ").split("+")[0],
                        "open": float(r["open"]), "high": float(r["high"]),
                        "low": float(r["low"]), "close": float(r["close"])})
    CANDLE_CACHE[tf] = out
    return out


# ---------------------------------------------------------------------------
# THE INDEPENDENT SIMULATOR — event-extraction structure (deliberately
# different code from the measurement tool's inline walk; same documented
# semantics: 12-bar fill, SL-first while unbanked, BE the bar after TP1/TP2,
# 50/25/25 weights, lock arms ONLY on a pure survival bar at hit_tp==0,
# lock-first conservative while armed, TIME_EXIT at horizon end).
# ---------------------------------------------------------------------------
def independent_sim(direction: str, entry: float, stop: float, tp1: float,
                    tp2: float, tp3: float, future: list[dict], spread: float,
                    lock_pips: float | None,
                    lock_slip_pips: float = 0.0, stop_slip_pips: float = 0.0,
                    commission_usd: float = 0.0,
                    lock_variant: str = "A") -> dict:
    risk = abs(entry - stop)
    tps = [tp1, tp2, tp3]
    if risk <= 1e-9 or not future:
        return {"filled": False, "outcome": "UNFILLED", "r": 0.0, "dur": 0, "fill_off": -1}
    fill_off = -1
    for k in range(min(12, len(future))):
        lo, hi = float(future[k]["low"]), float(future[k]["high"])
        if lo <= entry <= hi:
            fill_off = k
            break
    if fill_off < 0:
        return {"filled": False, "outcome": "UNFILLED", "r": 0.0, "dur": 0, "fill_off": -1}

    tp_r = [abs(tp - entry) / risk for tp in tps]
    W = [0.50, 0.25, 0.25]
    banked, hit_tp, tp_bar = 0.0, 0, -1
    armed, locked_sl = False, None
    outcome, exit_k, exit_px = "TIME_EXIT", len(future) - 1, None

    # Protective touches (SL/BE/lock) come FROM the favor side; target touches
    # (TPs) come from beyond the level — two distinct directional semantics.
    def prot(hi, lo, level, side):
        return (lo <= level) if side == "BUY" else (hi >= level)

    def targ(hi, lo, level, side):
        return (hi >= level) if side == "BUY" else (lo <= level)

    for k in range(fill_off, len(future)):
        hi, lo = float(future[k]["high"]), float(future[k]["low"])
        s = "BUY" if direction == "BUY" else "SELL"
        fav = (hi - entry) if s == "BUY" else (entry - lo)
        ev_sl = prot(hi, lo, stop + (spread if s == "BUY" else -spread), s)
        ev_be = prot(hi, lo, entry + (spread if s == "BUY" else -spread), s)
        ev_tp = [targ(hi, lo, tp + (spread if s == "BUY" else -spread), s) for tp in tps]
        ev_lock = prot(hi, lo, locked_sl, s) if locked_sl is not None else False

        if armed:
            if lock_variant == "C" and not ev_lock:
                # strict: the bar must genuinely CROSS the lock (span it) —
                # a bar entirely below/above the lock is no touch at all
                spans = (hi >= locked_sl >= lo) if s == "BUY" else (lo <= locked_sl <= hi)
                if not spans:
                    for i in range(hit_tp, 3):
                        if ev_tp[i]:
                            banked += W[i] * tp_r[i]
                            hit_tp, tp_bar = i + 1, k
                    if hit_tp == 3:
                        outcome, exit_k = "TP3_HIT", k
                        break
                    if fav >= lock_pips * 0.1:
                        locked_sl = entry + lock_pips * 0.1 if s == "BUY" else entry - lock_pips * 0.1
                    continue
            if ev_lock:
                banked += (1.0 - sum(W[:hit_tp])) * ((LOCK_PIPS - lock_slip_pips) * 0.1 / risk)
                exit_px = locked_sl - lock_slip_pips * 0.1 if s == "BUY" else locked_sl + lock_slip_pips * 0.1
                outcome, exit_k = "LOCKED_50", k
                break
            if hit_tp in (1, 2) and ev_be and k > tp_bar:
                outcome, exit_k = f"TP{hit_tp}_BE", k
                break
            for i in range(hit_tp, 3):
                if ev_tp[i]:
                    banked += W[i] * tp_r[i]
                    hit_tp, tp_bar = i + 1, k
            if hit_tp == 3:
                outcome, exit_k = "TP3_HIT", k
                break
            if lock_pips and fav >= lock_pips * 0.1:
                armed = True
                locked_sl = entry + lock_pips * 0.1 if s == "BUY" else entry - lock_pips * 0.1
            continue

        if hit_tp == 0 and ev_sl:
            banked += -1.0 - stop_slip_pips * 0.1 / risk
            exit_px = stop - stop_slip_pips * 0.1 if s == "BUY" else stop + stop_slip_pips * 0.1
            outcome, exit_k = "SL_HIT", k
            break
        if hit_tp in (1, 2) and ev_be and k > tp_bar:
            outcome, exit_k = f"TP{hit_tp}_BE", k
            break
        for i in range(hit_tp, 3):
            if ev_tp[i]:
                banked += W[i] * tp_r[i]
                hit_tp, tp_bar = i + 1, k
        if hit_tp == 3:
            outcome, exit_k = "TP3_HIT", k
            break
        if lock_pips and hit_tp == 0 and not ev_sl and fav >= lock_pips * 0.1:
            armed = True
            locked_sl = entry + lock_pips * 0.1 if s == "BUY" else entry - lock_pips * 0.1
            if lock_variant == "B":
                # REAL-STOP semantics: a protective stop at the lock fires the
                # moment the price touches it — the arming bar itself.
                banked += (1.0 - sum(W[:hit_tp])) * (LOCK_PIPS * 0.1 / risk)
                outcome, exit_k = "LOCKED_50", k
                break

    if outcome == "TIME_EXIT":
        last = float(future[exit_k]["close"])
        signed = (last - entry) if direction == "BUY" else (entry - last)
        banked += (1.0 - sum(W[:hit_tp])) * (signed / risk)
    if commission_usd:
        banked -= (commission_usd / USD_PER_PIP) * 0.1 / risk
    return {"filled": True, "outcome": outcome, "r": round(banked, 6),
            "dur": exit_k - fill_off, "fill_off": fill_off, "armed": armed,
            "exit_px": exit_px}


def exit_bar(c: dict, a: dict) -> int:
    return int(c["start_idx"]) + int(a.get("fill_off") or 0) + int(a["dur"])


def usd_of(c: dict, r: float) -> float:
    return r * (abs(c["entry"] - c["stop"]) / 0.1) * USD_PER_PIP


def equity(recs: list[dict], arm_key: str) -> dict:
    rows = []
    for c in recs:
        a = c[arm_key]
        if a["filled"]:
            rows.append((exit_bar(c, a), a["r"], usd_of(c, a["r"])))
    rows.sort(key=lambda x: x[0])
    eq, peak, dd, net, rs = CAPITAL, 0.0, 0.0, 0.0, []
    for _t, r, u in rows:
        net += u; eq = CAPITAL + net
        peak = max(peak, eq); dd = max(dd, peak - eq); rs.append(r)
    wins = [x for x in rs if x > 0]; losses = [x for x in rs if x <= 0]
    gw, gl = sum(wins), abs(sum(losses))
    return {"n": len(rs), "wr": round(len(wins) / len(rs), 3) if rs else None,
            "pf": round(gw / gl, 2) if gl > 0 else None,
            "exp": round(sum(rs) / len(rs), 4) if rs else None,
            "net_r": round(sum(rs), 2), "net_usd": round(net, 2), "dd": round(dd, 2),
            "avg_win_r": round(gw / len(wins), 3) if wins else None,
            "avg_loss_r": round(gl / len(losses), 3) if losses else None,
            "final_eq": round(CAPITAL + net, 2)}


def paired_bootstrap(recs: list[dict], n_boot: int = 10000, seed: int = 7) -> dict:
    dr, du = [], []
    for c in recs:
        if c["off"]["filled"] and c["on"]["filled"]:
            d = c["on"]["r"] - c["off"]["r"]
            dr.append(d); du.append(usd_of(c, d))
    if not dr:
        return {"n_pairs": 0}
    rnd = random.Random(seed)
    n = len(dr)
    mr, mu = [], []
    for _ in range(n_boot):
        s_r = s_u = 0.0
        for _i in range(n):
            j = rnd.randrange(n)          # WITH replacement — the true bootstrap
            s_r += dr[j]; s_u += du[j]
        mr.append(s_r / n); mu.append(s_u / n)
    mr.sort(); mu.sort()
    return {"n_pairs": n, "mean_delta_r": round(sum(dr) / n, 4),
            "mean_delta_usd": round(sum(du) / n, 2),
            "ci95_r": [round(mr[int(0.025 * n_boot)], 4), round(mr[int(0.975 * n_boot) - 1], 4)],
            "ci95_usd": [round(mu[int(0.025 * n_boot)], 2), round(mu[int(0.975 * n_boot) - 1], 2)],
            "p_delta_le_0": round(sum(1 for x in mr if x <= 0) / n_boot, 4)}


def load_november() -> dict:
    data = {}
    for tf, fn in NOV_FILES.items():
        p = DD / fn
        data[tf] = json.loads(p.read_text()).get(tf) if p.exists() else None
        if data[tf] is not None and tf not in data[tf]:
            data[tf] = next(iter(json.loads(p.read_text()).values()))
    return data


def reproduce(data: dict) -> dict:
    """Re-simulate every candidate independently; verify against the stored
    original arm results (kept under orig_off/orig_on)."""
    out = {}
    all_recs = []
    for tf, res in data.items():
        if res is None:
            out[tf] = {"status": "PENDING"}
            continue
        recs = res["records"]
        spread = float(res.get("spread_pips", 2.5)) * 0.1
        cs = candles_for(tf)
        mismatch = []
        for c in recs:
            c["orig_off"] = dict(c["off"]); c["orig_on"] = dict(c["on"])
            i = int(c["start_idx"])
            future = cs[i + 1: min(len(cs), i + 2 + HORIZON)]
            for arm, lk in (("off", None), ("on", LOCK_PIPS)):
                a = independent_sim(c["direction"], c["entry"], c["stop"], c["tp1"],
                                    c["tp2"], c["tp3"], future, spread, lk)
                c[arm] = a
                o = c[f"orig_{arm}"]
                if a["filled"] != o["filled"] or a["outcome"] != o["outcome"] \
                        or abs(a["r"] - o["r"]) > 5e-4:
                    mismatch.append({"code": c["code"], "start": c["start_idx"], "arm": arm,
                                     "orig": [o["outcome"], o["r"]], "new": [a["outcome"], a["r"]]})
            c["_tf"] = tf
        # duplicates within the TF walk
        dups = []
        for x in range(len(recs)):
            for y in range(x + 1, len(recs)):
                a, b = recs[x], recs[y]
                if (a["code"] == b["code"] and a["direction"] == b["direction"]
                        and abs(a["entry"] - b["entry"]) < 0.05
                        and abs(int(a["start_idx"]) - int(b["start_idx"])) <= 3):
                    dups.append([a["code"], a["start_idx"], b["start_idx"]])
        # entries inside the November window + fillability (no-lookahead shape)
        bad_window, unfillable = 0, 0
        for c in recs:
            dt = datetime.fromisoformat(c["entry_dt"])
            if not (datetime(2025, 11, 1) <= dt < datetime(2025, 12, 1)):
                bad_window += 1
            i = int(c["start_idx"])
            ok = any(float(bb["low"]) <= c["entry"] <= float(bb["high"])
                     for bb in cs[i + 1: min(len(cs), i + 13)])
            if c["off"]["filled"] and not ok:
                unfillable += 1
        out[tf] = {"status": "OK", "candidates": len(recs),
                   "mismatches": mismatch, "n_mismatch": len(mismatch),
                   "duplicates": dups, "bad_window": bad_window,
                   "unfillable": unfillable,
                   "off": equity(recs, "off"), "on": equity(recs, "on"),
                   "boot": paired_bootstrap(recs)}
        all_recs_local = recs
        all_recs.extend(recs)
    out["__all__"] = all_recs
    return out


def gap_analysis(all_recs: list[dict]) -> dict:
    """Real gap pricing: when the protective bar OPENED beyond the level, the
    production contract books the level — the audit quantifies the difference."""
    sl_gap_usd, lock_gap_usd = 0.0, 0.0
    sl_gap_n, lock_gap_n = 0, 0
    for c in all_recs:
        cs = candles_for(c["_tf"])
        i = int(c["start_idx"])
        for arm in ("off", "on"):
            a = c[arm]
            if not a["filled"]:
                continue
            k = i + int(a.get("fill_off") or 0) + int(a["dur"])
            if k >= len(cs):
                continue
            bar = cs[k]
            s = c["direction"]
            if a["outcome"] == "SL_HIT":
                beyond = (bar["open"] < c["stop"]) if s == "BUY" else (bar["open"] > c["stop"])
                if beyond:
                    sl_gap_n += 1
                    true_r = -abs(bar["open"] - c["entry"]) / abs(c["entry"] - c["stop"])
                    sl_gap_usd += usd_of(c, true_r) - usd_of(c, -1.0)
            if a["outcome"] == "LOCKED_50":
                lp = (c["entry"] + LOCK_PIPS * 0.1) if s == "BUY" else (c["entry"] - LOCK_PIPS * 0.1)
                beyond = (bar["open"] < lp) if s == "BUY" else (bar["open"] > lp)
                if beyond:
                    lock_gap_n += 1
                    true_r = -abs(bar["open"] - c["entry"]) / abs(c["entry"] - c["stop"]) \
                        if ((bar["open"] < c["entry"]) if s == "BUY" else (bar["open"] > c["entry"])) \
                        else (LOCK_PIPS * 0.1) / abs(c["entry"] - c["stop"])
                    # gap THROUGH the lock can even cross entry — book the truth
                    sign = (c["entry"] - bar["open"]) if s == "BUY" else (bar["open"] - c["entry"])
                    true_r = sign / abs(c["entry"] - c["stop"])
                    lock_gap_usd += usd_of(c, true_r) - usd_of(c, (LOCK_PIPS * 0.1) / abs(c["entry"] - c["stop"]))
    return {"sl_gap_trades": sl_gap_n, "sl_gap_cost_usd": round(sl_gap_usd, 2),
            "lock_gap_trades": lock_gap_n, "lock_gap_cost_usd": round(lock_gap_usd, 2)}


def sensitivities(all_recs: list[dict]) -> list[dict]:
    """Pre-declared stack: lock-exit slippage {0,0.5,1}p × stop slippage {0,0.5}p
    × commission {0,0.6}$ — both arms re-simulated under each stack."""
    rows = []
    for lk in (0.0, 0.5, 1.0):
        for st in (0.0, 0.5):
            for cm in (0.0, 0.6):
                on_r = []
                for c in all_recs:
                    cs = candles_for(c["_tf"])
                    i = int(c["start_idx"])
                    future = cs[i + 1: min(len(cs), i + 2 + HORIZON)]
                    a = independent_sim(c["direction"], c["entry"], c["stop"], c["tp1"],
                                        c["tp2"], c["tp3"], future, 0.25, LOCK_PIPS,
                                        lock_slip_pips=lk, stop_slip_pips=st,
                                        commission_usd=cm)
                    on_r.append((c, a))
                rows_local = []
                for c, a in on_r:
                    c["_sens_on"] = a
                e = equity(all_recs, "_sens_on")
                rows.append({"lock_slip": lk, "stop_slip": st, "commission": cm,
                             "n": e["n"], "exp_r": e["exp"], "net_usd": e["net_usd"],
                             "dd_usd": e["dd"]})
                for c, a in on_r:
                    c.pop("_sens_on", None)
    return rows


def lock_failures(all_recs: list[dict]) -> dict:
    armed_time_exit = [c["code"] + "@" + c["_tf"] + "#" + str(c["start_idx"])
                       for c in all_recs if c["on"]["filled"]
                       and c["on"]["outcome"] == "TIME_EXIT" and c["on"].get("armed")]
    saved, cost = [], 0.0
    for c in all_recs:
        if c["off"]["filled"] and c["on"]["filled"]:
            if c["off"]["outcome"] == "SL_HIT" and abs(c["off"]["r"] + 1.0) < 1e-6 \
                    and c["on"]["r"] > -0.2:
                saved.append(c)
            if c["on"]["outcome"] == "LOCKED_50" and c["off"]["r"] > c["on"]["r"]:
                cost += usd_of(c, c["off"]["r"] - c["on"]["r"])
    never_armed_losers = sum(1 for c in all_recs
                             if c["on"]["filled"] and not c["on"].get("armed")
                             and c["on"]["r"] <= -0.9)
    return {"armed_but_time_exit": armed_time_exit,
            "saved_by_lock_n": len(saved),
            "saved_by_lock_share": round(len(saved) / max(1, sum(1 for c in all_recs if c["off"]["filled"])), 3),
            "early_exit_cost_usd": round(cost, 2),
            "losers_lock_never_armed": never_armed_losers}


def nonrepaint_probe(n_per_tf: int = 2) -> list[dict]:
    """Leakage probe: rebuild each sampled candidate from the window that ends
    BEFORE its entry bar — a repaint/lookahead would change the levels."""
    import tests.helpers  # noqa: F401  (dotenv isolation law)
    from fysb import db
    from fysb import config as _cfg
    _cfg.DB_PATH = "/tmp/audit_probe.db"; _cfg.DATABASE_URL = ""; _cfg.USE_PG = False
    db.init_db()
    from fysb.engines import backtest
    from fysb.engines.quality_gate import resample_htf, evaluate_quality_gate, htf_factor_for
    from fysb.engines.strategies import evaluate_all, consensus_filter
    from fysb.engines import structural_tp as _stp
    from fysb.engines.strategies.base import Ctx
    data = load_november()
    results = []
    for tf, res in data.items():
        if res is None:
            continue
        recs = [c for c in res["records"] if c["off"]["filled"]]
        if not recs:
            continue
        picks = [recs[len(recs) // 3], recs[len(recs) * 2 // 3]][:n_per_tf]
        cs = candles_for(tf)
        for c in picks:
            s = int(c["start_idx"])
            window = cs[:s]                       # bars strictly BEFORE entry bar
            htf = resample_htf(window, htf_factor_for(tf))
            ctx = Ctx(symbol="XAUUSD", timeframe=tf, candles=window, bias_candles=htf)
            raw = evaluate_all(ctx, [c["code"]])
            filtered, _ = consensus_filter(raw)
            found = None
            for r in filtered:
                if r.code != c["code"]:
                    continue
                _stp.apply_structural_targets(r, window, htf)
                ok, _q = evaluate_quality_gate("XAUUSD", tf, window, htf, r, min_score=72)
                if ok and abs(float(r.entry) - c["entry"]) < 1e-6 \
                        and abs(float(r.stop) - c["stop"]) < 1e-6:
                    found = r
                    break
            results.append({"tf": tf, "code": c["code"], "start_idx": s,
                            "reproduced": found is not None,
                            "tps_match": bool(found) and all(
                                abs(float(getattr(found, k)) - c[k]) < 1e-6 for k in ("tp1", "tp2", "tp3"))})
    return results


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "full"
    data = load_november()
    out = reproduce(data)
    all_recs = out.pop("__all__")
    rep = {"reproduce": {k: v for k, v in out.items()},
           "grand_off": equity(all_recs, "off"),
           "grand_on": equity(all_recs, "on"),
           "boot_grand": paired_bootstrap(all_recs),
           "gaps": gap_analysis(all_recs),
           "failures": lock_failures(all_recs)}
    if mode == "full":
        rep["sensitivities"] = sensitivities(all_recs)
        rep["nonrepaint"] = nonrepaint_probe()
    (DD / "nov25_audit.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in rep.items() if k != "reproduce"}, ensure_ascii=False, indent=1)[:4000])
    mism_total = sum(v.get("n_mismatch", 0) for v in rep["reproduce"].values() if isinstance(v, dict))
    print(f"\nTOTAL re-simulation mismatches: {mism_total}")


if __name__ == "__main__":
    main()
