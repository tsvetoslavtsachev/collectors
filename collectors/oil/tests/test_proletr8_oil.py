"""ПРОЛЕТР8: последният бар на петрола от договора, съботният запис и повторните опити на EIA.

Числата са от 26.11.2026 (Yahoo, дневни затваряния): BZ=F 19.11 = 91,98 = BZF27; 20.11 записано
89,87 в деня, окончателно 92,57 = BZF27, а BZG27 е 89,95.
"""
import datetime as dt

import pandas as pd
import pytest
import requests

from collectors.oil import fetch_eia, sabota, scoring
from collectors.oil.fetch_prices import settle_last_bar

D = pd.to_datetime(["2026-11-18", "2026-11-19", "2026-11-20"])


def _s(vals):
    return pd.Series(vals, index=D[-len(vals):])


# --- последният бар от договора -------------------------------------------------------

def test_brent_20_11_takes_the_contract_not_the_live_quote():
    flat = _s([91.95, 91.98, 89.87])                 # в деня на записа: котировката на G27
    legs = [("BZF27.NYM", _s([91.95, 91.98, 92.57])),
            ("BZG27.NYM", _s([89.17, 89.44, 89.95]))]
    out, info = settle_last_bar(flat, legs)
    assert round(float(out.iloc[-1]), 2) == 92.57
    assert info["contract"] == "BZF27.NYM"
    assert info["flat"] == 89.87 and info["delta"] == 2.70
    assert info["roll_ambiguous"] and info["alt_contract"] == "BZG27.NYM"
    assert list(out.iloc[:-1]) == [91.95, 91.98]     # историята не се пипа


def test_contract_is_known_by_the_previous_day_not_by_the_last():
    # последният бар съвпада с втория договор, но предният ден е на първия: взима се първият
    flat = _s([91.98, 89.95])
    legs = [("BZF27.NYM", _s([91.98, 92.57])), ("BZG27.NYM", _s([89.44, 89.95]))]
    out, info = settle_last_bar(flat, legs)
    assert info["contract"] == "BZF27.NYM" and float(out.iloc[-1]) == 92.57


def test_no_roll_no_flag():
    flat = _s([91.98, 92.50])                        # живата котировка е на същия договор
    legs = [("BZF27.NYM", _s([91.98, 92.57])), ("BZG27.NYM", _s([89.44, 89.95]))]
    out, info = settle_last_bar(flat, legs)
    assert float(out.iloc[-1]) == 92.57 and "roll_ambiguous" not in info


def test_no_matching_contract_keeps_the_bar_and_says_so():
    flat = _s([83.21, 83.62])
    legs = [("CLF27.NYM", _s([82.44, 83.41]))]       # 19.11 не съвпада
    out, info = settle_last_bar(flat, legs)
    assert float(out.iloc[-1]) == 83.62
    assert info["contract"] is None and "предишен ден" in info["reason"]


def test_contract_without_the_last_day_is_not_used():
    flat = _s([91.98, 89.87])
    legs = [("BZF27.NYM", _s([91.98]).reindex(D[-2:-1]))]
    out, info = settle_last_bar(flat, legs)
    assert info["contract"] is None and float(out.iloc[-1]) == 89.87


# --- съботният запис: датата и часът -------------------------------------------------

FRI = dt.date(2026, 11, 20)
UTC = dt.timezone.utc


@pytest.mark.parametrize("today,expected", [
    (dt.date(2026, 11, 21), FRI),                  # събота -> вчера
    (dt.date(2026, 11, 22), FRI),                  # неделя
    (dt.date(2026, 11, 25), FRI),                  # сряда
    (dt.date(2026, 11, 27), FRI),                  # петък -> предният (своят не е завършил)
])
def test_last_friday(today, expected):
    assert sabota.last_friday(today) == expected


def test_saturday_write_is_green():
    ci = dt.datetime(2026, 11, 21, 5, 3, tzinfo=UTC)
    assert sabota.check_write("oil_brent_close", "2026-11-20", ci, FRI) == []


def test_friday_evening_write_is_red():
    # точно случаят от 20.11: ходът на GitHub записа в 22:32 UTC в петък
    ci = dt.datetime(2026, 11, 20, 22, 32, tzinfo=UTC)
    probs = sabota.check_write("oil_brent_close", "2026-11-20", ci, FRI)
    assert len(probs) == 1 and "преди края на петъка" in probs[0]


