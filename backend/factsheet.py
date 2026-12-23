"""Builds the fact sheet: the only facts the bots are allowed to use.

    python -m backend.factsheet AAPL             build it (or show today's saved one)
    python -m backend.factsheet AAPL --refresh   build it again
    python -m backend.factsheet AAPL --json      show exactly what the bots will get

F01 to F17 always mean the same thing for every stock. Headlines start at F18.
"""

import argparse
import json
import math
import sys
from datetime import date

from sqlalchemy import insert, select

from backend import db, edgar, fundamentals, news, signals
from backend.config import SETTINGS

MISSING = "missing"


def percent(value: float) -> str:
    return f"{value:+.1%}"


def plain_percent(value: float) -> str:
    return f"{value:.1%}"


def number(value: float) -> str:
    return f"{value:.2f}"


def signed_number(value: float) -> str:
    return f"{value:+.2f}"


def dollars(value: float) -> str:
    size, word = (1e9, "billion") if abs(value) >= 1e9 else (1e6, "million")
    return f"{'-' if value < 0 else ''}${abs(value) / size:,.1f} {word}"


# (ID, key, name, how to write it)
PRICE_FACTS = [
    ("F01", "momentum_12m", "12-month momentum vs SPY, skipping the last 21 trading days", percent),
    ("F02", "momentum_6m", "6-month momentum vs SPY, skipping the last 21 trading days", percent),
    ("F03", "return_1m", "Last 21 trading days' return vs SPY", percent),
    ("F04", "distance_200d", "Distance from the 200-day average", percent),
    ("F05", "distance_52w_high", "Distance below the 52-week high", percent),
    ("F06", "volatility", "Volatility, yearly", plain_percent),
    ("F07", "volume_trend", "Volume trend, ln(20-day / 120-day average)", signed_number),
]
COMPANY_FACTS = [
    ("F08", "price_earnings", "Price/earnings, last 12 months", number),
    ("F09", "price_sales", "Price/sales, last 12 months", number),
    ("F10", "revenue_growth", "Revenue growth, last 12 months vs the 12 before", percent),
    ("F11", "profit_margin", "Profit margin, last 12 months", percent),
    ("F12", "return_on_equity", "Return on equity, last 12 months", percent),
    ("F13", "debt_equity", "Debt/equity", number),
    ("F14", "free_cash_flow", "Free cash flow, last 12 months", dollars),
]
RISK_FACTS = [
    ("F15", "worst_drop", "Worst drop from a high in the past year", percent),
    ("F16", "beta", "Beta vs SPY, past year", number),
]


def make_fact(fact_id, group, key, name, value, write, note="", **extra) -> dict:
    """One fact. `text` is the only way it may be quoted; `value` is the exact number."""
    if value is None or not math.isfinite(value):
        return {"id": fact_id, "group": group, "key": key, "name": name, "value": None,
                "text": MISSING, "note": note or "not enough data"}
    return {"id": fact_id, "group": group, "key": key, "name": name, "value": value,
            "text": write(value), "note": note, **extra}


