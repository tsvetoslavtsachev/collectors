"""ПРОЛЕТР8: съботният запис на петрола (процедура по т. 11 на листа ZA-UREDITE).

Стопанин: съботният ритуал (раздел А, стъпка А18).
Ден и час: събота 07:00 местно, задача \\oil-sabota (oil_sabota.cmd), преди часовника на
светлините в 08:00, който дърпа data-core.
Команда: python -m collectors.oil.sabota            (пуска oil.yml и проверява)
         python -m collectors.oil.sabota --check    (само проверява, без пускане)
Гейт: последната точка на oil_brent_close и oil_wti_close в origin/main на data-core е
петъкът, а комитът, който я е записал, е след края на петъка (UTC). Последният бар е взет
от договора (raw.prices.settle в docs/state.json на collectors); ако не е, се казва.

Защо в събота: на 20.11.2026 петъчният ход на GitHub тръгна в 22:31 UTC, след борсите, и пак
записа 89,87 вместо 92,57 (котировката на втория договор в деня на записа). Кронът на GitHub
закъснява с 6 до 8 часа, затова главният ход се пуска оттук, а кронът в събота е резерва.
"""
from __future__ import annotations
import datetime as dt
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = "tsvetoslavtsachev/collectors"
WORKFLOW = "oil.yml"
DATACORE = Path(r"C:\Projects\data-core")
COLLECTORS = Path(__file__).resolve().parent.parent.parent
SERIES = ("oil_brent_close", "oil_wti_close")
LOG = Path(__file__).resolve().parent / "out" / "sabota_log.jsonl"
WAIT_RUN_S = 600      # колко чакаме ходът да се появи
WATCH_TIMEOUT_S = 1800


def last_friday(today: dt.date) -> dt.date:
    """Последният завършен петък: в събота е вчера; в петък е предният петък."""
    back = (today.weekday() - 4) % 7
    if back == 0:
        back = 7
    return today - dt.timedelta(days=back)


def friday_end_utc(friday: dt.date) -> dt.datetime:
    """Краят на петъка в UTC: записът трябва да е след него."""
    return dt.datetime.combine(friday + dt.timedelta(days=1), dt.time(0, 0),
                               tzinfo=dt.timezone.utc)


def check_write(series_id: str, last_as_of: str, commit_utc: dt.datetime,
                friday: dt.date) -> list[str]:
    """Проблемите на един запис; празен списък значи гейтът е зелен."""
    problems = []
    if last_as_of != friday.isoformat():
        problems.append(f"{series_id}: последната точка е {last_as_of}, а петъкът е {friday}")
    if commit_utc < friday_end_utc(friday):
        problems.append(f"{series_id}: записано в {commit_utc:%Y-%m-%d %H:%M} UTC, "
                        f"преди края на петъка {friday}")
    return problems


def check_settle(settle: dict | None) -> list[str]:
    """Бележки (не провал): последният бар не е от договор."""
    notes = []
    for leg in ("brent", "wti"):
        info = (settle or {}).get(leg) or {}
        if not info.get("contract"):
            notes.append(f"{leg}: последният бар не е от договор "
                         f"({info.get('reason', 'няма данни')}); точката е междинна до сряда")
        elif info.get("roll_ambiguous"):
            notes.append(f"{leg}: смяна на договора; записано {info.get('settled')} "
                         f"({info.get('contract')}), живата котировка {info.get('alt_value')} "
                         f"({info.get('alt_contract')}); сряда казва коя е останала")
    return notes


def _run(*args: str, cwd: Path | None = None, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(list(args), cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", timeout=timeout)


def dispatch_and_watch() -> tuple[bool, str]:
    t0 = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=30)
    r = _run("gh", "workflow", "run", WORKFLOW, "-R", REPO, "--ref", "main")
    if r.returncode != 0:
        return False, f"gh workflow run: {r.stderr.strip()[:300]}"
    run_id = None
    deadline = time.time() + WAIT_RUN_S
    while time.time() < deadline and run_id is None:
        time.sleep(15)
        r = _run("gh", "run", "list", "--workflow", WORKFLOW, "-R", REPO,
                 "-e", "workflow_dispatch", "-L", "5", "--json", "databaseId,createdAt")
        if r.returncode == 0:
            for row in json.loads(r.stdout or "[]"):
                created = dt.datetime.fromisoformat(row["createdAt"].replace("Z", "+00:00"))
                if created >= t0:
                    run_id = row["databaseId"]
                    break
    if run_id is None:
        return False, "ходът не се появи за 10 минути"
    r = _run("gh", "run", "watch", str(run_id), "-R", REPO, "--exit-status",
             "--interval", "20", timeout=WATCH_TIMEOUT_S)
    return r.returncode == 0, f"run {run_id}: {'success' if r.returncode == 0 else 'провал'}"


def read_origin() -> tuple[dict, dict]:
    """Последната точка и часът на комита за всяка серия в origin/main на data-core."""
    _run("git", "-C", str(DATACORE), "fetch", "-q", "origin")
    out = {}
    for sid in SERIES:
        path = f"data/canonical/{sid}.json"
        pts = json.loads(_run("git", "-C", str(DATACORE), "show", f"origin/main:{path}").stdout)
        ci = _run("git", "-C", str(DATACORE), "log", "-1", "--format=%cI",
                  "origin/main", "--", path).stdout.strip()
        out[sid] = (pts[-1]["as_of"], dt.datetime.fromisoformat(ci).astimezone(dt.timezone.utc),
                    pts[-1]["value"])
    _run("git", "-C", str(COLLECTORS), "fetch", "-q", "origin")
    st = _run("git", "-C", str(COLLECTORS), "show", "origin/main:docs/state.json").stdout
    try:
        settle = json.loads(st)["raw"]["prices"].get("settle")
    except Exception:
        settle = None
    return out, settle


def main(argv: list[str]) -> int:
    today = dt.date.today()
    friday = last_friday(today)
    rec = {"ran_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
           "friday": friday.isoformat()}
    if "--check" not in argv:
        ok, msg = dispatch_and_watch()
        rec["dispatch"] = msg
        if not ok:
            rec["gate"] = "ЧЕРВЕН"
            _log(rec)
            print(f"[oil-sabota] ЧЕРВЕН: {msg}")
            return 2
    got, settle = read_origin()
    problems = []
    for sid, (as_of, ci, val) in got.items():
        rec[sid] = {"as_of": as_of, "commit_utc": ci.strftime("%Y-%m-%d %H:%M"), "value": val}
        problems += check_write(sid, as_of, ci, friday)
    notes = check_settle(settle)
    rec["settle"] = settle
    rec["problems"], rec["notes"] = problems, notes
    rec["gate"] = "ЗЕЛЕН" if not problems else "ЧЕРВЕН"
    _log(rec)
    print(f"[oil-sabota] петък {friday}: {rec['gate']}")
    for sid in SERIES:
        print(f"  {sid}: {rec[sid]}")
    for p in problems + notes:
        print(f"  ! {p}")
    return 0 if not problems else 1


def _log(rec: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
