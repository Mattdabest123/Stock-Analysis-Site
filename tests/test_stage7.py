"""Tests for grading, the leaderboard and the daily job. No internet and no AI."""

from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest
from sqlalchemy import insert, select

from backend import daily, db, download, grading, quant
from backend.providers import NEW_YORK
from backend.signals import SIGNALS

DAYS = pd.bdate_range("2024-01-01", periods=400, name="date")


def prices(closes):
    return pd.DataFrame({"close": closes, "volume": 1000.0, "split": 1.0}, index=DAYS[:len(closes)])


def steps(before, after, days):
    """One price until day 63, then another one."""
    return [before] * 63 + [after] * (days - 63)


@pytest.fixture
def engine(tmp_path):
    return db.connect(f"sqlite:///{tmp_path}/test.db")


def predict(engine, ticker="AAPL", day=0, predictor="value", stage="after", p=0.6, price=100.0, debate_id=None):
    with engine.begin() as connection:
        return connection.execute(insert(db.predictions).values(
            ticker=ticker, made_on=DAYS[day].date(), predictor=predictor, stage=stage, probability=p, price=price,
            benchmark_price=100.0, model_name="m", prompt_version="v1", debate_id=debate_id)).inserted_primary_key[0]


def results(engine):
    with engine.connect() as connection:
        return connection.execute(select(db.results).order_by(db.results.c.prediction_id)).mappings().all()


# --- grading ---

def test_graded_on_day_63_and_not_before(engine):
    predict(engine)
    db.save_prices(engine, "SPY", prices([100.0] * 63), "fake")
    db.save_prices(engine, "AAPL", prices([100.0] * 63), "fake")
    assert grading.grade_due(engine) == (0, [])  # only 62 days have passed
    db.save_prices(engine, "SPY", prices(steps(100.0, 105.0, 80)), "fake")
    db.save_prices(engine, "AAPL", prices(steps(100.0, 110.0, 64) + [1.0] * 16), "fake")  # later prices don't matter
    assert grading.grade_due(engine) == (1, [])
    row = results(engine)[0]
    assert row["graded_on"] == DAYS[63].date() and row["beat_benchmark"]
    assert (row["stock_return"], row["benchmark_return"]) == pytest.approx((0.10, 0.05))
    assert grading.grade_due(engine) == (0, [])  # never graded twice


def test_split_after_the_prediction_is_not_a_loss(engine):
    predict(engine, price=400.0)  # the price at the time. A 4-for-1 split came later
    db.save_prices(engine, "SPY", prices([100.0] * 70), "fake")
    db.save_prices(engine, "AAPL", prices(steps(100.0, 110.0, 70)), "fake")
    grading.grade_due(engine)
    assert results(engine)[0]["stock_return"] == pytest.approx(0.10)


def test_stock_that_stopped_trading_is_reported(engine):
    predict(engine)
    db.save_prices(engine, "SPY", prices([100.0] * 70), "fake")
    db.save_prices(engine, "AAPL", prices([100.0] * 30), "fake")
    graded, problems = grading.grade_due(engine)
    assert graded == 0 and "AAPL" in problems[0]


# --- the leaderboard ---

def add_debates(engine, count, average, verdict, beat, dates=20):
    """Finished, graded debates. `beat(i)` says if stock i beat SPY."""
    with engine.begin() as connection:
        sheet = connection.execute(insert(db.fact_sheets).values(
            ticker="X", as_of=DAYS[0].date(), facts={})).inserted_primary_key[0]
    for i in range(count):
        with engine.begin() as connection:
            debate_id = connection.execute(insert(db.debates).values(
                ticker=f"T{i}", as_of=DAYS[i % dates].date(), fact_sheet_id=sheet, facts=[], status="done")).inserted_primary_key[0]
        for name, stage, p in [("average", "before", average(i)), ("verdict", "after", verdict(i)),
                               ("quant", "after", 0.5), ("value", "after", 0.9 if beat(i) else 0.1),
                               ("value", "before", 0.0), ("news", "after", 0.5), ("risk", "after", 0.5)]:
            pid = predict(engine, f"T{i}", i % dates, name, stage, p, debate_id=debate_id)
            with engine.begin() as connection:
                connection.execute(insert(db.results).values(
                    prediction_id=pid, graded_on=DAYS[70].date(), stock_return=0.1 if beat(i) else -0.1,
                    benchmark_return=0.0, beat_benchmark=beat(i)))


def test_scores_need_50_and_are_right(engine):
    def beat(i): return i % 5 < 2  # 40% beat SPY
    add_debates(engine, 49, lambda i: 0.5, lambda i: 0.6, beat)
    assert grading.leaderboard(engine)["scores"]["verdict"]["brier"] is None


