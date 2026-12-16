"""Create the synthetic input files for Harbour Lane Bank plc (fictional).

Harbour Lane is an imaginary UK bank lending to established SMEs. It pays
fixed on SONIA swaps to hedge fixed-rate commercial mortgages and receives
fixed to hedge fixed-rate deposits. Everything here is invented: the bank,
the counterparties, the trades and the payments. Run once; the outputs are
committed in data/ so results can be reproduced.

The counterparty statements and the payments queue contain deliberate
problems of the kind a treasury operations team sees every week.
"""
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from src.treasury_ops.curve import Curve
from src.treasury_ops.swaps import value_book, swap_value

DATA = Path(__file__).parent / "data"
VALUATION_DATE = date(2026, 12, 15)
rng = np.random.default_rng(20261215)

# 1. SONIA curve (continuously compounded zero rates), Bank Rate 4.00%.
curve_df = pd.DataFrame({
    "tenor": ["1M", "3M", "6M", "1Y", "2Y", "3Y", "5Y", "7Y", "10Y"],
    "years": [1/12, 0.25, 0.5, 1, 2, 3, 5, 7, 10],
    "zero_rate": [0.0393, 0.0391, 0.0386, 0.0378, 0.0366, 0.0362, 0.0365, 0.0372, 0.0384],
})
curve_df.to_csv(DATA / "sonia_curve.csv", index=False)
curve = Curve.from_csv(DATA / "sonia_curve.csv", VALUATION_DATE)

# 1b. Daily SONIA fixings for the past year (synthetic). Bank Rate 4.25% to
# 4 Feb 2026, 4.00% after; SONIA sits a few basis points below Bank Rate.
# Only working days have a fixing; the latest is for 14 Dec 2026, because
# SONIA for a day is published the next morning.
from src.treasury_ops.calendar_uk import is_working_day
days = [d.date() for d in pd.date_range("2025-12-01", "2026-12-14") if is_working_day(d.date())]
fix = [(d, round((0.0425 if d < date(2026, 2, 5) else 0.0400) - 0.0003
                 + rng.normal(0, 0.00005), 6)) for d in days]
pd.DataFrame(fix, columns=["date", "sonia"]).to_csv(DATA / "sonia_fixings.csv", index=False)
from src.treasury_ops.curve import load_fixings
fixings = load_fixings(DATA / "sonia_fixings.csv")

# 2. Swap book (our records).
N, T, E, K = ("Northgate Bank plc", "Thames Markets Ltd",
              "Eastbrook Securities plc", "Kingsway Capital Markets Ltd")
trades = pd.DataFrame([
    ("HLB-IRS-0001", N, "PAY_FIXED",     20_000_000, 0.0285, date(2023, 3, 10), date(2028, 3, 10), "Fixed-rate mortgage hedge"),
    ("HLB-IRS-0002", N, "PAY_FIXED",     35_000_000, 0.0410, date(2024, 6, 3),  date(2031, 6, 3),  "Fixed-rate mortgage hedge"),
    ("HLB-IRS-0003", N, "RECEIVE_FIXED", 15_000_000, 0.0445, date(2025, 1, 20), date(2028, 1, 20), "Fixed-rate deposit hedge"),
    ("HLB-IRS-0004", N, "PAY_FIXED",     25_000_000, 0.0372, date(2026, 2, 16), date(2033, 2, 16), "Fixed-rate mortgage hedge"),
    ("HLB-IRS-0005", T, "PAY_FIXED",     12_000_000, 0.0335, date(2025, 9, 1),  date(2030, 9, 1),  "Asset finance hedge"),
    ("HLB-IRS-0006", T, "RECEIVE_FIXED", 10_000_000, 0.0398, date(2026, 4, 14), date(2029, 4, 14), "Fixed-rate deposit hedge"),
    ("HLB-IRS-0007", T, "PAY_FIXED",      8_000_000, 0.0366, date(2026, 12, 15), date(2031, 12, 15), "New mortgage hedge traded today"),
    ("HLB-IRS-0008", E, "PAY_FIXED",     30_000_000, 0.0455, date(2024, 1, 8),  date(2034, 1, 8),  "Fixed-rate mortgage hedge"),
    ("HLB-IRS-0009", E, "PAY_FIXED",     18_000_000, 0.0390, date(2025, 5, 27), date(2032, 5, 27), "Fixed-rate mortgage hedge"),
    ("HLB-IRS-0010", E, "RECEIVE_FIXED", 22_000_000, 0.0350, date(2026, 7, 1),  date(2029, 7, 1),  "Fixed-rate deposit hedge"),
    ("HLB-IRS-0011", K, "RECEIVE_FIXED", 16_000_000, 0.0475, date(2023, 10, 2), date(2030, 10, 2), "Fixed-rate deposit hedge"),
    ("HLB-IRS-0012", K, "PAY_FIXED",     14_000_000, 0.0260, date(2022, 4, 4),  date(2029, 4, 4),  "Fixed-rate mortgage hedge"),
    ("HLB-IRS-0014", T, "PAY_FIXED",      6_000_000, 0.0361, date(2026, 12, 11), date(2031, 12, 11), "New mortgage hedge"),
    ("HLB-IRS-0015", N, "PAY_FIXED",     10_000_000, 0.0368, date(2026, 12, 14), date(2033, 12, 14), "New mortgage hedge"),
], columns=["trade_id", "counterparty", "direction", "notional", "fixed_rate",
            "start_date", "maturity_date", "purpose"])
