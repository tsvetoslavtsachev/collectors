# -*- coding: utf-8 -*-
"""The late dividends: what the one-month daily window can and cannot see, and the weekly sweep.
NO network, temporary archive root."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from datacore import archive
from collectors.price import late_dividends as ld
from collectors.price import to_datacore

SID = "px_x_daily"
CFG = {"settings": {"round_dp": 6}, "price": {SID: {"symbol": "X", "family": "etf"}}}
DAYS = [f"2026-09-{d:02d}" for d in (24, 25, 28, 29, 30)] + ["2026-10-01", "2026-10-02"]


def bar(ao, close=100.0, div=0.0, **kw):
    return {"as_of": ao, "value": close, "open": close, "high": close, "low": close, "close": close,
            "value_tr": close, "volume": 1000, "split_factor": 1.0, "dividend": div,
            "source": "yfinance", **kw}


@pytest.fixture
def root(tmp_path):
    (tmp_path / "catalog").mkdir()
    (tmp_path / "catalog" / "catalog.json").write_text(json.dumps(
        {"series": {SID: {"schema_version": 1, "frequency": "daily"}}}), encoding="utf-8")
    push(tmp_path, [bar(d) for d in DAYS], "2026-10-03")
    return tmp_path


def push(root, recs, day):
    r = to_datacore.push({SID: {"ok": True, "records": recs}}, root=root, recorded_on=day)[0]
    assert r["ok"], r
    return r


def view(root):
    return {r["as_of"]: r for r in archive.read(SID, root=str(root))}


def served(**div):
    """Yahoo's answer: every day at 100, with the given dividends ({"d29": 2.0} = 29.09)."""
    d = {f"2026-09-{k[1:]}": v for k, v in div.items()}
    return lambda symbols, period: {"X": {a: (100.0, d.get(a, 0.0)) for a in DAYS}}


def run(root, fetch, day="2026-12-19", **kw):
    return ld.sweep(CFG, root=root, fetch=fetch, recorded_on=day, log=lambda *_: None, **kw)


def test_inside_the_window_the_daily_run_heals_itself(root):
    push(root, [bar(d, div=2.0 if d == "2026-09-29" else 0.0) for d in DAYS], "2026-10-06")
    assert view(root)["2026-09-29"]["dividend"] == 2.0


def test_past_the_window_the_daily_run_never_sees_it_and_the_sweep_does(root):
    push(root, [bar("2026-12-18")], "2026-12-19")            # the daily window no longer holds 29.09
    assert view(root)["2026-09-29"]["dividend"] == 0.0
    run(root, served(d29=2.0))
    v = view(root)
    assert v["2026-09-29"]["dividend"] == 2.0 and v["2026-09-29"]["recorded_on"] == "2026-12-19"
    assert [d for d in DAYS if v[d]["recorded_on"] == "2026-12-19"] == ["2026-09-29"]


def test_the_total_return_carries_it_and_the_price_does_not_move(root):
    run(root, served(d29=2.0))
    tr = {r["as_of"]: r for r in archive.read_tr(SID, root=str(root))}
    assert tr["2026-09-28"]["value_tr"] == pytest.approx(98.0)
    assert tr["2026-09-29"]["value_tr"] == pytest.approx(100.0)
    assert all(r["close"] == 100.0 for r in tr.values())


def test_the_old_line_is_kept_and_a_second_sweep_writes_nothing(root):
    p = Path(root) / "archive" / SID / "2026.jsonl"
    before = p.read_text(encoding="utf-8").splitlines()
    run(root, served(d29=2.0))
    after = p.read_text(encoding="utf-8").splitlines()
    assert after[:len(before)] == before and len(after) == len(before) + 1
    assert archive.read(SID, root=str(root), as_of_vintage="2026-12-18")[3]["dividend"] == 0.0
    run(root, served(d29=2.0), day="2026-12-26")
    assert p.read_text(encoding="utf-8").splitlines() == after


def test_the_amount_per_old_share_is_corrected(root):
    push(root, [bar("2026-09-29", div=30.0)], "2026-10-04")   # per old share, the close is per new
    run(root, served(d29=2.0))
    assert view(root)["2026-09-29"]["dividend"] == 2.0


def test_named_but_not_written(root):
    push(root, [bar("2026-09-25", div=1.0), bar("2026-09-28", div=1.0)], "2026-10-04")
    r = run(root, served(d25=1.05))[SID]                       # 0.05% of the price; 28.09 is gone
    assert [x[0] for x in r["small"]] == ["2026-09-25"] and [x[0] for x in r["gone"]] == ["2026-09-28"]
    r = run(root, served(d25=1.12, d28=1.0))[SID]               # 0.12% of the price, 12% of the amount
    assert [x[0] for x in r["rate"]] == ["2026-09-25"]
    r = run(root, lambda s, p: {"X": {"2026-09-29": (50.0, 2.0)}})[SID]   # another split scale
    assert [x[0] for x in r["scale"]] == ["2026-09-29"]
    assert {d: view(root)[d]["dividend"] for d in DAYS if view(root)[d]["dividend"]} == {
        "2026-09-25": 1.0, "2026-09-28": 1.0}


def test_without_write_nothing_changes(root):
    p = Path(root) / "archive" / SID / "2026.jsonl"
    before = p.read_bytes()
    assert run(root, served(d29=2.0), write=False)[SID]["fix"]
    assert p.read_bytes() == before


def test_a_bar_yahoo_adds_days_later_is_appended_as_final(root):
    """Xetra 18.12.2026: the newer bar is in, the missing day arrives afterwards."""
    push(root, [bar("2026-10-06")], "2026-10-07")
    r = push(root, [bar("2026-10-05", close=101.0), bar("2026-10-06")], "2026-10-09")
    assert r["appended"] == 1
    assert view(root)["2026-10-05"]["close"] == 101.0 and not view(root)["2026-10-05"].get("provisional")
