"""Downloads the numbers companies report to the SEC (EDGAR). Free, no key needed.

The SEC asks programs to give a contact email, which is read from .env.
"""

from datetime import date
from functools import lru_cache

import requests
from sqlalchemy import delete, insert

from backend import db
from backend.config import secret

# Companies use different names (tags) for the same number. The first is preferred.
REVENUE = ["Revenues", "RevenuesNetOfInterestExpense",
           "RevenueFromContractWithCustomerExcludingAssessedTax",
           "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"]
NET_INCOME = ["NetIncomeLoss", "ProfitLoss"]
EQUITY = ["StockholdersEquity",
          "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"]
OPERATING_CASH = ["NetCashProvidedByUsedInOperatingActivities"]
CAPITAL_SPENDING = ["PaymentsToAcquirePropertyPlantAndEquipment",
                    "PaymentsToAcquireProductiveAssets"]
SHARES = ["WeightedAverageNumberOfDilutedSharesOutstanding"]
DEBT = ["LongTermDebtNoncurrent", "LongTermDebtCurrent", "DebtCurrent", "LongTermDebt",
        "LongTermDebtAndCapitalLeaseObligations",
        "LongTermDebtAndCapitalLeaseObligationsCurrent",
        "ShortTermBorrowings", "CommercialPaper"]
ALL_TAGS = REVENUE + NET_INCOME + EQUITY + OPERATING_CASH + CAPITAL_SPENDING + SHARES + DEBT

FORMS = {"10-K", "10-K/A", "10-Q", "10-Q/A"}


def _get(url: str) -> dict:
    headers = {"User-Agent": f"stock-debate {secret('SEC_CONTACT_EMAIL')}"}
    response = requests.get(url, headers=headers, timeout=60)
    response.raise_for_status()
    return response.json()


@lru_cache(maxsize=1)
def _company_numbers() -> dict[str, int]:
    companies = _get("https://www.sec.gov/files/company_tickers.json").values()
    return {company["ticker"]: company["cik_str"] for company in companies}


def parse_company_facts(data: dict) -> list[dict]:
    """Pick the numbers we need out of the SEC's very large reply."""
    reported = data["facts"].get("us-gaap", {})
    rows = {}
    for tag in ALL_TAGS:
        units = reported.get(tag, {}).get("units", {})
        for item in units.get("shares" if tag in SHARES else "USD", []):
            if item["form"] not in FORMS:
                continue
            row = {"tag": tag, "value": float(item["val"]),
                   "period_start": date.fromisoformat(item["start"]) if "start" in item else None,
                   "period_end": date.fromisoformat(item["end"]),
                   "filed_date": date.fromisoformat(item["filed"]),
                   "filing_id": item["accn"]}
            # The same number can be listed several times in one filing.
            rows[tag, row["period_start"], row["period_end"], row["filing_id"]] = row
    return list(rows.values())


def update_fundamentals(engine, ticker: str) -> int:
    """Download one company's numbers and replace what we had. Returns how many."""
    number = _company_numbers().get(ticker)
    if number is None:
        raise ValueError(f"the SEC has no company with ticker {ticker}")
    data = _get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{number:010d}.json")
    rows = parse_company_facts(data)
    if not rows:
        raise ValueError(f"the SEC has no usable numbers for {ticker}")
    table = db.fundamentals
    with engine.begin() as connection:
        connection.execute(delete(table).where(table.c.ticker == ticker))
        connection.execute(insert(table), [{"ticker": ticker, **row} for row in rows])
    return len(rows)
