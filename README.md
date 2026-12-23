# Stock debate

AI bots debate whether a US stock will beat the S&P 500 (SPY) over the next 63 trading days.

**Learning project, not financial advice. It never places trades.**

## Set up (once)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # then put your API keys in .env
```

Needs Python 3.11 or newer.

## Use

```bash
source .venv/bin/activate              # once per terminal window
python -m pytest                       # run the tests
python -m backend.download             # download and check everything in stocks.txt
python -m backend.download AAPL MSFT   # only these
python -m backend.download --status    # show what is saved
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
| `backend/download.py` | The command that ties these together |

## Known limits

- **Survivorship bias:** the list only has companies that still trade, so backtests look too good.
- **Dividends are left out** of prices, for both the stocks and SPY.
- **Spin-offs can look like losses:** when a company gives shareholders shares of a new company,
  its price drops but they lost nothing. The checks only catch very large cases.
- **Yahoo data** (yfinance) is unofficial and for personal use only. Tiingo's free plan is also
  personal use only, so check the terms before putting prices on a public site.
