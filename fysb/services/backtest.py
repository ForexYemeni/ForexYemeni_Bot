"""v8.17.0 — «الباك-تست الملكي الحقيقي» — the REAL royal backtest engine.

The owner's decree: a real, honest backtest per STRATEGY + TIMEFRAME + TOOL for
ANY market, rendered as an ultra-luxury PNG card, sendable to the owner, the
channels, or everyone, schedulable daily/weekly/monthly.

HONESTY CONTRACT (the «مضمون 100%» law = zero errors + full honesty):
  * The engine replays REAL fetched candles bar-by-bar; the strategy evaluate
    is the EXACT live code (fysb.engines.strategies registry) called on a
    sliding window of CLOSED bars only — zero look-ahead, ever.
  * The bias (HTF) series is sliced to bars whose close time <= the last entry
    bar — the same information the live engine would have had.
  * Intrabar ambiguity is resolved WORST-CASE: if a bar's range touches both
    the stop and a target, the STOP wins (pessimistic, disclosed).
  * Realized R follows the house royal ladder (disclosed on every card):
    one third of the position banks at each TP; after TP1 the stop is locked
    at entry (TP1_HIT → locked_sl = entry — the verified live behaviour).
  * Costs are NOT fabricated: no fake spread/fees numbers — the card states
    they are excluded rather than inventing them.
  * Nothing is ever invented: no data ⇒ an honest error, never fake metrics.
  * The grade is meeting conditions, NOT a win probability, and NOT a profit
    guarantee — every card carries that disclosure.
"""
from __future__ import annotations

import os
import threading

from fysb import config, db

BARS_PER_DAY = {"M1": 1440, "M5": 288, "M15": 96, "M30": 48,
                "H1": 24, "H4": 6, "D1": 1, "W1": 1 / 5}

WARMUP_BARS = 60          # minimum closed-bar window handed to a strategy
# v8.17.1 — the live engine hands strategies ~150-300 closed bars (its fetch
# outputsize); the replay matches that reality (last STRATEGY_WINDOW bars) —
# this keeps long replays O(n*W) instead of O(n²) without changing any verdict
# for strategies whose lookback fits the live window (all implemented ones).
STRATEGY_WINDOW = 300
DEFAULT_MAX_HOLD = 200    # bars a simulated trade may run before "open" state
QUICK_CODES = ("ALL", "TREND", "CLASSIC", "SK", "ICHIMOKU",
               "PRICE_ACTION", "FIBONACCI", "ICT", "SMC")
QUICK_TFS = ("M15", "H1", "H4", "D1")
QUICK_WINDOWS = (30, 90, 180, 365)


# --- history loading (real data or an honest failure) ------------------------
def _catalog_row(symbol: str) -> dict:
    with db.conn() as c:
        row = c.execute("SELECT * FROM market_catalog WHERE symbol=?",
                        (symbol,)).fetchone()
    if not row:
        raise RuntimeError(f"لا يوجد {symbol} في كتالوج الأسواق — أضفه أولاً من قسم الأسواق.")
    return dict(row)


def _bias_tf_for(tf: str) -> str:
    return tf if tf in ("H4", "D1", "W1") else "H4"


def _outputsize(tf: str, days: int) -> int:
    return max(160, min(4000, int(days * BARS_PER_DAY.get(tf, 24) * 1.3) + 80))


