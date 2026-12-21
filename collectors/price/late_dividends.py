# -*- coding: utf-8 -*-
"""LATE DIVIDENDS -- the dividends Yahoo publishes, or corrects, after the daily window.

THE HOLE (measured 2026-12-21). ``run --daily`` re-reads one month (settings.daily_period), so a
dividend that Yahoo adds within that month lands by itself: 1011 of the 1012 ETF dividends of 2026
were in the archive, the last one (SPY 18.12) three days old. A dividend that arrives LATER is never
read. Japan and Korea do that: the ex-date is 29.09, the company names the amount in November. Six
were stored as zero, others with the first estimate, and five with the amount per OLD share next to
a close that is already divided by the split (Tokio Marine 122.5 against 8.17: a false -23%).

THE RULE. Once a week, on the weekend run, the dividends of the last ``settings.dividend_lookback``
are read again and compared with the store. Only the ``dividend`` of a FINAL stored bar changes, as
a normal bitemporal restatement (new line, the old one kept). Prices are never touched here and
``value_tr`` stays as stored: total return is read with ``datacore.archive.read_tr``, which rebuilds
it from the closes and the dividends.

NOT WRITTEN, only named:
  * a difference under MIN_SHARE of the price;
  * another amount within MIN_CHANGE of the stored one: Yahoo re-converts a dividend paid in a
    foreign currency at TODAY's rate (Frontline 17.09: 33.9499 and 33.9549 within an hour), so
    the amount stored near the ex-date is the better one;
  * a stored dividend that Yahoo no longer shows (one missing answer must not erase a fact);
  * a bar whose close differs from the store (another split scale: split_heal's work).

    python -m collectors.price.late_dividends [--period 1y] [--only SPY,7974.T]      # shows only
    python -m collectors.price.late_dividends --write                                # writes
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

from . import to_datacore

MIN_SHARE = 0.001     # of the close; the same bar as datacore.archive.TR_MIN_DIV
MIN_CHANGE = 0.15    # of the stored amount
CLOSE_TOL = 0.005     # the stored and the served close must be the same bar on the same scale
CHUNK = 80
_META = ("recorded_on", "series_id", "schema_version", "provisional")


def fetch_dividends(symbols, period: str) -> dict:
    """{symbol: {as_of: (close, dividend)}}; a symbol Yahoo does not serve is absent."""
    import pandas as pd
    import yfinance as yf
    out: dict = {}
    symbols = sorted(set(symbols))
    for i in range(0, len(symbols), CHUNK):
        part = symbols[i:i + CHUNK]
        df = yf.download(part, period=period, interval="1d", auto_adjust=False, actions=True,
                         progress=False, group_by="ticker", threads=8)
        if df is None or df.empty:
            continue
        for s in part:
            if s not in df.columns.get_level_values(0):
                continue
            x = df[s].dropna(subset=["Close"])
            x = x[~x.index.duplicated(keep="last")]
            if x.empty:
                continue
            div = x["Dividends"] if "Dividends" in x.columns else pd.Series(0.0, index=x.index)
            out[s] = {d.date().isoformat(): (float(c), 0.0 if pd.isna(v) else float(v))
                      for d, c, v in zip(x.index, x["Close"], div)}
    return out


def compare(stored: dict, served: dict, *, round_dp: int = 6) -> dict:
    """{"fix": [records], "small": [...], "rate": [...], "gone": [...], "scale": [...]} for one series.
    ``stored`` = {as_of: stored bar}; ``served`` = {as_of: (close, dividend)}."""
    out: dict = {"fix": [], "small": [], "rate": [], "gone": [], "scale": []}
    for ao, (close, div) in sorted(served.items()):
        bar = stored.get(ao)
        if bar is None or bar.get("provisional") or not bar.get("close"):
            continue
        have, div = float(bar.get("dividend") or 0.0), round(div, round_dp)
        if abs(div - have) <= 1e-6 * max(1.0, div, have):
            continue
        row = (ao, have, div)
        if div <= 0:
            out["gone"].append(row)
        elif abs(close / bar["close"] - 1.0) > CLOSE_TOL:
            out["scale"].append(row)
        elif abs(div - have) < MIN_SHARE * bar["close"]:
            out["small"].append(row)
        elif have > 0 and abs(div / have - 1.0) < MIN_CHANGE:
            out["rate"].append(row)
        else:
            out["fix"].append({**{k: v for k, v in bar.items() if k not in _META}, "dividend": div})
    return out


def sweep(cfg: dict, sids=None, *, period: str | None = None, root=None, catalog=None, write=True,
          recorded_on=None, fetch=fetch_dividends, log=print) -> dict:
    """Compare, and with ``write`` restate. Returns {series_id: compare() + {"push": result}}."""
    from datacore import archive
    price = cfg["price"]
    period = period or cfg["settings"].get("dividend_lookback", "6mo")
    sids = [s for s in (sids if sids is not None else price)
            if not price[s].get("retired") and not price[s]["symbol"].upper().endswith("=X")]
    arch_root = to_datacore._resolve_root(root)
    cat = catalog if catalog is not None else to_datacore.load_catalog(arch_root)
    served = fetch([price[s]["symbol"] for s in sids], period)
    dp = int(cfg["settings"].get("round_dp", 6))
    out, n = {}, {"small": 0, "rate": 0, "gone": 0, "scale": 0}
    for sid in sids:
        rows = served.get(price[sid]["symbol"])
        if not rows:
            continue
        res = compare({r["as_of"]: r for r in archive.read(sid, root=arch_root)}, rows, round_dp=dp)
        for k in n:
            n[k] += len(res[k])
        for k in ("rate", "gone", "scale"):
            for ao, have, div in res[k]:
                log(f"  late dividend {sid} {ao}: {k}, stored {have}, served {div} -- not written")
        if res["fix"]:
            stored = {r["as_of"]: r for r in archive.read(sid, root=arch_root)}
            for r in res["fix"]:
                log(f"  late dividend {sid} {r['as_of']}: "
                    f"{stored[r['as_of']].get('dividend') or 0.0} -> {r['dividend']}")
            if write:
                res["push"] = to_datacore.push({sid: {"ok": True, "records": res["fix"]}},
                                               root=arch_root, catalog=cat, recorded_on=recorded_on)[0]
                if not res["push"].get("ok"):
                    log(f"  !! {sid}: NOT WRITTEN ({res['push'].get('skip_reason')})")
        if any(res[k] for k in ("fix", "small", "rate", "gone", "scale")):
            out[sid] = res
    fixed = sum(len(r["fix"]) for r in out.values())
    log(f"  late dividends [{period}]: {len(served)} of {len(sids)} series served, {fixed} "
        f"{'restated' if write else 'to restate'}, {n['small']} under {MIN_SHARE:.1%} of the price, "
        f"{n['rate']} within {MIN_CHANGE:.0%} of the amount, {n['gone']} no longer served, {n['scale']} on another scale")
    return out


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    def val(flag):
        return args[args.index(flag) + 1] if flag in args else None
    cfg = yaml.safe_load((Path(__file__).resolve().parent / "config.yaml").read_text(encoding="utf-8"))
    only = val("--only")
    want = {s.strip().upper() for s in only.split(",")} if only else None
    sids = [s for s, m in cfg["price"].items() if want is None or m["symbol"].upper() in want]
    sweep(cfg, sids, period=val("--period"), write="--write" in args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
