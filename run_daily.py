"""Run the daily treasury operations checks and write the daily pack.

Order of work, as a treasury operations analyst would run it:
1. Match confirmations for this week's trades before approving them.
   Then value the swap book on today's SONIA curve.
2. Reconcile values with each counterparty's statement.
3. Calculate variation margin calls under each CSA.
4. Check counterparty credit limits after today's collateral moves.
5. Add collateral payments to the payments queue (value-dated by the CSA
   notification time) and check the queue against scheme cut-offs and
   payment controls.
6. Project the end-of-day Bank of England reserves balance against the
   operating buffer.
7. Write an Excel pack and an exceptions list for the Treasury
   Operations Manager.
"""
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from src.treasury_ops.curve import Curve, load_fixings
from src.treasury_ops.swaps import value_book
from src.treasury_ops.reconcile import reconcile
from src.treasury_ops.margin import margin_calls
from src.treasury_ops.limits import limit_report
from src.treasury_ops.payments import check_payments
from src.treasury_ops.confirmations import match_confirmations

ROOT = Path(__file__).parent
DATA, OUT = ROOT / "data", ROOT / "output"
VALUATION_DATE = date(2026, 12, 15)
RUN_AT = datetime(2026, 12, 15, 16, 50)


def load():
    d = lambda s: pd.to_datetime(s).dt.date
    trades = pd.read_csv(DATA / "swap_book.csv")
    for c in ("trade_date", "start_date", "maturity_date"):
        trades[c] = d(trades[c])
    confirms = pd.read_csv(DATA / "confirmations_received.csv")
    for c in ("start_date", "maturity_date"):
        confirms[c] = d(confirms[c])
    stmt = pd.read_csv(DATA / "counterparty_statements.csv")
    csa = pd.read_csv(DATA / "csa_terms.csv")
    limits = pd.read_csv(DATA / "counterparty_limits.csv")
    queue = pd.read_csv(DATA / "payments_queue.csv", keep_default_na=False)
    queue["value_date"] = d(queue["value_date"])
    return trades, stmt, csa, limits, queue, confirms


def collateral_payments(margin: pd.DataFrame) -> pd.DataFrame:
    """Collateral we must deliver today goes into the CHAPS queue for approval."""
    rows = []
    for i, m in enumerate(margin[margin["net_transfer_to_us"] < 0].itertuples(), start=1):
        amount = abs(m.undisputed_amount if m.disputed else m.net_transfer_to_us)
        rows.append((f"COL-{i:03d}", f"{m.counterparty} (variation margin)", amount, "CHAPS",
                     m.settlement_date, f"Collateral {m.transfer_type.lower()}", "Treasury Ops", "", "PENDING"))
    return pd.DataFrame(rows, columns=["payment_id", "beneficiary", "amount", "scheme", "value_date",
                                       "purpose", "created_by", "approved_by", "status"])