def fetch_history_sync(symbol: str, tf: str, days: int,
                       row: dict | None = None) -> dict:
    """REAL candles for symbol/tf covering ~days — {entry, bias, bias_tf, bars}.

    Raises RuntimeError honestly when the providers are unreachable — the UI
    renders that failure; the engine NEVER fabricates data. When the caller
    passes a pre-resolved catalog `row` (the isolated-worker contract: the
    child NEVER opens the database), the catalog lookup is skipped entirely.
    """
    from fysb.engines import market_data
    if row is None:
        row = _catalog_row(symbol)
    provider = row.get("provider_symbol") or symbol
    api_key = getattr(config, "TWELVEDATA_API_KEY", "") or ""
    entry = market_data.fetch_candles(provider, market_data.parse_interval(tf),
                                      api_key, outputsize=_outputsize(tf, days))
    candles = list(entry.get("values") or [])
    if len(candles) < WARMUP_BARS + 30:
        raise RuntimeError(f"تاريخ غير كافٍ لـ {symbol} {tf} ({len(candles)} شمعة فقط).")
    btf = _bias_tf_for(tf)
    if btf == tf:
        bias = candles
    else:
        bp = market_data.fetch_candles(provider, market_data.parse_interval(btf),
                                       api_key, outputsize=_outputsize(btf, days))
        bias = list(bp.get("values") or [])
        if len(bias) < WARMUP_BARS:
            bias = candles          # honest fallback: entry series carries the bias slot
    return {"entry": candles, "bias": bias, "bias_tf": btf,
            "symbol": symbol, "tf": tf, "days": days,
            "title": row.get("title") or symbol}


# --- the simulation core ------------------------------------------------------
def _r_multiples(res, direction: str) -> tuple[float, float, float, float]:
    entry, stop = float(res.entry), float(res.stop)
    risk = (entry - stop) if direction == "BUY" else (stop - entry)
    if risk <= 0:
        return 0.0, 0.0, 0.0, 0.0
    f = (lambda tp: (float(tp) - entry) / risk) if direction == "BUY" \
        else (lambda tp: (entry - float(tp)) / risk)
    return f(res.tp1), f(res.tp2), f(res.tp3), float(risk)


def _walk_trade(candles: list[dict], start: int, direction: str,
                entry: float, stop: float, r1: float, r2: float, r3: float,
                risk: float, max_hold: int) -> dict:
    """Bar-walk with worst-case intrabar resolution and the royal TP ladder."""
    n = len(candles)
    end = min(n, start + max(1, max_hold))
    filled = False
    fill_price = entry
    realized = 0.0
    banked = [0.0, 0.0, 0.0]        # r1/r2/r3 banked legs
    be = False                       # stop locked at entry after TP1
    mae_r = 0.0
    exit_bar = end - 1
    outcome = "open"
    for j in range(start, end):
        bar = candles[j]
        hi, lo = float(bar["high"]), float(bar["low"])
        if not filled:
            # the zone fills only when the bar RANGE actually covers the level —
            # works for both the breakout buy-stop (entry above market) and the
            # dip buy-limit (entry below market); filled AT the level, no fake
            # better-fill optimism.
            if (lo <= entry <= hi):
                fill_price = entry
                filled = True
            else:
                continue
        if direction == "BUY":
            mae_r = max(mae_r, (fill_price - lo) / risk)
            sl = entry if be else stop
            if lo <= sl:                            # worst-case: stop first
                if be:
                    outcome = "be_exit"
                else:
                    outcome = "sl"
                    realized = -1.0
                exit_bar = j
                break
            # targets ascending, each banks its third
            if banked[0] == 0.0 and hi >= entry + r1 * risk:
                banked[0] = r1
                be = True
            if banked[0] and banked[1] == 0.0 and hi >= entry + r2 * risk:
                banked[1] = r2
            if banked[1] and banked[2] == 0.0 and hi >= entry + r3 * risk:
                banked[2] = r3
                exit_bar = j
                outcome = "tp3"
                break
        else:
            mae_r = max(mae_r, (hi - fill_price) / risk)
            sl = entry if be else stop
            if hi >= sl:
                if be:
                    outcome = "be_exit"
                else:
                    outcome = "sl"
                    realized = -1.0
                exit_bar = j
                break
            if banked[0] == 0.0 and lo <= entry - r1 * risk:
                banked[0] = r1
                be = True
            if banked[0] and banked[1] == 0.0 and lo <= entry - r2 * risk:
                banked[1] = r2
            if banked[1] and banked[2] == 0.0 and lo <= entry - r3 * risk:
                banked[2] = r3
                exit_bar = j
                outcome = "tp3"
                break
    if banked[0]:
        # royal thirds: one third of the position banks at each TP
        realized = sum(banked) / 3.0
    elif outcome == "open" and filled:
        # floating: honest mark-to-latest in R (disclosed as an open trade)
        last = float(candles[end - 1]["close"])
        realized = ((last - fill_price) / risk) if direction == "BUY" \
            else ((fill_price - last) / risk)
        exit_bar = end - 1
    return {"filled": filled, "realized_r": round(realized, 4),
            "banked": banked, "be": be, "mae_r": round(mae_r, 4),
            "exit_bar": exit_bar, "outcome": outcome or ("open" if filled else "nofill")}


