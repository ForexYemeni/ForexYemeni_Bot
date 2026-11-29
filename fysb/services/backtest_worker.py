"""v8.17.3 — «عامل الحساب الملكي المعزول» — the isolated royal computation worker.

Run as:  python -m fysb.services.backtest_worker
Reads ONE JSON spec on stdin:  {"module": "...", "func": "...", "args": [...], "kwargs": {...}}
Writes ONE JSON result on stdout: {"value": ...}  or  {"error": "Type: msg"}.

This process NEVER imports main.py, never boots the bot, never touches the
database — it exists so the heavy backtest replay runs OUTSIDE the bot's
process (no GIL fight, no GC storms, no latency bleed), and a timeout simply
kills it.
"""
from __future__ import annotations

import json
import os
import sys


def main() -> None:
    try:
        spec = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        path = spec.get("path")
        if path and os.path.isdir(path) and path not in sys.path:
            sys.path.append(path)          # import the caller's module honestly
        module = __import__(spec["module"], fromlist=[str(spec["func"]).split(".")[0]])
        obj = module
        for part in str(spec["func"]).split("."):
            obj = getattr(obj, part)
        value = obj(*spec.get("args") or [], **spec.get("kwargs") or {})
        sys.stdout.write(json.dumps({"value": value}, ensure_ascii=False))
    except Exception as e:
        # an honest error transport — the parent reports it, nothing is invented
        sys.stdout.write(json.dumps({"error": f"{type(e).__name__}: {e}"},
                                    ensure_ascii=False))
    finally:
        try:
            sys.stdout.flush()
        except Exception:
            pass


if __name__ == "__main__":
    main()
