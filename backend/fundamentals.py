"""Turns reported company numbers into ratios such as price/earnings.

Only reports filed BEFORE the chosen day are used. A report filed on the day
itself often comes out after the market closes, so it counts from the next day.

"Last 12 months" is worked out like this, because companies report the year so far:
    last full year + this year so far - the same part of last year
"""

from dataclasses import dataclass
from datetime import date

import pandas as pd
from sqlalchemy import select

from backend import db, edgar
from backend.config import SETTINGS

METRICS = ["price_earnings", "price_sales", "revenue_growth", "profit_margin",
           "return_on_equity", "debt_equity", "free_cash_flow"]

# One "share" in Berkshire's reports is a class A share, worth 1,500 class B shares.
# Multiplying by the class B price would give nonsense.
SHARES_DO_NOT_MATCH_PRICE = {"BRK-B", "BRK-A"}


@dataclass
class Metric:
    value: float | None = None
    period_end: date | None = None
    filed: date | None = None
    note: str = ""


@dataclass
class Number:
    value: float
    end: pd.Timestamp
    filed: pd.Timestamp


def load_reports(engine, ticker: str, as_of: date) -> pd.DataFrame:
    """Everything the public could see on `as_of`, with the newest version of each number."""
    table = db.fundamentals
    query = (select(table.c.tag, table.c.value, table.c.period_start,
                    table.c.period_end, table.c.filed_date)
             .where(table.c.ticker == ticker, table.c.filed_date < as_of)
             .order_by(table.c.filed_date, table.c.id))
    with engine.connect() as connection:
        rows = connection.execute(query).all()
    frame = pd.DataFrame(rows, columns=["tag", "value", "start", "end", "filed"])
    for column in ["start", "end", "filed"]:
        frame[column] = pd.to_datetime(frame[column])
    frame = frame.drop_duplicates(["tag", "start", "end"], keep="last")
    frame["days"] = (frame["end"] - frame["start"]).dt.days
    return frame


def _near(dates: pd.Series, target: pd.Timestamp, days: int = 10) -> pd.Series:
    return (dates - target).abs() <= pd.Timedelta(days=days)


def last_12_months(reports: pd.DataFrame, tag: str, end: pd.Timestamp) -> Number | None:
    """Total for the 12 months ending on (or within 10 days of) `end`, or None."""
    rows = reports[(reports["tag"] == tag) & reports["days"].notna()]
    full_years = rows[rows["days"].between(350, 380)]

    match = full_years[_near(full_years["end"], end)]
    if not match.empty:
        row = match.sort_values("end").iloc[-1]
        return Number(row["value"], row["end"], row["filed"])

    so_far = rows[_near(rows["end"], end) & (rows["days"] < 350)]
    if so_far.empty:
        return None
    this_year = so_far.sort_values("days").iloc[-1]  # the longest is the year so far
    last_year = full_years[_near(full_years["end"], this_year["start"])]
    same_part = rows[_near(rows["end"], this_year["end"] - pd.DateOffset(years=1))
                     & _near(rows["start"], this_year["start"] - pd.DateOffset(years=1))]
    if last_year.empty or same_part.empty:
        return None
    total = last_year.iloc[-1]["value"] + this_year["value"] - same_part.iloc[-1]["value"]
    return Number(total, this_year["end"], this_year["filed"])


def _fresh(reports: pd.DataFrame, as_of: date) -> pd.DataFrame:
    limit = pd.Timestamp(as_of) - pd.Timedelta(days=SETTINGS["facts"]["max_report_age_days"])
    return reports[reports["end"] >= limit]


def newest_12_months(reports, tags: list[str], as_of: date) -> tuple[str, Number] | None:
    """Try each tag and return the most recent total. Earlier tags win a tie."""
    best = None
    fresh = _fresh(reports, as_of)
    for tag in tags:
        for end in sorted(fresh.loc[fresh["tag"] == tag, "end"].unique(), reverse=True):
            total = last_12_months(reports, tag, end)
            if total:
                if best is None or total.end > best[1].end:
                    best = (tag, total)
                break
    return best


