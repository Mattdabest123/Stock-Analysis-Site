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
python -m backend.debate AAPL          # run a debate in the terminal. This costs money
python -m backend.daily                # update prices and grade predictions now
```

To use Tiingo, set `provider = "tiingo"` in `settings.toml`. Its free plan allows 50
requests per hour, so the first full download takes two runs, an hour apart. The second
run skips the stocks that are already done.

## Debates

A debate makes at least 14 AI calls and needs `ant auth login` (or `ANTHROPIC_API_KEY` in
`.env`). The `ant` tool: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart.
Restart the site after changing `.env`. Run the download first, so that prices and news are up to date.

In `settings.toml` you can choose each bot's model and the daily spending limit. The limit is
checked before every call, using the most that call could cost, and assumes the prices in
`[ai.prices]` are right. Set a limit in the Anthropic Console too, as a second safety net.

If you change any text in `backend/prompts.py`, also change `PROMPT_VERSION` there.

## Daily job and grading

While the site runs, it updates prices by itself after 6 pm New York time, saves a free
forecast for every stock about once a week, and grades predictions that are 63 trading days
old. If the site was off, it catches up when it starts. It never starts a debate, so it costs
nothing. Turn it off with `enabled = false` under `[daily]` in `settings.toml`.

Scores appear after 50 graded predictions. Predictions made close together overlap, so 50 of
them count for less than 50 independent tests.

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
| `backend/quant.py` | The Quant and up/down models, and their walk-forward tests |
| `backend/ai.py` | Calls the AI models, counts costs, enforces the spending limit |
| `backend/factcheck.py` | Checks the bots' claims against the facts |
| `backend/prompts.py` | Everything the bots are told |
| `backend/debate.py` | The three rounds, the judge and the final number |
| `backend/grading.py` | Grades old predictions and adds up the scores |
| `backend/daily.py` | The daily job |
| `backend/app.py` | The web server |
| `models/` | The trained models and their test results |
| `frontend/` | The web pages |

## Known limits

- **Survivorship bias:** the list only has companies that still trade, so backtests look too good.
- **Dividends are left out** of prices, for both the stocks and SPY.
- **Spin-offs can look like losses:** when a company gives shareholders shares of a new company,
  its price drops but they lost nothing. Yahoo adjusts for most newer spin-offs, but not all.
  The checks only catch very large ones.
- **Some ratios are "missing" on purpose:** for example price/earnings when a company lost money.
  Banks often have no standard revenue, debt or capital spending numbers. The SEC's data feed
  can also run months behind for some companies.
- **Profit is as reported,** so one-off gains or losses can distort price/earnings and margins.
- **Headlines** come from Yahoo. Many are only loosely about the stock, and heavily covered
  companies may only go back a few days.
- **Yahoo data** (yfinance) is unofficial and for personal use only. Tiingo's free plan is also
  personal use only, so check the terms before putting prices on a public site.
