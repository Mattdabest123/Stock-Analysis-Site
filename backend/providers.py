"""Downloads prices. The rest of the app only calls get_prices().

To add another provider, write one function that returns the same table and
add it to PROVIDERS at the bottom.

Every provider returns: index = date, columns = close, volume and split. Close and
volume are adjusted for splits but not for dividends. Split is 1 on normal days.
"""

from datetime import datetime, time
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from backend.config import SETTINGS, secret

NEW_YORK = ZoneInfo("America/New_York")


class RateLimitError(Exception):
    """The provider says we've made too many requests for now."""


def adjust_for_splits(raw: pd.DataFrame) -> pd.DataFrame:
    """Turn raw prices into split-adjusted prices.

    `raw` needs close, volume and split columns. On the day of a 4-for-1 split,
    split is 4; on normal days it is 1. Every price BEFORE a split is divided by
    it, and every volume before it is multiplied.
    """
    # Multiply all splits from each day to the end, then shift by one day so
    # the split day itself isn't adjusted (it already trades at the new price).
    later_splits = raw["split"][::-1].cumprod()[::-1].shift(-1, fill_value=1.0)
    return pd.DataFrame({"close": raw["close"] / later_splits,
                         "volume": raw["volume"] * later_splits,
                         "split": raw["split"].astype(float)})


def _from_tiingo(ticker: str, start: str) -> pd.DataFrame:
    response = requests.get(
        f"https://api.tiingo.com/tiingo/daily/{ticker}/prices",
        params={"startDate": start},
        # The key goes in a header, not the URL, so it can't leak into error messages.
        headers={"Authorization": f"Token {secret('TIINGO_API_KEY')}"},
        timeout=30,
    )
    if response.status_code == 429:
        raise RateLimitError("Tiingo's request limit was reached")
    response.raise_for_status()
    data = response.json()
    if not data:
        raise ValueError(f"Tiingo has no prices for {ticker}")
    raw = pd.DataFrame(data)
    raw.index = pd.to_datetime(raw["date"].str[:10])
    # Tiingo's adjClose also adjusts for dividends, so we adjust for splits ourselves.
    return adjust_for_splits(raw.rename(columns={"splitFactor": "split"}))


def _from_yfinance(ticker: str, start: str) -> pd.DataFrame:
    import yfinance
    from yfinance.exceptions import YFRateLimitError

    try:
        # With auto_adjust=False, "Close" is adjusted for splits but not dividends.
        raw = yfinance.Ticker(ticker).history(start=start, auto_adjust=False)
    except YFRateLimitError as error:
        raise RateLimitError("Yahoo's request limit was reached") from error
    if raw.empty:
        raise ValueError(f"yfinance has no prices for {ticker}")
    frame = raw[["Close", "Volume"]].rename(columns=str.lower)
    frame["split"] = raw["Stock Splits"].replace(0, 1).astype(float)  # Yahoo uses 0 for "none"
    frame.index = pd.to_datetime(frame.index.date)
    return frame


def drop_unfinished_day(frame: pd.DataFrame, now: datetime | None = None) -> pd.DataFrame:
    """Remove the newest row if its closing price isn't final yet.

    That means today's row before 6 pm New York time, or a newest row whose price is
    still empty. Yahoo sometimes lists a day hours before it fills in the price, even
    past midnight. An empty price with later days after it is kept, so that the data
    checks can reject it.
    """
    now = now or datetime.now(NEW_YORK)
    is_today = frame.index == pd.Timestamp(now.date())
    if now.time() < time(18, 0):
        frame = frame[~is_today]
    if len(frame) and pd.isna(frame["close"].iloc[-1]):
        frame = frame.iloc[:-1]
    return frame


PROVIDERS = {"tiingo": _from_tiingo, "yfinance": _from_yfinance}


def get_prices(ticker: str, start: str | None = None) -> pd.DataFrame:
    """Download one ticker's daily prices from the provider chosen in settings.toml."""
    name = SETTINGS["prices"]["provider"]
    if name not in PROVIDERS:
        raise ValueError(f"Unknown provider {name!r}. Choose from {list(PROVIDERS)}")
    frame = PROVIDERS[name](ticker, start or SETTINGS["prices"]["start_date"])
    frame.index.name = "date"
    return drop_unfinished_day(frame)
