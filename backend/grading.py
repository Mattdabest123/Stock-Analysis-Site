"""Grades predictions once 63 trading days have passed, and adds up the scores.

    python -m backend.grading      grade everything that is due (free, no internet)

Predictions are never edited. Each grade is a new row in the `results` table.
"""

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import insert, select

from backend import db, quant
from backend.config import SETTINGS, read_stock_list
from backend.quant import HORIZON
from backend.signals import compute_signals

ALONE = "alone"  # the stage name for forecasts saved for every stock, without a debate
DAYS_FOR_DEBATE_CHECK = 10  # different dates needed before we say if debates help


# --- grading ---

def grade_due(engine) -> tuple[int, list[str]]:
    """Grade every prediction that is old enough. Returns (how many, problems)."""
    p, r = db.predictions, db.results
    query = select(p).where(~select(r.c.prediction_id).where(r.c.prediction_id == p.c.id).exists())
    with engine.connect() as connection:
        waiting = connection.execute(query).mappings().all()
    spy = db.load_prices(engine, SETTINGS["prices"]["benchmark"])["close"]
    grades, problems, prices = [], set(), {}
    for row in waiting:
        ticker, start = row["ticker"], pd.Timestamp(row["made_on"])
        if start not in spy.index:
            problems.add(f"{ticker}: SPY has no price for {row['made_on']}")
            continue
        due = spy.index.get_loc(start) + HORIZON
        if due >= len(spy):
            continue  # not old enough yet
        end = spy.index[due]
        if ticker not in prices:
            prices[ticker] = db.load_prices(engine, ticker)["close"]
        stock = prices[ticker]
        if start not in stock.index or end not in stock.index:
            problems.add(f"{ticker}: no price for {row['made_on']} or {end.date()}, so it can't be graded")
            continue
        # Both prices come from today's history, not from the saved prediction. If the stock
        # split in between, the history is adjusted for it and the saved price is not.
        stock_return = float(stock[end] / stock[start] - 1)
        spy_return = float(spy[end] / spy[start] - 1)
        grades.append({"prediction_id": row["id"], "graded_on": end.date(),
                       "stock_return": stock_return, "benchmark_return": spy_return,
                       "beat_benchmark": stock_return > spy_return})
    if grades:
        with engine.begin() as connection:
            connection.execute(insert(r), grades)
    return len(grades), sorted(problems)


# --- free forecasts for every stock ---

def save_forecasts(engine) -> int:
    """Save Quant's and the up/down model's forecast for every stock, about once a week.

    These cost nothing. Saving them daily would add rows but almost no information,
    because two forecasts made a day apart share 62 of their 63 days.
    """
    models = [("quant", quant.load_model()), ("direction", quant.load_direction_model())]
    spy = db.load_prices(engine, SETTINGS["prices"]["benchmark"])
    if spy.empty or not all(model for _, model in models):
        return 0
    p, today = db.predictions, spy.index[-1]
    with engine.connect() as connection:
        last = connection.execute(select(p.c.made_on).where(p.c.stage == ALONE)
                                  .order_by(p.c.made_on.desc()).limit(1)).scalar()
    if last and (spy.index > pd.Timestamp(last)).sum() < SETTINGS["daily"]["forecast_every_days"]:
        return 0
    rows = []
    for ticker in read_stock_list():
        stock = db.load_prices(engine, ticker)
        if stock.empty or stock.index[-1] != today:
            continue  # its prices are out of date
        signals = compute_signals(stock.tail(300), spy).iloc[-1].to_dict()
        for name, model in models:
            answer = quant.explain(model, signals)
            if answer:
                rows.append({"ticker": ticker, "made_on": today.date(), "predictor": name, "stage": ALONE,
                             "probability": answer["probability"], "price": float(stock["close"].iloc[-1]),
                             "benchmark_price": float(spy["close"].iloc[-1]), "prompt_version": "none",
                             "model_name": f"logistic regression {model.get('trained_on', 'unknown')}"})
    if rows:
        with engine.begin() as connection:
            connection.execute(insert(p), rows)
    return len(rows)


# --- adding up the scores ---

def load_graded(engine) -> pd.DataFrame:
    """Every graded prediction, with `happened`: did the thing it predicted come true?"""
    p, r = db.predictions.c, db.results.c
    query = select(p.debate_id, p.ticker, p.made_on, p.predictor, p.stage, p.probability,
                   r.stock_return, r.benchmark_return, r.beat_benchmark).join(db.results)
    with engine.connect() as connection:
        rows = connection.execute(query).all()
    table = pd.DataFrame(rows, columns=["debate_id", "ticker", "made_on", "predictor", "stage", "probability",
                                        "stock_return", "benchmark_return", "beat"])
    went_up = table["stock_return"] > 0
    table["happened"] = table["beat"].astype(bool).where(table["predictor"] != "direction", went_up)
    table["excess"] = table["stock_return"] - table["benchmark_return"]
    return table