def newest_snapshot(reports, tags: list[str], as_of: date) -> Number | None:
    """Most recent value of something measured on one day, such as equity."""
    fresh = _fresh(reports, as_of)
    best = None
    for tag in tags:
        rows = fresh[(fresh["tag"] == tag) & fresh["start"].isna()].sort_values("end")
        if not rows.empty and (best is None or rows.iloc[-1]["end"] > best.end):
            row = rows.iloc[-1]
            best = Number(row["value"], row["end"], row["filed"])
    return best


def total_debt(reports: pd.DataFrame, day: pd.Timestamp) -> float | None:
    """Add up the debt lines reported for one day. None if there aren't any."""
    rows = reports[reports["start"].isna() & (reports["end"] == day)]
    found = dict(zip(rows["tag"], rows["value"]))

    short = found.get("ShortTermBorrowings", found.get("CommercialPaper", 0.0))
    for long_part, current_part in [
        ("LongTermDebtNoncurrent", "LongTermDebtCurrent"),
        ("LongTermDebtAndCapitalLeaseObligations", "LongTermDebtAndCapitalLeaseObligationsCurrent"),
    ]:
        if long_part in found:
            if "DebtCurrent" in found:  # already includes all short-term debt
                return found[long_part] + found["DebtCurrent"]
            return found[long_part] + found.get(current_part, 0.0) + short
    if "LongTermDebt" in found:  # already includes the part due within a year
        return found["LongTermDebt"] + short
    return None


def join_net_income(reports: pd.DataFrame) -> pd.DataFrame:
    """Treat the net income names as one series, preferring the first name for each period."""
    order = {tag: n for n, tag in enumerate(edgar.NET_INCOME)}
    income = reports[reports["tag"].isin(order)]
    income = (income.assign(order=income["tag"].map(order)).sort_values("order")
              .drop_duplicates(["start", "end"]).drop(columns="order").assign(tag="NetIncome"))
    return pd.concat([reports, income], ignore_index=True)


def share_count(reports: pd.DataFrame, as_of: date) -> Number | None:
    """Newest share count, checked against the number on the report's front page.

    A few companies report the main count in millions by mistake, which would make the
    price/earnings ratio a million times too small.
    """
    fresh = _fresh(reports, as_of)
    rows = fresh[fresh["tag"].isin(edgar.SHARES) & (fresh["value"] > 0)]
    diluted = None
    if not rows.empty:
        row = rows.sort_values(["end", "days"], ascending=[True, False]).iloc[-1]
        diluted = Number(row["value"], row["end"], row["filed"])
    cover = newest_snapshot(reports, [edgar.COVER_SHARES], as_of)
    if diluted and cover:
        return diluted if 0.5 < diluted.value / cover.value < 2 else cover
    if diluted and diluted.value < 1_000_000:
        return None  # impossibly few for a listed company, and nothing to check it against
    return diluted or cover


def split_factor(splits: pd.Series, after: pd.Timestamp) -> float | None:
    """How many of today's shares one share became after a report was filed.

    Yahoo also records spin-offs as odd splits such as 1.281. Those don't change the
    share count in a way we can know, so we return None instead of guessing.
    """
    factor = 1.0
    for split in splits[(splits.index > after) & (splits != 1)]:
        ratio = split if split > 1 else 1 / split
        if ratio < 1.45 or abs(ratio * 2 - round(ratio * 2)) > 0.02:
            return None
        factor *= split
    return factor


def market_value(ticker, reports, prices: pd.DataFrame, as_of: date) -> tuple[float | None, str]:
    """Share price x number of shares, plus a reason if it can't be worked out."""
    if ticker in SHARES_DO_NOT_MATCH_PRICE:
        return None, "reported share count is for a different share class"
    shares = share_count(reports, as_of)
    if not shares:
        return None, "no recent share count"
    # Stored prices are adjusted for every split up to today, so the count must be too.
    factor = split_factor(prices["split"], shares.filed)
    if factor is None:
        return None, "a spin-off or unusual split happened after the last report"
    price = prices.loc[prices.index <= pd.Timestamp(as_of), "close"].iloc[-1]
    return float(price * shares.value * factor), ""


