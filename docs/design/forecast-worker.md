# Forecast Worker

## 1. Problem statement

Given a checked copy of an NSE stock's daily closing prices and a set of future trading dates, return a middle estimate and a price band for each requested close. The chart and forecast use the same saved price history. If there is too little usable history, the history is too old, or the forecast method cannot reach the requested dates, return a clear reason.

Use the last-close method with bands based on historical price moves as the beta default. The worker must fit within the beta host's time and memory budget, including when requests arrive together. For live forecasts, it reads the saved PostgreSQL snapshot by ID. The [scheduled price refresh](market-data-and-calendar.md#scheduled-refresh) supplies that history independently. The [market-data design](market-data-and-calendar.md#4-price-history-for-the-forecast-model) explains how trading dates map to forecast steps.

## 2. Testing mechanism

```mermaid
flowchart LR
    Synthetic["Made-up closing prices"] -->|"Ordered prices and five steps"| Smoke["CPU smoke test"]
    Fixtures["Fixed prices and NSE calendar examples"] -->|"Known inputs and expected results"| WorkerTests["Worker tests"]
    History["Saved historical NSE prices"] -->|"Prices through each cutoff date"| Models["Chronos and last-close baseline"]
    Models -->|"Forecasts for dates after the cutoff"| Evaluation["Compare price error, interval score, and runtime"]
    History -->|"Actual closes after each cutoff"| Evaluation
    Evaluation -->|"Summary and individual forecasts"| Reports["Timestamped text report and CSV"]
    Reports --> Decision["Choose settings and check them on later dates"]
```

### CPU smoke test

Load `amazon/chronos-bolt-small` once on CPU, pass it a short sequence of made-up closes, and ask for five steps at P10, P50, and P90. Check that it returns five sets of three finite, ordered values. This checks model loading and the library call before we finalize the worker's request and response. [Chronos Bolt Small model card](https://huggingface.co/amazon/chronos-bolt-small)

On Windows, run these commands from the repository root in PowerShell using the existing Python 3.12 environment. Install the packages once, then run the [smoke-test script](../../scripts/smoke_forecast.py). The script downloads the model weights if they are missing from the local cache. [PyTorch installation guide](https://pytorch.org/get-started/locally/) · [Chronos package requirements](https://pypi.org/project/chronos-forecasting/)

```powershell
.\.venv\Scripts\python.exe -m pip install --index-url https://download.pytorch.org/whl/cpu torch
.\.venv\Scripts\python.exe -m pip install chronos-forecasting
.\.venv\Scripts\python.exe scripts\smoke_forecast.py
```

With the virtual environment active and PowerShell already in `scripts`, run `python smoke_forecast.py`.

### Worker tests with fixed data

Use small, repeatable examples. Check the dates and errors independently from forecast accuracy.

- Map each model step to an actual trading session. Cover weekends, holidays, and missing calendar coverage.
- When Friday is the last usable close and Monday's bar is late after Monday's session ends, request six steps for the next five closes. Leave Monday's estimate out of the result.
- Report insufficient or unusable history, too much staleness, and a request beyond the model's supported steps.
- Verify that the worker reads the exact snapshot named by the request and rejects missing, non-finite, or incorrectly ordered forecast values.

### Backtest on real prices

Use `yfinance` to fetch daily closes for personal testing and save the input dataset for repeatable runs. Start with one stock and one cutoff date. Give the model only the observations through that date, then compare the forecasts with the actual closes that followed. Repeat with rolling cutoffs across several supported stocks. Check the dates and account for stock splits consistently so a change in per-share scale does not distort the comparison.

For the first run, use the [single-stock backtest script](../../scripts/backtest_forecast.py). From the repository root with the virtual environment active:

```powershell
python -m pip install yfinance
python scripts/backtest_forecast.py INFY.NS 2026-06-01
```

After the single run works, add an end date to move the cutoff across the same stock's history:

```powershell
python scripts/backtest_forecast.py INFY.NS 2026-06-01 --rolling-until 2026-10-30
```

The script downloads one history range and loads Chronos once. It scores one cutoff every five returned sessions so the five-close evaluation windows do not overlap. Each cutoff uses the latest 128 closes through that date and the next five closes as actual results. It reports incomplete or split windows as skipped. It uses the trading dates returned by Yahoo. Validation against the NSE calendar and saving datasets for repeatable scoring belong to the broader evaluation.

For each forecast step, the baseline takes the absolute price changes over that many sessions within the available history. Its band extends from the last close by the 80th percentile of those percentage changes in either direction. Both methods report mean absolute P50 error, how often the actual close fell in the band, mean band width, and mean interval score. For the P10–P90 band, the interval score is the width plus 10 times how far the close fell outside the band. Lower is better. The report includes overall results and separate results for each forecast step. [Interval score definition](https://sites.stat.washington.edu/raftery/Research/PDF/Gneiting2007jasa.pdf#page=13)

Use `--also` to run the same comparison on stocks across several sectors:

```powershell
python scripts/backtest_forecast.py INFY.NS 2026-06-01 --rolling-until 2026-10-30 --also HDFCBANK.NS RELIANCE.NS MARUTI.NS SUNPHARMA.NS
```

The script loads Chronos once for the whole run. It reports results in rupees for each stock, then divides each P50 error and interval score by the last close available at that cutoff. The combined row gives each stock the same weight. Use a separate date range when evaluating a later change to the live method.

Each completed run saves two files in a new timestamped folder under `backtest-results/` at the repository root. The terminal prints the folder path.

- `summary.txt` contains the per-stock and cross-stock tables, the run settings, and any skipped dates.
- `forecasts.csv` contains one row per stock, cutoff, and forecast date. Each row includes both forecasts, the actual close, and the scores so the run can be analyzed in a spreadsheet or Python.

- Use the same stocks, cutoff dates, and forecast steps for each method. For future tests, compare 128, 256, and 512 sessions of input and evaluate longer horizons separately.
- Use the last observed close for the baseline's middle estimate. Use earlier price moves over the same forecast length to form its lower and upper estimates. Both methods can use only information available through that cutoff.
- Compare the P50 error, the share of actual closes inside the P10–P90 band, the band's width, and the interval score. Report results by forecast length. Record warm CPU time and peak memory separately from download, startup, and queue wait.
- Use an earlier evaluation period to choose settings and keep a later period for checking that choice. Set acceptance thresholds before scoring the later period.

## 3. Beta forecast method

Use the last-close method for the initial five-session forecast with 128 completed daily closes. The most recent close is the middle estimate for each step. Use the historical-move calculation above for the bands.

This choice comes from the 2026-06-01 through 2026-10-30 backtest. Five NSE stocks shared 22 cutoff dates, for 550 comparisons. Both scores below are percentages of the last close, with lower values preferred.

| Method | Mean absolute middle-estimate error | Mean interval score |
|---|---:|---:|
| Last close | 1.96% | 9.65% |
| Chronos Bolt Small | 1.99% | 9.85% |

The last-close bands scored better on four of the five stocks and 18 of the 22 cutoff dates. This evidence covers steps one through five on the selected stocks and dates. Treat forecasts that require extra steps to bridge late data as a separate case when setting the worker's supported step budget.

Keep Chronos Bolt Small as a benchmark. A future open-source model can become an alternative or replace the default after a comparison on a separate date range. Use the same worker request and result for each method. Record the chosen method and its version in forecast results and cache keys so a change of default cannot reuse another method's result.