def run_backtest(candles: list[dict], bias_candles: list[dict],
                 strategy_code: str, symbol: str, timeframe: str,
                 market_row: dict | None = None, max_hold: int = DEFAULT_MAX_HOLD,
                 cooldown: bool = True, evaluator=None) -> dict:
    """Bar-by-bar replay of ONE strategy — the exact live evaluate on closed
    windows only (no look-ahead), worst-case fills, royal ladder accounting."""
    from fysb.engines.strategies import Ctx
    if evaluator is None:
        from fysb.engines import strategies as _reg
        mod = _reg.get(strategy_code)
        if mod is None or not hasattr(mod, "evaluate"):
            raise RuntimeError(f"استراتيجية غير معروفة: {strategy_code}")
        evaluator = mod.evaluate
    if len(candles) < WARMUP_BARS + 10:
        raise RuntimeError("شموع غير كافية للباك-تست (أقل من نافذة الإحماء).")

    trades: list[dict] = []
    bp0 = 0                         # moving bias pointer — both series are time-sorted
    i = WARMUP_BARS
    while i < len(candles) - 2:
        # bars i-STRATEGY_WINDOW..i-1 CLOSED — bar i-1 is the signal bar; the
        # capped window is EXACTLY what the live engine hands its strategies.
        window = candles[max(0, i - STRATEGY_WINDOW):i]
        dt_last = window[-1]["datetime"]
        while bp0 + 1 < len(bias_candles) and bias_candles[bp0 + 1]["datetime"] <= dt_last:
            bp0 += 1
        bias_win = bias_candles[max(0, bp0 + 1 - STRATEGY_WINDOW):bp0 + 1] or window
        ctx = Ctx(symbol=symbol, timeframe=timeframe, candles=window,
                  bias_candles=bias_win, market_row=market_row)
        try:
            res = evaluator(ctx)
        except Exception:
            res = None
        if res is None or res.direction not in ("BUY", "SELL"):
            i += 1
            continue
        r1, r2, r3, risk = _r_multiples(res, res.direction)
        if risk <= 0 or r1 <= 0:
            i += 1
            continue
        t = _walk_trade(candles, i, res.direction, float(res.entry),
                        float(res.stop), r1, r2, r3, risk, max_hold)
        if not t["filled"]:
            i += 1
            continue
        t.update({"strategy": strategy_code, "direction": res.direction,
                  "entry": float(res.entry), "stop": float(res.stop),
                  "r1": round(r1, 3), "r2": round(r2, 3), "r3": round(r3, 3),
                  "signal_bar": i, "score": int(res.score)})
        trades.append(t)
        i = (t["exit_bar"] + 1) if cooldown else (i + 1)

    return _metrics(trades, strategy_code, symbol, timeframe)