# Swaps here start on the trade date (spot starting, as is usual for SONIA swaps).
trades.insert(5, "trade_date", trades["start_date"])
trades.to_csv(DATA / "swap_book.csv", index=False)
book = value_book(curve, trades, fixings)

# 3. Counterparty valuation statements (their side, so signs are reversed).
stmt = []
for r in book.itertuples():
    if r.trade_id == "HLB-IRS-0007":
        continue  # traded today, not yet on the counterparty's statement
    their = -r.our_mtm + rng.normal(0, 400)          # normal small pricing noise
    if r.trade_id == "HLB-IRS-0004":
        their = -r.our_mtm * 1.25                    # booked at GBP 31.25m, not 25m
    if r.trade_id == "HLB-IRS-0015":                 # they booked 3.86%, we booked 3.68%
        their = -swap_value(curve, r.notional, 0.0386, r.start_date, r.maturity_date, r.direction, fixings)
    if r.trade_id == "HLB-IRS-0009":
        their = -(r.our_mtm + 0.0006 * r.notional)   # counterparty used yesterday's curve
    stmt.append((r.trade_id, r.counterparty, round(their, 2)))
stmt.append(("HLB-IRS-0013", K, -1_250.00))           # matured 14 Dec, still reported
pd.DataFrame(stmt, columns=["trade_id", "counterparty", "counterparty_mtm"]).to_csv(
    DATA / "counterparty_statements.csv", index=False)

# 3b. Confirmations received from counterparties for this week's trades
# (their side: "RECEIVE_FIXED" means we pay fixed). HLB-IRS-0014 has no
# confirmation yet; HLB-IRS-0015 shows a different fixed rate.
pd.DataFrame([
    ("HLB-IRS-0007", T, "RECEIVE_FIXED", 8_000_000, 0.0366, date(2026, 12, 15), date(2031, 12, 15)),
    ("HLB-IRS-0015", N, "RECEIVE_FIXED", 10_000_000, 0.0386, date(2026, 12, 14), date(2033, 12, 14)),
], columns=["trade_id", "counterparty", "direction", "notional", "fixed_rate",
            "start_date", "maturity_date"]).to_csv(DATA / "confirmations_received.csv", index=False)

# 4. CSA terms and collateral balances (positive = cash held by us).
exp = book.groupby("counterparty")["our_mtm"].sum()
csa = pd.DataFrame([
    (N, "VM CSA (2016)", 0, 0, 100_000, 10_000, round(exp[N] - 1_430_000, -4)),
    (T, "VM CSA (2016)", 0, 0, 100_000, 10_000, round(exp[T] + 60_000, -4)),
    (E, "VM CSA (2016)", 0, 0, 250_000, 50_000, round(exp[E] + 640_000, -4)),
    (K, "Legacy CSA (2014)", 1_000_000, 1_000_000, 500_000, 100_000, 0),
], columns=["counterparty", "csa_type", "threshold_cpty", "threshold_ours",
            "mta", "rounding", "collateral_balance"])
csa["notification_time"] = "13:00"   # London time; calls after this settle next working day
csa.to_csv(DATA / "csa_terms.csv", index=False)

# 5. Counterparty credit limits.
pd.DataFrame([
    (N, "A+", 8_000_000), (T, "A", 2_500_000),
    (E, "A-", 5_000_000), (K, "BBB+", 1_500_000),
], columns=["counterparty", "rating", "limit_gbp"]).to_csv(DATA / "counterparty_limits.csv", index=False)

