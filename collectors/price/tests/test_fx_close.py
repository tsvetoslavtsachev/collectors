# -*- coding: utf-8 -*-
"""FX close (Yahoo ``=X``): the stored close is the end of the London day, not its start.

Fixture: the real week 09.12-18.12.2026 of EURUSD=X, rounded to 5 dp. Offline.
"""
import pandas as pd
import pytest

from collectors.price import fetch_prices, fx_close, fx_rebuild

# as_of, open, high, low, close as Yahoo's daily bar gives it, true close (last hourly)
BARS = [("2026-12-09", 1.08652, 1.08944, 1.08520, 1.08660, 1.08944),
        ("2026-12-10", 1.08903, 1.08905, 1.07818, 1.08921, 1.07631),
        ("2026-12-11", 1.07673, 1.08483, 1.07648, 1.07619, 1.07910),
        ("2026-12-14", 1.07860, 1.07921, 1.07399, 1.07849, 1.07458),
        ("2026-12-15", 1.07428, 1.07643, 1.07226, 1.07432, 1.07619),
        ("2026-12-16", 1.07595, 1.07654, 1.06733, 1.07596, 1.06746),
        ("2026-12-17", 1.06721, 1.07223, 1.06679, 1.06717, 1.07331),
        ("2026-12-18", 1.07331, 1.07469, 1.06704, 1.07307, 1.06712)]
ECB_WEEK = (1.0704 / 1.0820 - 1) * 100      # ECB reference rate, 11.12 -> 18.12.2026


def daily(stub=True):
    rows = [b[1:5] for b in BARS] + ([(1.06689,) * 4] if stub else [])
    idx = pd.to_datetime([b[0] for b in BARS] + (["2026-12-19"] if stub else []))
    df = pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx)
    df["Adj Close"], df["Volume"] = df["Close"], 0
    return df


def hourly(skip=()):
    t, v = [], []
    for d, o, _h, _l, _c, true in BARS:
        if d not in skip:
            t += [f"{d} 00:00", f"{d} 21:00"]
            v += [o, true]
    return pd.DataFrame({"Close": v}, index=pd.DatetimeIndex(t, tz="Europe/London").tz_convert("UTC"))


def feed(monkeypatch, h):
    import yfinance as yf
    monkeypatch.setattr(yf, "download",
                        lambda s, **k: h if k["interval"] == "1h" else daily())


def week(recs):
    c = {r["as_of"]: r["close"] for r in recs}
    return (c["2026-12-18"] / c["2026-12-11"] - 1) * 100


def test_week_matches_ecb(monkeypatch):
    feed(monkeypatch, hourly())
    recs = fetch_prices.fetch_one("EURUSD=X", period="1mo", round_dp=6)
    assert abs(week(recs) - ECB_WEEK) < 0.10
    assert recs[-1]["as_of"] == "2026-12-18" and recs[-1]["provisional"]      # no Saturday stub
    assert all(r["low"] <= r["close"] <= r["high"] and r["value"] == r["value_tr"] == r["close"] for r in recs)
    vendor = [{"as_of": b[0], "close": b[4]} for b in BARS]
    assert abs(week(vendor) - ECB_WEEK) > 0.70                                # the defect itself


def test_day_without_hourly_is_not_written(monkeypatch):
    feed(monkeypatch, hourly(skip=("2026-12-16",)))
    assert "2026-12-16" not in [r["as_of"] for r in fetch_prices.fetch_one("EURUSD=X", period="1mo", round_dp=6)]


def test_no_hourly_at_all_refuses(monkeypatch):
    feed(monkeypatch, pd.DataFrame())
    with pytest.raises(RuntimeError, match="hourly"):
        fetch_prices.fetch_one("EURUSD=X", period="1mo", round_dp=6)


def test_other_symbols_keep_the_daily_close(monkeypatch):
    feed(monkeypatch, None)
    assert fetch_prices.fetch_one("DX-Y.NYB", period="1mo", round_dp=6)[-2]["close"] == 1.07307


def stored(n=30, shifted=True):
    days = pd.bdate_range("2026-10-01", periods=n)
    lv = [1.1 + 0.004 * ((i * 7) % 5 - 2) for i in range(n + 1)]              # opens
    return [{"as_of": str(d.date()), "open": lv[i], "high": max(lv[i], lv[i + 1]),
             "low": min(lv[i], lv[i + 1]), "close": lv[i] if shifted else lv[i + 1]}
            for i, d in enumerate(days)]


def test_shift_detector():
    assert fx_close.looks_shifted(stored()) is True
    assert fx_close.looks_shifted(stored(shifted=False)) is False
    assert fx_close.looks_shifted(stored(n=5)) is None


def test_rebuild_takes_the_next_open_and_leaves_the_rest():
    s = stored()
    s[0]["as_of"] = "2010-08-03"                                             # before the defect
    fresh = [{"as_of": s[25]["as_of"], "close": 9.0}]
    out = fx_rebuild.plan(s, fresh)
    assert [r["as_of"] for r in out] == [r["as_of"] for r in s[1:25]] + [s[25]["as_of"]]
    assert all(r["close"] == r["value"] == r["value_tr"] == round(n["open"], 6) for r, n in zip(out, s[2:26]))
    assert out[-1] is fresh[0]
