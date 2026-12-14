"""VRM weekly collector — third citizen of data-core (INIT-22 E4/E5).

Run:  python -m collectors.vrm.run [--mock]

Flow: fetch (yfinance + FRED) -> compute (ahe YoY, pce nowcast) -> manual (ISM) ->
WRITE each series through the data-core gate (identity + schema + health) -> report.
The numbers live in data-core; this repo holds only the fetch/compute logic.

52 series un-frozen: 34 yfinance (32 ETF/idx dual-basis + ^VIX/^MOVE) + 14 FRED
levels + 2 computed (ahe_yoy, pce_nowcast) + 2 manual ISM.

Cardinal rule: a model never writes numbers here. Point DATACORE_ROOT at a TEMP
base for Gate 1 — the real canonical is never touched until acceptance + sign-off.
"""
from __future__ import annotations
import os
import sys
import datetime as dt
from pathlib import Path
import yaml

from . import to_datacore

HERE = Path(__file__).resolve().parent

# Cardinal-rule guard moved to to_datacore.assert_safe_root (Gate-5 hardening: it
# now fires at the write path, not just here). main() still calls it early for
# fast-fail (refuse before a ~60s live fetch), and push() enforces it structurally.


def _safe(fn, *args) -> dict:
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001
        return {"__error__": f"{type(e).__name__}: {e}"}


def expected_series(cfg: dict) -> list:
    """The 51 series_ids the collector is responsible for (completeness check)."""
    ids = list(cfg["yfinance"])
    ids += [s for s, m in cfg["fred"].items() if not m.get("computed")]
    ids += [s for s, m in cfg["fred"].items() if m.get("computed")]  # ahe -> compute
    ids += list(cfg["computed"])
    ids += list(cfg["manual"]["series"])
    return ids


def assemble(cfg: dict) -> dict:
    """Live assembly of the {series_id: {ok, records}} raw from all four feeds."""
    from . import (fetch_prices, fetch_fred, compute, manual_ism, fetch_bridge,
                   carry_forward)

    raw: dict = {}
    raw.update(fetch_prices.fetch_prices(cfg))       # yfinance (skips bridge:true)
    raw.update(fetch_bridge.fetch_bridge(cfg))       # mkt_vix/mkt_move via barometer

    fred_raw = fetch_fred.fetch_fred(cfg)
    for sid, blk in fred_raw.items():
        if blk.get("ok") and blk.get("model_records") is not None:
            raw[sid] = {"ok": True, "records": blk["model_records"]}
        elif not blk.get("ok"):
            raw[sid] = {"ok": False, "error": blk.get("error")}
    raw.update(compute.compute_all(fred_raw, cfg))   # ahe_yoy, pce_nowcast
    raw.update(manual_ism.load_ism(cfg))

    # PCE tip = CPI nowcast, not flat carry (Цветослав 2026-06-23): core PCE lags ~a
    # month; nowcast its latest level from the released core CPI (the Excel RAW_MACRO!H
    # approach), so inflation is not understated. Runs BEFORE carry_forward so core_pce
    # reaches the frontier as a nowcast, never a flat carry.
    for sid, months in carry_forward.pce_nowcast_fill(raw, cfg):
        print(f"  pce-nowcast-fill {sid}: {months}")
    # Carry-forward fill the rest of the month-end macro cohort (Gate-4 decision) so a
    # live FRED source gap (Oct-2025 BLS delay) does not null the recent regime. Filled
    # cells are flagged (filled=carry_forward, provisional).
    for sid, months in carry_forward.carry_forward_macro(raw, cfg):
        print(f"  carry-forward {sid}: filled {months}")
    return raw


