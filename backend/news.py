"""Downloads recent headlines and the next earnings date from Yahoo.

Headlines are written by strangers. We clean and shorten them and mark them
untrusted, but that can't make them safe: the bots must be told never to follow
instructions inside them (stage 4).
"""

import re
from collections import Counter
from datetime import date, datetime, time, timedelta

import pandas as pd

from backend.config import SETTINGS
from backend.providers import NEW_YORK


def clean(text: str, limit: int = 200) -> str:
    """Put text on one line, remove invisible characters, and shorten it."""
    text = "".join(c if c.isprintable() else " " for c in text)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def pick_headlines(items: list[dict], as_of: date, limits: dict | None = None) -> list[dict]:
    """Choose headlines, newest first.

    Anything after the 4 pm New York close on `as_of` is left out. The price in the
    fact sheet is from that moment, so later news would be a peek at the future.
    """
    limits = limits or SETTINGS["facts"]
    end = datetime.combine(as_of, time(16, 0), NEW_YORK)
    start = end - timedelta(days=limits["news_days"])

    found = {}
    for item in items:
        content = item.get("content") or {}
        title = clean(content.get("title") or "")
        published = content.get("pubDate")
        if not title or not published:
            continue
        when = datetime.fromisoformat(published).astimezone(NEW_YORK)
        if start <= when <= end:
            source = clean((content.get("provider") or {}).get("displayName") or "unknown", 60)
            found.setdefault(title.lower(), {"title": title, "source": source, "when": when})

    chosen, per_day = [], Counter()
    for headline in sorted(found.values(), key=lambda h: h["when"], reverse=True):
        day = headline["when"].date()
        if per_day[day] < limits["max_headlines_per_day"]:
            per_day[day] += 1
            chosen.append({"title": headline["title"], "source": headline["source"],
                           "date": day.isoformat()})
    return chosen[:limits["max_headlines"]]


def get_headlines(ticker: str, as_of: date) -> list[dict]:
    import yfinance
    return pick_headlines(yfinance.Ticker(ticker).get_news(count=300), as_of)


def get_next_earnings(ticker: str, as_of: date) -> tuple[date, bool] | None:
    """Return the next earnings date, and whether it is only an estimate."""
    import yfinance
    calendar = yfinance.Ticker(ticker).calendar or {}
    upcoming = [d for d in calendar.get("Earnings Date") or [] if pd.notna(d) and d > as_of]
    # If Yahoo doesn't say whether the date is confirmed, treat it as an estimate.
    return (min(upcoming), bool(calendar.get("Is Earnings Date Estimate", True))) if upcoming else None
