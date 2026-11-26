"""Серия 1 + фалсификатор: Brent M1-M2 спред и WTI флат цена (yfinance)."""
from __future__ import annotations
import datetime as dt
import pandas as pd

MONTH_CODES = "FGHJKMNQUVXZ"  # ян..дек


def _candidate_contracts(prefix: str, suffix: str, n: int = 6) -> list[str]:
    """Следващите n месечни контракта, започвайки от следващия месец."""
    today = dt.date.today()
    out = []
    y, m = today.year, today.month
    for _ in range(n):
        m += 1
        if m > 12:
            m, y = 1, y + 1
        out.append(f"{prefix}{MONTH_CODES[m - 1]}{str(y)[-2:]}{suffix}")
    return out


def _close_series(h) -> pd.Series:
    c = h["Close"]
    if isinstance(c, pd.DataFrame):
        c = c.iloc[:, 0]
    return c.dropna()


def _legs(yf, prefix: str, suffix: str, n: int = 2) -> list[tuple[str, pd.Series]]:
    """Първите n валидни месечни договора (от следващия месец нататък)."""
    legs = []
    for tkr in _candidate_contracts(prefix, suffix):
        try:
            h = yf.download(tkr, period="3mo", interval="1d",
                            progress=False, auto_adjust=False)
            if h is not None and not h.empty:
                c = _close_series(h)
                if len(c) > 0:
                    legs.append((tkr, c))
            if len(legs) == n:
                break
        except Exception:
            continue
    return legs


# ПРОЛЕТР8: в деня на записа последният бар на непрекъснатия тикер (BZ=F, CL=F) не е
# окончателната цена, а около смяната на договора е котировката на следващия договор
# (20.11.2026: записано 89,87, окончателно 92,57 = януарският договор; февруарският е 89,95).
# По-късно Yahoo пренаписва деня с договора, на който стои историята. Затова последният бар
# се взема от договора, на който тикерът стои, познат по предишния ден.
MATCH_TOL = 0.05   # $/барел: предишният ден на тикера и на договора са един и същ бар


def settle_last_bar(flat: pd.Series, legs: list[tuple[str, pd.Series]],
                    tol: float = MATCH_TOL) -> tuple[pd.Series, dict]:
    """Заменя последния бар на непрекъснатия тикер с бара на договора, на който стои тикерът.

    Договорът се познава по предишния ден: този, чието затваряне тогава съвпада с тикера (до tol).
    Без съвпадение барът остава и info["contract"] е None (точката е междинна; сряда я пренаписва).
    """
    info = {"contract": None, "as_of": None, "flat": None, "settled": None}
    flat = flat.dropna()
    if len(flat) < 2:
        info["reason"] = "под два бара"
        return flat, info
    d_last, d_prev = flat.index[-1], flat.index[-2]
    info["as_of"] = d_last.strftime("%Y-%m-%d")
    info["flat"] = round(float(flat.iloc[-1]), 2)
    best = None
    for tkr, c in legs:
        if d_prev not in c.index or d_last not in c.index:
            continue
        gap = abs(float(c[d_prev]) - float(flat[d_prev]))
        if gap <= tol and (best is None or gap < best[0]):
            best = (gap, tkr, float(c[d_last]))
    if best is None:
        info["reason"] = "няма договор със същия предишен ден"
        return flat, info
    out = flat.copy()
    out.iloc[-1] = best[2]
    info.update(contract=best[1], settled=round(best[2], 2),
                delta=round(best[2] - info["flat"], 2))
    # Двусмислено: живата котировка е по-близо до друг договор. Така е и при ранната котировка
    # (20.11.2026, историята остана на първия), и при истинската смяна в историята на Yahoo
    # (26.11.2026 за BZ=F); в деня на записа двете не се различават. Точката се знае до сряда.
    for tkr, c in legs:
        if tkr != best[1] and d_last in c.index and abs(info["delta"]) > tol and                 abs(float(c[d_last]) - info["flat"]) < abs(info["delta"]):
            info.update(roll_ambiguous=True, alt_contract=tkr,
                        alt_value=round(float(c[d_last]), 2))
            break
    return out, info


def fetch_prices(cfg: dict) -> dict:
    import yfinance as yf

    p = cfg["prices"]
    out: dict = {"ok": False}

    # WTI флат — за фалсификатора
    wti = yf.download(p["wti_flat_ticker"], period="1y", interval="1d",
                      progress=False, auto_adjust=False)
    if wti is None or wti.empty:
        raise RuntimeError("Няма данни за WTI флат")
    closes = _close_series(wti)
    closes, out_settle_wti = settle_last_bar(
        closes, _legs(yf, p["wti_contract_prefix"], p["contract_suffix"]))
    out["settle"] = {"wti": out_settle_wti}
    out["wti_closes"] = [(d.strftime("%Y-%m-%d"), round(float(v), 2))
                         for d, v in closes.items()]
    out["wti_last"] = round(float(closes.iloc[-1]), 2)

    # Brent M1 и M2: първите два валидни месечни договора (и за кривата, и за последния бар)
    legs = _legs(yf, p["brent_contract_prefix"], p["contract_suffix"])

    # Brent флат + Канарчето (Brent−WTI)
    brent = yf.download(p["brent_flat_ticker"], period="1y", interval="1d",
                        progress=False, auto_adjust=False)
    if brent is not None and not brent.empty:
        # ЗАЛ2: нивото на Brent front-month (BZ=F), без корекция при ролване
        bc, out["settle"]["brent"] = settle_last_bar(_close_series(brent), legs)
        bcl = bc
        out["brent_closes"] = [(d.strftime("%Y-%m-%d"), round(float(v), 2))
                               for d, v in bcl.items()]
        bw = pd.concat([bc.rename("b"), closes.rename("w")], axis=1).dropna()
        bw["spr"] = bw["b"] - bw["w"]
        out["bw_spread_series"] = [(d.strftime("%Y-%m-%d"), round(float(v), 2))
                                   for d, v in bw["spr"].items()]
        out["bw_last"] = round(float(bw["spr"].iloc[-1]), 2)

    if len(legs) < 2:
        raise RuntimeError("Не намерих два валидни Brent контракта за M1-M2")

    (t1, c1), (t2, c2) = legs
    joined = pd.concat([c1.rename("m1"), c2.rename("m2")], axis=1).dropna()
    joined["spread"] = joined["m1"] - joined["m2"]
    out["m1_ticker"], out["m2_ticker"] = t1, t2
    out["spread_series"] = [(d.strftime("%Y-%m-%d"), round(float(v), 3))
                            for d, v in joined["spread"].items()]
    out["spread_last"] = round(float(joined["spread"].iloc[-1]), 3)
    out["brent_m1_last"] = round(float(joined["m1"].iloc[-1]), 2)
    out["ok"] = True
    return out