def score(rows: pd.DataFrame) -> dict:
    """Count, and the scores once there are enough. 50% or less counts as predicting "no"."""
    result = {"graded": len(rows), "dates": int(rows["made_on"].nunique()), "brier": None, "accuracy": None}
    if len(rows) >= SETTINGS["debate"]["grades_for_weight"]:
        result["brier"] = float(((rows["probability"] - rows["happened"]) ** 2).mean())
        result["accuracy"] = float(((rows["probability"] > 0.5) == rows["happened"]).mean())
    return result


def score_usual(rows: pd.DataFrame) -> dict:
    """Always guessing the more common outcome.

    This is a tough rival: it knows the real rate, which nobody knew in advance.
    """
    rate = rows["happened"].mean() if len(rows) else 0.0
    return score(rows.assign(probability=rate))


def does_debate_help(debated: pd.DataFrame) -> str:
    """Compare the final verdict with the simple average, on the same debates.

    Returns "waiting", "yes", "no" or "unclear". Debates from the same day tend to be right
    or wrong together, so we measure luck between days, not between debates.
    """
    wide = debated.pivot(index="debate_id", columns="predictor", values=["probability", "happened"])
    if len(wide) < SETTINGS["debate"]["grades_for_weight"]:
        return "waiting"
    dates = debated.drop_duplicates("debate_id").set_index("debate_id")["made_on"]
    if dates.nunique() < DAYS_FOR_DEBATE_CHECK:
        return "waiting"
    happened = wide[("happened", "verdict")].astype(float)
    # Above zero: the verdict's error was smaller than the average's.
    gain = ((wide[("probability", "average")].astype(float) - happened) ** 2
            - (wide[("probability", "verdict")].astype(float) - happened) ** 2)
    mean = gain.mean()
    luck = ((gain - mean).groupby(dates).sum() ** 2).sum() ** 0.5 / len(gain)
    if abs(mean) <= 2 * luck or mean == 0:
        return "unclear"
    return "yes" if mean > 0 else "no"


def leaderboard(engine) -> dict:
    table = load_graded(engine)
    debated = table[table["debate_id"].notna()]
    # Compare everyone on the same debates: final answers, plus the average from before.
    final = debated[(debated["stage"] == "after") | (debated["predictor"] == "average")]
    alone = table[table["stage"] == ALONE]

    def of(rows: pd.DataFrame, name: str) -> pd.DataFrame:
        return rows[rows["predictor"] == name]

    verdicts = of(final, "verdict")
    scores = {name: score(of(final, name))
              for name in ("quant", "average", "verdict", "value", "news", "risk")}
    scores["usual"] = score_usual(verdicts)
    ready = {bot: scores[bot]["brier"] for bot in ("quant", "value", "news", "risk")
             if scores[bot]["brier"] is not None}
    is_buy = verdicts["probability"] >= SETTINGS["verdict"]["good"]
    signals = {}
    for name, rows in (("buy", verdicts[is_buy]), ("dont", verdicts[~is_buy])):
        enough = len(rows) >= SETTINGS["debate"]["grades_for_weight"]
        signals[name] = {"graded": len(rows),
                         "beat_rate": float(rows["happened"].mean()) if enough else None,
                         "average_excess": float(rows["excess"].mean()) if enough else None,
                         "middle_excess": float(rows["excess"].median()) if enough else None}
    p, r = db.predictions, db.results
    with engine.connect() as connection:
        oldest = {bool(is_debate): when for when, is_debate in connection.execute(
            select(p.c.made_on, p.c.debate_id.isnot(None)).outerjoin(r)
            .where(r.c.prediction_id.is_(None)).order_by(p.c.made_on.desc()))}
        waiting = connection.execute(select(p.c.debate_id).outerjoin(r).where(
            r.c.prediction_id.is_(None), p.c.debate_id.isnot(None)).distinct()).all()
    return {"needed": SETTINGS["debate"]["grades_for_weight"], "scores": scores, "signals": signals,
            "debate_helps": does_debate_help(final),
            "best_track_record": min(ready, key=ready.get) if ready else None,
            "debates_waiting": len(waiting),
            # 63 trading days is about 92 calendar days.
            "next_grade": (oldest[True] + timedelta(days=92)).isoformat() if True in oldest else None,
            "forecasts": {name: {"model": score(of(alone, name)), "usual": score_usual(of(alone, name)),
                                 "started": _first_forecast(engine)}
                          for name in ("quant", "direction")}}


def _first_forecast(engine) -> str | None:
    p = db.predictions.c
    with engine.connect() as connection:
        first: date | None = connection.execute(
            select(p.made_on).where(p.stage == ALONE).order_by(p.made_on).limit(1)).scalar()
    return first and first.isoformat()


def main() -> None:
    graded, problems = grade_due(db.connect())
    print(f"{graded} predictions graded.")
    for problem in problems:
        print(f"  - {problem}")


if __name__ == "__main__":
    main()
