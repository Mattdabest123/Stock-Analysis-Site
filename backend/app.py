"""The web server.

    python -m uvicorn backend.app:app

Then open http://127.0.0.1:8000. Addresses starting with /api send data; everything
else is a file from the frontend folder.
"""

import json
import logging
import time
from contextlib import asynccontextmanager
from functools import lru_cache
from threading import Lock, Thread

import pandas as pd
from fastapi import FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select

from backend import ai, db, debate, factsheet, quant
from backend.config import ROOT, SETTINGS, read_stock_names
from backend.signals import SIGNALS, compute_signals, shared_days

GRADES_NEEDED = 50
REUSE_SECONDS = 15 * 60  # how long to keep a fact sheet that had a failed download

log = logging.getLogger("uvicorn.error")
engine = db.connect()


@asynccontextmanager
async def on_start(app):
    debate.close_interrupted(engine)
    yield


app = FastAPI(title="Stock debate", lifespan=on_start)
_incomplete_sheets: dict[str, tuple[float, dict, list[str]]] = {}
_sheet_lock = Lock()


def known(ticker: str) -> str:
    ticker = ticker.upper()
    if ticker not in read_stock_names():
        raise HTTPException(404, f"{ticker} is not in the stock list")
    return ticker


def quant_answer(signals: dict) -> dict | None:
    model = quant.load_model()
    answer = quant.explain(model, signals) if model else None
    return answer and {**answer, "verdict": quant.verdict(answer["probability"])}


def direction_answer(signals: dict) -> dict | None:
    model = quant.load_direction_model()
    answer = quant.explain(model, signals) if model else None
    return answer and {"probability": answer["probability"], "usual": model["usual_rate"],
                       "direction": quant.direction(answer["probability"])}


@lru_cache(maxsize=1)
def _overview(newest, model_changed) -> list[dict]:
    """Quant's answer for every stock. Reused until new prices or a new model arrive."""
    spy = db.load_prices(engine, SETTINGS["prices"]["benchmark"])
    stocks = []
    for ticker, name in read_stock_names().items():
        prices = db.load_prices(engine, ticker)
        if prices.empty:
            continue
        latest = compute_signals(prices.tail(300), spy).iloc[-1]
        answer = quant_answer(latest.to_dict()) or {}
        way = direction_answer(latest.to_dict()) or {}
        stocks.append({"ticker": ticker, "name": name, "price": prices["close"].iloc[-1],
                       "as_of": prices.index[-1].date().isoformat(),
                       "probability": answer.get("probability"), "verdict": answer.get("verdict"),
                       "direction": way.get("direction"), "from": "quant"})
    return stocks


@app.get("/api/stocks")
def all_stocks():
    with engine.connect() as connection:
        newest = connection.execute(
            select(func.max(db.prices.c.date), func.count()).select_from(db.prices)).one()
    changed = quant.MODEL_FILE.stat().st_mtime if quant.MODEL_FILE.exists() else None
    stocks = _overview(tuple(newest), changed)
    # Where today's debate has finished, its verdict replaces Quant's.
    d = db.debates.c
    with engine.connect() as connection:
        verdicts = {(row.ticker, row.as_of.isoformat()): row for row in connection.execute(
            select(d.ticker, d.as_of, d.probability, d.verdict).where(d.status == "done"))}
    merged = []
    for stock in stocks:
        row = verdicts.get((stock["ticker"], stock["as_of"]))
        merged.append({**stock, "probability": row.probability, "verdict": row.verdict, "from": "debate"}
                      if row else stock)
    return {"stocks": merged, "limits": SETTINGS["verdict"]}


def _sheet(ticker: str) -> tuple[dict, list[str]]:
    """Complete sheets are saved in the database. Incomplete ones are kept for a short
    time, so that reloading a page doesn't download everything again."""
    with _sheet_lock:
        kept = _incomplete_sheets.get(ticker)
        if kept and time.monotonic() - kept[0] < REUSE_SECONDS:
            return kept[1], kept[2]
        sheet, problems = factsheet.get_fact_sheet(engine, ticker)
        for problem in problems:
            log.warning("%s: %s", ticker, problem)
        if problems:
            _incomplete_sheets[ticker] = (time.monotonic(), sheet, problems)
        else:
            _incomplete_sheets.pop(ticker, None)
        return sheet, problems


