"""The Quant model: turns the seven signals into a probability of beating SPY.

The same code also trains a second, separate model for direction: the probability that
the price itself goes up. A stock can go up and still lose to SPY.

    python -m backend.quant        test it honestly, then train and save the final model

How the test works ("walk-forward"): to test on 2014, train only on data from before
2014. To test on 2015, train only on data from before 2015, and so on. An answer takes
63 trading days to arrive, so the last 63 days before each test year are left out too.
"""

import json
import math
from datetime import date
from functools import lru_cache

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

from backend import db
from backend.config import ROOT, SETTINGS, read_stock_list
from backend.signals import SIGNALS, compute_signals, shared_days

HORIZON = 63      # trading days until we know the answer
STEP = 21         # test about once a month...
MODEL_FILE = ROOT / "models" / "quant_model.json"
BACKTEST_FILE = ROOT / "models" / "quant_backtest.json"
DIRECTION_FILE = ROOT / "models" / "direction_model.json"
DIRECTION_BACKTEST_FILE = ROOT / "models" / "direction_backtest.json"


def verdict(probability: float) -> str:
    """Turn a probability into good, neutral or bad, using the limits in settings.toml."""
    limits = SETTINGS["verdict"]
    if probability >= limits["good"]:
        return "good"
    return "bad" if probability <= limits["bad"] else "neutral"


def direction(probability: float) -> str:
    """Turn the chance of a higher price into up, unclear or down."""
    limits = SETTINGS["direction"]
    if probability >= limits["up"]:
        return "up"
    return "down" if probability <= limits["down"] else "unclear"


# --- building the table of examples ---

def examples_for(stock: pd.DataFrame, spy: pd.DataFrame) -> pd.DataFrame:
    """One row per day: the signals, and how the stock did vs SPY over the NEXT 63 days."""
    stock, spy = shared_days(stock, spy)
    table = compute_signals(stock, spy)
    table["own_return"] = stock["close"].shift(-HORIZON) / stock["close"] - 1
    table["excess"] = table["own_return"] - (spy["close"].shift(-HORIZON) / spy["close"] - 1)
    return table


def build_examples(engine, tickers: list[str]) -> pd.DataFrame:
    """Put every stock in one table. `day` is the position in SPY's calendar."""
    spy = db.load_prices(engine, SETTINGS["prices"]["benchmark"])
    position = pd.Series(range(len(spy)), index=spy.index)
    parts = []
    for ticker in tickers:
        stock = db.load_prices(engine, ticker)
        if stock.empty:
            continue
        table = examples_for(stock, spy).dropna()
        parts.append(table.assign(ticker=ticker, day=position[table.index].to_numpy(),
                                  date=table.index))
    return pd.concat(parts, ignore_index=True)


# --- the model ---

def train(rows: pd.DataFrame, target: str = "excess") -> dict:
    """Fit the model. Everything it needs is returned as plain numbers.

    `target` is what should be above zero: "excess" (beat SPY) or "own_return" (went up).
    """
    x = rows[SIGNALS].to_numpy()
    low, high = np.percentile(x, [1, 99], axis=0)
    capped = np.clip(x, low, high)
    mean, spread = capped.mean(axis=0), capped.std(axis=0)
    fit = LogisticRegression().fit((capped - mean) / spread, rows[target] > 0)
    return {"signals": SIGNALS, "low": low.tolist(), "high": high.tolist(),
            "mean": mean.tolist(), "spread": spread.tolist(),
            "weights": fit.coef_[0].tolist(), "intercept": float(fit.intercept_[0])}


def z_scores(model: dict, x: np.ndarray) -> np.ndarray:
    return (np.clip(x, model["low"], model["high"]) - model["mean"]) / np.array(model["spread"])


def predict(model: dict, x: np.ndarray) -> np.ndarray:
    log_odds = z_scores(model, x) @ np.array(model["weights"]) + model["intercept"]
    return 1 / (1 + np.exp(-log_odds))


@lru_cache(maxsize=4)
def _read_model(path, changed_at: float) -> dict:
    return json.loads(path.read_text())


def load_model() -> dict | None:
    """The saved Quant model, or None if it hasn't been trained yet."""
    return _read_model(MODEL_FILE, MODEL_FILE.stat().st_mtime) if MODEL_FILE.exists() else None


def load_direction_model() -> dict | None:
    if not DIRECTION_FILE.exists():
        return None
    return _read_model(DIRECTION_FILE, DIRECTION_FILE.stat().st_mtime)


def explain(model: dict, signals: dict[str, float]) -> dict | None:
    """Probability for one stock, and how hard each signal pushed it up or down.

    A push is in log-odds. Near 50%, 0.04 is about 1 percentage point.
    """
    x = np.array([signals[name] for name in model["signals"]], dtype=float)
    if not np.isfinite(x).all():
        return None
    pushes = z_scores(model, x) * np.array(model["weights"])
    return {"probability": float(predict(model, x)),
            "pushes": dict(zip(model["signals"], pushes.tolist()))}


# --- the honest test ---