def main() -> int:
    cfg = yaml.safe_load((HERE / "config.yaml").read_text(encoding="utf-8"))
    to_datacore.assert_safe_root()   # cardinal rule: never the real base without opt-in
    root = os.environ.get("DATACORE_ROOT", "(data-core repo default)")
    exp = expected_series(cfg)
    print(f"VRM collector -> DATACORE_ROOT = {root}")
    print(f"expected series: {len(exp)}  (wiring check: {'OK' if len(exp) == 80 else 'MISMATCH'})")  # 80 = 51 VRM + fx_usdjpy (мандат ORGANISM-v1 Ф6) + macro_mn_ore_cny (INIT-27 план А) + mkt_ust_10y/mkt_real_10y/mkt_term_premium_10y (ЗЛТ1) + macro_real_dpi/mkt_gasoline_retail/macro_retail_food_services/macro_air_enplanements (УБР2) + mkt_pce_transport_services (УБР5б) + mkt_consumer_sentiment (УЛМ1) + mkt_baa_10y_spread (s9_tech О2) + mkt_ust_2y/mkt_ust_30y (ЗАЛ2) + 3 ИЛЮ3 (mkt_ust_3m, mkt_ust_5y, mkt_real_5y) + 4 КРЪГ1п (mkt_ig_oas, mkt_mortgage_30y, mkt_fed_funds_eff, macro_headline_cpi) + 3 КРЪГW50П (mkt_hy_bb_oas, mkt_hy_b_oas, mkt_hy_ccc_oas) + 5 ПРОЦЕСМ7П8 (просрочията и отписванията: macro_delinq_all_loans, macro_delinq_business_loans, macro_delinq_cre_loans, macro_chargeoff_business_loans, macro_chargeoff_credit_cards)

    if "--mock" in sys.argv:
        from . import mockdata
        raw = mockdata.raw(cfg)
    else:
        raw = assemble(cfg)

    pushed = to_datacore.push(raw)

    wrote = [r for r in pushed if r.get("rows") is not None]
    skipped = [r for r in pushed if r.get("rows") is None]
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    print(f"[{stamp}] vrm citizen: {len(wrote)} written, {len(skipped)} skipped "
          f"(of {len(exp)} expected)")
    for r in wrote:
        warn = f"  [WARN: {'; '.join(r['warnings'])}]" if r.get("warnings") else ""
        kept = f"  [kept head: {r['retained_head']} rows]" if r.get("retained_head") else ""
        print(f"  + {r['series_id']}: {r['rows']} rows, as_of {r['as_of']}{kept}{warn}")
    for r in skipped:
        print(f"  - {r['series_id']}: SKIP ({r.get('skipped')})")
    # ISM is the licensed manual holdout: its slot (ism_manual.json) is gitignored, so
    # it is absent in CI -> those 2 series skip there EVERY run. Flag that explicitly so
    # a green CI's two skips don't read as a failure. The write path skips a series with
    # no records (it never zeroes one), so the existing ISM canonical is preserved.
    ism_ids = set(cfg.get("manual", {}).get("series", {}))
    ism_skipped = [r for r in skipped if r["series_id"] in ism_ids]
    if ism_skipped:
        ids = ", ".join(r["series_id"] for r in ism_skipped)
        print(f"  [i] {len(ism_skipped)} manual ISM slot(s) skipped ({ids}) -- EXPECTED without "
              f"the licensed ism_manual.json (e.g. in CI); existing ISM canonical is PRESERVED, "
              f"not zeroed. Refresh ISM locally when the monthly Bloomberg print is entered.")
    warned = [r for r in wrote if r.get("warnings")]
    if warned:
        print(f"  ! {len(warned)} series written WITH edge/gap warnings (see [WARN] above): "
              f"a live source gap shrank them vs the established base; fill policy = Gate-4 decision")

    missing = sorted(set(exp) - {r["series_id"] for r in pushed})
    if missing:
        print(f"  ! MISSING from raw (not even attempted): {missing}")
    loud = loud_failures(raw, cfg)
    for why in loud:
        print(f"::error::ИЛЮ3 В5 {why}")
    return LOUD_RC if loud else 0


LOUD_RC = 3   # ИЛЮ3 В5: записът е минал, но глава, мост или серия са паднали; vrm.yml червенее в края


def loud_failures(raw: dict, cfg: dict | None = None) -> list:
    """ИЛЮ3 В5 (22.11.2026): отхвърлена глава от Министерството и застоял, празен или
    подменен ценови архив за mkt_vix / mkt_move. Серията се пропуска или остава от FRED,
    но ходът не бива да е зелен.

    ПРОЦЕСМ3 (01.12.2026): същото за всяка серия, чието теглене е върнало грешка
    (ok False или __error__), например обикновена серия от FRED или yfinance. Успешните
    серии вече са записани; ходът само червенее в края. Изключение са ръчните ISM слотове
    (cfg["manual"]["series"]): по замисъл липсват в CI на всеки ход (вж. [i] реда в main)."""
    import importlib
    out = []
    ff = sys.modules.get(f"{__package__}.fetch_fred")
    if ff is not None:
        out += list(getattr(ff, "LOUD", []))
    fb = importlib.import_module(f"{__package__}.fetch_bridge")
    for sid in fb.ARCHIVE_MAP:
        blk = raw.get(sid)
        if isinstance(blk, dict) and blk.get("ok") is False:
            out.append(f"{sid}: {blk.get('error')}")
    expected_absent = set((cfg or {}).get("manual", {}).get("series", {}))
    for sid, blk in raw.items():
        if sid in fb.ARCHIVE_MAP or sid in expected_absent or not isinstance(blk, dict):
            continue
        if "__error__" in blk:
            out.append(f"{sid}: fetch failed ({blk['__error__']})")
        elif blk.get("ok") is False:
            out.append(f"{sid}: fetch failed ({blk.get('error')})")
    return out


if __name__ == "__main__":
    raise SystemExit(main())