@app.get("/api/stocks/{ticker}/facts")
def stock_facts(ticker: str):
    ticker = known(ticker)
    try:
        sheet, problems = _sheet(ticker)
    except ValueError as error:
        raise HTTPException(404, str(error))
    facts = {fact["key"]: fact for fact in sheet["facts"]}
    signals = {name: facts[name]["value"] if facts[name]["value"] is not None else float("nan")
               for name in SIGNALS}
    answer = quant_answer(signals)
    if answer:
        # Near 50%, multiplying by p(1-p) turns a push in log-odds into percentage points.
        p = answer["probability"]
        answer["pushes"] = [{"fact": facts[name]["id"], "name": facts[name]["name"],
                             "text": facts[name]["text"], "points": push * p * (1 - p) * 100}
                            for name, push in answer["pushes"].items()]
    return {"name": read_stock_names()[ticker], "sheet": sheet, "quant": answer,
            "direction": direction_answer(signals),
            # Only which part failed. Details stay in the server's log.
            "failed": [problem.split(":")[0] for problem in problems]}


@app.get("/api/stocks/{ticker}/chart")
def stock_chart(ticker: str, months: int = 12):
    """Percent change since the start of the period, for the stock and for SPY."""
    ticker = known(ticker)
    if months not in (3, 12, 60):
        raise HTTPException(422, "months must be 3, 12 or 60")
    stock, spy = shared_days(db.load_prices(engine, ticker),
                             db.load_prices(engine, SETTINGS["prices"]["benchmark"]))
    if stock.empty:
        raise HTTPException(404, f"No saved prices for {ticker}")
    start = stock.index[-1] - pd.DateOffset(months=months)
    stock, spy = stock[stock.index >= start], spy[spy.index >= start]

    def change(prices: pd.DataFrame) -> list[float]:
        return (prices["close"] / prices["close"].iloc[0] - 1).round(5).tolist()

    return {"dates": [day.date().isoformat() for day in stock.index],
            "stock": change(stock), "spy": change(spy), "price": stock["close"].round(2).tolist()}


def _debate_state(ticker: str) -> dict:
    """The newest debate and today's spending. The page asks for this while a debate runs."""
    d = debate.newest_debate(engine, ticker)
    if d:
        d = {key: d[key] for key in ("as_of", "status", "error", "probability", "verdict", "result",
                                     "facts", "messages", "cost_usd")}
        d["signal"] = debate.signal(d["probability"]) if d["status"] == "done" else None
    with engine.connect() as connection:
        # Average cost of finished debates, so the page can say what to expect.
        each = (select(func.sum(db.ai_calls.c.cost_usd).label("cost")).join(db.debates)
                .where(db.debates.c.status == "done").group_by(db.debates.c.id).subquery())
        typical = connection.execute(select(func.avg(each.c.cost))).scalar()
    return {"debate": d, "ready": ai.has_credentials(), "typical_cost": typical,
            "spent_today": ai.spent_today(engine), "daily_limit": SETTINGS["ai"]["daily_limit_usd"]}


@app.get("/api/stocks/{ticker}/debate")
def get_debate(ticker: str):
    return _debate_state(known(ticker))


@app.post("/api/stocks/{ticker}/debate")
def start_debate(ticker: str, x_from_site: str | None = Header(default=None)):
    """Start today's debate. This spends money.

    Browsers don't let other websites send our X-From-Site header, so another site
    can't start debates behind your back.
    """
    if not x_from_site:
        raise HTTPException(403, "Debates can only be started from this site")
    ticker = known(ticker)
    try:
        new = debate.start(engine, ticker)
    except (ai.AIError, ValueError) as error:
        raise HTTPException(409, str(error))
    if new:
        Thread(target=debate.run_safely, args=[new], daemon=True).start()
    return _debate_state(ticker)


@app.get("/api/leaderboard")
def leaderboard():
    with engine.connect() as connection:
        saved = connection.execute(select(func.count()).select_from(db.predictions)).scalar()
        rows = connection.execute(select(db.predictions.c.predictor, func.count())
                                  .join(db.results).group_by(db.predictions.c.predictor)).all()
    test = json.loads(quant.BACKTEST_FILE.read_text()) if quant.BACKTEST_FILE.exists() else None
    way = (json.loads(quant.DIRECTION_BACKTEST_FILE.read_text())
           if quant.DIRECTION_BACKTEST_FILE.exists() else None)
    return {"graded": {predictor: count for predictor, count in rows}, "needed": GRADES_NEEDED,
            "saved": saved, "backtest": test, "direction_backtest": way}


app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True))
