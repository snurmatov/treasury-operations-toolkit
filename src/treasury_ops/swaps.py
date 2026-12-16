"""Valuation of fixed-for-SONIA overnight index swaps (OIS).

A bank that lends at fixed rates (commercial mortgages, asset finance)
usually pays fixed and receives SONIA on swaps to hedge that interest
rate risk. Under a single SONIA curve the compounded floating leg is
worth DF(start) - DF(end) of notional, so the swap value is simple to
compute and easy to check by hand.

For a swap whose current period has already started, part of that
period's SONIA is already known. The floating leg is then worth
notional x (growth of compounded SONIA from the period start to today
- DF(maturity)), using the published daily fixings. Ignoring those
fixings is a common shortcut that misprices every seasoned swap.

Sign convention: values are from the bank's own point of view.
Positive = the swap is an asset to the bank (the counterparty owes it).
"""
from __future__ import annotations

from datetime import date

import pandas as pd

from .curve import Curve, year_fraction


def schedule(start: date, maturity: date) -> list:
    """Annual payment dates, as used on most sterling SONIA swaps over one year."""
    dates, year = [], start.year + 1
    while True:
        try:
            d = start.replace(year=year)
        except ValueError:  # 29 February
            d = start.replace(year=year, day=28)
        if d >= maturity:
            break
        dates.append(d)
        year += 1
    dates.append(maturity)
    return dates


def sonia_growth(fixings: pd.Series, start: date, end: date) -> float:
    """Compounded SONIA growth factor over calendar days in [start, end).

    A Friday fixing applies over the weekend, so each calendar day uses the
    latest published rate (ACT/365). Fixings must cover the whole window.
    """
    first = min(fixings.index.min(), start)
    every_day = pd.Index(pd.date_range(first, end, inclusive="left").date)
    rates = fixings.reindex(every_day).ffill()
    rates = rates[rates.index >= start]
    if rates.isna().any():
        raise ValueError(f"Missing SONIA fixings between {start} and {end}")
    return float((1 + rates / 365.0).prod())


def swap_value(curve: Curve, notional: float, fixed_rate: float,
               start: date, maturity: date, direction: str,
               fixings: pd.Series | None = None) -> float:
    """Present value of the remaining cash flows at the valuation date."""
    vd = curve.valuation_date
    pay_dates = schedule(start, maturity)
    fixed_pv, prev = 0.0, start
    for d in pay_dates:
        if d > vd:
            accrual = year_fraction(prev, d)
            fixed_pv += notional * fixed_rate * accrual * curve.df(d)
        prev = d
    # Floating leg. Find the start of the current period.
    period_start = start
    for d in pay_dates:
        if d <= vd:
            period_start = d
    if period_start < vd:
        if fixings is None:
            raise ValueError("Seasoned swap: SONIA fixings are needed for the current period")
        float_pv = notional * (sonia_growth(fixings, period_start, vd) - curve.df(maturity))
    else:
        float_pv = notional * (curve.df(max(start, vd)) - curve.df(maturity))
    if direction == "PAY_FIXED":
        return float_pv - fixed_pv
    if direction == "RECEIVE_FIXED":
        return fixed_pv - float_pv
    raise ValueError(f"Unknown direction {direction}")


def par_rate(curve: Curve, start: date, maturity: date) -> float:
    """Fixed rate that gives the swap zero value: (DF(start)-DF(end)) / annuity."""
    annuity, prev = 0.0, start
    for d in schedule(start, maturity):
        annuity += year_fraction(prev, d) * curve.df(d)
        prev = d
    return (curve.df(start) - curve.df(maturity)) / annuity


def value_book(curve: Curve, trades: pd.DataFrame, fixings: pd.Series | None = None) -> pd.DataFrame:
    out = trades.copy()
    out["our_mtm"] = [
        round(swap_value(curve, r.notional, r.fixed_rate, r.start_date,
                         r.maturity_date, r.direction, fixings), 2)
        for r in trades.itertuples()
    ]
    return out
