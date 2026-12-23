"""Tests for stage 1. They use small made-up prices and never touch the internet."""

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from backend import db, download, providers
from backend.checks import check_prices
from backend.config import read_stock_list

LIMITS = {"impossible_jump_ratio": 3.0, "suspicious_jump": 0.40,
          "max_gap_days": 5, "max_days_behind": 5}


def make_prices(closes, start="2024-01-01"):
    index = pd.bdate_range(start, periods=len(closes), name="date")
    return pd.DataFrame({"close": np.array(closes, dtype=float), "volume": 1000.0,
                         "split": 1.0}, index=index)


@pytest.fixture
def engine(tmp_path):
    return db.connect(f"sqlite:///{tmp_path}/test.db")


# --- data checks ---

def test_good_data_passes():
    frame = make_prices([100, 101, 102])
    report = check_prices(frame, frame.index, LIMITS)
    assert report.ok and not report.warnings


@pytest.mark.parametrize("bad", [-5, 0, float("nan"), float("inf")])
def test_bad_price_is_rejected(bad):
    assert not check_prices(make_prices([100, bad, 102]), limits=LIMITS).ok


def test_repeated_date_is_rejected():
    frame = make_prices([100, 101, 102])
    assert not check_prices(pd.concat([frame, frame.tail(1)]), limits=LIMITS).ok


@pytest.mark.parametrize("price", [400, 25])
def test_impossible_jump_is_rejected(price):
    assert not check_prices(make_prices([100, price]), limits=LIMITS).ok


def test_gamestop_sized_jump_is_only_a_warning():
    report = check_prices(make_prices([100, 235]), limits=LIMITS)  # +135% in one day
    assert report.ok and "+135%" in report.warnings[0]


def test_short_gap_warns_and_long_gap_is_rejected():
    full = make_prices([100] * 20)
    short = check_prices(full.drop(full.index[5:7]), full.index, LIMITS)
    assert short.ok and "2 missing" in short.warnings[0]
    assert not check_prices(full.drop(full.index[5:11]), full.index, LIMITS).ok


def test_old_data_is_rejected():
    full = make_prices([100] * 20)
    assert not check_prices(full.iloc[:14], full.index, LIMITS).ok


# --- split adjustment and unfinished days ---

def test_two_splits_are_adjusted():
    raw = make_prices([800, 400, 404, 101])
    raw["split"] = [1, 2, 1, 4]
    adjusted = providers.adjust_for_splits(raw)
    assert adjusted["close"].tolist() == [100, 100, 101, 101]
    assert adjusted["volume"].tolist() == [8000, 4000, 4000, 1000]


def test_today_is_dropped_until_the_evening():
    frame = make_prices([100, 101])  # Mon Jan 1 and Tue Jan 2, 2024
    noon = datetime(2024, 1, 2, 12, tzinfo=providers.NEW_YORK)
    evening = datetime(2024, 1, 2, 19, tzinfo=providers.NEW_YORK)
    assert len(providers.drop_unfinished_day(frame, noon)) == 1
    assert len(providers.drop_unfinished_day(frame, evening)) == 2


def test_only_todays_empty_price_counts_as_unfinished():
    evening = datetime(2024, 1, 2, 19, tzinfo=providers.NEW_YORK)
    today_empty = make_prices([100, float("nan")])
    older_empty = make_prices([float("nan"), 100])
    assert len(providers.drop_unfinished_day(today_empty, evening)) == 1
    assert len(providers.drop_unfinished_day(older_empty, evening)) == 2


class FakeResponse:
    def __init__(self, status_code, data=None):
        self.status_code, self.data = status_code, data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def test_tiingo_reply_is_split_adjusted(monkeypatch):
    reply = [{"date": "2024-01-01T00:00:00.000Z", "close": 200.0, "volume": 10, "splitFactor": 1.0},
             {"date": "2024-01-02T00:00:00.000Z", "close": 101.0, "volume": 20, "splitFactor": 2.0}]
    monkeypatch.setenv("TIINGO_API_KEY", "fake")
    monkeypatch.setattr(providers.requests, "get", lambda *a, **k: FakeResponse(200, reply))
    frame = providers._from_tiingo("TEST", "2024-01-01")
    assert frame["close"].tolist() == [100, 101]
    assert frame["volume"].tolist() == [20, 20]


def test_tiingo_limit_is_recognised(monkeypatch):
    monkeypatch.setenv("TIINGO_API_KEY", "fake")
    monkeypatch.setattr(providers.requests, "get", lambda *a, **k: FakeResponse(429))
    with pytest.raises(providers.RateLimitError):
        providers._from_tiingo("TEST", "2024-01-01")


def test_newest_price_can_still_be_empty_after_midnight():
    days = pd.DatetimeIndex(["2024-12-16", "2024-12-17", "2024-12-18"], name="date")
    after_midnight = datetime(2024, 12, 19, 0, 30, tzinfo=providers.NEW_YORK)

    def kept(closes):
        frame = pd.DataFrame({"close": closes, "volume": 1.0, "split": 1.0}, index=days)
        return len(providers.drop_unfinished_day(frame, after_midnight))

    assert kept([1.0, 2.0, None]) == 2
    assert kept([1.0, None, 3.0]) == 3  # a hole in the middle stays, so the checks reject it


# --- database ---

def test_save_and_load_gives_the_same_prices(engine):
    frame = make_prices([100, 101.5])
    db.save_prices(engine, "TEST", frame, "fake")
    pd.testing.assert_frame_equal(db.load_prices(engine, "TEST"), frame,
                                  check_freq=False, check_index_type=False)


def test_saving_again_replaces_old_prices(engine):
    db.save_prices(engine, "TEST", make_prices([100, 101, 102]), "fake")
    db.save_prices(engine, "TEST", make_prices([50, 51]), "fake")
    assert db.load_prices(engine, "TEST")["close"].tolist() == [50, 51]


# --- the download command ---

def test_bad_download_keeps_old_prices(engine, monkeypatch):
    good = make_prices([100] * 10)
    db.save_prices(engine, "BAD", good.iloc[:5], "old")
    fake = {"SPY": good, "GOOD": good, "BAD": make_prices([100] * 9 + [-1])}
    monkeypatch.setattr(download, "get_prices", fake.__getitem__)
    assert download.download_all(engine, ["GOOD", "BAD"], pause=0) is False
    assert len(db.load_prices(engine, "GOOD")) == 10
    assert len(db.load_prices(engine, "BAD")) == 5


def test_rate_limit_stops_then_resumes(engine, monkeypatch):
    good, calls = make_prices([100] * 10), []

    def limited(ticker):
        if ticker == "B" and "B" not in calls:
            calls.append(ticker)
            raise providers.RateLimitError("limit")
        calls.append(ticker)
        return good

    monkeypatch.setattr(download, "get_prices", limited)
    assert download.download_all(engine, ["A", "B"], pause=0) is False
    assert download.download_all(engine, ["A", "B"], pause=0) is True
    assert calls == ["SPY", "A", "B", "SPY", "B"]  # A was not downloaded twice


def test_stock_list_is_clean():
    tickers = read_stock_list()
    assert len(tickers) == len(set(tickers)) and "GME" in tickers
