"""Daily treasury payments queue checks.

Run at a set time (16:50 in the example) to catch problems while there
is still time to act. Scheme rules used:
- CHAPS: same-day high-value payments; customer payments must be
  submitted by 17:40 and the system closes at 18:00 (Bank of England).
  The bank's own internal release cut-off is set earlier (17:00).
- Faster Payments: near-instant and available 24/7, with a scheme
  maximum of GBP 1m per payment; each bank sets its own lower limit.
- Bacs: a three-working-day cycle (input, processing, entry), so a
  file must be submitted two working days before the value date.
Controls: payments at or above the dual-approval level need a second
person, different from the creator, to approve them (four-eyes), and
possible duplicates are held for checking.
"""
from datetime import datetime, time

import pandas as pd

from .calendar_uk import is_working_day, working_days_between

CHAPS_INTERNAL_CUTOFF = time(17, 0)
CHAPS_CUSTOMER_CUTOFF = time(17, 40)
FPS_BANK_LIMIT = 250_000.0      # this bank's own Faster Payments limit
FPS_SCHEME_LIMIT = 1_000_000.0
DUAL_APPROVAL_LEVEL = 100_000.0


def check_payments(queue: pd.DataFrame, run_at: datetime) -> pd.DataFrame:
    today = run_at.date()
    q = queue.copy()
    issues = {i: [] for i in q.index}

    for i, p in q.iterrows():
        vd = p["value_date"]
        if not is_working_day(vd) and p["scheme"] in ("CHAPS", "BACS"):
            issues[i].append(f"Value date {vd:%d %b} is not a UK working day: move it")
        if p["amount"] >= DUAL_APPROVAL_LEVEL:
            if not isinstance(p["approved_by"], str) or not p["approved_by"].strip():
                issues[i].append("Needs second approval (four-eyes) before release")
            elif p["approved_by"] == p["created_by"]:
                issues[i].append("Approved by its own creator: four-eyes control failed")
        if p["scheme"] == "FPS" and p["amount"] > FPS_BANK_LIMIT:
            lim = "scheme" if p["amount"] > FPS_SCHEME_LIMIT else "bank's"
            issues[i].append(f"Above the {lim} Faster Payments limit: send by CHAPS")
        if p["scheme"] == "CHAPS" and vd == today and p["status"] == "PENDING":
            if run_at.time() >= CHAPS_CUSTOMER_CUTOFF:
                issues[i].append("Missed today's CHAPS cut-off: agree a new value date")
            elif run_at.time() >= CHAPS_INTERNAL_CUTOFF:
                issues[i].append("Past internal cut-off: release now and tell the CHAPS team")
            else:
                mins = (datetime.combine(today, CHAPS_INTERNAL_CUTOFF) - run_at).seconds // 60
                issues[i].append(f"Still pending: {mins} minutes to the internal CHAPS cut-off")
        if p["scheme"] == "BACS" and p["status"] == "PENDING":
            if working_days_between(today, vd) < 2:
                issues[i].append("Too late for Bacs (needs 2 working days): pay by FPS or CHAPS")

    dupes = q.duplicated(subset=["beneficiary", "amount", "value_date"], keep="first")
    for i in q.index[dupes]:
        issues[i].append("Possible duplicate of an earlier payment: hold and check")

    q["issues"] = ["; ".join(v) for v in issues.values()]
    q["rag"] = ["RED" if any(k in v for k in ("Missed", "failed", "duplicate", "Too late", "not a UK"))
                else ("AMBER" if v else "GREEN") for v in q["issues"]]
    return q
