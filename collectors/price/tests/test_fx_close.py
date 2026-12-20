# -*- coding: utf-8 -*-
"""FX close (Yahoo ``=X``): the stored close is the end of the London day, not its start.

Fixture: the real week 09.12-18.12.2026 of EURUSD=X, rounded to 5 dp. Offline.
"""
import pandas as pd
import pytest

from collectors.price import fetch_prices, fx_close, fx_rebuild, fx_repair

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


def test_spike_detector():
    s = stored(shifted=False)
    assert fx_close.spikes(s) == []
    s[10]["close"] *= 1.10                                                   # 2008-10-08: +10% for a day
    assert fx_close.spikes(s) == [s[10]["as_of"]]
    assert fx_close.spikes(s, last=10) == []                                 # outside the window
    s = stored(shifted=False)
    for r in s[10:]:
        r["close"] *= 1.10                                                   # a real move stays
    assert fx_close.spikes(s) == []


def test_repair_takes_the_swapped_bars_home():
    ecb, bars = {}, []
    for d in pd.bdate_range("2008-01-01", "2008-12-31"):
        k = str(d.date())
        ecb[k] = 1.55 if "2008-08" <= k[:7] <= "2008-08" else 1.30
        if not "2008-08-01" <= k <= "2008-08-25" or k == "2008-08-08":
            v = 1.55 if k in fx_repair.SWAPPED else ecb[k]
            bars.append({"as_of": k, "open": v, "high": v, "low": v, "close": v, "source": "yfinance"})
    out = {r["as_of"]: r for r in fx_repair.plan(bars, ecb)}
    assert out["2008-12-08"]["close"] == 1.30 and out["2008-12-08"]["high"] == 1.30
    assert out["2008-08-12"]["close"] == 1.55 and out["2008-08-12"]["source"] == "yfinance"
    assert out["2008-08-13"]["source"] == "ecb" and "2008-08-02" not in out and "2008-08-08" not in out
    view = {**{b["as_of"]: b for b in bars}, **out}
    assert fx_repair.plan([view[k] for k in sorted(view)], ecb) == []        # a second run writes nothing
    ecb["2008-12-09"], ecb["2008-12-08"] = 1.30, 1.20
    with pytest.raises(RuntimeError, match="ECB"):
        fx_repair.plan(bars, ecb)


def test_cny_repair_follows_the_ecb_rate():
    def bar(d, o, h, l, c):
        return {"as_of": d, "open": o, "high": h, "low": l, "close": c, "source": "yfinance"}
    s = [bar("2011-07-14", 6.46, 6.47, 6.45, 6.46), bar("2011-07-15", 6.46, 6.47, 5.863, 5.863),
         bar("2011-07-18", 5.863, 6.468, 5.857, 6.457), bar("2011-07-19", 6.457, 6.46, 6.45, 6.458),
         bar("2024-03-04", 7.30, 7.31, 7.29, 7.30)]
    ecb = {"2011-07-14": 6.461, "2011-07-15": 6.463, "2011-07-18": 6.46, "2011-07-19": 6.46, "2024-03-04": 7.2}
    out = fx_repair.plan_cny(s, ecb)
    assert [(r["as_of"], r["open"], r["high"], r["low"], r["close"]) for r in out] == [
        ("2011-07-15", 6.46, 6.47, 6.46, 6.463), ("2011-07-18", 6.463, 6.468, 6.457, 6.457)]
    view = {**{r["as_of"]: r for r in s}, **{r["as_of"]: r for r in out}}
    assert fx_repair.plan_cny([view[k] for k in sorted(view)], ecb) == []    # a second run writes nothing
