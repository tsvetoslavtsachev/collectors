"""ПРОЦЕСМ7П8: просрочията и отписванията по банковите кредити (тримесечни) са извън кохортата.

Петте серии на Фед (DRALACBS, DRBLACBS, DRCRELEXFACBS, CORBLACBS, CORCCACBS) захранват
раздела „Качеството: плащат ли длъжниците?“ в m_kredit на data-core. FRED ги дава само на
тримесечие. model_freq: quarterly не е "monthly", значи carry_forward не ги вижда: без
кохорта, без котва, без запълване, с родните дати (първо число на тримесечието), като
mkt_pce_transport_services (УБР5б). Мутационният тест доказва, че пазачът не е сянка: с
model_freq: monthly серията влиза в кохортата, мести фронтира или получава измислени месеци.

Тестовете са върху синтетични данни (без мрежа, без запис в data-core).

Run: python -m pytest collectors/vrm/tests/test_procesm7p8_prosrochia.py
"""
import copy
from pathlib import Path

import pytest
import yaml

from collectors.vrm import carry_forward as cf
from collectors.vrm import fetch_fred
from collectors.vrm import run as vrm_run
from collectors.vrm.tests.test_ubr2_macro_drivers import ANCHORS_BEFORE, COHORT_BEFORE, _month_ends

CFG = yaml.safe_load((Path(vrm_run.__file__).parent / "config.yaml")
                     .read_text(encoding="utf-8"))
SERIES = {
    "macro_delinq_all_loans": "DRALACBS",
    "macro_delinq_business_loans": "DRBLACBS",
    "macro_delinq_cre_loans": "DRCRELEXFACBS",
    "macro_chargeoff_business_loans": "CORBLACBS",
    "macro_chargeoff_credit_cards": "CORCCACBS",
}


@pytest.mark.parametrize("sid,ticker", SERIES.items())
def test_series_is_wired(sid, ticker):
    m = CFG["fred"][sid]
    assert m["ticker"] == ticker and m["transform"] == "level" and not m.get("computed")
    assert m["model_freq"] == "quarterly" and m["source_freq"] == "quarterly"
    assert sid in vrm_run.expected_series(CFG)


def test_count_is_80():
    assert len(vrm_run.expected_series(CFG)) == 80   # 75 + 5 ПРОЦЕСМ7П8


def test_cohort_and_anchors_are_unchanged():
    assert set(cf._cohort_ids(CFG)) == COHORT_BEFORE
    assert set(cf._anchor_ids(CFG)) == ANCHORS_BEFORE
    assert not set(SERIES) & set(cf._fill_ids(CFG))


@pytest.mark.parametrize("sid", SERIES)
def test_native_quarter_dates_are_kept(sid):
    obs = [("2026-01-01", 1.46), ("2026-04-01", 1.41)]
    assert fetch_fred._to_model_freq(obs, CFG["fred"][sid], 6) == obs   # без month-end, без отрязване


def _raw(cfg):
    """Кохортата до 2026-08; петте серии с тримесечие Q3 2026 (2026-07-01), пред фронтира."""
    raw = {sid: {"ok": True, "records": [
        {"as_of": d, "value": 1.0, "source": "t", "resolution": "monthly"}
        for d in _month_ends("2026-01", "2026-08")]} for sid in cf._cohort_ids(cfg)}
    obs = [("2026-01-01", 1.46), ("2026-04-01", 1.41), ("2026-07-01", 1.39)]
    for sid in SERIES:
        lv = fetch_fred._to_model_freq(obs, cfg["fred"][sid], 6)
        raw[sid] = {"ok": True, "records": [
            {"as_of": d, "value": v, "source": "t", "resolution": cfg["fred"][sid]["model_freq"]}
            for d, v in lv]}
    return raw


def test_frontier_does_not_move_and_nothing_is_filled():
    raw = _raw(CFG)
    before = {sid: copy.deepcopy(raw[sid]["records"]) for sid in SERIES}
    cf.carry_forward_macro(raw, CFG)
    assert all(raw[sid]["records"] == before[sid] for sid in SERIES)
    assert max(r["as_of"][:7] for sid in cf._anchor_ids(CFG) for r in raw[sid]["records"]) == "2026-08"


@pytest.mark.parametrize("sid", SERIES)
def test_mutation_monthly_moves_the_frontier_and_invents_months(sid):
    bad = copy.deepcopy(CFG)
    bad["fred"][sid]["model_freq"] = "monthly"
    assert set(cf._cohort_ids(bad)) == COHORT_BEFORE | {sid}
    raw = _raw(bad)
    cf.carry_forward_macro(raw, bad)
    front = max(r["as_of"][:7] for s in cf._anchor_ids(bad) for r in raw[s]["records"])
    filled = sum(1 for s in raw for r in raw[s]["records"] if r.get("filled") == "carry_forward")
    assert front != "2026-08" or filled > 0                      # пазачът има какво да пази
