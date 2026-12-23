"""Database tables, and the functions that save and load prices.

We describe tables with SQLAlchemy instead of writing SQL by hand, so the same
code works with SQLite now and PostgreSQL later.
"""

from datetime import datetime, timezone

import pandas as pd
from sqlalchemy import (
    JSON, Boolean, Column, Date, DateTime, Float, ForeignKey, Integer, MetaData,
    String, Table, UniqueConstraint, create_engine, delete, event, func, insert, select,
)
from sqlalchemy.engine import make_url

from backend.config import ROOT, SETTINGS

metadata = MetaData()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


prices = Table(
    "prices", metadata,
    Column("ticker", String(12), primary_key=True),
    Column("date", Date, primary_key=True),
    Column("close", Float, nullable=False),   # adjusted for splits, NOT for dividends
    Column("volume", Float, nullable=False),  # adjusted for splits
    # 1 on normal days, 4 on the day of a 4-for-1 split
    Column("split", Float, nullable=False, default=1.0, server_default="1"),
    Column("source", String(20), nullable=False),
)

# Numbers exactly as companies reported them. Ratios are calculated when needed.
fundamentals = Table(
    "fundamentals", metadata,
    Column("id", Integer, primary_key=True),
    Column("ticker", String(12), nullable=False, index=True),
    Column("tag", String(100), nullable=False),  # the SEC's name for the number
    Column("value", Float, nullable=False),
    Column("period_start", Date),  # empty for a snapshot such as debt
    Column("period_end", Date, nullable=False),
    Column("filed_date", Date, nullable=False),  # when the public could first see it
    Column("filing_id", String(30), nullable=False),
)

fact_sheets = Table(
    "fact_sheets", metadata,
    Column("id", Integer, primary_key=True),
    Column("ticker", String(12), nullable=False, index=True),
    Column("as_of", Date, nullable=False),
    Column("facts", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, default=now_utc),
)

debates = Table(
    "debates", metadata,
    Column("id", Integer, primary_key=True),
    Column("ticker", String(12), nullable=False, index=True),
    Column("as_of", Date, nullable=False),
    Column("fact_sheet_id", ForeignKey("fact_sheets.id"), nullable=False),
    Column("facts", JSON, nullable=False),  # the fact sheet plus Quant's own facts
    Column("status", String(10), nullable=False, default="running"),  # running, done or failed
    Column("error", String(500)),
    Column("probability", Float),  # empty until the debate finishes
    Column("verdict", String(10)),
    Column("result", JSON),  # weights, the judge's scores and so on
    Column("created_at", DateTime(timezone=True), nullable=False, default=now_utc),
)

messages = Table(
    "messages", metadata,
    Column("id", Integer, primary_key=True),
    Column("debate_id", ForeignKey("debates.id"), nullable=False, index=True),
    Column("round", Integer, nullable=False),
    Column("bot", String(20), nullable=False),
    Column("model_name", String(80), nullable=False),
    Column("prompt_version", String(20), nullable=False),
    Column("content", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, default=now_utc),
)

# One row for every paid AI call, including ones whose answer we couldn't use.
ai_calls = Table(
    "ai_calls", metadata,
    Column("id", Integer, primary_key=True),
    Column("debate_id", ForeignKey("debates.id"), index=True),
    Column("model_name", String(80), nullable=False),
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("cost_usd", Float, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, default=now_utc),
)

# Predictions are written once and never edited. Grades go in `results` instead.
predictions = Table(
    "predictions", metadata,
    Column("id", Integer, primary_key=True),
    Column("ticker", String(12), nullable=False),
    Column("made_on", Date, nullable=False),
    # quant, value, news, risk, average or verdict. "direction" predicts a higher price instead.
    Column("predictor", String(20), nullable=False),
    # "before" or "after" the debate, or "alone" for forecasts made without one
    Column("stage", String(10), nullable=False),
    Column("probability", Float, nullable=False),
    Column("price", Float, nullable=False),
    Column("benchmark_price", Float, nullable=False),
    Column("model_name", String(80), nullable=False),
    Column("prompt_version", String(20), nullable=False),
    Column("debate_id", ForeignKey("debates.id")),
    Column("created_at", DateTime(timezone=True), nullable=False, default=now_utc),
    UniqueConstraint("ticker", "made_on", "predictor", "stage"),
)

results = Table(
    "results", metadata,
    Column("prediction_id", ForeignKey("predictions.id"), primary_key=True),
    Column("graded_on", Date, nullable=False),
    Column("stock_return", Float, nullable=False),
    Column("benchmark_return", Float, nullable=False),
    Column("beat_benchmark", Boolean, nullable=False),
)

job_runs = Table(
    "job_runs", metadata,
    Column("id", Integer, primary_key=True),
    Column("started_at", DateTime(timezone=True), nullable=False, default=now_utc),
    Column("finished_at", DateTime(timezone=True)),
    Column("ok", Boolean, nullable=False, default=False),
    Column("summary", String(2000)),
)


def connect(url: str | None = None):
    """Open the database and create any tables that don't exist yet."""
    url = make_url(url or SETTINGS["database"]["url"])
    is_sqlite = url.get_backend_name() == "sqlite"
    if is_sqlite and url.database and url.database != ":memory:":
        path = ROOT / url.database  # an absolute path stays as it is
        path.parent.mkdir(parents=True, exist_ok=True)
        url = url.set(database=str(path))
    engine = create_engine(url)
    if is_sqlite:
        # SQLite ignores links between tables unless we ask it to check them.
        @event.listens_for(engine, "connect")
        def turn_on_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
    metadata.create_all(engine)
    return engine


def save_prices(engine, ticker: str, frame: pd.DataFrame, source: str) -> None:
    """Replace a ticker's whole price history.

    We replace instead of adding new days because a new split changes every
    older split-adjusted price. Both steps happen in one transaction: if the
    second fails, the old prices are kept.
    """
    rows = [
        {"ticker": ticker, "date": day.date(), "close": float(close),
         "volume": float(volume), "split": float(split), "source": source}
        for day, close, volume, split in zip(frame.index, frame["close"],
                                             frame["volume"], frame["split"])
    ]
    if not rows:
        raise ValueError(f"No prices to save for {ticker}")
    with engine.begin() as connection:
        connection.execute(delete(prices).where(prices.c.ticker == ticker))
        connection.execute(insert(prices), rows)


def load_prices(engine, ticker: str) -> pd.DataFrame:
    """Return a table of close, volume and split, with the date as the index."""
    query = (select(prices.c.date, prices.c.close, prices.c.volume, prices.c.split)
             .where(prices.c.ticker == ticker).order_by(prices.c.date))
    with engine.connect() as connection:
        rows = connection.execute(query).all()
    frame = pd.DataFrame(rows, columns=["date", "close", "volume", "split"])
    frame["date"] = pd.to_datetime(frame["date"])
    return frame.set_index("date")


def price_summary(engine) -> pd.DataFrame:
    """One row per ticker: how many days we have, from when to when, and the source."""
    query = (select(prices.c.ticker, func.count().label("days"),
                    func.min(prices.c.date).label("first"),
                    func.max(prices.c.date).label("last"),
                    func.max(prices.c.source).label("source"))
             .group_by(prices.c.ticker).order_by(prices.c.ticker))
    with engine.connect() as connection:
        rows = connection.execute(query).all()
    return pd.DataFrame(rows, columns=["ticker", "days", "first", "last", "source"])
