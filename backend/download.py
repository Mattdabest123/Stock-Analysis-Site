"""Download, check and save prices.

    python -m backend.download              everything in stocks.txt
    python -m backend.download AAPL MSFT    only these
    python -m backend.download --force      download again even if up to date
    python -m backend.download --status     show what is in the database
"""

import argparse
import sys
import time

from backend import db
from backend.checks import check_prices
from backend.config import SETTINGS, read_stock_list
from backend.providers import RateLimitError, get_prices


def download_all(engine, tickers: list[str], force: bool = False, pause: float = 0.3) -> bool:
    """Download each ticker. Returns True if every one is now saved and up to date."""
    provider = SETTINGS["prices"]["provider"]
    benchmark = SETTINGS["prices"]["benchmark"]

    # SPY comes first: its dates are the calendar every other stock is checked against.
    print(f"Downloading from {provider}\n")
    try:
        spy = get_prices(benchmark)
    except RateLimitError as error:
        print(f"{error}. Wait an hour and run the same command again.")
        return False
    report = check_prices(spy)
    _show(benchmark, len(spy), report)
    if not report.ok:
        print(f"\n{benchmark} failed its checks, so nothing else can be checked. Stopping.")
        return False
    db.save_prices(engine, benchmark, spy, provider)
    calendar = spy.index

    saved = db.price_summary(engine).set_index("ticker")
    failed, skipped = [], 0
    todo = [t for t in tickers if t != benchmark]
    for position, ticker in enumerate(todo):
        up_to_date = (ticker in saved.index
                      and saved.loc[ticker, "source"] == provider
                      and saved.loc[ticker, "last"] >= calendar[-1].date())
        if up_to_date and not force:
            skipped += 1
            continue
        try:
            frame = get_prices(ticker)
        except RateLimitError as error:
            print(f"\n{error}, with {len(todo) - position} stocks left to look at.")
            print("Wait an hour and run the same command again. Finished stocks are skipped.")
            return False
        except Exception as error:  # one broken ticker shouldn't stop the others
            print(f"{ticker:6} FAILED   {error}")
            failed.append(ticker)
            continue
        report = check_prices(frame, calendar)
        _show(ticker, len(frame), report)
        if report.ok:
            db.save_prices(engine, ticker, frame, provider)
        else:
            failed.append(ticker)
        time.sleep(pause)

    done = len(todo) - len(failed) - skipped
    print(f"\n{done} saved, {skipped} already up to date, {len(failed)} failed"
          + (f": {', '.join(failed)}" if failed else ""))
    return not failed


def _show(ticker: str, days: int, report) -> None:
    state = "REJECTED" if not report.ok else "warning" if report.warnings else "ok"
    print(f"{ticker:6} {state:8} {days} days")
    for line in report.errors + report.warnings:
        print(f"         - {line}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Download, check and save prices.")
    parser.add_argument("tickers", nargs="*", help="leave empty to use stocks.txt")
    parser.add_argument("--force", action="store_true", help="download even if up to date")
    parser.add_argument("--status", action="store_true", help="show what is saved, then stop")
    args = parser.parse_args()

    engine = db.connect()
    if args.status:
        summary = db.price_summary(engine)
        print("No prices saved yet." if summary.empty else summary.to_string(index=False))
        return
    tickers = [t.upper() for t in args.tickers] or read_stock_list()
    if not download_all(engine, tickers, force=args.force):
        sys.exit(1)


if __name__ == "__main__":
    main()
