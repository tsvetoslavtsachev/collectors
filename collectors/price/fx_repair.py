"""ONE-OFF repairs of the stored ``=X`` history against the ECB reference rate.

1. EUR/USD and USD/JPY: the August 2008 bars that Yahoo files under swapped day and month.
2. USD/CNY: the days before the hourly era whose close the ECB rate contradicts.

AUGUST 2008 (found 2026-12-20). Yahoo serves the daily bar of 2008-08-05 as 2008-05-08, of
2008-08-12 as 2008-12-08 and so on: eight days "2008-MM-08" carry an August price (EUR/USD 1.4918
on 2008-12-08 against 1.2854 at the ECB), and 2008-08-01..25 is missing except 08-08.

The repair, checked bar by bar against the ECB (USD/JPY = EURJPY / EURUSD):
  2008-MM-08           -> open = the previous close, close = the next bar's open, high/low = the
                          widest of open, close and the ECB rate (the true range is not served)
  2008-08-MM, missing  -> the bar that was filed under 2008-MM-08
  the rest of the gap  -> the ECB rate of the day as a flat bar, source "ecb"

USD/CNY (found 2026-12-20). Its history takes the next bar's open as the close, and Yahoo's open is
at times a bad tick (5.863 on 2011-07-18, 7.4784 on 2016-12-06) or sits 1% off the market (08.2023
to 02.2024). In the hourly era the true close is never more than 0.65% off the ECB rate, 0.05% on
average. Repair, from the 2005 float to the first hourly bar:
  close over 0.5% off the ECB rate     -> the ECB rate
  open over 0.5% off the prior close   -> the prior close
  high/low over 2% off the ECB rate    -> the wider of open and close

Writes through the archive's append: the old lines stay. A second run writes nothing. Dry run
unless ``--write``; no pull touches these days (a day without an hourly price yields no bar).

  DATACORE_ROOT=<price-archive> PYTHONPATH=<data-core>;<collectors> \
      python -m collectors.price.fx_repair [--write]
"""
from __future__ import annotations

import csv
import io
import os
import sys
import urllib.request
from datetime import date, timedelta

from . import fx_close, to_datacore

PAIRS = {"px_eurusd_daily": "USD", "px_usdjpy_daily": "JPY", "px_usdcny_daily": "CNY"}
CNY = ("2005-07-21", "2024-03-01")      # the float .. the last bar without an hourly price
CNY_OFF, CNY_RANGE = 0.005, 0.02
SWAPPED = [f"2008-{m:02d}-08" for m in (1, 2, 4, 5, 7, 9, 10, 12)]      # the weekdays among them
GAP = ("2008-08-01", "2008-08-25")
MAX_OFF = 0.015                  # the ECB fixes at 14:15 CET, the bar closes at midnight in London
ECB = ("https://data-api.ecb.europa.eu/service/data/EXR/D.{c}.EUR.SP00.A"
       "?format=csvdata&detail=dataonly&startPeriod=2005-07-01&endPeriod=2024-03-31")


def ecb_rates(ccy: str) -> dict:
    with urllib.request.urlopen(ECB.format(c=ccy), timeout=60) as r:
        rows = csv.DictReader(io.StringIO(r.read().decode("utf-8")))
        return {x["TIME_PERIOD"]: float(x["OBS_VALUE"]) for x in rows if x["OBS_VALUE"]}


def plan(stored: list[dict], ecb: dict, *, round_dp: int = 6) -> list[dict]:
    """Bars to append. ``stored`` = the archive's current view, ``ecb`` = {day: rate of the pair}."""
    view = {r["as_of"]: r for r in stored}
    days = sorted(view)
    out = {}

    def put(day, o, h, l, c, source):
        o, h, l, c = (round(x, round_dp) for x in (o, h, l, c))
        out[day] = {"as_of": day, "open": o, "high": h, "low": l, "close": c, "value": c,
                    "value_tr": c, "volume": 0, "dividend": 0.0, "split_factor": 1.0,
                    "source": source, "provisional": False}

    for d in SWAPPED:
        bar = view[d]
        if abs(bar["close"] / ecb[d] - 1) <= MAX_OFF and bar["source"] != "yfinance":
            continue                                                     # already repaired
        i = days.index(d)
        o, c = view[days[i - 1]]["close"], view[days[i + 1]]["open"]
        put(d, o, max(o, c, ecb[d]), min(o, c, ecb[d]), c, "yfinance+ecb")
        home = f"2008-08-{d[5:7]}"
        if home not in view and date.fromisoformat(home).weekday() < 5:
            put(home, bar["open"], bar["high"], bar["low"], bar["close"], "yfinance")
    d, end = (date.fromisoformat(x) for x in GAP)
    while d <= end:
        k = d.isoformat()
        if k in ecb and k not in view and k not in out:
            put(k, *[ecb[k]] * 4, "ecb")
        d += timedelta(1)
    off = {k: round(r["close"] / ecb[k] - 1, 4) for k, r in out.items()
           if abs(r["close"] / ecb[k] - 1) > MAX_OFF}
    if off:
        raise RuntimeError(f"repaired closes still off the ECB rate: {off}")
    return [out[k] for k in sorted(out)]


def plan_cny(stored: list[dict], ecb: dict, *, round_dp: int = 6) -> list[dict]:
    """USD/CNY bars to append. Days without an ECB rate keep their close."""
    out, prev = [], None
    for r in stored:
        d = r["as_of"]
        if prev is not None and CNY[0] <= d <= CNY[1]:
            e = ecb.get(d, r["close"])
            c = round(e, round_dp) if abs(r["close"] / e - 1) > CNY_OFF else r["close"]
            o = prev if abs(r["open"] / prev - 1) > CNY_OFF else r["open"]
            hi, lo = (x if abs(x / e - 1) <= CNY_RANGE else c for x in (r["high"], r["low"]))
            new = {"open": o, "high": max(hi, o, c), "low": min(lo, o, c), "close": c}
            if any(abs(v - r[k]) > 1e-6 for k, v in new.items()):
                r = {**{k: v for k, v in r.items() if k != "recorded_on"}, **new,
                     "value": c, "value_tr": c, "source": "yfinance+ecb", "provisional": False}
                out.append(r)
        prev = r["close"]
    return out


def main() -> int:
    from datacore import archive
    write, root = "--write" in sys.argv[1:], os.environ["DATACORE_ROOT"]
    usd, bad = ecb_rates("USD"), 0
    for sid, ccy in PAIRS.items():
        rate = usd if ccy == "USD" else {d: v / usd[d] for d, v in ecb_rates(ccy).items() if d in usd}
        view = {r["as_of"]: r for r in archive.read(sid, root=root)}
        recs = (plan_cny if ccy == "CNY" else plan)(list(view.values()), rate)
        print(f"{sid}: {len(recs)} bars")
        for r in recs:
            was = view.get(r["as_of"], {}).get("close")
            print(f"   {r['as_of']}  {was if was else 'missing':>10} -> {r['close']:<10} "
                  f"ECB {rate.get(r['as_of'], 0):.4f}  {r['source']}")
        if write and recs:
            res = to_datacore.push({sid: {"ok": True, "records": recs}}, root=root)[0]
            print("  ", {k: v for k, v in res.items() if k not in ("series_id", "files_touched", "held")})
            left = fx_close.spikes(archive.read(sid, root=root))
            print("   one-day spikes left:", left)
            bad += (not res.get("ok")) or bool(left)
    print("WRITTEN" if write else "dry run: nothing written")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
