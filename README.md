# Treasury Operations Toolkit

A daily treasury operations run for a small UK bank, written in Python. It takes one day's inputs (a SONIA swap book, counterparty statements, swap and gilt confirmations, gilt coupons received in custody, CSA terms, credit limits and the payments queue) and produces the pack a Treasury Operations Manager would want on their desk before the CHAPS cut-off: what to approve, what to chase, which margin calls to make, which payments to stop and how much liquidity is left at the end of the day.

All data is synthetic. "Harbour Lane Bank plc" and its four counterparties are invented, and so is every trade, rate and payment. The scenario is set at 16:50 on Tuesday 15 December 2026.

## The daily run

`run_daily.py` works through the day in the order an operations analyst would:

| Step | Module | What it checks |
|---|---|---|
| 1 | `confirmations.py` | Matches this week's confirmations to our booking on notional, fixed rate, dates and direction (with the counterparty's direction reversed). A mismatch blocks approval; a missing confirmation older than T+1 is flagged for chasing, the UK EMIR deadline for interest rate swaps between financial counterparties. |
| 1b | `gilts.py` | Checks broker confirmations for gilt purchases settling T+1 in CREST: nominal, clean price, accrued interest (ACT/ACT, negative inside the 7-working-day ex-dividend period) and total consideration. Reconciles coupons received in custody with nominal held × coupon ÷ 2, and works out the nominal a short payment implies. |
| 2 | `curve.py`, `swaps.py` | Values every fixed-for-SONIA swap on today's curve. For swaps part way through a period, the floating leg uses the published SONIA fixings since the period started. |
| 3 | `reconcile.py` | Compares our value of each trade with the counterparty's statement, after flipping their sign. Tolerance is the greater of £2,500 and 2bp of notional. Breaks get a likely cause: a ratio such as 1.25 points to static data (notional), a small consistent gap to a different curve date, a one-sided trade to booking or maturity. |
| 4 | `margin.py` | Works out variation margin under each CSA: thresholds, minimum transfer amount and rounding, with deliveries rounded up and returns rounded down. Where trades are in dispute it calculates the undisputed amount to settle now. Calls made after the 13:00 notification time settle on the next London working day. |
| 5 | `limits.py` | Counterparty credit exposure after collateral, plus a potential future exposure add-on by maturity bucket (0%, 0.5% and 1.5% of notional, as in the Basel current exposure method). AMBER from 75% of the limit, BREACH above 100%. |
| 6 | `payments.py` | Checks the payments queue against CHAPS cut-offs (an internal 17:00 cut-off ahead of the scheme's 17:40 deadline for customer payments), the bank's £250k Faster Payments limit, the Bacs three-day cycle, four-eyes approval above £100k, non-working value dates and possible duplicates. Collateral transfers from step 4 are added to the queue with the right value date. |
| 7 | `run_daily.py` | Projects the closing Bank of England reserves balance against the operating buffer, then writes `output/daily_treasury_ops_pack.xlsx` and `output/exceptions.csv`. |

England and Wales bank holidays from December 2025 to January 2027 (including Boxing Day observed on 28 December 2026) come from `calendar_uk.py` and drive every working-day calculation.

## What the run finds on 15 December

| Area | Result |
|---|---|
| Book | 14 swaps, £241m notional, net value −£290,549 to the bank |
| Confirmations | 1 agreed; HLB-IRS-0015 shows 3.86% against our 3.68% (do not approve); HLB-IRS-0014 is past T+1 with no confirmation |
| Gilts | GT-002 is not approved: it settles on 16 December, inside the ex-dividend period, so accrued interest is −£3,279, but the broker shows +£96,721 (a £100,000 difference, exactly the coupon the buyer will not receive); GT-003 has no confirmation; the 4.25% gilt coupon was paid on £20m nominal against £25m held; today's 4.50% gilt coupon has not arrived |
| Reconciliation | 10 of 15 lines agree; breaks are a notional booked at £31.25m instead of £25m, a counterparty using yesterday's curve, the rate mismatch above, a matured trade still on their statement, and today's new trade not yet on theirs |
| Margin | Northgate: call for the return of £1.25m of our collateral plus £190k, disputed, so £1.36m undisputed is called; Eastbrook: we deliver £650k; both settle 16 December |
| Credit limits | Kingsway (legacy CSA with a £1m threshold) at 82% of its limit: AMBER |
| Payments | 8 of 12 need action: a self-approved CHAPS payment, a missing second approval, a Faster Payment above the bank's limit, Bacs payroll too late for its value date, a Christmas Day value date and a duplicate supplier payment |
| Liquidity | Closing reserves £180.4m against a £175m buffer: £5.4m headroom |

The Excel pack has one sheet per step plus a Summary and an Exceptions sheet sorted for the manager.

## How to run

```
pip install -r requirements.txt
python generate_data.py   # rebuilds the synthetic inputs in data/ (already committed)
python run_daily.py       # prints the summary and writes the pack to output/
python -m pytest -q       # 15 tests
```

The tests cover the maths and the controls: gilt accrued interest either side of the ex-dividend date, a short coupon payment, a swap struck at the par rate is worth zero, pay-fixed and receive-fixed values mirror each other, a Friday SONIA fixing carries over the weekend, accrued SONIA on a seasoned swap, MTA and rounding, threshold behaviour, each reconciliation status, confirmation mismatches and lateness, payment controls, CSA settlement timing and an end-to-end run.

## Design choices

- A single SONIA curve is used for both projection and discounting, which is the market standard for sterling OIS. The compounded floating leg is then worth DF(start) − DF(end) of notional, so every value can be checked by hand.
- For seasoned swaps the floating leg is notional × (SONIA growth since the period start − DF(maturity)). Leaving out the fixings already known understated the book by about £3m in this scenario, which is why the shortcut fails a reconciliation.
- Disputes follow the usual CSA practice: the party settles what is not in dispute today and reconciles the difference, rather than holding the whole call.
- Every exception carries a suggested next step in operations language, because the output is meant to be acted on, not just read.

## What a production setup would do differently

- Gilt settlement would be matched in CREST and coupons confirmed against the custodian's corporate actions feed.
- Trades, valuations and payments would sit in a treasury management system (for example FIS Quantum, ION Wallstreet Suite or Kyriba), with confirmations matched electronically through SWIFT or DTCC and margin calls agreed through AcadiaSoft.
- The curve would be bootstrapped from OIS market quotes and interpolated on log discount factors, with payment lags and observation shifts on the SONIA legs.
- Counterparty credit exposure would use SA-CCR rather than the older current exposure method used here for transparency.
- CHAPS payments would be built as ISO 20022 pacs.008 messages, and the cash position would be monitored intraday rather than once at 16:50.

## Author

Shukurullo Nurmatov, MSc Finance and Investment, Durham University. [LinkedIn](https://www.linkedin.com/in/nurmatov-shukurullo) · [GitHub](https://github.com/snurmatov)