def compute_fundamentals(engine, ticker: str, prices: pd.DataFrame, as_of: date) -> dict[str, Metric]:
    """Return every metric. One that can't be calculated has value None and a reason."""
    reports = load_reports(engine, ticker, as_of)
    if reports.empty:
        return {name: Metric(note="no company reports available") for name in METRICS}
    if _fresh(reports, as_of).empty:
        newest = reports.loc[reports["tag"] != edgar.COVER_SHARES, "end"].max().date()
        return {name: Metric(note=f"the SEC's data has nothing newer than {newest}") for name in METRICS}
    reports = join_net_income(reports)

    revenue = newest_12_months(reports, edgar.REVENUE, as_of)
    income = newest_12_months(reports, ["NetIncome"], as_of)
    all_profit = income is None
    if all_profit:
        income = newest_12_months(reports, [edgar.ALL_PROFIT], as_of)
    cash = newest_12_months(reports, edgar.OPERATING_CASH, as_of)
    equity = newest_snapshot(reports, edgar.EQUITY, as_of)
    value, value_problem = market_value(ticker, reports, prices, as_of)

    def metric(number: float, *sources: Number) -> Metric:
        return Metric(float(number), max(s.end for s in sources).date(),
                      max(s.filed for s in sources).date())

    def with_profit(m: Metric) -> Metric:
        m.note = "uses reported profit, which can include one-off gains or losses"
        if all_profit:
            m.note += " and other owners' share"
        return m

    def missing(reason: str) -> Metric:
        return Metric(note=reason)

    def same_period(a: Number, b: Number) -> bool:
        return abs((a.end - b.end).days) <= 10

    out = {}
    if not income:
        out["price_earnings"] = missing("no recent net income reported")
    elif value is None:
        out["price_earnings"] = missing(value_problem)
    elif income[1].value <= 0:
        out["price_earnings"] = missing("the company lost money, so the ratio has no meaning")
    else:
        out["price_earnings"] = with_profit(metric(value / income[1].value, income[1]))

    if not revenue or revenue[1].value <= 0:
        for name in ["price_sales", "revenue_growth", "profit_margin"]:
            out[name] = missing("no recent revenue reported in a standard form")
    else:
        tag, sales = revenue
        out["price_sales"] = missing(value_problem) if value is None else metric(value / sales.value, sales)
        year_ago = last_12_months(reports, tag, sales.end - pd.DateOffset(years=1))
        out["revenue_growth"] = (metric(sales.value / year_ago.value - 1, sales)
                                 if year_ago and year_ago.value > 0
                                 else missing("no matching revenue from a year earlier"))
        out["profit_margin"] = (with_profit(metric(income[1].value / sales.value, income[1], sales))
                                if income and same_period(income[1], sales)
                                else missing("no net income for the same period as revenue"))

    if not equity:
        out["return_on_equity"] = out["debt_equity"] = missing("no recent equity reported")
    elif equity.value <= 0:
        out["return_on_equity"] = out["debt_equity"] = missing(
            "equity is negative, so the ratio has no meaning")
    else:
        out["return_on_equity"] = (with_profit(metric(income[1].value / equity.value, income[1], equity))
                                   if income and same_period(income[1], equity)
                                   else missing("no net income for the same period as equity"))
        debt = total_debt(reports, equity.end)
        out["debt_equity"] = (missing("debt not reported in a standard form") if debt is None
                              else metric(debt / equity.value, equity))

    spending = None
    if cash:
        spending = next((s for s in (last_12_months(reports, tag, cash[1].end)
                                     for tag in edgar.CAPITAL_SPENDING) if s), None)
    out["free_cash_flow"] = (metric(cash[1].value - spending.value, cash[1], spending) if spending
                             else missing("no matching cash flow and capital spending"))
    return {name: out[name] for name in METRICS}