def walk_forward(examples: pd.DataFrame, start_day: int, target: str = "excess") -> pd.DataFrame:
    """Predict every year from first_test_year on, never training on later answers."""
    rows = examples[examples["day"] % STEP == start_day]
    years = rows["date"].dt.year
    tested = []
    for year in range(SETTINGS["quant"]["first_test_year"], years.max() + 1):
        test = rows[years == year]
        if test.empty:
            continue
        first_test_day = examples.loc[examples["date"].dt.year == year, "day"].min()
        past = rows[rows["day"] + HORIZON < first_test_day]
        model = train(past, target)
        tested.append(test.assign(
            probability=predict(model, test[SIGNALS].to_numpy()),
            usual_rate=float((past[target] > 0).mean())))
    return pd.concat(tested)


def score(tested: pd.DataFrame) -> dict:
    """Grade one set of predictions."""
    beat = tested["excess"] > 0
    p = tested["probability"]
    limits, cost = SETTINGS["verdict"], 2 * SETTINGS["quant"]["cost_per_trade"]
    good, bad = p >= limits["good"], p <= limits["bad"]
    no_gme = good & (tested["ticker"] != "GME")

    def average(values: pd.Series) -> float:
        return float(values.mean()) if len(values) else float("nan")

    return {
        "accuracy": average((p > 0.5) == beat),
        "always_no_accuracy": average(~beat),
        "usual_answer_accuracy": average((tested["usual_rate"] > 0.5) == beat),
        "auc": float(roc_auc_score(beat, p)),
        "brier": average((p - beat) ** 2),
        "average_excess": average(tested["excess"]),  # simply owning the whole list
        "good_share": average(good), "bad_share": average(bad),
        "good_excess": average(tested.loc[good, "excess"]),
        "good_excess_after_costs": average(tested.loc[good, "excess"]) - cost,
        "good_excess_without_gme": average(tested.loc[no_gme, "excess"]),
        "good_middle_excess": float(tested.loc[good, "excess"].median()),
        "good_beat_rate": average(beat[good]),
        "bad_excess": average(tested.loc[bad, "excess"]),
    }


def score_direction(tested: pd.DataFrame) -> dict:
    """Grade up/down predictions against simply expecting the usual rate every time."""
    rose, p, usual = tested["own_return"] > 0, tested["probability"], tested["usual_rate"]
    limits = SETTINGS["direction"]
    up, down = p >= limits["up"], p <= limits["down"]
    return {
        "accuracy": float(((p > 0.5) == rose).mean()),
        "always_up_accuracy": float(rose.mean()),
        "auc": float(roc_auc_score(rose, p)),
        "brier": float(((p - rose) ** 2).mean()),
        "usual_rate_brier": float(((usual - rose) ** 2).mean()),
        "up_share": float(up.mean()), "down_share": float(down.mean()),
        "up_rose_rate": float(rose[up].mean()),
        "not_up_rose_rate": float(rose[~up].mean()) if (~up).any() else float("nan"),
    }


def backtest(examples: pd.DataFrame, target: str = "excess", grade=score) -> dict:
    """Repeat the test for all 21 possible start days and average the results."""
    scores = pd.DataFrame([grade(walk_forward(examples, day, target)) for day in range(STEP)])
    tested = examples[examples["date"].dt.year >= SETTINGS["quant"]["first_test_year"]]
    averages = {name: None if math.isnan(value) else round(value, 4)
                for name, value in scores.mean().items()}
    return {**averages,
            "accuracy_lowest": round(scores["accuracy"].min(), 4),
            "accuracy_highest": round(scores["accuracy"].max(), 4),
            "stocks": int(tested["ticker"].nunique()),
            "first_date": str(tested["date"].min().date()),
            "last_date": str(tested["date"].max().date()),
            "run_on": date.today().isoformat()}


def main() -> None:
    examples = build_examples(db.connect(), read_stock_list())
    print(f"{len(examples):,} examples. Testing...\n")
    results = backtest(examples)
    MODEL_FILE.parent.mkdir(exist_ok=True)
    BACKTEST_FILE.write_text(json.dumps(results, indent=2) + "\n")
    for name, value in results.items():
        print(f"{name:26} {value}")
    if results["auc"] > 0.55:
        print("\nWARNING: this looks too good. Look for leaked future data before trusting it.")

    # The live model learns from every day whose answer is known.
    model = {**train(examples), "trained_to": str(examples["date"].max().date()),
             "trained_on": date.today().isoformat()}
    MODEL_FILE.write_text(json.dumps(model, indent=2) + "\n")
    print("\nWeights (above zero = pushes the probability up):")
    for name, weight in zip(SIGNALS, model["weights"]):
        print(f"  {name:20} {weight:+.3f}")
    print(f"\nSaved {MODEL_FILE.relative_to(ROOT)}\n\nDirection model (will the price go up?)")

    results = backtest(examples, "own_return", score_direction)
    DIRECTION_BACKTEST_FILE.write_text(json.dumps(results, indent=2) + "\n")
    for name, value in results.items():
        print(f"{name:26} {value}")
    if results["auc"] > 0.58:
        print("\nWARNING: this looks too good. Look for leaked future data before trusting it.")
    model = {**train(examples, "own_return"), "usual_rate": float((examples["own_return"] > 0).mean()),
             "trained_to": str(examples["date"].max().date()), "trained_on": date.today().isoformat()}
    DIRECTION_FILE.write_text(json.dumps(model, indent=2) + "\n")
    print(f"Saved {DIRECTION_FILE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
