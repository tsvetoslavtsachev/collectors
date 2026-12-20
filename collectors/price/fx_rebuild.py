"""ONE-OFF: rebuild the history of the ``=X`` pairs spoiled since 2010-08-04 (see fx_close.py).

  hourly price available (~730 days)  -> close = last hourly price of the London day
  older, from 2010-08-04              -> close = the NEXT weekday bar's open (on a Friday that is
                                         Monday's open, so a weekend gap stays inside)
  before 2010-08-04                   -> untouched

Writes through the archive's append: each corrected bar is a NEW line with today's recorded_on,
the old line stays. Dry run unless ``--write``. Run it BEFORE the fetch fix reaches the daily job.

  DATACORE_ROOT=<price-archive> PYTHONPATH=<data-core>;<collectors> \
      python -m collectors.price.fx_rebuild [--write]
"""
from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path

import yaml

from . import fx_close, to_datacore
from .fetch_prices import fetch_one


def plan(stored: list[dict], hourly: list[dict], *, round_dp: int = 6) -> list[dict]:
    """Bars to append. ``stored`` = the archive's current view, ``hourly`` = fetch_one's bars."""
    fresh = {r["as_of"]: r for r in hourly}
    first = min(fresh)
    week = [r for r in stored if date.fromisoformat(r["as_of"]).weekday() < 5]
    out = []
    for r, nxt in zip(week, week[1:]):
        if not fx_close.DEFECT_FROM <= r["as_of"] < first:
            continue
        c = round(nxt["open"], round_dp)
        out.append({**{k: v for k, v in r.items() if k != "recorded_on"},
                    "close": c, "value": c, "value_tr": c,
                    "high": max(r["high"], c), "low": min(r["low"], c), "provisional": False})
    return out + [fresh[k] for k in sorted(fresh)]


def main() -> int:
    from datacore import archive
    write = "--write" in sys.argv[1:]
    root = Path(os.environ["DATACORE_ROOT"])
    cfg = yaml.safe_load((Path(__file__).parent / "config.yaml").read_text(encoding="utf-8"))
    dp = int(cfg["settings"].get("round_dp", 6))
    bad = 0
    for sid, m in cfg["price"].items():
        if not fx_close.is_fx(m["symbol"]):
            continue
        stored = archive.read(sid, root=str(root))
        recs = plan(stored, fetch_one(m["symbol"], period="max", round_dp=dp), round_dp=dp)
        old = {r["as_of"]: r["close"] for r in stored}
        moved = [r for r in recs if r["as_of"] in old and abs(r["close"] - old[r["as_of"]]) > 1e-6]
        print(f"{sid}: {len(recs)} bars {recs[0]['as_of']}..{recs[-1]['as_of']}, close moves on {len(moved)}")
        if write:
            res = to_datacore.push({sid: {"ok": True, "records": recs}}, root=str(root))[0]
            print("  ", {k: v for k, v in res.items() if k not in ("series_id", "files_touched", "held")})
            still = fx_close.looks_shifted(archive.read(sid, root=str(root)), last=fx_close.ARCHIVE_PAIRS)
            print("   shifted after the write:", still)
            bad += (not res.get("ok")) or still is not False
    print("WRITTEN" if write else "dry run: nothing written")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