# 6. Payments queue at 16:50 on 15 December 2026.
P = [
    ("PAY-1001", "Oakfield Joinery Ltd (loan drawdown)", 2_500_000, "CHAPS", date(2026, 12, 15), "Loan drawdown", "A. Khan", "R. Patel", "PENDING"),
    ("PAY-1002", "Marlow Dental Group (loan drawdown)", 750_000, "CHAPS", date(2026, 12, 15), "Loan drawdown", "J. Smith", "", "PENDING"),
    ("PAY-1003", "Solicitors client account (property purchase)", 1_180_000, "CHAPS", date(2026, 12, 15), "Completion funds", "R. Patel", "L. Brown", "RELEASED"),
    ("PAY-1004", "Brook Facilities Ltd", 120_000, "CHAPS", date(2026, 12, 15), "Supplier invoice", "L. Brown", "L. Brown", "PENDING"),
    ("PAY-1005", "Northern Cloud Services", 45_600, "FPS", date(2026, 12, 15), "Supplier invoice", "J. Smith", "", "RELEASED"),
    ("PAY-1006", "Greenline Vehicle Finance", 400_000, "FPS", date(2026, 12, 15), "Asset finance payout", "A. Khan", "R. Patel", "PENDING"),
    ("PAY-1007", "Staff payroll December", 310_000, "BACS", date(2026, 12, 16), "Payroll top-up", "HR system", "R. Patel", "PENDING"),
    ("PAY-1008", "Supplier batch run 52", 186_400, "BACS", date(2026, 12, 18), "Supplier payments", "AP system", "L. Brown", "PENDING"),
    ("PAY-1009", "Harbour Lane Bank (Bank of England reserves account)", 5_000_000, "CHAPS", date(2026, 12, 25), "Liquidity transfer", "A. Khan", "R. Patel", "PENDING"),
    ("PAY-1010", "Northern Cloud Services", 45_600, "FPS", date(2026, 12, 15), "Supplier invoice", "J. Smith", "", "PENDING"),
    ("PAY-1011", "Kestrel Print Ltd", 8_250, "FPS", date(2026, 12, 15), "Supplier invoice", "J. Smith", "", "RELEASED"),
]
pd.DataFrame(P, columns=["payment_id", "beneficiary", "amount", "scheme", "value_date",
                         "purpose", "created_by", "approved_by", "status"]).to_csv(
    DATA / "payments_queue.csv", index=False)
# 7. Opening position on the Bank of England reserves account, and the
# operating buffer set by ALCO (Treasury keeps reserves above it all day).
pd.DataFrame([("opening_reserves", 182_000_000), ("expected_inflows_today", 3_400_000),
              ("operating_buffer", 175_000_000)], columns=["item", "gbp"]).to_csv(
    DATA / "reserves_position.csv", index=False)
# 8. Gilt holdings in the liquidity buffer (fictional issues; semi-annual coupons).
G1, G2, G3, G4, G5 = ("3.75% Gilt 2030", "4.25% Gilt 2032", "4.50% Gilt 2028",
                      "1.25% Gilt 2027", "4.00% Gilt 2031")
pd.DataFrame([
    (G1, 0.0375, date(2030, 12, 7),  40_000_000),
    (G2, 0.0425, date(2032, 12, 7),  25_000_000),
    (G3, 0.0450, date(2028, 12, 15), 15_000_000),
    (G4, 0.0125, date(2027, 7, 22),  30_000_000),
    (G5, 0.0400, date(2031, 12, 22), 20_000_000),
], columns=["gilt", "coupon", "maturity", "nominal"]).to_csv(DATA / "gilt_holdings.csv", index=False)

# Coupons received in the custody account since 7 December. G2 was paid on
# GBP 20m nominal, not 25m; today's G3 coupon has not arrived yet.
pd.DataFrame([(date(2026, 12, 7), G1, 750_000.00), (date(2026, 12, 7), G2, 425_000.00)],
             columns=["date", "gilt", "amount"]).to_csv(DATA / "custody_coupon_receipts.csv", index=False)

# Gilt purchases traded today for T+1 settlement in CREST, and broker
# confirmations. GT-002 settles inside G5's ex-dividend period, but the
# broker shows positive accrued interest; GT-003 has no confirmation yet.
from src.treasury_ops.gilts import accrued_per_100
gt = pd.DataFrame([
    ("GT-001", G4, 0.0125, date(2027, 7, 22), 10_000_000, 98.40, date(2026, 12, 15), date(2026, 12, 16)),
    ("GT-002", G5, 0.0400, date(2031, 12, 22), 5_000_000, 100.85, date(2026, 12, 15), date(2026, 12, 16)),
    ("GT-003", G1, 0.0375, date(2030, 12, 7),  8_000_000, 99.62, date(2026, 12, 15), date(2026, 12, 16)),
], columns=["trade_id", "gilt", "coupon", "maturity", "nominal", "clean_price", "trade_date", "settle_date"])
gt.to_csv(DATA / "gilt_trades.csv", index=False)
bc = []
for t in gt.itertuples():
    if t.trade_id == "GT-003":
        continue
    ai = accrued_per_100(t.coupon, t.maturity, t.settle_date)
    if t.trade_id == "GT-002":                  # broker ignored the ex-dividend rule
        ai = t.coupon * 100 / 2 * (t.settle_date - date(2026, 6, 22)).days / (date(2026, 12, 22) - date(2026, 6, 22)).days
    acc = round(t.nominal * ai / 100, 2)
    bc.append((t.trade_id, t.nominal, t.clean_price, acc, round(t.nominal * t.clean_price / 100 + acc, 2)))
pd.DataFrame(bc, columns=["trade_id", "nominal", "clean_price", "accrued_interest", "consideration"]).to_csv(
    DATA / "gilt_confirmations.csv", index=False)
print("Synthetic data written to", DATA)