def main():
    trades, stmt, csa, limits, queue, confirms = load()
    curve = Curve.from_csv(DATA / "sonia_curve.csv", VALUATION_DATE)

    fixings = load_fixings(DATA / "sonia_fixings.csv")
    book = value_book(curve, trades, fixings)
    conf = match_confirmations(book, confirms, VALUATION_DATE)
    recon = reconcile(book, stmt)
    margin = margin_calls(recon, csa, RUN_AT)
    lim = limit_report(book, margin, limits, VALUATION_DATE)
    queue = pd.concat([queue, collateral_payments(margin)], ignore_index=True)
    pays = check_payments(queue, RUN_AT)

    # End-of-day liquidity: reserves after today's expected payments.
    pos = pd.read_csv(DATA / "reserves_position.csv").set_index("item")["gbp"]
    going_today = pays[(pays.value_date == VALUATION_DATE) & (pays.status != "CANCELLED")]
    outflows = going_today.amount.sum()
    closing = pos.opening_reserves + pos.expected_inflows_today - outflows
    headroom = closing - pos.operating_buffer

    # Control check: the counted statuses must cover every trade line.
    assert len(recon) == len(set(book.trade_id) | set(stmt.trade_id)), "Reconciliation lost a trade"

    exceptions = pd.concat([
        conf[conf["status"] != "AGREED"]
            .assign(area="Confirmations", item=lambda x: x["trade_id"],
                    detail=lambda x: x["status"] + ": " + x["action"] + x["differences"].map(lambda d: f" ({d})" if d else "")),
        recon[~recon["status"].isin(["MATCHED", "WITHIN_TOLERANCE"])]
            .assign(area="MTM reconciliation", item=lambda x: x["trade_id"], detail=lambda x: x["suggested_action"]),
        margin[margin["net_transfer_to_us"] != 0]
            .assign(area="Margin call", item=lambda x: x["counterparty"], detail=lambda x: x["action"]),
        lim[lim["status"] != "OK"]
            .assign(area="Credit limit", item=lambda x: x["counterparty"],
                    detail=lambda x: x["status"] + " at " + (x["utilisation"] * 100).round(0).astype(int).astype(str) + "%: " + x["action"]),
        pays[pays["rag"] != "GREEN"]
            .assign(area="Payments (" + pays["rag"] + ")", item=lambda x: x["payment_id"], detail=lambda x: x["issues"]),
    ])[["area", "item", "detail"]].reset_index(drop=True)

    summary = pd.DataFrame({
        "Measure": ["Valuation date", "Swaps in book", "Confirmations to approve / not agreed", "Book notional (GBP)", "Net MTM, our view (GBP)",
                    "Trades matched or within tolerance", "Breaks and missing trades",
                    "Margin calls to issue (GBP)", "Collateral to deliver (GBP)",
                    "Counterparties at AMBER or BREACH", "Payments in queue", "Payments needing action",
                    "Opening BoE reserves (GBP)", "Payments value-dated today (GBP)",
                    "Projected closing reserves (GBP)", "Headroom over operating buffer (GBP)"],
        "Value": [f"{VALUATION_DATE:%d %b %Y}, run at {RUN_AT:%H:%M}", len(book),
                  f"{int((conf.status == 'AGREED').sum())} / {int((conf.status != 'AGREED').sum())}", f"{book.notional.sum():,.0f}",
                  f"{book.our_mtm.sum():,.0f}",
                  int(recon.status.isin(["MATCHED", "WITHIN_TOLERANCE"]).sum()),
                  int((~recon.status.isin(["MATCHED", "WITHIN_TOLERANCE"])).sum()),
                  f"{margin.loc[margin.net_transfer_to_us > 0, 'net_transfer_to_us'].sum():,.0f}",
                  f"{-margin.loc[margin.net_transfer_to_us < 0, 'net_transfer_to_us'].sum():,.0f}",
                  int((lim.status != "OK").sum()), len(pays), int((pays.rag != "GREEN").sum()),
                  f"{pos.opening_reserves:,.0f}", f"{outflows:,.0f}", f"{closing:,.0f}", f"{headroom:,.0f}"],
    })

    OUT.mkdir(exist_ok=True)
    with pd.ExcelWriter(OUT / "daily_treasury_ops_pack.xlsx", engine="openpyxl") as xw:
        for name, df in [("Summary", summary), ("Exceptions", exceptions), ("Confirmations", conf),
                         ("MTM_Reconciliation", recon),
                         ("Margin_Calls", margin), ("Credit_Limits", lim), ("Payments", pays),
                         ("Swap_Book", book)]:
            df.to_excel(xw, sheet_name=name, index=False)
            ws = xw.sheets[name]
            for col in ws.columns:
                width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
                ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 70)
            ws.freeze_panes = "A2"
    exceptions.to_csv(OUT / "exceptions.csv", index=False)

    pd.set_option("display.width", 200, "display.max_colwidth", 120)
    print(summary.to_string(index=False))
    print("\nExceptions for the Treasury Operations Manager:")
    print(exceptions.to_string(index=False))
    return book, recon, margin, lim, pays, conf


if __name__ == "__main__":
    main()