def build_fact_sheet(engine, ticker: str) -> tuple[dict, list[str]]:
    """Return the fact sheet and a list of downloads that failed."""
    benchmark = SETTINGS["prices"]["benchmark"]
    stock, spy = db.load_prices(engine, ticker), db.load_prices(engine, benchmark)
    if stock.empty or spy.empty:
        raise ValueError(f"No saved prices for {ticker}. Run: python -m backend.download {ticker}")
    stock, spy = signals.shared_days(stock, spy)
    as_of = stock.index[-1].date()
    problems, facts = [], []

    latest = signals.compute_signals(stock, spy).iloc[-1]
    for fact_id, key, name, write in PRICE_FACTS:
        facts.append(make_fact(fact_id, "price", key, name, float(latest[key]), write))

    try:
        edgar.update_fundamentals(engine, ticker)
    except Exception as error:  # carry on with any reports saved earlier
        problems.append(f"Company reports: {error}")
    company = fundamentals.compute_fundamentals(engine, ticker, stock, as_of)
    for fact_id, key, name, write in COMPANY_FACTS:
        m = company[key]
        dates = {"period_end": m.period_end.isoformat(), "filed": m.filed.isoformat()} if m.filed else {}
        facts.append(make_fact(fact_id, "company", key, name, m.value, write, m.note, **dates))

    risk = {"worst_drop": signals.worst_drop(stock), "beta": signals.beta(stock, spy)}
    for fact_id, key, name, write in RISK_FACTS:
        facts.append(make_fact(fact_id, "risk", key, name, risk[key], write))

    earnings, headlines = None, []
    try:
        earnings = news.get_next_earnings(ticker, as_of)
    except Exception as error:
        problems.append(f"Next earnings date: {error}")
    facts.append({"id": "F17", "group": "news", "key": "next_earnings", "name": "Next earnings date",
                  "value": None, "text": earnings[0].isoformat() if earnings else MISSING,
                  "note": "" if earnings and not earnings[1] else
                          "estimate, not confirmed" if earnings else "no date found"})
    try:
        headlines = news.get_headlines(ticker, as_of)
    except Exception as error:
        problems.append(f"Headlines: {error}")
    for position, headline in enumerate(headlines):
        facts.append({"id": f"F{18 + position}", "group": "news", "key": "headline",
                      "name": "Headline", "value": None, "text": headline["title"], "note": "",
                      "source": headline["source"], "date": headline["date"], "untrusted": True})
    if not headlines:
        facts.append({"id": "F18", "group": "news", "key": "headline", "name": "Headlines",
                      "value": None, "text": MISSING, "note": f"no headlines found from the {SETTINGS['facts']['news_days']} days "
                                                   "before this price"})

    sheet = {"ticker": ticker, "as_of": as_of.isoformat(), "benchmark": benchmark,
             "price": round(float(stock["close"].iloc[-1]), 2),
             "benchmark_price": round(float(spy["close"].iloc[-1]), 2), "facts": facts}
    return sheet, problems


def load_saved(engine, ticker: str, as_of: date) -> dict | None:
    table = db.fact_sheets
    query = (select(table.c.facts).where(table.c.ticker == ticker, table.c.as_of == as_of)
             .order_by(table.c.id.desc()).limit(1))
    with engine.connect() as connection:
        return connection.execute(query).scalar()


def get_fact_sheet(engine, ticker: str, refresh: bool = False) -> tuple[dict, list[str]]:
    """Return the saved sheet for the newest price date, or build and save one.

    A sheet with failed downloads is returned but not saved, so the next try can fix it.
    """
    stock = db.load_prices(engine, ticker)
    if not refresh and not stock.empty:
        saved = load_saved(engine, ticker, stock.index[-1].date())
        if saved:
            return saved, []
    sheet, problems = build_fact_sheet(engine, ticker)
    if not problems:
        with engine.begin() as connection:
            connection.execute(insert(db.fact_sheets).values(
                ticker=ticker, as_of=date.fromisoformat(sheet["as_of"]), facts=sheet))
    return sheet, problems


def describe(fact: dict) -> str:
    """Write one fact as a line, such as `F01: 12-month momentum ... = +20.9%`."""
    if fact.get("untrusted"):
        return f'{fact["id"]}: {fact["date"]}, {fact["source"]}: "{fact["text"]}"'
    line = f'{fact["id"]}: {fact["name"]} = {fact["text"]}'
    details = [fact["note"]] if fact["note"] else []
    if fact.get("filed"):
        details.append(f'period to {fact["period_end"]}, filed {fact["filed"]}')
    return line + (f" ({'; '.join(details)})" if details else "")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build one stock's fact sheet.")
    parser.add_argument("ticker")
    parser.add_argument("--refresh", action="store_true", help="build it again")
    parser.add_argument("--json", action="store_true", help="show the JSON")
    args = parser.parse_args()

    try:
        sheet, problems = get_fact_sheet(db.connect(), args.ticker.upper(), args.refresh)
    except ValueError as error:
        sys.exit(str(error))
    if args.json:
        print(json.dumps(sheet, indent=2, ensure_ascii=False))
    else:
        print(f'{sheet["ticker"]} on {sheet["as_of"]}: ${sheet["price"]:,.2f}   '
              f'({sheet["benchmark"]} ${sheet["benchmark_price"]:,.2f})')
        group = None
        for fact in sheet["facts"]:
            if fact["group"] != group:
                group = fact["group"]
                print(f"\n{group.upper()}")
            print("  " + describe(fact))
    if problems:
        print("\nSome downloads failed, so this sheet was not saved:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
