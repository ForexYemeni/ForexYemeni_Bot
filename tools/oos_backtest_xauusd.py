"""Out-of-sample backtest of the v8.17.30 ICT engine on REAL historical data.

Owner decree: «ممنوع بيانات اصطناعية كدليل نجاح» — this runner feeds the
engine REAL XAUUSD M15 candles (public GitHub dataset, URL below) through
`backtest.run_backtest` — the SAME walk-forward path as production (strictly
causal HTF resample, consensus filter, quality gate, real spread, SL-first
simulation, BE trailing). Nothing here is tuned on the dataset: the strategy
weights/parameters shipped with v8.17.30 were fixed by the audit BEFORE this
run, so the whole series is out-of-sample.

Data provenance (free public sample, weekly-refreshed):
  https://github.com/getdata-finance/xauusd-15m-ohlcv-metals-historical-data
  file XAUUSD_15m.csv — 11,989 rows, 2026-03-26T02:30Z .. 2026-09-25T20:30Z.
  Store it at tools/oos_data/XAUUSD_15m.csv (git-ignored; re-download to
  reproduce — the file is NOT committed to keep the repo clean of data).

Acceptance criteria (owner): PF > 1.15 after costs, MaxDD < 25% (equity;
in R units with 1–2% risk/trade that is ≈ 12.5–25R), Expectancy > 0.05R.
"""
from __future__ import annotations

import csv
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("BOT_TOKEN", "000:oos-dummy-token")
os.environ.setdefault("ADMIN_ID", "1")
os.environ.setdefault("FYSB_PRICE_GATE", "0")

DATA = Path(__file__).resolve().parent / "oos_data" / "XAUUSD_15m.csv"


def load_candles() -> list[dict]:
    out = []
    with DATA.open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            dt = r["datetime"].replace("T", " ").split("+")[0]
            out.append({"datetime": dt, "open": float(r["open"]), "high": float(r["high"]),
                        "low": float(r["low"]), "close": float(r["close"]),
                        "volume": float(r["volume"] or 0)})
    return out


def _run(name: str, cs: list[dict], spread: float | None) -> dict:
    from fysb.engines.backtest import run_backtest
    rep = run_backtest("XAUUSD", "M15", candles=cs, strategies=["ICT"],
                       spread_pips=spread)
    return {
        "scenario": name,
        "error": rep.error or "",
        "bars_tested": rep.bars_tested,
        "total_signals": rep.total_signals,
        "filled": rep.filled_trades,
        "unfilled": rep.unfilled,
        "wins": rep.wins,
        "losses": rep.losses,
        "win_rate_pct": rep.win_rate_pct,
        "net_r": rep.net_r,
        "expectancy_r": rep.expectancy_r,
        "profit_factor": rep.profit_factor,
        "max_drawdown_r": rep.max_drawdown_r,
        "by_strategy": rep.by_strategy,
    }


def main() -> None:
    import argparse
    from fysb import config, db
    config.DB_PATH = os.environ.get("DB_PATH", "/tmp/oos_ict.db")
    config.DATABASE_URL = ""
    config.USE_PG = False
    db.init_db()

    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", required=True,
                    choices=["full", "half", "stress"])
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    candles = load_candles()
    half = len(candles) // 2
    if args.scenario == "full":
        res = _run("full_period_real_spread", candles, None)
    elif args.scenario == "half":
        res = _run("oos_last_half_real_spread", candles[half:], None)
    else:
        from fysb import instruments
        res = _run("full_period_double_spread_stress", candles,
                   2.0 * float(instruments.typical_spread_pips("XAUUSD")))

    blob = json.dumps(res, indent=2, ensure_ascii=False)
    print(blob)
    if args.out:
        Path(args.out).write_text(blob, encoding="utf-8")


if __name__ == "__main__":
    main()