def test_missing_friday_point_is_red():
    ci = dt.datetime(2026, 11, 21, 5, 3, tzinfo=UTC)
    probs = sabota.check_write("oil_wti_close", "2026-11-19", ci, FRI)
    assert len(probs) == 1 and "2026-11-19" in probs[0]


def test_settle_notes():
    good = {"brent": {"contract": "BZF27.NYM"}, "wti": {"contract": "CLZ26.NYM"}}
    assert sabota.check_settle(good) == []
    bad = {"brent": {"contract": None, "reason": "няма договор със същия предишен ден"},
           "wti": {"contract": "CLZ26.NYM"}}
    notes = sabota.check_settle(bad)
    assert len(notes) == 1 and notes[0].startswith("brent")
    assert len(sabota.check_settle(None)) == 2
    amb = {"brent": {"contract": "BZF27.NYM", "settled": 96.12, "roll_ambiguous": True,
                     "alt_contract": "BZG27.NYM", "alt_value": 91.66},
           "wti": {"contract": "CLF27.NYM"}}
    notes = sabota.check_settle(amb)
    assert len(notes) == 1 and "смяна на договора" in notes[0]


# --- EIA: повторни опити и Cushing отделно -------------------------------------------

class _Resp:
    def __init__(self, code, payload=None):
        self.status_code = code
        self._payload = payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)

    def json(self):
        return self._payload


def _payload(start, n, base, step):
    per = pd.date_range(start, periods=n, freq="W-FRI")
    return {"response": {"data": [{"period": p.strftime("%Y-%m-%d"), "value": base + i * step}
                                  for i, p in enumerate(per)]}}


def test_504_is_retried_then_succeeds(monkeypatch):
    calls = []

    def get(url, params, timeout):
        calls.append(url)
        return _Resp(504) if len(calls) == 1 else _Resp(200, {"ok": 1})

    monkeypatch.setattr(fetch_eia.requests, "get", get)
    r = fetch_eia._get("X", "k", sleep=lambda s: None)
    assert r.status_code == 200 and len(calls) == 2


def test_400_is_not_retried(monkeypatch):
    calls = []

    def get(url, params, timeout):
        calls.append(url)
        return _Resp(400)

    monkeypatch.setattr(fetch_eia.requests, "get", get)
    with pytest.raises(requests.HTTPError):
        fetch_eia._get("X", "k", sleep=lambda s: None)
    assert len(calls) == 1


def test_504_three_times_raises(monkeypatch):
    calls = []
    monkeypatch.setattr(fetch_eia.requests, "get",
                        lambda url, params, timeout: calls.append(1) or _Resp(504))
    with pytest.raises(requests.HTTPError):
        fetch_eia._get("X", "k", sleep=lambda s: None)
    assert len(calls) == fetch_eia.TRIES


def test_cushing_failure_keeps_crude(monkeypatch):
    # 25.11.2026: Cushing върна 504 и целият блок отпадна. Сега суровият остава.
    crude = _payload("2020-01-03", 360, 400_000, 10)

    def get(url, params, timeout):
        return _Resp(504) if "YCUOK" in url else _Resp(200, crude)

    monkeypatch.setenv("EIA_API_KEY", "k")
    monkeypatch.setattr(fetch_eia.requests, "get", get)
    monkeypatch.setattr(fetch_eia.time, "sleep", lambda s: None)
    cfg = {"series3_eia": {"series_crude": "PET.WCESTUS1.W",
                           "series_cushing": "PET.W_EPC0_SAX_YCUOK_MBBL.W",
                           "seasonal_years": 5, "bull_avg_deviation_mbbl": -3.0,
                           "bull_window_weeks": 4, "bear_consecutive_builds": 2}}
    out = fetch_eia.fetch_eia(cfg)
    assert out["ok"] and len(out["deviations_mbbl"]) == 26
    assert out["cushing_last_mbbl"] is None and "504" in out["cushing_error"]
    s3 = scoring.score_s3(out, cfg)                  # бележката не пада без Cushing
    assert "Cushing: няма данни" in s3["detail"]