def _metrics(trades: list[dict], code: str, symbol: str, tf: str) -> dict:
    n = len(trades)
    wins = sum(1 for t in trades if t["realized_r"] > 0)
    losses = sum(1 for t in trades if t["realized_r"] < 0)
    rs = [t["realized_r"] for t in trades]
    gross_win = sum(r for r in rs if r > 0)
    gross_loss = sum(r for r in rs if r < 0)
    consec = best = 0
    for t in trades:
        consec = consec + 1 if t["realized_r"] < 0 else 0
        best = max(best, consec)
    def _pct(k: int) -> float:
        return round(100.0 * sum(1 for t in trades if t["banked"][k] > 0) / n, 1) if n else 0.0
    return {
        "strategy": code, "symbol": symbol, "tf": tf, "trades": n,
        "wins": wins, "losses": losses,
        "win_rate": round(100.0 * wins / n, 1) if n else 0.0,
        "tp1_pct": _pct(0), "tp2_pct": _pct(1), "tp3_pct": _pct(2),
        "sl_pct": round(100.0 * sum(1 for t in trades if t["outcome"] == "sl") / n, 1) if n else 0.0,
        "be_pct": round(100.0 * sum(1 for t in trades if t["outcome"] == "be_exit") / n, 1) if n else 0.0,
        "open_n": sum(1 for t in trades if t["outcome"] == "open"),
        "avg_r": round(sum(rs) / n, 3) if n else 0.0,
        "total_r": round(sum(rs), 2),
        "pf": round(gross_win / abs(gross_loss), 2) if gross_loss < 0 else (0.0 if not gross_win else 99.0),
        "max_consec_losses": best,
        "avg_mae_r": round(sum(t["mae_r"] for t in trades) / n, 3) if n else 0.0,
        "by_direction": {
            d: {
                "trades": sum(1 for t in trades if t["direction"] == d),
                "win_rate": round(100.0 * sum(1 for t in trades if t["direction"] == d and t["realized_r"] > 0)
                                  / max(1, sum(1 for t in trades if t["direction"] == d)), 1),
                "avg_r": round(sum(t["realized_r"] for t in trades if t["direction"] == d)
                               / max(1, sum(1 for t in trades if t["direction"] == d)), 3),
            } for d in ("BUY", "SELL")
        },
        "trades_log": trades[-40:],
    }


# --- v8.17.3 «العزل الملكي» — the heavy replay NEVER touches the bot process ---
BT_PROCESS_TIMEOUT_ALL = 300      # seconds — the ALL-strategies ceiling
BT_PROCESS_TIMEOUT_ONE = 120      # seconds — one strategy ceiling

_SLOT = threading.BoundedSemaphore(1)   # ONE backtest computation at a time, ever


def try_acquire_slot() -> bool:
    """The single-flight royal slot: stacked presses can NEVER multiply the
    heavy CPU (the v8.17.2-era emergency root cause)."""
    return _SLOT.acquire(blocking=False)


def release_slot() -> None:
    try:
        _SLOT.release()
    except ValueError:
        pass


def slot_free() -> bool:
    acquired = try_acquire_slot()
    if acquired:
        release_slot()
    return acquired


_WORKER_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))


def _worker_spec(fn, args, kwargs) -> dict:
    """Export the computation as plain JSON data for the isolated worker."""
    module = getattr(fn, "__module__", None)
    qual = getattr(fn, "__qualname__", None)
    if not module or not qual or "<locals>" in qual:
        raise RuntimeError(
            "الغرض المطلوب حسابه غير قابل للتصدير إلى العامل المنفصل.")
    spec = {"module": module, "func": qual,
            "args": list(args), "kwargs": dict(kwargs)}
    code = getattr(fn, "__code__", None)
    path = getattr(code, "co_filename", None)
    if path:
        spec["path"] = os.path.dirname(path)   # lets the child import the module
    return spec


def run_in_process(fn, *args, timeout: float = BT_PROCESS_TIMEOUT_ONE, **kwargs):
    """The heavy royal computation in a DEDICATED WORKER PROCESS
    (python -m fysb.services.backtest_worker): true parallelism — the bot's
    event loop, memory and latency stay UNTOUCHED (no GIL fight, no GC storms
    in the bot, and the child NEVER imports main.py or boots the bot). The
    timeout kills the worker stone dead; a crashed worker is reported
    honestly — never a silent stall, never a thread fallback that could stall
    the bot again."""
    import json
    import subprocess
    import sys as _sys
    spec = _worker_spec(fn, args, kwargs)
    try:
        proc = subprocess.run(
            [_sys.executable, "-m", "fysb.services.backtest_worker"],
            input=json.dumps(spec, ensure_ascii=False).encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=float(timeout), cwd=_WORKER_ROOT)
    except subprocess.TimeoutExpired:
        raise RuntimeError(
            f"تجاوز الحساب المهلة الملكية ({int(timeout)} ثانية) — "
            "قلّص النافذة أو اختر استراتيجية واحدة وأعد المحاولة.")
    except OSError as e:
        raise RuntimeError(f"تعذر تشغيل عامل الحساب المنفصل: {type(e).__name__}")
    if proc.returncode != 0:
        tail = (proc.stderr or b"")[-300:].decode("utf-8", "replace").strip()
        raise RuntimeError(
            f"انهار عامل الحساب المنفصل (exit {proc.returncode})"
            + (f": {tail}" if tail else "") + " — أعد المحاولة.")
    try:
        out = json.loads(proc.stdout.decode("utf-8"))
    except Exception:
        raise RuntimeError(
            "رد عامل الحساب المنفصل غير مفهوم — أُلغي الحساب بأمان؛ أعد المحاولة.")
    if "error" in out:
        raise RuntimeError(f"فشل الحساب في العامل المنفصل: {out['error']}")
    return out.get("value")


