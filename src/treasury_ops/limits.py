"""Counterparty credit limit monitoring for the derivatives book.

Exposure = current exposure after collateral (including today's agreed
transfer) plus a potential future exposure add-on. The add-on uses the
Basel Current Exposure Method factors for interest rate contracts
(0% up to 1 year, 0.5% for 1 to 5 years, 1.5% over 5 years). Regulatory
capital now uses SA-CCR, but the CEM factors keep a daily limit check
simple and easy to explain.
"""
import pandas as pd

from .curve import year_fraction

AMBER_LEVEL = 0.75


def addon_factor(years: float) -> float:
    if years <= 1:
        return 0.0
    if years <= 5:
        return 0.005
    return 0.015


def limit_report(book: pd.DataFrame, margin: pd.DataFrame,
                 limits: pd.DataFrame, valuation_date) -> pd.DataFrame:
    book = book.copy()
    book["years_left"] = [year_fraction(valuation_date, d) for d in book["maturity_date"]]
    book["addon"] = book["notional"] * book["years_left"].map(addon_factor)
    addon = book.groupby("counterparty")["addon"].sum()
    rows = []
    for l in limits.itertuples():
        m = margin[margin["counterparty"] == l.counterparty].iloc[0]
        # Collateral after today's transfer settles (positive = held by us).
        collateral_after = m["collateral_balance"] + m["net_transfer_to_us"]
        current = max(m["exposure_our_view"] - collateral_after, 0.0)
        total = current + addon.get(l.counterparty, 0.0)
        use = total / l.limit_gbp
        status = "BREACH" if use > 1 else ("AMBER" if use >= AMBER_LEVEL else "OK")
        rows.append({
            "counterparty": l.counterparty, "rating": l.rating,
            "net_mtm": m["exposure_our_view"], "collateral_after_today": collateral_after,
            "current_exposure": round(current, 2), "pfe_addon": round(addon.get(l.counterparty, 0.0), 2),
            "total_exposure": round(total, 2), "limit": l.limit_gbp,
            "utilisation": round(use, 4), "status": status,
            "action": {"BREACH": "Escalate to Treasury and Credit Risk today; no new trades",
                       "AMBER": "Report in daily pack; check before any new trade",
                       "OK": ""}[status],
        })
    return pd.DataFrame(rows)
