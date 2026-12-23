"""Looks for bad price data before it is saved.

An ERROR means the data can't be trusted, so it is not saved.
A WARNING means it might be real, so it is saved and you should take a look.
"""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from backend.config import SETTINGS


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def check_prices(frame: pd.DataFrame, calendar: pd.DatetimeIndex | None = None,
                 limits: dict | None = None) -> Report:
    """Check one ticker. `calendar` is the list of days SPY traded."""
    limits = limits or SETTINGS["checks"]
    report = Report()

    if frame.empty:
        report.errors.append("no prices at all")
        return report

    # 1. Dates must be in order, with no repeats.
    if frame.index.has_duplicates:
        report.errors.append(f"{frame.index.duplicated().sum()} repeated dates")
    if not frame.index.is_monotonic_increasing:
        report.errors.append("dates are out of order")

    # 2. Prices must be real numbers above zero. Volume can't be negative.
    bad_close = ~np.isfinite(frame["close"]) | (frame["close"] <= 0)
    if bad_close.any():
        report.errors.append(f"{bad_close.sum()} missing, zero or negative prices, "
                             f"first on {frame.index[bad_close][0].date()}")
    bad_volume = ~np.isfinite(frame["volume"]) | (frame["volume"] < 0)
    if bad_volume.any():
        report.errors.append(f"{bad_volume.sum()} missing or negative volumes")
    if report.errors:
        return report  # the checks below would only give confusing answers

    no_trades = int((frame["volume"] == 0).sum())
    if no_trades:
        report.warnings.append(f"{no_trades} days with zero volume")

    # 3. Jumps from one day to the next.
    ratio = (frame["close"] / frame["close"].shift(1)).iloc[1:]
    limit = limits["impossible_jump_ratio"]
    impossible = (ratio >= limit) | (ratio <= 1 / limit)
    suspicious = ((ratio - 1).abs() >= limits["suspicious_jump"]) & ~impossible
    for day, value in ratio[impossible].items():
        report.errors.append(f"impossible jump of {value - 1:+.0%} on {day.date()}")
    for day, value in ratio[suspicious].items():
        report.warnings.append(f"big jump of {value - 1:+.0%} on {day.date()}")

    # 4. Days when SPY traded but this stock has no price.
    if calendar is not None:
        expected = calendar[(calendar >= frame.index[0]) & (calendar <= frame.index[-1])]
        missing = ~expected.isin(frame.index)
        longest = run = 0
        for is_missing in missing:
            run = run + 1 if is_missing else 0
            longest = max(longest, run)
        if longest > limits["max_gap_days"]:
            report.errors.append(f"gap of {longest} trading days in a row")
        elif longest:
            report.warnings.append(f"{missing.sum()} missing trading days")

        extra = int((~frame.index[frame.index <= calendar[-1]].isin(calendar)
                     & (frame.index[frame.index <= calendar[-1]] >= calendar[0])).sum())
        if extra:
            report.warnings.append(f"{extra} prices on days SPY did not trade")

        behind = int((calendar > frame.index[-1]).sum())
        if behind > limits["max_days_behind"]:
            report.errors.append(f"newest price is {behind} trading days old")
        elif behind:
            report.warnings.append(f"newest price is {behind} trading days behind SPY")

    return report
