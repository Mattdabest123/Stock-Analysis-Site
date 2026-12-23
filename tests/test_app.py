"""Tests for the web server. No internet."""

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend import app as site
from backend import db, edgar, news, quant
from backend.signals import SIGNALS


def make_prices(seed, days=400):
    index = pd.bdate_range(end="2024-12-31", periods=days, name="date")
    rng = np.random.default_rng(seed)
    return pd.DataFrame({"close": 100 * np.cumprod(1 + rng.normal(0, 0.01, days)),
                         "volume": rng.uniform(500, 1500, days), "split": 1.0}, index=index)


@pytest.fixture
def client(tmp_path, monkeypatch):
    engine = db.connect(f"sqlite:///{tmp_path}/test.db")
    db.save_prices(engine, "SPY", make_prices(1), "fake")
    db.save_prices(engine, "AAPL", make_prices(2), "fake")
    model = {"signals": SIGNALS, "low": [-9] * 7, "high": [9] * 7, "mean": [0] * 7,
             "spread": [1] * 7, "weights": [0.1] * 7, "intercept": 0.0}
    monkeypatch.setattr(site, "engine", engine)
    monkeypatch.setattr(quant, "load_model", lambda: model)
    monkeypatch.setattr(news, "get_next_earnings", lambda *a: None)
    monkeypatch.setattr(news, "get_headlines", lambda *a: [])

    def no_email(*args):
        raise RuntimeError("private detail")

    monkeypatch.setattr(edgar, "update_fundamentals", no_email)
    site._overview.cache_clear()
    site._incomplete_sheets.clear()
    yield TestClient(site.app)
    site._overview.cache_clear()
    site._incomplete_sheets.clear()


def test_home_and_stock_page_agree(client):
    listed = client.get("/api/stocks").json()["stocks"]
    assert [s["ticker"] for s in listed] == ["AAPL"]
    page = client.get("/api/stocks/aapl/facts").json()
    assert page["quant"]["probability"] == pytest.approx(listed[0]["probability"])
    assert [p["fact"] for p in page["quant"]["pushes"]] == [f"F0{n}" for n in range(1, 8)]


def test_failures_are_named_without_details(client):
    reply = client.get("/api/stocks/AAPL/facts")
    assert reply.json()["failed"] == ["Company reports"] and "private detail" not in reply.text


def test_chart_starts_at_zero(client):
    chart = client.get("/api/stocks/AAPL/chart?months=3").json()
    assert chart["stock"][0] == chart["spy"][0] == 0
    assert len(chart["dates"]) == len(chart["stock"]) == len(chart["spy"])


@pytest.mark.parametrize("address, status", [
    ("/api/stocks/NOPE/facts", 404), ("/api/stocks/MSFT/facts", 404),
    ("/api/stocks/AAPL/chart?months=7", 422), ("/", 200), ("/.env", 404), ("/../.env", 404)])
def test_status_codes(client, address, status):
    assert client.get(address).status_code == status


def test_leaderboard_starts_empty(client):
    assert client.get("/api/leaderboard").json()["graded"] == {}
