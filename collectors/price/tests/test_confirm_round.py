# -*- coding: utf-8 -*-
"""ПОТВ (03.12.2026): the confirmed close and the weekend second round, through run.main.

Replays the 2026-11-27/28 shape on a TEMP archive (never the real one):
  * SPY: Friday bar first seen after the day (the Friday-close run fired Sat 03:29 UTC); the
    Saturday run re-delivers it unchanged -> confirmed in the first round.
  * XDEW / VWCE: Friday bar stored as a frozen intraday snapshot (Fri 09:08, volume ~15% of
    normal); the Saturday run brings the real bar -> revised (still provisional); the second
    round re-delivers it unchanged -> confirmed. Values are the real archive values.
  * a second round that brings a DIFFERENT value keeps the tip provisional and names it loud.
  * a weekday run makes no second round.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from datacore import archive
from collectors.price import run, register_catalog

import yaml

PRICE_DIR = Path(register_catalog.__file__).resolve().parent
CFG = yaml.safe_load((PRICE_DIR / "config.yaml").read_text(encoding="utf-8"))
FRI, SAT = "2026-11-27", "2026-11-28"
SIDS = ("px_spy_daily", "px_xdew_de_daily", "px_vwce_de_daily")
# (stored Friday tip: close, volume, recorded_on) and (Saturday daytime bar: close, volume)
STORED = {"px_spy_daily": (728.320007, 40442200, SAT),
          "px_xdew_de_daily": (111.120003, 13306, FRI),
          "px_vwce_de_daily": (165.740005, 55242, FRI)}
REAL = {"px_spy_daily": (728.320007, 40442200),
        "px_xdew_de_daily": (111.239998, 125694),
        "px_vwce_de_daily": (165.460007, 301382)}
NORMAL_VOLUME = {"px_spy_daily": 70_000_000, "px_xdew_de_daily": 90_909,
                 "px_vwce_de_daily": 382_027}


def _bar(as_of, close, volume, *, provisional=False, recorded_on=None):
    r = {"as_of": as_of, "value": close, "open": close, "high": close, "low": close,
         "close": close, "value_tr": close, "volume": volume, "split_factor": 1.0,
         "dividend": 0.0, "source": "yfinance"}
    if provisional:
        r["provisional"] = True
    if recorded_on:
        r["recorded_on"] = recorded_on
    return r


def _sessions_before(end_iso, n=20):
    out, d = [], dt.date.fromisoformat(end_iso)
    while len(out) < n:
        d -= dt.timedelta(days=1)
        if d.weekday() < 5:
            out.append(d.isoformat())
    return sorted(out)


def _seed() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="px_potv_"))
    (tmp / "catalog").mkdir(parents=True)
    (tmp / "catalog" / "catalog.json").write_text(
        json.dumps({"catalog_schema_version": 1, "series": {}}) + "\n", encoding="utf-8")
    register_catalog.register(CFG, tmp)
    for sid in SIDS:
        hist = [_bar(a, 100.0, NORMAL_VOLUME[sid], recorded_on=a) for a in _sessions_before(FRI)]
        archive.append(sid, hist, root=str(tmp))
        c, v, rec = STORED[sid]
        archive.append(sid, [_bar(FRI, c, v, provisional=True, recorded_on=rec)], root=str(tmp))
    return tmp


def _window(sid, close, volume):
    """What fetch_one returns: the window, tip flagged provisional."""
    bars = [_bar(a, 100.0, NORMAL_VOLUME[sid]) for a in _sessions_before(FRI, 4)]
    return bars + [_bar(FRI, close, volume, provisional=True)]


class _FixedDate(dt.date):
    @classmethod
    def today(cls):
        return cls.fromisoformat(SAT)


@contextlib.contextmanager
def _saturday_run(tmp, rounds, *, today=SAT):
    """run.main against ``tmp`` with ``rounds`` = list of {sid: (close, volume)} per fetch."""
    calls = []

    def fake_fetch(cfg, *, period=None, only=None):
        served = rounds[len(calls)]
        calls.append({"period": period, "only": list(only) if only is not None else None})
        return {sid: {"ok": True, "records": _window(sid, *served[sid])}
                for sid in (only or SIDS) if sid in served}

    saved = (run.fetch_prices, run._utc_today, run.reconcile.reconcile, archive.date,
             run.split_heal.detect_split_symbols, sys.argv, os.environ.get("DATACORE_ROOT"))
    run.fetch_prices = fake_fetch
    run._utc_today = lambda: dt.date.fromisoformat(today)
    run.reconcile.reconcile = lambda cfg, sids: ([], [])
    run.split_heal.detect_split_symbols = lambda *a, **k: []
    archive.date = _FixedDate
    os.environ["DATACORE_ROOT"] = str(tmp)
    sys.argv = ["x", "--spot", "SPY,XDEW.DE,VWCE.DE"]
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            run.main()
        yield calls, out.getvalue()
    finally:
        (run.fetch_prices, run._utc_today, run.reconcile.reconcile, archive.date,
         run.split_heal.detect_split_symbols, sys.argv, env) = saved
        if env is None:
            os.environ.pop("DATACORE_ROOT", None)
        else:
            os.environ["DATACORE_ROOT"] = env


def _friday(tmp, sid):
    return {r["as_of"]: r for r in archive.read(sid, root=str(tmp))}[FRI]


def test_saturday_run_confirms_friday_for_spy_xdew_vwce():
    tmp = _seed()
    try:
        with _saturday_run(tmp, [REAL, REAL]) as (calls, log):
            pass
        assert len(calls) == 2, calls
        assert calls[1]["period"] == run.CONFIRM_ROUND_PERIOD
        assert sorted(calls[1]["only"]) == ["px_vwce_de_daily", "px_xdew_de_daily"], calls
        for sid in SIDS:
            fri = _friday(tmp, sid)
            assert fri["provisional"] is False, (sid, fri)
            assert (fri["close"], fri["volume"]) == REAL[sid], (sid, fri)
        assert "every written tip is final" in log, log
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_second_round_disagreement_keeps_tip_provisional_and_says_so():
    tmp = _seed()
    try:
        moved = dict(REAL, px_vwce_de_daily=(165.5, 301500))
        with _saturday_run(tmp, [REAL, moved]) as (_calls, log):
            pass
        assert _friday(tmp, "px_xdew_de_daily")["provisional"] is False
        vwce = _friday(tmp, "px_vwce_de_daily")
        assert vwce["provisional"] is True and vwce["close"] == 165.5, vwce
        assert "NOT CONFIRMED: 1 series" in log and "px_vwce_de_daily@2026-11-27" in log, log
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_frozen_snapshot_on_saturday_morning_is_not_confirmed():
    """Yahoo still serving the Friday-morning Xetra snapshot: identical after the day, but the
    volume floor refuses it -> provisional, hold low_volume, named."""
    tmp = _seed()
    try:
        stale = dict(REAL, px_xdew_de_daily=STORED["px_xdew_de_daily"][:2],
                     px_vwce_de_daily=STORED["px_vwce_de_daily"][:2])
        with _saturday_run(tmp, [stale, stale]) as (_calls, log):
            pass
        assert _friday(tmp, "px_spy_daily")["provisional"] is False
        for sid in ("px_xdew_de_daily", "px_vwce_de_daily"):
            assert _friday(tmp, sid)["provisional"] is True, sid
        assert "low_volume=2" in log, log
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_weekday_run_makes_no_second_round():
    tmp = _seed()
    try:
        with _saturday_run(tmp, [REAL, REAL], today="2026-11-26") as (calls, log):
            pass
        assert len(calls) == 1, calls
        assert "second round" not in log
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("  [PASS]", name)
