# -*- coding: utf-8 -*-
"""P5 daily gate -- proves the ROUTINE daily increment (run --daily window + the daily
verify mode) against a TEMPORARY archive root. NO network: crafted daily-window fetch
blocks drive the SAME push->archive.append path the live citizen uses.

The 9 verify gates (mapping to the P5 mandate):
  d1 one-new-row   -- two consecutive daily runs append EXACTLY one new row/symbol; the
                      prior window bars are idempotent (a re-run appends nothing)
  d2 freeze        -- the prior provisional tip FINALIZES on the next run (revise-in-window
                      AND freeze-when-window-moved-past); exactly one provisional, at the tip;
                      + (d2e-g) a frame TRUNCATED behind the tip (the 2026-07-01 px_crwd_daily
                      failure) lands its mid-history "provisional" as a FINALIZED restatement
  d3 no-silent     -- a finalized bar NEVER silently overwrites: a value change is a bitemporal
                      restate (new recorded_on, prior line retained); a same-vintage change is
                      REFUSED (the stale value is dropped, the stored line untouched)
  d4 cascade-bound -- a value_tr (dividend) shift restates ONLY the in-window bars; history
                      OUTSIDE the window keeps its value_tr (the short window bounds the cascade)
  d5 year-blob     -- a current-year append re-writes ONLY the current-year file; prior-year
                      files stay byte-identical (the git year-partition invariant, file-level)
  d6 cardinal      -- real data-core root REFUSED; DATACORE_ROOT unset REFUSED; ALLOW_REAL=1
                      REFUSED; the daily workflow never SETS ALLOW_REAL (vrm.yml step not copied)
  d7 workflow      -- price-daily.yml is workflow_dispatch + scheduled, has NO two-key confirm
                      (routine, not the backfill), runs `run --daily` + `verify --daily`, pushes
                      origin + bus-factor backup
  d8 daily-verify  -- verify(--daily) PASSES a legitimate bitemporal restatement + frozen tip,
                      and HARD-FAILS a duplicate vintage / a mid-history provisional bar;
                      + (d8g/h) v2a allows ONLY the documented quarantined series dead
                      (_QUARANTINE_DEAD_OK, P8b HON / P8c ROG.SW) -- fail-closed otherwise

(d9 -- "P1 archive.py byte-intact + citizen touched only per the agreed (a) extension" -- is a
git-level check done at build end, not a unit test.)

Run:
  PYTHONPATH=<data-core>;<collectors> python collectors/price/tests/test_daily.py
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import date, timedelta
from pathlib import Path

import yaml

from datacore import archive
from collectors.price import to_datacore, register_catalog, verify_backfill

PRICE_DIR = Path(register_catalog.__file__).resolve().parent
CFG = yaml.safe_load((PRICE_DIR / "config.yaml").read_text(encoding="utf-8"))

R0, R1, R2, R3 = "2026-06-25", "2026-06-26", "2026-06-27", "2026-06-28"


class Gate:
    def __init__(self):
        self.total = 0
        self.fails: list[str] = []
        self.warns: list[str] = []

    def check(self, name, cond, detail="", hard=True):
        self.total += 1
        tag = "[PASS]" if cond else ("[FAIL]" if hard else "[WARN]")
        print(f"  {tag} {name}" + (f" -- {detail}" if detail else ""))
        if not cond and hard:
            self.fails.append(name)
        elif not cond:
            self.warns.append(name)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _seed_temp_root() -> Path:
    """A temp archive root with the px_* universe registered (mirrors test_backfill)."""
    tmp = Path(tempfile.mkdtemp(prefix="px_p5_"))
    (tmp / "catalog").mkdir(parents=True)
    (tmp / "catalog" / "catalog.json").write_text(
        json.dumps({"catalog_schema_version": 1,
                    "series": {"px_probe_daily": {"description": "seed probe",
                                                  "source": "synthetic-probe",
                                                  "schema_version": 1}}},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    register_catalog.register(CFG, tmp)
    return tmp


def _bar(as_of, value, *, value_tr=None, split_factor=1.0, provisional=False, source="test"):
    r = {"as_of": as_of, "value": value, "open": value, "high": value, "low": value,
         "close": value, "value_tr": value if value_tr is None else value_tr,
         "volume": 1000, "split_factor": split_factor, "dividend": 0.0, "source": source}
    if provisional:
        r["provisional"] = True
    return r


def _run(tmp, cat, blocks, rec):
    """One daily run: push {sid: [bars]} through the citizen path; -> {sid: result_dict}."""
    raw = {sid: {"ok": True, "records": bars} for sid, bars in blocks.items()}
    res = to_datacore.push(raw, root=str(tmp), catalog=cat, recorded_on=rec)
    return {r["series_id"]: r for r in res}


def _seq(start_iso, n):
    d0 = date.fromisoformat(start_iso)
    return [(d0 + timedelta(days=i)).isoformat() for i in range(n)]


def _write_raw(tmp, sid, recs):
    """Write jsonl lines DIRECTLY (bypassing append) to stage an edge/corrupt archive for d8."""
    d = tmp / "archive" / sid
    d.mkdir(parents=True, exist_ok=True)
    byyear: dict[str, list] = {}
    for r in recs:
        byyear.setdefault(r["as_of"][:4], []).append(r)
    for yr, rs in byyear.items():
        (d / f"{yr}.jsonl").write_text(
            "".join(json.dumps(r, sort_keys=True) + "\n" for r in rs), encoding="utf-8")


def _find_daily_workflow():
    """price-daily.yml lives in the SEPARATE price-archive repo. Best-effort locate it for a
    local build (hard lint); absent in the collectors-only CI checkout (soft skip)."""
    for c in (PRICE_DIR.parents[3] / "price-archive" / ".github" / "workflows" / "price-daily.yml",
              Path("C:/Projects/price-archive/.github/workflows/price-daily.yml")):
        if c.exists():
            return c
    return None


# --------------------------------------------------------------------------- #
# Gates
# --------------------------------------------------------------------------- #
def offline(g: Gate) -> None:
    SID = "px_spy_daily"

    # d1 + d2: consecutive daily runs, one new row each, prior tip finalizes -------------
    tmp = _seed_temp_root()
    cat = to_datacore.load_catalog(tmp)
    # window0 establishes [D20 final, D22 final, D23 provisional-tip]
    _run(tmp, cat, {SID: [_bar("2026-06-20", 100), _bar("2026-06-22", 101),
                          _bar("2026-06-23", 102, provisional=True)]}, R0)
    # Run A: window slides one day -> D24 new tip; D23 finalizes
    a = _run(tmp, cat, {SID: [_bar("2026-06-22", 101), _bar("2026-06-23", 102),
                              _bar("2026-06-24", 103, provisional=True)]}, R1)[SID]
    # Run B: window slides again -> D25 new tip; D24 finalizes
    b = _run(tmp, cat, {SID: [_bar("2026-06-23", 102), _bar("2026-06-24", 103),
                              _bar("2026-06-25", 104, provisional=True)]}, R2)[SID]
    g.check("d1a Run A appends EXACTLY one new bar", a.get("appended") == 1,
            f"appended={a.get('appended')} revised={a.get('revised')} skipped={a.get('skipped')}")
    g.check("d1b Run B appends EXACTLY one new bar", b.get("appended") == 1,
            f"appended={b.get('appended')}")
    # re-run of Run B's window. ПОТВ (03.12.2026): recorded on R2, a day AFTER the tip's as_of,
    # the unchanged re-download CONFIRMS the tip (flag flip, no new line); nothing appends.
    # A third identical run is then a pure idempotent no-op (all skipped, no file touched).
    win = [_bar("2026-06-23", 102), _bar("2026-06-24", 103), _bar("2026-06-25", 104, provisional=True)]
    b2 = _run(tmp, cat, {SID: list(win)}, R2)[SID]
    b3 = _run(tmp, cat, {SID: list(win)}, R2)[SID]
    g.check("d1c re-running the same window appends nothing: the agreeing re-download confirms "
            "the tip (POTV), the next re-run is idempotent (all skipped, no file touched)",
            b2.get("appended") == 0 and b2.get("confirmed") == 1 and b2.get("skipped") == 2
            and b3.get("appended") == 0 and b3.get("skipped") == 3 and b3.get("files_touched") == [],
            f"b2 appended={b2.get('appended')} confirmed={b2.get('confirmed')} "
            f"skipped={b2.get('skipped')}; b3 skipped={b3.get('skipped')} "
            f"files={b3.get('files_touched')}")

    view = archive.read(SID, root=str(tmp))
    provs = [r["as_of"] for r in view if r.get("provisional")]
    g.check("d2a no provisional bar left: prior tips finalized, the tip confirmed (POTV)",
            provs == [] and view[-1]["as_of"] == "2026-06-25",
            f"provs={provs} tip={view[-1]['as_of']}")
    d24 = next(r for r in view if r["as_of"] == "2026-06-24")
    g.check("d2b the prior provisional tip finalized (revise path, window re-included it)",
            d24.get("provisional") is False, f"D24.provisional={d24.get('provisional')}")
    shutil.rmtree(tmp, ignore_errors=True)

    # d2c: the FREEZE path -- a window that JUMPED PAST the prior tip (a missed run) freezes it
    tmp = _seed_temp_root()
    cat = to_datacore.load_catalog(tmp)
    _run(tmp, cat, {SID: [_bar("2026-06-10", 90), _bar("2026-06-11", 91, provisional=True)]}, R0)
    f = _run(tmp, cat, {SID: [_bar("2026-06-15", 95), _bar("2026-06-16", 96, provisional=True)]}, R1)[SID]
    g.check("d2c freeze path: window past the prior tip finalizes it (frozen>=1)",
            f.get("frozen") == 1, f"frozen={f.get('frozen')} appended={f.get('appended')}")
    v = archive.read(SID, root=str(tmp))
    d11 = next(r for r in v if r["as_of"] == "2026-06-11")
    g.check("d2d frozen bar is now finalized, exactly one provisional (the new tip)",
            d11.get("provisional") is False
            and [r["as_of"] for r in v if r.get("provisional")] == ["2026-06-16"])
    shutil.rmtree(tmp, ignore_errors=True)

    # d2e-d2g: a TRUNCATED upstream frame (P5 daily 2026-07-01, px_crwd_daily) -- the frame
    # ends BEHIND the archive tip (stale vendor window, or recent rows dropped for a NaN
    # close), so the fetcher's provisional mark sits on a MID-HISTORY bar with a nudged
    # value. P1 strips the flag on the way in: the bar lands as a FINALIZED bitemporal
    # restatement, the unchanged tip stays the ONLY provisional, and v4c' stays green.
    tmp = _seed_temp_root()
    cat = to_datacore.load_catalog(tmp)
    _run(tmp, cat, {SID: [_bar("2026-06-24", 100), _bar("2026-06-25", 101),
                          _bar("2026-06-26", 102),
                          _bar("2026-06-29", 103, provisional=True)]}, R0)
    t = _run(tmp, cat, {SID: [_bar("2026-06-25", 101),
                              _bar("2026-06-26", 102.5, provisional=True)]}, R1)[SID]
    v = archive.read(SID, root=str(tmp))
    provs = [r["as_of"] for r in v if r.get("provisional")]
    d26 = next(r for r in v if r["as_of"] == "2026-06-26")
    g.check("d2e truncated frame: mid-history provisional STRIPPED -> finalized restate",
            t.get("restated") == 1 and d26["value"] == 102.5
            and d26.get("provisional") is False,
            f"restated={t.get('restated')} d26.provisional={d26.get('provisional')}")
    g.check("d2f exactly one provisional survives -- the unchanged tip",
            provs == ["2026-06-29"] and v[-1]["as_of"] == "2026-06-29", f"provs={provs}")
    gt = Gate()
    verify_backfill.verify(tmp, CFG, gt, daily=True)
    g.check("d2g verify(--daily) v4c' GREEN after a truncated-frame day",
            not any(f.startswith("v4c'") for f in gt.fails),
            f"v4_fails={[f for f in gt.fails if f.startswith('v4')]}")
    shutil.rmtree(tmp, ignore_errors=True)

    # d3: no silent overwrite -- value change = bitemporal restate; same-vintage = refused ----
    tmp = _seed_temp_root()
    cat = to_datacore.load_catalog(tmp)
    _run(tmp, cat, {SID: [_bar("2026-06-22", 100), _bar("2026-06-23", 101, provisional=True)]}, R0)
    _run(tmp, cat, {SID: [_bar("2026-06-23", 101), _bar("2026-06-24", 102, provisional=True)]}, R1)
    # restate a FINALIZED bar (a split / vendor correction) with an ADVANCING vintage
    r = _run(tmp, cat, {SID: [_bar("2026-06-22", 999)]}, R2)[SID]
    raw_22 = [ln for ln in (tmp / "archive" / SID).glob("*.jsonl")
              for ln in ln.read_text(encoding="utf-8").splitlines()]
    n_22 = sum(1 for ln in raw_22 if json.loads(ln)["as_of"] == "2026-06-22")
    cur = next(x for x in archive.read(SID, root=str(tmp)) if x["as_of"] == "2026-06-22")
    old = next(x for x in archive.read(SID, root=str(tmp), as_of_vintage=R0)
               if x["as_of"] == "2026-06-22")
    g.check("d3a a changed finalized value is a bitemporal restate (restated=1)",
            r.get("restated") == 1, f"restated={r.get('restated')}")
    g.check("d3b both vintages retained on disk (2 lines for the as_of)", n_22 == 2, f"lines={n_22}")
    g.check("d3c current view shows the new value; point-in-time shows the old (retained)",
            cur["value"] == 999 and old["value"] == 100, f"cur={cur['value']} old={old['value']}")
    # a SAME-vintage change must be REFUSED (no silent overwrite of the latest line)
    ref = _run(tmp, cat, {SID: [_bar("2026-06-22", 555)]}, R2)[SID]
    cur2 = next(x for x in archive.read(SID, root=str(tmp)) if x["as_of"] == "2026-06-22")
    g.check("d3d a same-vintage change is REFUSED (per-series skip, not a silent overwrite)",
            ref.get("ok") is False and "ArchiveError" in str(ref.get("skip_reason")),
            f"reason={ref.get('skip_reason')}")
    g.check("d3e the stored value is unchanged after the refused same-vintage write",
            cur2["value"] == 999, f"value={cur2['value']}")
    shutil.rmtree(tmp, ignore_errors=True)

    # d4: value_tr (dividend) cascade is BOUNDED to the window ---------------------------
    tmp = _seed_temp_root()
    cat = to_datacore.load_catalog(tmp)
    days = _seq("2025-03-03", 30)                       # B0..B29 (B29 provisional tip)
    seed = [_bar(d, 100.0 + i, value_tr=100.0 + i,
                 provisional=(i == 29)) for i, d in enumerate(days)]
    _run(tmp, cat, {SID: seed}, R0)
    # an ex-dividend re-pull: ONLY the last 4 days re-fetched, their value_tr shifted ~0.1%;
    # value/close UNCHANGED so the restatement is driven purely by value_tr (the dividend axis).
    win = days[26:30] + ["2025-04-02"]                  # B26..B29 + a new bar B30
    block = []
    for j, d in enumerate(win):
        if d == "2025-04-02":
            block.append(_bar(d, 130.0, value_tr=130.0, provisional=True))
        else:
            i = 26 + j
            block.append(_bar(d, 100.0 + i, value_tr=round((100.0 + i) * 0.999, 6)))
    rr = _run(tmp, cat, {SID: block}, R1)[SID]
    g.check("d4a value_tr shift restates ONLY the in-window finalized bars (restated=3, not 29)",
            rr.get("restated") == 3, f"restated={rr.get('restated')} (history=29)")
    view = archive.read(SID, root=str(tmp))
    untouched_ok = all(
        next(x for x in view if x["as_of"] == days[i])["value_tr"] == 100.0 + i
        for i in range(26))                              # B0..B25 outside the window
    g.check("d4b history OUTSIDE the window keeps its original value_tr (cascade bounded)",
            untouched_ok)
    shutil.rmtree(tmp, ignore_errors=True)

    # d5: a current-year append re-writes ONLY the current-year file ---------------------
    tmp = _seed_temp_root()
    cat = to_datacore.load_catalog(tmp)
    _run(tmp, cat, {SID: [_bar("2024-12-30", 100), _bar("2024-12-31", 101),
                          _bar("2025-01-02", 102, provisional=True)]}, R0)
    y2024 = tmp / "archive" / SID / "2024.jsonl"
    before = y2024.read_bytes()
    res5 = _run(tmp, cat, {SID: [_bar("2025-01-02", 102),
                                 _bar("2025-01-03", 103, provisional=True)]}, R1)[SID]
    touched = res5.get("files_touched") or []
    g.check("d5a a 2025 append touches ONLY 2025.jsonl (not the prior-year file)",
            "2025.jsonl" in touched and "2024.jsonl" not in touched, f"touched={touched}")
    g.check("d5b the prior-year file is byte-identical after the current-year append",
            y2024.read_bytes() == before)
    shutil.rmtree(tmp, ignore_errors=True)

    # d6: cardinal-rule refusals --------------------------------------------------------
    tmp = _seed_temp_root()
    cat = to_datacore.load_catalog(tmp)
    real = Path(archive.__file__).resolve().parent.parent      # the real data-core repo
    refused_real = False
    try:
        to_datacore.push({SID: {"ok": True, "records": [_bar("2026-06-25", 1.0)]}},
                         root=str(real), catalog={"series": {SID: {}}}, recorded_on=R0)
    except SystemExit:
        refused_real = True
    g.check("d6a a daily write aimed at the real data-core base -> REFUSED (uncaught SystemExit)",
            refused_real)

    saved = os.environ.pop("DATACORE_ROOT", None)
    refused_unset = False
    try:
        to_datacore.push({SID: {"ok": True, "records": [_bar("2026-06-25", 1.0)]}},
                         catalog={"series": {SID: {}}}, recorded_on=R0)  # root=None, env unset
    except SystemExit:
        refused_unset = True
    finally:
        if saved is not None:
            os.environ["DATACORE_ROOT"] = saved
    g.check("d6b DATACORE_ROOT unset -> REFUSED (would default to the real base)", refused_unset)

    os.environ["DATACORE_ALLOW_REAL"] = "1"
    refused_allow = False
    try:
        to_datacore.push({SID: {"ok": True, "records": [_bar("2026-06-25", 1.0)]}},
                         root=str(tmp), catalog=cat, recorded_on=R0)
    except SystemExit:
        refused_allow = True
    finally:
        os.environ.pop("DATACORE_ALLOW_REAL", None)
    g.check("d6c push REFUSES DATACORE_ALLOW_REAL=1 (price never needs the real-base override)",
            refused_allow)
    shutil.rmtree(tmp, ignore_errors=True)

    # d6d/d7: the daily workflow lint (hard if co-located, soft skip in collectors-only CI) --
    wf = _find_daily_workflow()
    if wf is None:
        g.check("d7 price-daily.yml lint (price-archive not co-located -> skipped here)",
                True, "run from a full local checkout to lint the workflow", hard=False)
    else:
        text = wf.read_text(encoding="utf-8")
        def _sets_allow_real(t):
            # an ASSIGNMENT of ALLOW_REAL (env: KEY: 1 or KEY=1); a "do NOT set" comment is fine
            import re
            return bool(re.search(r"DATACORE_ALLOW_REAL\s*[:=]\s*[\"']?1", t))
        allow_ok = not _sets_allow_real(text)
        g.check("d6d the daily workflow never SETS DATACORE_ALLOW_REAL=1 (vrm.yml step not copied)",
                allow_ok, "" if allow_ok else "found a DATACORE_ALLOW_REAL=1 assignment in the workflow")
        g.check("d7a workflow is workflow_dispatch + scheduled (routine daily cadence)",
                "workflow_dispatch" in text and "schedule" in text and "cron" in text)
        g.check("d7b NO two-key confirm input (routine daily, not the one-time backfill)",
                "BACKFILL-REAL" not in text and "confirm:" not in text)
        verify_line_daily = any("verify_backfill" in ln and "--daily" in ln
                                for ln in text.splitlines())
        g.check("d7c runs the SHORT-window citizen (run --daily) AND the daily verify gate (verify --daily)",
                "run --daily" in text and verify_line_daily,
                "" if ("run --daily" in text and verify_line_daily)
                else "run --daily present=%s; verify line carries --daily=%s"
                     % ("run --daily" in text, verify_line_daily))
        g.check("d7d commits the current-year blob and mirrors to the bus-factor backup",
                "git add archive/" in text and "backup" in text)

    # d8: the daily verify mode -- passes a legit restatement, fails corruption -----------
    # legit: a finalized history + one bitemporal restatement (advancing vintage) + frozen tip.
    good = _seed_temp_root()
    catg = to_datacore.load_catalog(good)
    _run(good, catg, {SID: [_bar("1993-01-29", 43.0), _bar("2024-06-10", 540.0),
                            _bar("2024-06-11", 541.0, provisional=True)]}, R0)
    _run(good, catg, {SID: [_bar("2024-06-11", 541.0),
                            _bar("2024-06-12", 542.0, provisional=True)]}, R1)   # freeze 06-11
    _run(good, catg, {SID: [_bar("2024-06-10", 545.0)]}, R2)                     # restate 06-10
    gg = Gate()
    verify_backfill.verify(good, CFG, gg, daily=True)
    daily_fails = [f for f in gg.fails if f.startswith("v4")]
    g.check("d8a verify(--daily) PASSES a legitimate bitemporal restatement + frozen tip",
            daily_fails == [], f"unexpected v4 fails={daily_fails}")
    # the SAME archive under the SEED gate (no --daily) MUST fail v4 (proves the modes differ)
    gs = Gate()
    verify_backfill.verify(good, CFG, gs, daily=False)
    g.check("d8b the seed gate (no --daily) HARD-FAILS the same restated archive (modes differ)",
            any(f.startswith("v4") for f in gs.fails), f"seed fails={[f for f in gs.fails if f[:2]=='v4']}")
    shutil.rmtree(good, ignore_errors=True)

    # corruption 1: a DUPLICATE vintage (two lines, same recorded_on) -> v4a' HARD-FAIL
    bad = _seed_temp_root()
    _write_raw(bad, SID, [
        {**_bar("2024-06-10", 540.0), "series_id": SID, "schema_version": 1, "recorded_on": R0},
        {**_bar("2024-06-10", 545.0), "series_id": SID, "schema_version": 1, "recorded_on": R0},
        {**_bar("2024-06-11", 541.0, provisional=True), "series_id": SID,
         "schema_version": 1, "recorded_on": R0},
    ])
    gb = Gate()
    verify_backfill.verify(bad, CFG, gb, daily=True)
    g.check("d8c verify(--daily) HARD-FAILS a duplicate vintage (unreachable prior = silent overwrite)",
            any(f.startswith("v4a'") for f in gb.fails), f"fails={[f for f in gb.fails if f[:2]=='v4']}")
    shutil.rmtree(bad, ignore_errors=True)

    # corruption 2: a MID-HISTORY provisional bar (the tip never froze) -> v4c' HARD-FAIL
    bad2 = _seed_temp_root()
    _write_raw(bad2, SID, [
        {**_bar("2024-06-10", 540.0, provisional=True), "series_id": SID,
         "schema_version": 1, "recorded_on": R0},
        {**_bar("2024-06-11", 541.0, provisional=True), "series_id": SID,
         "schema_version": 1, "recorded_on": R0},
    ])
    gb2 = Gate()
    verify_backfill.verify(bad2, CFG, gb2, daily=True)
    g.check("d8d verify(--daily) HARD-FAILS a mid-history provisional bar (finalization broke)",
            any(f.startswith("v4c'") for f in gb2.fails), f"fails={[f for f in gb2.fails if f[:2]=='v4']}")
    shutil.rmtree(bad2, ignore_errors=True)

    # d8e: a COMPLETE (all-132) archive in daily mode -- the coverage + recency + daily-restatement
    # gates are GREEN (the "green direction" at the unit layer). The depth gates (v1b/v2b) legitimately
    # fail on a SHALLOW synthetic; full-depth green is proven LIVE by the real-archive --daily run.
    allsids = list(CFG["price"])
    comp = _seed_temp_root()
    catc = to_datacore.load_catalog(comp)
    _run(comp, catc, {sid: [_bar("2025-01-08", 10.0), _bar("2025-01-09", 10.1),
                            _bar("2025-01-10", 10.2, provisional=True)] for sid in allsids}, R0)
    gc = Gate()
    verify_backfill.verify(comp, CFG, gc, daily=True)
    green = [f for f in gc.fails if f[:3] in ("v2a", "v2c") or f.startswith("v4")]
    g.check("d8e complete archive: coverage (v2a) + recency (v2c) + daily restatement (v4') gates GREEN",
            green == [], f"unexpected fails={green}")
    shutil.rmtree(comp, ignore_errors=True)

    # d8f: one symbol stuck >4 sessions behind the universe -> v2c SURFACES it (soft WARN), so a
    # PARTIAL Yahoo throttle is no longer a SILENT green (and it does not block the other commits).
    comp2 = _seed_temp_root()
    catc2 = to_datacore.load_catalog(comp2)
    lagged = allsids[1]
    _run(comp2, catc2,
         {sid: ([_bar("2024-12-31", 9.0), _bar("2025-01-02", 9.1, provisional=True)] if sid == lagged
                else [_bar("2025-01-09", 10.0), _bar("2025-01-10", 10.1, provisional=True)])
          for sid in allsids}, R0)
    gd = Gate()
    verify_backfill.verify(comp2, CFG, gd, daily=True)
    g.check("d8f a symbol lagging the universe by >4d is surfaced by v2c (partial-throttle de-silenced)",
            any(w.startswith("v2c") for w in gd.warns), f"v2c_warns={[w for w in gd.warns if w[:3]=='v2c']}")
    shutil.rmtree(comp2, ignore_errors=True)

    # d8g/d8h: the QUARANTINE allowlist MECHANISM (P8b HON / P8c ROG.SW pattern). An archive
    # complete except a DOCUMENTED quarantined series passes v2a (allowed-dead, listed loudly);
    # any OTHER dead series still HARD-FAILS (fail-closed). Driven by a SYNTHETIC one-entry
    # allowlist so the test is independent of the LIVE _QUARANTINE_DEAD_OK contents -- which is
    # legitimately EMPTY whenever every real quarantine has been lifted (HON re-backfilled +
    # ROG.SW->ROP.SW renamed, both 2026-07-03). One root, two verifies: first with an extra
    # non-quarantined series dead (must FAIL), then healed (must PASS).
    quar = next(s for s in allsids if s != "px_spy_daily")          # synthetic quarantined series
    extra_dead = next(s for s in allsids if s not in (quar, "px_spy_daily"))
    q = {quar}
    saved_q = verify_backfill._QUARANTINE_DEAD_OK
    verify_backfill._QUARANTINE_DEAD_OK = {quar: "synthetic test quarantine (mechanism check)"}
    try:
        comp3 = _seed_temp_root()
        catc3 = to_datacore.load_catalog(comp3)
        _run(comp3, catc3,
             {sid: [_bar("2025-01-09", 10.0), _bar("2025-01-10", 10.1, provisional=True)]
              for sid in allsids if sid not in q and sid != extra_dead}, R0)
        ge = Gate()
        verify_backfill.verify(comp3, CFG, ge, daily=True)
        g.check("d8g a dead NON-quarantined series still HARD-FAILS v2a (fail-closed)",
                any(f.startswith("v2a") for f in ge.fails),
                f"v2a_fails={[f for f in ge.fails if f[:3] == 'v2a']}")
        _run(comp3, catc3, {extra_dead: [_bar("2025-01-09", 10.0),
                                         _bar("2025-01-10", 10.1, provisional=True)]}, R0)
        gf = Gate()
        verify_backfill.verify(comp3, CFG, gf, daily=True)
        g.check("d8h ONLY the (synthetic) quarantined series dead -> v2a GREEN (allowed-dead, loud)",
                not any(f.startswith("v2a") for f in gf.fails),
                f"v2a_fails={[f for f in gf.fails if f[:3] == 'v2a']}")
        shutil.rmtree(comp3, ignore_errors=True)
    finally:
        verify_backfill._QUARANTINE_DEAD_OK = saved_q

    # ---- d10: the FRESHNESS gate (v2c recency + v2d density) -------------------------------
    # Every threshold is exercised AT its edge -- N must stay soft, N+1 must go hard. A guard
    # tested only far from its boundary is a guard nobody has actually tested; and this whole
    # gate exists because the previous one fired correctly for weeks while the run stayed green.
    # Driven through freshness_report() on synthetic views (as_of is all it reads), so the
    # boundaries are exact instead of approximated by seeding archives.
    sids_all = verify_backfill._series_ids(CFG)
    us_sids = [s for s in sids_all if "." not in CFG["price"][s]["symbol"]]
    DAYS = ([f"2026-06-{d:02d}" for d in range(1, 31)]
            + [f"2026-07-{d:02d}" for d in range(1, 11)])      # 40 dates -> calendar = last 30
    victim = us_sids[0]

    def _rep(overrides=None, today="2026-07-10"):
        views = {s: [{"as_of": d} for d in DAYS] for s in sids_all}
        for sid, ds in (overrides or {}).items():
            views[sid] = [{"as_of": d} for d in ds]
        return verify_backfill.freshness_report(CFG, views, sids_all, today=today)

    def _tier(rep, key, sid):
        return next((r["tier"] for r in rep[key] if r["series_id"] == sid), None)

    # d10a baseline: a complete, aligned universe fires nothing at all
    base = _rep()
    g.check("d10a a complete aligned universe: 0 stale, 0 sparse, not hard",
            not base["stale"] and not base["sparse"] and not base["hard"],
            f"stale={len(base['stale'])} sparse={len(base['sparse'])} hard={base['hard']}")

    # d10n (ILU Ch6) the gate NAMES laggards it never fails: a US name 1d behind the pack
    # (SNDK on a split day) and a retired constituent with an old frozen tip (CTRA, EA...).
    ret = next(s for s, m in CFG["price"].items() if m.get("retired"))
    rn = verify_backfill.freshness_report(
        CFG, {s: [{"as_of": d} for d in (DAYS[:-1] if s == victim else DAYS)] for s in sids_all},
        sids_all, today="2026-07-10", retired_tips={ret: "2026-05-07"})
    g.check("d10n a 1d-behind US name and a retired old tip are NAMED, and neither is hard",
            [r["series_id"] for r in rn["behind"]] == [victim]
            and [r["series_id"] for r in rn["retired_stale"]] == [ret] and not rn["hard"],
            f"behind={[r['series_id'] for r in rn['behind']]} retired={rn['retired_stale']}")

    # d10b/c RECENCY at the edge: 10 days behind the pack is the last SOFT day; 11 is hard.
    r10 = _rep({victim: [d for d in DAYS if d <= "2026-06-30"]})   # mode 07-10 -> 10 days
    r11 = _rep({victim: [d for d in DAYS if d <= "2026-06-29"]})   # -> 11 days
    g.check(f"d10b recency AT the line ({verify_backfill._STALE_FAIL_DAYS}d behind): WARN, not hard",
            _tier(r10, "stale", victim) == "warn" and not r10["hard"],
            f"tier={_tier(r10, 'stale', victim)} hard={r10['hard']}")
    g.check(f"d10c recency ONE DAY past the line ({verify_backfill._STALE_FAIL_DAYS + 1}d): HARD",
            _tier(r11, "stale", victim) == "fail" and r11["hard"],
            f"tier={_tier(r11, 'stale', victim)} hard={r11['hard']}")

    # d10d/e DENSITY at the edge -- the BK/SATS shape: tip still fresh, interior sessions gone.
    # 4 missing is the worst legitimate gap ever measured (px_vend_ol 2025-10-28..31) -> soft.
    gap4 = [d for d in DAYS if d not in {"2026-06-20", "2026-06-21", "2026-06-22", "2026-06-23"}]
    gap5 = [d for d in gap4 if d != "2026-06-24"]
    r4, r5 = _rep({victim: gap4}), _rep({victim: gap5})
    g.check(f"d10d density AT the line ({verify_backfill._SPARSE_FAIL_MAX} interior sessions "
            f"missing, tip fresh): WARN, not hard",
            _tier(r4, "sparse", victim) == "warn" and not r4["hard"] and not r4["stale"],
            f"tier={_tier(r4, 'sparse', victim)} hard={r4['hard']} stale={len(r4['stale'])}")
    g.check(f"d10e density ONE SESSION past the line ({verify_backfill._SPARSE_FAIL_MAX + 1}): HARD "
            f"-- caught while the tip is still current (what v2c cannot see)",
            _tier(r5, "sparse", victim) == "fail" and r5["hard"] and not r5["stale"],
            f"tier={_tier(r5, 'sparse', victim)} hard={r5['hard']} stale={len(r5['stale'])}")

    # d10f the false-positive that would kill trust: a venue holiday moves the WHOLE group.
    holiday = _rep({s: [d for d in DAYS if d <= "2026-06-20"] for s in sids_all})
    g.check("d10f a whole-universe shift (holiday/full block) fires NOTHING (mode-relative)",
            not holiday["stale"] and not holiday["sparse"] and not holiday["hard"],
            f"stale={len(holiday['stale'])} sparse={len(holiday['sparse'])}")

    # d10g a RETIRED constituent is out of scope entirely -- a permanently frozen CTRA must never
    # come back as a daily alarm (the gotcha that made `retired` the mechanism, not close_epoch).
    g.check("d10g retired constituents are outside the freshness scope (CTRA cannot re-alarm)",
            "px_ctra_daily" not in sids_all and CFG["price"]["px_ctra_daily"].get("retired"),
            f"in_scope={'px_ctra_daily' in sids_all}")

    # d10h/i the exemption ROTS: live review_by demotes a hard failure; an expired one IS one.
    saved_ex = verify_backfill._FRESHNESS_EXEMPT
    try:
        verify_backfill._FRESHNESS_EXEMPT = {victim: ("synthetic test exemption", "2026-08-01")}
        live_ex = _rep({victim: [d for d in DAYS if d <= "2026-06-29"]}, today="2026-07-10")
        g.check("d10h an UNEXPIRED exemption demotes the hard failure (green, but listed loudly)",
                _tier(live_ex, "stale", victim) == "exempt" and not live_ex["hard"]
                and [e["series_id"] for e in live_ex["exempt"]] == [victim],
                f"tier={_tier(live_ex, 'stale', victim)} hard={live_ex['hard']}")
        dead_ex = _rep(today="2026-08-02")        # everything healthy, only the excuse is stale
        g.check("d10i an EXPIRED exemption HARD-FAILS on its own, with nothing else wrong",
                dead_ex["hard"] and [e["series_id"] for e in dead_ex["expired_exempt"]] == [victim]
                and not dead_ex["stale"] and not dead_ex["sparse"],
                f"hard={dead_ex['hard']} expired={dead_ex['expired_exempt']}")
    finally:
        verify_backfill._FRESHNESS_EXEMPT = saved_ex

    # d10m a FOREIGN INDEX is judged on its own venue's calendar, not the US one (ЧУЖ1). A
    # 5-session Tokyo closure (Golden-Week shape) that the whole .T group shares fires nothing
    # for ^N225; on the bare-symbol US rule the same views would be a HARD density failure.
    t_week = {"2026-06-22", "2026-06-23", "2026-06-24", "2026-06-25", "2026-06-26"}
    tokyo = [s for s in sids_all if verify_backfill._exch_group(CFG["price"][s]["symbol"]) == "T"]
    jp = _rep({s: [d for d in DAYS if d not in t_week] for s in tokyo})
    g.check("d10m ^N225 maps to the Tokyo group; a shared Tokyo holiday week fires nothing for it "
            "(bare ^ symbols other than the foreign indices stay US)",
            "px_n225_daily" in tokyo and _tier(jp, "sparse", "px_n225_daily") is None
            and not jp["hard"] and verify_backfill._exch_group("^VIX9D") == "US",
            f"in_tokyo={'px_n225_daily' in tokyo} tier={_tier(jp, 'sparse', 'px_n225_daily')} "
            f"hard={jp['hard']}")
    saved_iv = verify_backfill._INDEX_VENUE
    try:
        verify_backfill._INDEX_VENUE = {}           # the pre-ЧУЖ1 rule: ^N225 lands in US
        us_rule = _rep({s: [d for d in DAYS if d not in t_week] for s in tokyo})
    finally:
        verify_backfill._INDEX_VENUE = saved_iv
    g.check("d10m' control: on the bare-symbol US rule the same Tokyo week HARD-fails ^N225",
            _tier(us_rule, "sparse", "px_n225_daily") == "fail" and us_rule["hard"],
            f"tier={_tier(us_rule, 'sparse', 'px_n225_daily')} hard={us_rule['hard']}")

    # d10j the verdict survives the round-trip to disk and becomes an EXIT CODE
    tmpd = Path(tempfile.mkdtemp(prefix="fresh_"))
    try:
        clean_p, hard_p = tmpd / "clean.json", tmpd / "hard.json"
        clean_p.write_text(json.dumps(base), encoding="utf-8")
        hard_p.write_text(json.dumps(r11), encoding="utf-8")
        g.check("d10j --assert-freshness: clean report -> 0, hard report -> 1, missing -> 0",
                verify_backfill.assert_freshness(clean_p) == 0
                and verify_backfill.assert_freshness(hard_p) == 1
                and verify_backfill.assert_freshness(tmpd / "nope.json") == 0)
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)

    # d10k a WARN is no longer counted as a PASS (the headline that hid BK/SATS for two weeks)
    gw = verify_backfill.Gate()
    gw.check("synthetic soft check", False, hard=False)
    g.check("d10k Gate counts a fired WARN separately from PASS (honest tally)",
            gw.warns == ["synthetic soft check"] and gw.fails == [] and gw.total == 1,
            f"warns={gw.warns} fails={gw.fails}")

    # d10l the WORKFLOW wiring -- the gate must be UNABLE to withhold the commit
    if wf is not None:
        text = wf.read_text(encoding="utf-8")
        i_commit = text.find("Commit current-year partition")
        i_fresh = text.find("--assert-freshness")
        g.check("d10l1 the verify step writes the deferred verdict (--freshness-report)",
                "--freshness-report" in text)
        g.check("d10l2 the freshness gate runs AFTER the commit step (good bars land first)",
                i_commit != -1 and i_fresh != -1 and i_fresh > i_commit,
                f"commit@{i_commit} freshness@{i_fresh}")
        g.check("d10l3 the freshness gate still reports when an earlier step failed (if: always)",
                "if: always()" in text[i_commit:] if i_commit != -1 else False)
    else:
        g.check("d10l workflow freshness wiring (price-archive not co-located -> skipped)",
                True, "run from a full local checkout to lint the workflow", hard=False)


def main() -> int:
    g = Gate()
    print("P5 daily gate (offline, temp root)")
    offline(g)
    print("\nP5 daily gate: %d/%d PASS" % (g.total - len(g.fails), g.total))
    if g.fails:
        print("FAILED: " + ", ".join(g.fails))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
