"""Gilt operations: settlement confirmations and coupon reconciliation.

UK banks hold gilts in their liquidity buffer, so treasury operations
check two things every day:

1. Bond trade confirmations. A gilt purchase settles T+1 in CREST. The
   broker's confirmation must agree with our booking on nominal, clean
   price, accrued interest and total consideration before it is approved.
   Accrued interest on gilts is ACT/ACT on semi-annual periods. A gilt
   goes ex-dividend 7 working days before each coupon date: a buyer
   settling in that window does not receive the next coupon, so accrued
   interest is negative.
2. Coupon receipts. Each coupon received in the custody account is
   compared with nominal held x annual rate / 2.
"""
from datetime import date

import pandas as pd

from .calendar_uk import add_working_days


def coupon_dates(maturity: date, settle: date) -> tuple:
    """Previous and next coupon dates around the settlement date (semi-annual)."""
    d = maturity
    while d > settle:
        prev_month = d.month - 6
        year = d.year + (prev_month - 1) // 12
        month = (prev_month - 1) % 12 + 1
        prev = d.replace(year=year, month=month)
        if prev <= settle:
            return prev, d
        d = prev
    raise ValueError("Settlement is on or after maturity")


def ex_dividend_date(coupon_date: date) -> date:
    """7 working days before the coupon date."""
    return add_working_days(coupon_date, -7)


def accrued_per_100(coupon_rate: float, maturity: date, settle: date) -> float:
    prev, nxt = coupon_dates(maturity, settle)
    half = coupon_rate * 100 / 2
    period = (nxt - prev).days
    if settle > ex_dividend_date(nxt):
        return -half * (nxt - settle).days / period
    return half * (settle - prev).days / period


def check_bond_confirmations(trades: pd.DataFrame, confirms: pd.DataFrame, tol: float = 1.0) -> pd.DataFrame:
    """Compare our booked gilt trades with broker confirmations (amounts in GBP)."""
    conf = confirms.set_index("trade_id")
    rows = []
    for t in trades.itertuples():
        ai = accrued_per_100(t.coupon, t.maturity, t.settle_date)
        our_ai = round(t.nominal * ai / 100, 2)
        our_total = round(t.nominal * t.clean_price / 100 + our_ai, 2)
        if t.trade_id not in conf.index:
            rows.append((t.trade_id, t.gilt, t.settle_date, our_ai, None, our_total, None, "MISSING",
                         "No broker confirmation: chase before CREST settlement"))
            continue
        c = conf.loc[t.trade_id]
        issues = []
        if c.nominal != t.nominal:
            issues.append(f"nominal ours {t.nominal:,.0f}, broker {c.nominal:,.0f}")
        if abs(c.clean_price - t.clean_price) > 1e-9:
            issues.append(f"clean price ours {t.clean_price}, broker {c.clean_price}")
        if abs(c.accrued_interest - our_ai) > tol:
            hint = " (broker may have missed the ex-dividend period)" if (our_ai < 0) != (c.accrued_interest < 0) else ""
            issues.append(f"accrued ours {our_ai:,.2f}, broker {c.accrued_interest:,.2f}{hint}")
        if abs(c.consideration - our_total) > tol:
            issues.append(f"consideration ours {our_total:,.2f}, broker {c.consideration:,.2f}")
        status = "MISMATCH" if issues else "AGREED"
        action = ("Do not approve: query with the broker before settlement; " + "; ".join(issues)) if issues \
            else "Approve confirmation and release for CREST settlement"
        rows.append((t.trade_id, t.gilt, t.settle_date, our_ai, c.accrued_interest, our_total,
                     c.consideration, status, action))
    return pd.DataFrame(rows, columns=["trade_id", "gilt", "settle_date", "our_accrued", "broker_accrued",
                                       "our_consideration", "broker_consideration", "status", "action"])


def reconcile_coupons(holdings: pd.DataFrame, receipts: pd.DataFrame, since: date, today: date) -> pd.DataFrame:
    """Coupons due in [since, today] against cash received in the custody account."""
    got = receipts.groupby("gilt")["amount"].sum()
    rows = []
    for h in holdings.itertuples():
        prev, nxt = coupon_dates(h.maturity, today)
        due_date = nxt if nxt == today else prev
        if not since <= due_date <= today:
            continue
        expected = round(h.nominal * h.coupon / 2, 2)
        received = float(got.get(h.gilt, 0.0))
        diff = round(received - expected, 2)
        if received == 0:
            status, action = "NOT_RECEIVED", "Chase the custodian today; check the holding was not sold before the ex-dividend date"
        elif abs(diff) > 1:
            implied = received / (h.coupon / 2)
            status = "SHORT" if diff < 0 else "OVER"
            action = f"Received for nominal {implied:,.0f}, we hold {h.nominal:,.0f}: check custody position"
        else:
            status, action = "MATCHED", ""
        rows.append((h.gilt, due_date, h.nominal, expected, received, diff, status, action))
    return pd.DataFrame(rows, columns=["gilt", "coupon_date", "nominal", "expected", "received",
                                       "difference", "status", "action"])
