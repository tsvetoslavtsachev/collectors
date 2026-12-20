"""FX CLOSE -- the real end-of-day close for the Yahoo spot pairs (``=X``).

THE VENDOR DEFECT (found 2026-12-20). Since 2010-08-04 Yahoo's DAILY bar of an ``=X`` pair
carries the START of the day in ``Close``: Close(t) ~ Open(t) ~ the true close of t-1. Open,
High and Low are right. Stored as served, every EUR/USD return is dated one day late: daily
correlation with the FXE fund 2011-2026 is 0.04 on the same day and 0.93 one day off, and the
week 11.12-18.12.2026 read -0.29% against -1.07% at the ECB. While the day is still open the
field holds the live price, so the provisional tip looks right and is spoiled when it is final.

THE RULE. A ``=X`` close is never read from the daily bar. It is the last HOURLY price of the
London day, the day Yahoo's own daily bar covers. A day with no hourly price yields no bar.
Yahoo keeps ~730 days of hourly prices; older bars are rebuilt once from the NEXT bar's open
(fx_rebuild.py) and no later pull, however long its period, touches them.

THE CHECK. In a sound bar the close lies next to the NEXT open, in a spoiled one next to its
OWN open. ``looks_shifted`` compares the two distances: no threshold, no second source.

THE SECOND CHECK. ``spikes`` names the days a rate jumps 3% and is back the next day. Over
1996-2026 that is ten days in the three pairs, all ten vendor errors (a bar of another date or
a bad tick) by the ECB rate, and no real move. EUR/USD and USD/JPY: repaired in fx_repair.py.
"""
from __future__ import annotations

from statistics import median

DEFECT_FROM = "2010-08-04"      # first spoiled daily bar (EURUSD=X and USDJPY=X alike)
HOURLY_PERIODS = {"1d", "5d", "1mo", "3mo", "6mo", "1y", "2y"}
MIN_PAIRS = 12                  # fewer consecutive bars -> no verdict
CHECK_PAIRS = 20                # one month of daily bars, what the daily pull brings
SPIKE = 0.03                    # out and back within a day: never a real move in 30 years
SPIKE_BARS = 250                # the stored series (verify v8b): the last year, where bars arrive
ARCHIVE_PAIRS = 60              # the stored series (verify v8a): no false alarm since 2010


def is_fx(symbol: str) -> bool:
    return symbol.upper().endswith("=X")


def looks_shifted(bars: list[dict], *, last: int = CHECK_PAIRS) -> bool | None:
    """True = the closes are start-of-day prices; None = too few bars to tell.

    ``bars``: {"as_of", "open", "close"} in date order. The tip has no next open, so it is
    never judged."""
    pairs = list(zip(bars, bars[1:]))[-last:]
    if len(pairs) < MIN_PAIRS:
        return None
    own = median(abs(a["close"] - a["open"]) for a, _ in pairs)
    nxt = median(abs(a["close"] - b["open"]) for a, b in pairs)
    return own < nxt


def spikes(bars: list[dict], *, last: int | None = None) -> list[str]:
    """Days whose close leaves by more than SPIKE and returns the next day. The tip is not judged."""
    b = bars[-last:] if last else bars
    out = []
    for p, r, n in zip(b, b[1:], b[2:]):
        go, back = r["close"] / p["close"] - 1, n["close"] / r["close"] - 1
        if go * back < 0 and min(abs(go), abs(back)) > SPIKE \
                and abs(n["close"] / p["close"] - 1) < min(abs(go), abs(back)) / 2:
            out.append(r["as_of"])
    return out


def london_closes(hourly) -> dict:
    """{date: last hourly Close of that London weekday}."""
    s = hourly["Close"].dropna()
    idx = s.index.tz_localize("UTC") if s.index.tz is None else s.index
    s.index = idx.tz_convert("Europe/London")
    s = s.sort_index()
    return {d: float(g.iloc[-1]) for d, g in s.groupby(s.index.date) if d.weekday() < 5}


def apply_closes(df, closes: dict):
    """The daily frame with the true closes: weekend stubs and days without an hourly price are
    dropped, High/Low are widened when the true close lies outside them."""
    keep = [d for d in df.index if d.date() in closes]
    out = df.loc[keep].copy()
    c = [closes[d.date()] for d in keep]
    out["Close"] = c
    if "Adj Close" in out.columns:
        out["Adj Close"] = c
    for col, pick in (("High", max), ("Low", min)):
        if col in out.columns:
            out[col] = [v if x != x else pick(x, v) for x, v in zip(out[col], c)]
    return out


def true_close(symbol: str, df, period: str, *, flatten, download=None):
    """Replace the vendor's daily closes of one pair. Raises when that cannot be done."""
    if download is None:
        import yfinance as yf
        download = yf.download
    h = download(symbol, period=period if period in HOURLY_PERIODS else "730d",
                 interval="1h", auto_adjust=False, progress=False)
    if h is None or h.empty:
        raise RuntimeError(f"no hourly prices for {symbol}: the daily close is not usable")
    out = apply_closes(df, london_closes(flatten(h)))
    if out.empty:
        raise RuntimeError(f"no day of {symbol} has an hourly close")
    bars = [{"open": float(o), "close": float(c)}
            for o, c in zip(out["Open"], out["Close"]) if o == o]
    if looks_shifted(bars):
        raise RuntimeError(f"{symbol}: closes still sit on their own open (shifted day)")
    return out
