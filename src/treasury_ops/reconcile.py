"""Daily mark-to-market (MTM) reconciliation against counterparty statements.

Counterparties report each trade's value from their own side, so their
figure is multiplied by -1 before comparison. Each trade is matched on
its trade ID (the UTI in practice) and classified. Where the size or
sign of a difference points to a likely cause, the cause is suggested,
because most breaks in practice are static data or timing problems,
not pricing disagreements.
"""
import numpy as np
import pandas as pd

ABS_TOLERANCE = 2_500.0      # GBP
NOTIONAL_TOLERANCE = 0.0002  # 2 basis points of notional


def tolerance(notional: float) -> float:
    return max(ABS_TOLERANCE, NOTIONAL_TOLERANCE * notional)


def _likely_cause(ours: float, theirs: float) -> str:
    if ours == 0 or theirs == 0:
        return "Check valuation inputs"
    if np.sign(ours) != np.sign(theirs) and abs(abs(ours) - abs(theirs)) < 0.05 * abs(ours):
        return "Direction (pay/receive) booked differently: check confirmation"
    ratio = theirs / ours
    for r in (1.25, 0.8, 1.5, 2 / 3, 2.0, 0.5):
        if abs(ratio - r) < 0.02:
            return f"Values differ by a factor of {ratio:.2f}: check notional (static data)"
    return "Valuation difference: compare curve date and fixing used"


def reconcile(book: pd.DataFrame, statement: pd.DataFrame) -> pd.DataFrame:
    stmt = statement.rename(columns={"counterparty": "stmt_counterparty"}).copy()
    stmt["their_mtm_our_view"] = -stmt["counterparty_mtm"]
    merged = book.merge(stmt[["trade_id", "stmt_counterparty", "their_mtm_our_view"]],
                        on="trade_id", how="outer", indicator=True)
    merged["counterparty"] = merged["counterparty"].fillna(merged["stmt_counterparty"])
    rows = []
    for _, r in merged.iterrows():
        if r["_merge"] == "left_only":
            status, diff, tol = "MISSING_AT_COUNTERPARTY", np.nan, np.nan
            action = ("Trade not on counterparty statement: check trade date and "
                      "confirmation status (new trades often appear a day later)")
        elif r["_merge"] == "right_only":
            status, diff, tol = "MISSING_IN_OUR_BOOK", np.nan, np.nan
            action = "Counterparty reports a trade we do not hold: check maturity and booking"
        else:
            diff = round(r.our_mtm - r.their_mtm_our_view, 2)
            tol = tolerance(r.notional)
            if abs(diff) < 0.01:
                status, action = "MATCHED", ""
            elif abs(diff) <= tol:
                status, action = "WITHIN_TOLERANCE", ""
            else:
                status = "BREAK"
                action = _likely_cause(r.our_mtm, r.their_mtm_our_view)
        rows.append({
            "trade_id": r.trade_id, "counterparty": r.counterparty,
            "notional": r.notional, "our_mtm": r.our_mtm,
            "their_mtm_our_view": r.their_mtm_our_view,
            "difference": diff, "tolerance": tol, "status": status,
            "suggested_action": action,
        })
    return pd.DataFrame(rows).sort_values(["counterparty", "trade_id"]).reset_index(drop=True)
