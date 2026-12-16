"""Variation margin calls under ISDA Credit Support Annexes (CSAs).

For each counterparty:
1. Exposure = net MTM of all trades under the CSA, from our side.
2. Required collateral = exposure less the relevant threshold (zero for
   regulatory variation margin, but kept as a parameter).
3. The required balance is compared with the collateral already held
   (positive) or posted (negative). Deliveries and returns are worked out
   separately, as the CSA defines them, and each is:
   - ignored if it is below the Minimum Transfer Amount (MTA);
   - rounded: deliveries up and returns down to the rounding unit
     (a common CSA election; check each CSA, as terms vary).
4. If the MTM reconciliation shows a break above tolerance, the call is
   flagged as disputed and the undisputed amount (the smaller call, based
   on the counterparty's figures) is shown, so it can still settle today.
"""
import math
from datetime import date, datetime, time

import pandas as pd

from .calendar_uk import is_working_day, add_working_days


def _round_up(x: float, unit: float) -> float:
    return math.ceil(x / unit) * unit if x > 0 else 0.0


def _round_down(x: float, unit: float) -> float:
    return math.floor(x / unit) * unit if x > 0 else 0.0


def flows(exposure: float, balance: float, threshold_cpty: float,
          threshold_ours: float, mta: float, rounding: float) -> dict:
    """Collateral transfers for one CSA. Positive net = collateral comes to us."""
    required = max(exposure - threshold_cpty, 0.0) - max(-exposure - threshold_ours, 0.0)
    held, posted = max(balance, 0.0), max(-balance, 0.0)
    req_held, req_posted = max(required, 0.0), max(-required, 0.0)

    cpty_delivers = _round_up(req_held - held, rounding)      # we call them
    we_return = _round_down(held - req_held, rounding)        # they call us for return
    we_deliver = _round_up(req_posted - posted, rounding)     # they call us
    cpty_returns = _round_down(posted - req_posted, rounding) # we call our collateral back

    parts = {"cpty_delivers": cpty_delivers, "we_return": we_return,
             "we_deliver": we_deliver, "cpty_returns": cpty_returns}
    parts = {k: (v if v >= mta else 0.0) for k, v in parts.items()}
    parts["required_balance"] = round(required, 2)
    parts["net_to_us"] = parts["cpty_delivers"] + parts["cpty_returns"] - parts["we_deliver"] - parts["we_return"]
    return parts


def settlement_date(run_at: datetime, notification_time: str) -> date:
    """VM CSA timing: a call made by the notification time settles the same
    London working day; a later call settles on the next working day."""
    hh, mm = map(int, notification_time.split(":"))
    d = run_at.date()
    if run_at.time() <= time(hh, mm) and is_working_day(d):
        return d
    return add_working_days(d, 1)


def margin_calls(recon: pd.DataFrame, csa: pd.DataFrame, run_at: datetime) -> pd.DataFrame:
    rows = []
    for c in csa.itertuples():
        trades = recon[recon["counterparty"] == c.counterparty]
        ours = trades.loc[trades["status"] != "MISSING_IN_OUR_BOOK", "our_mtm"].sum()
        both = trades[trades["status"].isin(["MATCHED", "WITHIN_TOLERANCE", "BREAK"])]
        theirs = (both["their_mtm_our_view"].sum()
                  + trades.loc[trades["status"] == "MISSING_AT_COUNTERPARTY", "our_mtm"].sum())
        args = (c.collateral_balance, c.threshold_cpty, c.threshold_ours, c.mta, c.rounding)
        f_ours, f_theirs = flows(ours, *args), flows(theirs, *args)
        breaks = int((trades["status"] == "BREAK").sum())
        disputed = breaks > 0 and f_ours["net_to_us"] != f_theirs["net_to_us"]
        net = f_ours["net_to_us"]
        if disputed and net * f_theirs["net_to_us"] > 0:
            undisputed = min(abs(net), abs(f_theirs["net_to_us"])) * (1 if net > 0 else -1)
        elif disputed:
            undisputed = 0.0
        else:
            undisputed = net
        parts = []
        if f_ours["cpty_returns"]:
            parts.append(f"Call {c.counterparty} to return GBP {f_ours['cpty_returns']:,.0f} of our posted collateral")
        if f_ours["cpty_delivers"]:
            parts.append(f"then to deliver GBP {f_ours['cpty_delivers']:,.0f}")
        if f_ours["we_deliver"]:
            parts.append(f"Expect call: we deliver GBP {f_ours['we_deliver']:,.0f}")
        if f_ours["we_return"]:
            parts.append(f"Expect call: we return GBP {f_ours['we_return']:,.0f} of their collateral")
        settle = settlement_date(run_at, c.notification_time)
        action = "; ".join(parts) if parts else "No transfer: change is within the threshold or MTA"
        if disputed:
            action += f"; valuation disputed, settle undisputed GBP {abs(undisputed):,.0f} and reconcile the breaks"
        if parts:
            action += f" (settles {settle:%d %b}: past the {c.notification_time} notification time)" \
                if settle != run_at.date() else f" (settles today)"
        rows.append({
            "counterparty": c.counterparty, "csa_type": c.csa_type,
            "exposure_our_view": round(ours, 2), "exposure_their_view": round(theirs, 2),
            "collateral_balance": c.collateral_balance,
            "required_balance": f_ours["required_balance"], "mta": c.mta,
            "rounding": c.rounding, "net_transfer_to_us": net,
            "transfer_type": ("Delivery" if f_ours["cpty_delivers"] or f_ours["we_deliver"]
                              else "Return" if net else ""),
            "disputed": disputed, "undisputed_amount": undisputed,
            "settlement_date": settle if net else None, "action": action,
        })
    return pd.DataFrame(rows)
