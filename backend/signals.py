"""Calculates the seven price signals and the two price-based risk numbers.

Every signal on a given day uses only that day's prices and earlier ones. Stage 3
trains the Quant model with this same code, so the model and the live site can't
end up calculating a signal in two different ways.
"""

import numpy as np
import pandas as pd

YEAR = 252  # trading days in a year
HALF_YEAR = 126
MONTH = 21

SIGNALS = ["momentum_12m", "momentum_6m", "return_1m", "distance_200d",
           "distance_52w_high", "volatility", "volume_trend"]


def shared_days(stock: pd.DataFrame, spy: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Keep only days when both traded, so "21 days ago" is the same date for both."""
    days = stock.index.intersection(spy.index)
    return stock.loc[days], spy.loc[days]


def compute_signals(stock: pd.DataFrame, spy: pd.DataFrame) -> pd.DataFrame:
    """Return one row per day and one column per signal.

    A signal is empty (NaN) until there is enough history to calculate it.
    """
    stock, spy = shared_days(stock, spy)
    close, market, volume = stock["close"], spy["close"], stock["volume"]

    def return_vs_spy(start: int, end: int) -> pd.Series:
        """Return from `start` days ago to `end` days ago, minus SPY's."""
        return (close.shift(end) / close.shift(start)) - (market.shift(end) / market.shift(start))

    daily_returns = close / close.shift(1) - 1
    recent_volume = volume.rolling(20).mean()
    normal_volume = volume.rolling(120).mean()
    volume_ratio = (recent_volume / normal_volume).where(lambda ratio: ratio > 0)

    return pd.DataFrame({
        "momentum_12m": return_vs_spy(YEAR, MONTH),
        "momentum_6m": return_vs_spy(HALF_YEAR, MONTH),
        "return_1m": return_vs_spy(MONTH, 0),
        "distance_200d": close / close.rolling(200).mean() - 1,
        "distance_52w_high": close / close.rolling(YEAR).max() - 1,
        "volatility": daily_returns.rolling(63).std() * np.sqrt(YEAR),
        "volume_trend": np.log(volume_ratio),
    })[SIGNALS]


def worst_drop(stock: pd.DataFrame) -> float:
    """Biggest fall from a high to a later low in the past year, such as -0.25."""
    close = stock["close"].tail(YEAR)
    if len(close) < YEAR:
        return float("nan")
    return float((close / close.cummax() - 1).min())


def beta(stock: pd.DataFrame, spy: pd.DataFrame) -> float:
    """How much the stock tends to move when SPY moves 1%, over the past year."""
    stock, spy = shared_days(stock, spy)
    returns = pd.DataFrame({"stock": stock["close"], "spy": spy["close"]}).pct_change().tail(YEAR)
    if len(returns) < YEAR or returns.isna().any().any() or returns["spy"].var() == 0:
        return float("nan")
    return float(returns["stock"].cov(returns["spy"]) / returns["spy"].var())
