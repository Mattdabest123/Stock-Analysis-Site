"""Tests for the Quant model. Made-up prices, no internet."""

import numpy as np
import pandas as pd
import pytest

from backend import quant
from backend.signals import SIGNALS


def make_prices(seed, days=3200):
    index = pd.bdate_range("2010-01-04", periods=days, name="date")
    rng = np.random.default_rng(seed)
    return pd.DataFrame({"close": 100 * np.cumprod(1 + rng.normal(0, 0.01, days)),
                         "volume": rng.uniform(500, 1500, days), "split": 1.0}, index=index)


def make_examples(stocks=8):
    spy, parts = make_prices(0), []
    for seed in range(1, stocks + 1):
        table = quant.examples_for(make_prices(seed), spy).dropna()
        parts.append(table.assign(ticker=f"S{seed}", date=table.index,
                                  day=spy.index.get_indexer(table.index)))
    return pd.concat(parts, ignore_index=True)


def test_answer_is_the_next_63_days():
    stock, spy = make_prices(1), make_prices(2)
    row = quant.examples_for(stock, spy).iloc[500]
    expected = (stock["close"].iloc[563] / stock["close"].iloc[500]
                - spy["close"].iloc[563] / spy["close"].iloc[500])
    assert row["excess"] == pytest.approx(expected)


def test_training_never_sees_answers_from_the_test_year(monkeypatch):
    examples, seen = make_examples(2), []
    real_train = quant.train
    monkeypatch.setattr(quant, "train", lambda rows, target: seen.append(rows["day"].max()) or real_train(rows, target))
    tested = quant.walk_forward(examples, 0)
    first_days = examples.groupby(examples["date"].dt.year)["day"].min()
    for last_training_day, year in zip(seen, sorted(tested["date"].dt.year.unique()), strict=True):
        assert last_training_day + quant.HORIZON < first_days[year]


def test_random_prices_cannot_be_predicted():
    examples = make_examples()
    scores = [quant.score(quant.walk_forward(examples, day))["auc"] for day in (0, 7, 14)]
    assert 0.42 < np.mean(scores) < 0.58


def test_a_planted_pattern_is_found():
    examples = make_examples()
    examples["excess"] = examples["return_1m"]  # pretend the past repeats
    result = quant.score(quant.walk_forward(examples, 0))
    assert result["auc"] > 0.95


def test_explanation_adds_up_to_the_probability():
    examples = make_examples(2)
    model = quant.train(examples)
    signals = examples.iloc[0][SIGNALS].to_dict()
    result = quant.explain(model, signals)
    log_odds = model["intercept"] + sum(result["pushes"].values())
    assert result["probability"] == pytest.approx(1 / (1 + np.exp(-log_odds)))
    assert quant.explain(model, {**signals, "volatility": float("nan")}) is None


def test_direction_uses_the_stock_alone():
    stock, spy = make_prices(1), make_prices(2)
    row = quant.examples_for(stock, spy).iloc[500]
    assert row["own_return"] == pytest.approx(stock["close"].iloc[563] / stock["close"].iloc[500] - 1)


def test_direction_model_finds_a_planted_pattern():
    examples = make_examples(3)
    examples["own_return"] = examples["return_1m"]
    tested = quant.walk_forward(examples, 0, "own_return")
    assert quant.score_direction(tested)["auc"] > 0.95
    assert [quant.direction(p) for p in (0.55, 0.5, 0.45)] == ["up", "unclear", "down"]


@pytest.mark.parametrize("p, expected", [(0.55, "good"), (0.549, "neutral"),
                                         (0.451, "neutral"), (0.45, "bad")])
def test_verdict_limits(p, expected):
    assert quant.verdict(p) == expected
