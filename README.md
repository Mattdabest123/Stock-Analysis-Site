# Stock debate

AI bots debate whether a US stock will beat the S&P 500 (SPY) over the next 63 trading days.

**Learning project, not financial advice. It never places trades.**

## Set up (once)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # then put your API keys and SEC contact email in .env
```

Needs Python 3.11 or newer.

## Use

```bash
source .venv/bin/activate              # once per terminal window
python -m pytest                       # run the tests
python -m backend.download             # download and check everything in stocks.txt
python -m backend.download AAPL MSFT   # only these
python -m backend.download --status    # show what is saved
python -m backend.factsheet AAPL       # build one stock's fact sheet
python -m backend.quant                # test and train the Quant model
python -m uvicorn backend.app:app      # run the site at http://127.0.0.1:8000
```

To use Tiingo, set `provider = "tiingo"` in `settings.toml`. Its free plan allows 50
requests per hour, so the first full download takes two runs, an hour apart. The second
run skips the stocks that are already done.

## Files

| File | Job |
|---|---|
| `settings.toml` | Settings you can change |
| `stocks.txt` | Stocks to download |
| `backend/config.py` | Reads the settings, keys and stock list |
| `backend/providers.py` | Downloads prices from Tiingo or Yahoo |
| `backend/checks.py` | Rejects bad data, warns about odd data |
| `backend/db.py` | Database tables, saving and loading |
| `backend/download.py` | The command that downloads, checks and saves prices |
| `backend/signals.py` | The seven price signals, worst drop and beta |
| `backend/edgar.py` | Downloads company reports from the SEC |
| `backend/fundamentals.py` | Turns those reports into ratios |
| `backend/news.py` | Headlines and the next earnings date |
| `backend/factsheet.py` | Puts every fact in one sheet with IDs |
| `backend/quant.py` | The Quant model and its walk-forward test |
| `backend/app.py` | The web server |
| `models/` | The trained Quant model and its test results |
| `frontend/` | The web pages |

## Known limits

- **Survivorship bias:** the list only has companies that still trade, so backtests look too good.
- **Dividends are left out** of prices, for both the stocks and SPY.
- **Spin-offs can look like losses:** when a company gives shareholders shares of a new company,
  its price drops but they lost nothing. Yahoo adjusts for most newer spin-offs, but not all.
  The checks only catch very large ones.
- **Some ratios are "missing" on purpose:** for example price/earnings when a company lost money.
  Banks often have no standard revenue, debt or capital spending numbers.
- **Headlines** come from Yahoo. Many are only loosely about the stock, and heavily covered
  companies may only go back a few days.
- **Yahoo data** (yfinance) is unofficial and for personal use only. Tiingo's free plan is also
  personal use only, so check the terms before putting prices on a public site.