def test_leaderboard_by_hand(engine):
    def beat(i): return i % 5 < 2
    add_debates(engine, 50, lambda i: 0.5, lambda i: 0.6, beat)
    board = grading.leaderboard(engine)
    verdict, usual = board["scores"]["verdict"], board["scores"]["usual"]
    assert verdict["brier"] == pytest.approx(0.4 * 0.16 + 0.6 * 0.36) and verdict["accuracy"] == pytest.approx(0.4)
    assert usual["brier"] == pytest.approx(0.24) and usual["accuracy"] == pytest.approx(0.6)
    assert board["scores"]["value"]["brier"] == pytest.approx(0.01)  # only its final answers count
    assert board["best_track_record"] == "value"
    assert board["signals"]["buy"]["graded"] == 50 and board["signals"]["dont"]["beat_rate"] is None
    assert board["signals"]["buy"]["average_excess"] == pytest.approx(0.4 * 0.1 - 0.6 * 0.1)


@pytest.mark.parametrize("average, verdict, dates, expected", [
    (lambda i: 0.5, lambda i: 0.6 if i % 2 else 0.4, 20, "yes"),
    (lambda i: 0.6 if i % 2 else 0.4, lambda i: 0.5, 20, "no"),
    (lambda i: 0.5, lambda i: 0.5, 20, "unclear"),
    (lambda i: 0.5, lambda i: 0.6 if bool(i % 2) == (i % 5 < 3) else 0.4, 20, "unclear"),  # right 60% of the time
    (lambda i: 0.5, lambda i: 0.6 if i % 2 else 0.4, 5, "waiting")])
def test_does_the_debate_help(engine, average, verdict, dates, expected):
    add_debates(engine, 60, average, verdict, lambda i: bool(i % 2), dates)
    assert grading.leaderboard(engine)["debate_helps"] == expected


def test_direction_is_graded_on_going_up_not_on_beating_spy(engine):
    predict(engine, predictor="direction", stage="alone", p=0.7)
    db.save_prices(engine, "SPY", prices(steps(100.0, 120.0, 70)), "fake")
    db.save_prices(engine, "AAPL", prices(steps(100.0, 110.0, 70)), "fake")
    grading.grade_due(engine)
    row = grading.load_graded(engine).iloc[0]
    assert row["happened"] and not row["beat"]


# --- free forecasts ---

def test_forecasts_are_saved_about_once_a_week(engine, monkeypatch):
    model = {"signals": SIGNALS, "low": [-9] * 7, "high": [9] * 7, "mean": [0] * 7, "spread": [1] * 7,
             "weights": [0.1] * 7, "intercept": 0.0}
    monkeypatch.setattr(quant, "load_model", lambda: model)
    monkeypatch.setattr(quant, "load_direction_model", lambda: model)
    monkeypatch.setattr(grading, "read_stock_list", lambda: ["AAPL", "OLD"])
    up = [100 + i * 0.1 + i % 3 for i in range(400)]

    def on_day(n):
        db.save_prices(engine, "SPY", prices(up[:n]), "fake")
        db.save_prices(engine, "AAPL", prices(up[:n]), "fake")
        db.save_prices(engine, "OLD", prices(up[:290]), "fake")
        return grading.save_forecasts(engine)

    assert [on_day(n) for n in (300, 300, 304, 305)] == [2, 0, 0, 2]  # OLD has old prices


# --- the daily job ---

def ny(*parts):
    return datetime(*parts, tzinfo=NEW_YORK)


@pytest.mark.parametrize("now, expected", [
    (ny(2024, 12, 17, 17, 59), date(2024, 12, 16)), (ny(2024, 12, 17, 18, 0), date(2024, 12, 17)),
    (ny(2024, 12, 21, 12), date(2024, 12, 20)), (ny(2024, 12, 16, 9), date(2024, 12, 13))])
def test_newest_close(now, expected):
    assert daily.newest_close(now) == expected


def test_when_the_job_is_due(engine):
    now = ny(2024, 1, 3, 19)  # a Wednesday evening
    assert daily.is_due(engine, now)  # never ran

    def ran(hours_ago, ok):
        with engine.begin() as connection:
            connection.execute(insert(db.job_runs).values(
                started_at=now.astimezone(timezone.utc) - timedelta(hours=hours_ago), ok=ok))

    db.save_prices(engine, "SPY", prices([100.0] * 3), "fake")  # up to Jan 3
    ran(2, True)
    assert not daily.is_due(engine, now)
    assert daily.is_due(engine, now + timedelta(days=1))  # a new close is out
    ran(2, False)
    assert daily.is_due(engine, now)  # try again after a problem
    ran(0.5, False)
    assert not daily.is_due(engine, now)  # but not right away


def test_job_grades_even_if_a_download_failed(engine, monkeypatch):
    predict(engine)
    db.save_prices(engine, "SPY", prices([100.0] * 70), "fake")
    db.save_prices(engine, "AAPL", prices([100.0] * 70), "fake")
    monkeypatch.setattr(download, "download_all", lambda *a: False)
    monkeypatch.setattr(grading, "save_forecasts", lambda e: 0)
    assert daily.run(engine) is False
    assert len(results(engine)) == 1 and daily.last_run(engine)["ok"] is False


def test_job_records_a_crash(engine, monkeypatch):
    def crash(*args):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(download, "download_all", crash)
    assert daily.run(engine) is False
    with engine.connect() as connection:
        summary = connection.execute(select(db.job_runs.c.summary)).scalar()
    assert "RuntimeError" in summary and "secret" not in summary