def run_backtest_suite_core(provider_symbol: str, title: str, symbol: str,
                            tf: str, days: int, code: str = "ALL",
                            max_hold: int = DEFAULT_MAX_HOLD,
                            market_row: dict | None = None) -> dict:
    """v8.17.3 — the DB-FREE suite core: fetch + replay + metrics ONLY.

    Deliberately free of any database touch so it can run inside the ISOLATED
    worker process (the child must never need the bot's database): the caller
    passes the pre-resolved catalog `market_row` (provider/title/spread/pip
    specs) and the candles fetch uses it instead of any catalog lookup."""
    hist = fetch_history_sync(provider_symbol, tf, days, row=market_row)
    hist["symbol"] = symbol
    hist["title"] = title or (market_row or {}).get("title") or symbol
    if code == "ALL":
        from fysb.engines.strategies import REGISTRY
        codes = [c for c in REGISTRY if hasattr(REGISTRY[c], "evaluate")]
    else:
        codes = [code]
    per = {}
    for c in codes:
        try:
            per[c] = run_backtest(hist["entry"], hist["bias"], c,
                                  symbol, tf, market_row=market_row,
                                  max_hold=max_hold)
        except RuntimeError:
            raise
        except Exception as e:            # a single strategy never sinks the suite
            per[c] = {"strategy": c, "symbol": symbol, "tf": tf, "trades": 0,
                      "error": f"{type(e).__name__}"}
    agg_trades = []
    for m in per.values():
        agg_trades.extend(m.get("trades_log") or [])
    agg = _metrics(agg_trades, code, symbol, tf) if code == "ALL" else per[code]
    return {"params": {"symbol": symbol, "tf": tf, "days": days, "code": code,
                       "title": hist.get("title") or symbol,
                       "bars": len(hist["entry"]), "bias_tf": hist["bias_tf"]},
            "per_strategy": per, "aggregate": agg}


def run_backtest_suite(symbol: str, tf: str, days: int,
                       code: str = "ALL", max_hold: int = DEFAULT_MAX_HOLD) -> dict:
    """DB-aware in-process wrapper (tests and diagnostics; the BUTTONS use the
    offloaded process path instead)."""
    row = _catalog_row(symbol)
    return run_backtest_suite_core(row.get("provider_symbol") or symbol,
                                   row.get("title") or symbol,
                                   symbol, tf, days, code, max_hold,
                                   market_row=dict(row))


def run_backtest_suite_offloaded(symbol: str, tf: str, days: int,
                                 code: str = "ALL") -> dict:
    """The SUITE in the isolated worker process — the ONLY path the buttons
    use. The catalog row (provider/title/spread/pip specs) is resolved HERE in
    the parent (the single DB touch) and INJECTED into the child, so the
    worker never needs the database — the v8.17.3-era «لا يوجد XAU/USD في
    كتالوج الأسواق» child-side catalog re-lookup is dead forever."""
    row = _catalog_row(symbol)
    timeout = BT_PROCESS_TIMEOUT_ALL if code == "ALL" else BT_PROCESS_TIMEOUT_ONE
    return run_in_process(
        run_backtest_suite_core,
        row.get("provider_symbol") or symbol,
        row.get("title") or symbol,
        symbol, tf, int(days), code, DEFAULT_MAX_HOLD,
        market_row=dict(row),
        timeout=timeout)
