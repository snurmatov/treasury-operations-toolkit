"""Matching swap confirmations before approval.

Treasury operations approve a confirmation only when every economic term
agrees with the trade as booked. The counterparty describes the trade
from its own side, so its "receive fixed" is our "pay fixed". Under UK
EMIR timely-confirmation rules, non-cleared OTC derivatives between
financial counterparties should be confirmed by the end of the working
day after the trade date (T+1), so unconfirmed trades are aged.
"""
import pandas as pd

from .calendar_uk import working_days_between

FLIP = {"PAY_FIXED": "RECEIVE_FIXED", "RECEIVE_FIXED": "PAY_FIXED"}
FIELDS = ["notional", "fixed_rate", "start_date", "maturity_date", "direction"]


def match_confirmations(book: pd.DataFrame, confirms: pd.DataFrame, today) -> pd.DataFrame:
    recent = book[book["trade_date"] >= book["trade_date"].max() - pd.Timedelta(days=7)]
    conf = confirms.set_index("trade_id")
    rows = []
    for t in recent.itertuples():
        age = working_days_between(t.trade_date, today)
        if t.trade_id not in conf.index:
            status = "LATE" if age > 1 else "AWAITED"
            action = ("Chase counterparty today: past the T+1 confirmation deadline"
                      if status == "LATE" else "Not yet received: due by end of T+1")
            rows.append((t.trade_id, t.counterparty, t.trade_date, age, status, "", action))
            continue
        c = conf.loc[t.trade_id]
        theirs = {"notional": c.notional, "fixed_rate": c.fixed_rate,
                  "start_date": c.start_date, "maturity_date": c.maturity_date,
                  "direction": FLIP[c.direction]}
        def show(f, v):
            return f"{v:.4%}" if f == "fixed_rate" else (f"{v:,.0f}" if f == "notional" else str(v))
        diffs = [f"{f.replace('_', ' ')}: ours {show(f, getattr(t, f))}, theirs {show(f, theirs[f])}"
                 for f in FIELDS if getattr(t, f) != theirs[f]]
        if diffs:
            rows.append((t.trade_id, t.counterparty, t.trade_date, age, "MISMATCH", "; ".join(diffs),
                         "Do not approve: check the deal with the dealer, then dispute with the counterparty"))
        else:
            rows.append((t.trade_id, t.counterparty, t.trade_date, age, "AGREED", "",
                         "All economic terms agree: approve confirmation"))
    return pd.DataFrame(rows, columns=["trade_id", "counterparty", "trade_date",
                                       "working_days_old", "status", "differences", "action"])
