import io
import contextlib
from datetime import date, datetime

import pandas as pd
import pytest

from src.treasury_ops.calendar_uk import add_working_days, working_days_between
from src.treasury_ops.curve import Curve
from src.treasury_ops.swaps import swap_value, par_rate, sonia_growth
from src.treasury_ops.margin import settlement_date
from src.treasury_ops.margin import flows
from src.treasury_ops.reconcile import reconcile
from src.treasury_ops.payments import check_payments
from src.treasury_ops.confirmations import match_confirmations
from src.treasury_ops.gilts import accrued_per_100, ex_dividend_date, reconcile_coupons
import run_daily

VD = date(2026, 12, 15)
FLAT = Curve(VD, pd.Series([0.5, 10.0]).to_numpy(), pd.Series([0.04, 0.04]).to_numpy())


def test_working_days_skip_christmas_and_boxing_day():
    # Thu 24 Dec + 1 working day = Tue 29 Dec (25 Dec Fri, 28 Dec Mon holidays)
    assert add_working_days(date(2026, 12, 24), 1) == date(2026, 12, 29)
    assert working_days_between(date(2026, 12, 15), date(2026, 12, 17)) == 2


def test_swap_at_par_rate_is_worth_zero():
    start, end = VD, date(2031, 12, 15)
    k = par_rate(FLAT, start, end)
    assert abs(swap_value(FLAT, 10_000_000, k, start, end, "PAY_FIXED")) < 1.0


def test_pay_and_receive_fixed_are_mirror_images():
    fix = pd.Series(0.04, index=pd.date_range("2026-06-01", VD).date)
    args = (FLAT, 5_000_000, 0.045, date(2025, 6, 1), date(2030, 6, 1))
    assert swap_value(*args, "PAY_FIXED", fix) == pytest.approx(-swap_value(*args, "RECEIVE_FIXED", fix))
    # Paying 4.5% fixed when rates are 4% is a liability.
    assert swap_value(*args, "PAY_FIXED", fix) < 0


def test_margin_below_mta_moves_nothing():
    f = flows(exposure=1_080_000, balance=1_000_000, threshold_cpty=0, threshold_ours=0,
              mta=100_000, rounding=10_000)
    assert f["net_to_us"] == 0


def test_delivery_rounds_up_and_return_rounds_down():
    call = flows(1_234_567, 0, 0, 0, 100_000, 10_000)
    assert call["cpty_delivers"] == 1_240_000
    ret = flows(-1_000_000, -2_234_567, 0, 0, 100_000, 10_000)
    assert ret["cpty_returns"] == 1_230_000


def test_threshold_leaves_exposure_uncollateralised():
    f = flows(800_000, 0, 1_000_000, 1_000_000, 500_000, 100_000)
    assert f["required_balance"] == 0 and f["net_to_us"] == 0


def test_reconciliation_reverses_counterparty_sign_and_finds_notional_error():
    book = pd.DataFrame({"trade_id": ["A", "B", "C"], "counterparty": ["X"] * 3,
                         "notional": [10e6] * 3, "our_mtm": [100_000.0, -50_000.0, 20_000.0]})
    stmt = pd.DataFrame({"trade_id": ["A", "B", "D"], "counterparty": ["X"] * 3,
                         "counterparty_mtm": [-100_000.0, 62_500.0, 5.0]})
    r = reconcile(book, stmt).set_index("trade_id")
    assert r.loc["A", "status"] == "MATCHED"
    assert r.loc["B", "status"] == "BREAK" and "notional" in r.loc["B", "suggested_action"]
    assert r.loc["C", "status"] == "MISSING_AT_COUNTERPARTY"
    assert r.loc["D", "status"] == "MISSING_IN_OUR_BOOK"


def test_payment_controls():
    q = pd.DataFrame([
        ("P1", "A", 150_000, "CHAPS", VD, "x", "Ann", "Ann", "PENDING"),
        ("P2", "B", 90_000, "BACS", date(2026, 12, 16), "x", "Ann", "", "PENDING"),
        ("P3", "C", 5_000, "FPS", VD, "x", "Ann", "", "RELEASED"),
        ("P4", "C", 5_000, "FPS", VD, "x", "Ann", "", "PENDING"),
    ], columns=["payment_id", "beneficiary", "amount", "scheme", "value_date",
                "purpose", "created_by", "approved_by", "status"])
    out = check_payments(q, datetime(2026, 12, 15, 17, 45)).set_index("payment_id")
    assert "four-eyes control failed" in out.loc["P1", "issues"]
    assert "Missed today's CHAPS cut-off" in out.loc["P1", "issues"]
    assert "Too late for Bacs" in out.loc["P2", "issues"]
    assert out.loc["P3", "rag"] == "GREEN"
    assert "duplicate" in out.loc["P4", "issues"]


