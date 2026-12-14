"""КРЪГW50П (12.12.2026): стълбата на спредовете по рейтинг (ред 44 в опашката на Кръга).

mkt_hy_bb_oas (BAMLH0A1HYBB), mkt_hy_b_oas (BAMLH0A2HYB), mkt_hy_ccc_oas (BAMLH0A3HYC):
ICE във FRED, подвижен прозорец от 3 години, главата се пренася като при HY и IG. Нито една
не е вход на режима: кохортата, котвите и множеството за запълване остават същите.
Мутацията доказва, че пазачът не е сянка: без rolling_window CCC губи пренасянето на главата.

Тестовете са върху конфигурацията (без мрежа, без запис в data-core).

Run: python -m pytest collectors/vrm/tests/test_kragw50p_rating_spreads.py
"""
import copy
from pathlib import Path

import yaml

from collectors.vrm import carry_forward as cf
from collectors.vrm import run as vrm_run
from collectors.vrm import to_datacore as td
from collectors.vrm.tests.test_ubr2_macro_drivers import ANCHORS_BEFORE, COHORT_BEFORE

CFG = yaml.safe_load((Path(vrm_run.__file__).parent / "config.yaml")
                     .read_text(encoding="utf-8"))
NEW = {
    "mkt_hy_bb_oas": "BAMLH0A1HYBB",
    "mkt_hy_b_oas": "BAMLH0A2HYB",
    "mkt_hy_ccc_oas": "BAMLH0A3HYC",
}


def test_series_are_wired():
    exp = vrm_run.expected_series(CFG)
    for sid, tkr in NEW.items():
        m = CFG["fred"][sid]
        assert m["ticker"] == tkr and m["transform"] == "level" and not m.get("computed")
        assert m["model_freq"] == "daily"
        assert sid in exp
    assert len(exp) == 80   # +5 ПРОЦЕСМ7П8


def test_all_three_are_rolling_windows():
    rolling = td.rolling_window_series(CFG)
    for sid in NEW:
        assert sid in rolling


def test_cohort_anchors_and_fill_are_unchanged():
    assert set(cf._cohort_ids(CFG)) == COHORT_BEFORE
    assert set(cf._anchor_ids(CFG)) == ANCHORS_BEFORE
    for sid in NEW:
        assert sid not in cf._fill_ids(CFG)


def test_mutation_ccc_without_rolling_window_loses_head_carry():
    bad = copy.deepcopy(CFG)
    del bad["fred"]["mkt_hy_ccc_oas"]["rolling_window"]
    assert "mkt_hy_ccc_oas" not in td.rolling_window_series(bad)
