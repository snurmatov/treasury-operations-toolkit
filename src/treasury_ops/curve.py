"""SONIA discount curve.

The curve is a set of continuously compounded zero rates by tenor.
Discount factors between pillars are found by linear interpolation on
zero rates, which is simple and transparent; a front-office curve would
be bootstrapped from OIS quotes and interpolated on log discount factors.
"""
from dataclasses import dataclass
from datetime import date
import math

import numpy as np
import pandas as pd


def year_fraction(start: date, end: date) -> float:
    """ACT/365 Fixed, the standard day count for sterling SONIA swaps."""
    return (end - start).days / 365.0


@dataclass
class Curve:
    valuation_date: date
    times: np.ndarray   # pillar times in years
    zeros: np.ndarray   # continuously compounded zero rates (decimal)

    @classmethod
    def from_csv(cls, path, valuation_date: date) -> "Curve":
        df = pd.read_csv(path)
        return cls(valuation_date, df["years"].to_numpy(float), df["zero_rate"].to_numpy(float))

    def zero(self, t: float) -> float:
        # Flat extrapolation beyond the first and last pillars.
        return float(np.interp(t, self.times, self.zeros))

    def df(self, d: date) -> float:
        t = year_fraction(self.valuation_date, d)
        if t <= 0:
            return 1.0
        return math.exp(-self.zero(t) * t)


def load_fixings(path) -> pd.Series:
    """Daily SONIA fixings (decimal), indexed by the date each rate applies to."""
    df = pd.read_csv(path, parse_dates=["date"])
    return pd.Series(df["sonia"].to_numpy(float), index=pd.Index(df["date"].dt.date))