def test_daily_run_end_to_end():
    with contextlib.redirect_stdout(io.StringIO()):
        book, recon, margin, lim, pays, conf, bond_conf, coupons = run_daily.main()
    assert len(book) == 14
    assert (recon["status"] == "BREAK").sum() == 3
    assert set(conf.loc[conf.status != "AGREED", "trade_id"]) == {"HLB-IRS-0014", "HLB-IRS-0015"}
    north = margin.set_index("counterparty").loc["Northgate Bank plc"]
    assert north["disputed"] and north["net_transfer_to_us"] == 1_440_000
    assert north["undisputed_amount"] == 1_360_000
    assert north["settlement_date"] == date(2026, 12, 16)
    assert lim.set_index("counterparty").loc["Kingsway Capital Markets Ltd", "status"] == "AMBER"
    assert book.our_mtm.sum() == pytest.approx(-290_549, abs=1)
    assert (pays["rag"] == "RED").sum() == 4
    assert dict(zip(bond_conf.trade_id, bond_conf.status)) == {"GT-001": "AGREED", "GT-002": "MISMATCH", "GT-003": "MISSING"}
    assert set(coupons.loc[coupons.status != "MATCHED", "status"]) == {"SHORT", "NOT_RECEIVED"}


def test_confirmation_mismatch_and_late_chase():
    book = pd.DataFrame([
        ("T1", "X", "PAY_FIXED", 1e6, 0.0368, date(2026, 12, 14), date(2026, 12, 14), date(2031, 12, 14)),
        ("T2", "X", "PAY_FIXED", 1e6, 0.0360, date(2026, 12, 11), date(2026, 12, 11), date(2031, 12, 11)),
    ], columns=["trade_id", "counterparty", "direction", "notional", "fixed_rate",
                "trade_date", "start_date", "maturity_date"])
    conf = pd.DataFrame([("T1", "X", "RECEIVE_FIXED", 1e6, 0.0386, date(2026, 12, 14), date(2031, 12, 14))],
                        columns=["trade_id", "counterparty", "direction", "notional", "fixed_rate",
                                 "start_date", "maturity_date"])
    out = match_confirmations(book, conf, VD).set_index("trade_id")
    assert out.loc["T1", "status"] == "MISMATCH" and "3.8600%" in out.loc["T1", "differences"]
    assert out.loc["T2", "status"] == "LATE"


def test_sonia_growth_carries_friday_fixing_over_weekend():
    fix = pd.Series([0.04, 0.05], index=[date(2026, 12, 11), date(2026, 12, 14)])  # Fri, Mon
    g = sonia_growth(fix, date(2026, 12, 11), date(2026, 12, 15))
    assert g == pytest.approx((1 + 0.04 / 365) ** 3 * (1 + 0.05 / 365))


def test_seasoned_swap_includes_accrued_sonia():
    start, end = date(2026, 6, 15), date(2031, 6, 15)
    fix = pd.Series(0.04, index=pd.date_range(start, VD).date)
    with_fix = swap_value(FLAT, 10e6, 0.04, start, end, "PAY_FIXED", fix)
    # Accrued SONIA for six months at 4% is worth about GBP 200k to the receiver of SONIA.
    assert 150_000 < with_fix - (swap_value(FLAT, 10e6, 0.04, start, end, "PAY_FIXED", pd.Series(0.0, index=fix.index))) < 250_000
    with pytest.raises(ValueError):
        swap_value(FLAT, 10e6, 0.04, start, end, "PAY_FIXED")


def test_margin_call_after_notification_time_settles_next_working_day():
    assert settlement_date(datetime(2026, 12, 15, 11, 0), "13:00") == date(2026, 12, 15)
    assert settlement_date(datetime(2026, 12, 15, 16, 50), "13:00") == date(2026, 12, 16)
    assert settlement_date(datetime(2026, 12, 24, 16, 0), "13:00") == date(2026, 12, 29)


def test_gilt_accrued_cum_and_ex_dividend():
    # 4% gilt, coupons 22 Jun / 22 Dec; ex-dividend 7 working days before 22 Dec 2026 = 11 Dec.
    assert ex_dividend_date(date(2026, 12, 22)) == date(2026, 12, 11)
    cum = accrued_per_100(0.04, date(2031, 12, 22), date(2026, 12, 11))
    assert cum == pytest.approx(2 * 172 / 183)
    ex = accrued_per_100(0.04, date(2031, 12, 22), date(2026, 12, 16))
    assert ex == pytest.approx(-2 * 6 / 183)


def test_coupon_short_payment_implies_nominal():
    h = pd.DataFrame([("G", 0.0425, date(2032, 12, 7), 25_000_000)], columns=["gilt", "coupon", "maturity", "nominal"])
    r = pd.DataFrame([(date(2026, 12, 7), "G", 425_000.0)], columns=["date", "gilt", "amount"])
    out = reconcile_coupons(h, r, date(2026, 12, 7), VD)
    assert out.loc[0, "status"] == "SHORT" and "20,000,000" in out.loc[0, "action"]
