# -*- coding: utf-8 -*-
"""The consumer's total-return rules == datacore.archive.total_return (2026-12-19).

The same rules live in two places on purpose (the radars' CI must not depend on the data-core version).
This test keeps them equal: the constants, the pinned list, and -- when an archive is reachable through
PRICE_ARCHIVE_ROOT -- every px_*_daily series.

    python -m collectors.price.tests.test_tr_parity
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from collectors.price import consumer as K


def both(sid, rows):
    from datacore import archive
    c = [r["close"] for r in rows]
    a = K._total_return_close(c, [r["value_tr"] for r in rows], [r.get("dividend") or 0.0 for r in rows],
                              series_id=sid, recorded_on=[r["recorded_on"] for r in rows])
    tr = archive.total_return({r["as_of"]: r for r in rows}, sid)
    b = [tr[r["as_of"]] for r in rows]
    return max((abs(x / y - 1.0) for x, y in zip(a, b)), default=0.0)


def one(args):
    from datacore import archive
    sid, root = args
    rows = [r for r in archive.read(sid, root=root) if r.get("close") and r["close"] > 0 and r.get("value_tr")]
    return sid, both(sid, rows) if rows else 0.0


def main() -> int:
    from datacore import archive as T
    if not hasattr(T, "total_return"):
        print("SKIP: this data-core has no total_return yet")
        return 0
    assert K._UNFAITHFUL_SERIES == T.TR_UNFAITHFUL, "pinned lists differ"
    assert (K._TR_DISCRIMINATOR_THRESHOLD, K._TR_MIN_DIV_FRACTION, K._TR_BELT_FRESH_DAYS, K._TR_BELT_TOL) == \
        (T.TR_SCORE_MIN, T.TR_MIN_DIV, T.TR_BELT_DAYS, T.TR_BELT_TOL), "constants differ"
    root = os.environ.get("PRICE_ARCHIVE_ROOT")
    if not root:
        print("constants and list equal; SKIP archive sweep (PRICE_ARCHIVE_ROOT not set)")
        return 0
    from concurrent.futures import ProcessPoolExecutor
    sids = sorted(p.name for p in (Path(root) / "archive").glob("px_*_daily"))
    with ProcessPoolExecutor(8) as ex:
        bad = [(s, d) for s, d in ex.map(one, [(s, root) for s in sids], chunksize=16) if d > 1e-9]
    print(f"parity: {len(sids)} series, {len(bad)} differ {bad[:5]}")
    return 1 if bad or not sids else 0


if __name__ == "__main__":
    sys.exit(main())
