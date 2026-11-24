# Forecast Worker

## 1. Problem statement

Given a checked copy of an NSE stock's daily closing prices and a set of selected future trading dates, return a middle estimate and a price band for each selected close. The chart and forecast use the same saved price history. Before job submission, market data and calendar selects dates that fit the coverage rules and reports why a forecast is unavailable if it cannot select any. [Forecast date selection](market-data-and-calendar.md#forecast-date-selection)

Use the last-close method with bands based on historical price moves as the beta default. The worker must fit within the beta host's time and memory budget, including when requests arrive together. For live forecasts, it reads the saved PostgreSQL snapshot by ID. The [scheduled price refresh](market-data-and-calendar.md#scheduled-refresh) supplies that history independently. The [market-data design](market-data-and-calendar.md#4-price-history-for-the-forecast-model) explains how trading dates map to forecast steps. The [database design](database-design.md#5-read-a-forecasts-exact-inputs) explains how the worker loads its assigned version of the 128 closes.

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
- Check that 128 saved rows with a missing trading date in the required window are unavailable for forecasting. Check that supplying the missing close makes the window usable.
- Submit a forecast just before close and start the worker just after close. Check that it still uses the target dates assigned at submission.
- With Friday as the last usable close, ask for the next five closes after Monday's session ends. Check that the job selects Tuesday through Friday and the result is partial. During the grace period, explain that Monday's close is still missing. Add the stale-data label once it becomes late. Once Monday's close is saved, check that a fresh request for the same dates gets full coverage.
- Ask for a date beyond the forecast window. Check that the service automatically selects the eligible near-term dates, labels them as an alternative, and keeps the original target available for the explanation.
- Check that insufficient or unusable history, two late closes, a pending split, or no eligible future close yields unavailable with a reason. Check that an unsupported selected date yields `forecast_dates_unsupported` at the worker.
- Check that the worker reads the exact snapshot named by the request and returns `snapshot_unavailable` if the pinned history cannot be used. Check that the result carries the data-through date when known and `null` when unknown.
- Verify that success returns one band per selected date, in order. Simulate an unexpected calculation error and invalid output such as a missing, non-finite, or incorrectly ordered estimate. Check that these yield `forecast_failed` with a safe message and no bands. [Worker request and result](#4-worker-request-and-result)
- Verify that job requests and successful results serialize `error` as `null`. Reject job requests that omit `error` or contain an error object.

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

Support up to five trading steps from the last usable close. The job carries the snapshot ID and the dates selected at submission. Read that snapshot, map the selected dates to their trading steps, and return estimates for those dates only. If a selected date falls outside the supported steps or the pinned data cannot be used, return an unavailable status with the reason and data-through date when known. The analysis service retains the original request and uses the coverage details to explain a partial forecast or near-term alternative. [Forecast date selection](market-data-and-calendar.md#forecast-date-selection)

This choice comes from the 2026-06-01 through 2026-10-30 backtest. Five NSE stocks shared 22 cutoff dates, for 550 comparisons. Both scores below are percentages of the last close, with lower values preferred.

| Method | Mean absolute middle-estimate error | Mean interval score |
|---|---:|---:|
| Last close | 1.96% | 9.65% |
| Chronos Bolt Small | 1.99% | 9.85% |

The last-close bands scored better on four of the five stocks and 18 of the 22 cutoff dates. This evidence covers steps one through five on the selected stocks and dates. Evaluate any additional steps before enabling them.

Keep Chronos Bolt Small as a benchmark. A future open-source model can become an alternative or replace the default after a comparison on a separate date range. Use the same worker request and result for each method. Record the chosen method and its version in each forecast result.

## 4. Worker request and result

The worker receives a snapshot ID and selected dates, along with the job ID and the versions used to reproduce the computation. The analysis service retains the user's original dates and labels the forecast as full, partial, or a near-term alternative. A worker success covers exactly the selected dates, including when the user receives a partial forecast. [Forecast date selection](market-data-and-calendar.md#forecast-date-selection)

```mermaid
sequenceDiagram
    participant J as Job service
    participant W as Forecast worker
    participant D as Price snapshot store
    J->>W: Job request with pinned inputs and error set to null
    W->>D: Read pinned history by job and snapshot IDs
    D-->>W: Pinned closes and data-through date, or unavailable
    alt Pinned history unavailable or selected dates unsupported
        W-->>J: unavailable with code, message, and data-through date when known
    else Inputs usable
        W->>W: Compute and validate one band per selected date
        alt All bands valid
            W-->>J: success with dated INR bands, input provenance, and error set to null
        else Computation or output validation fails
            W-->>J: failed with code, message, and data-through date
        end
    end
```

### Request

All fields are required. `job_id` is a nonempty string and `snapshot_id` is a positive integer. `selected_dates` contains one to five unique NSE trading dates in ascending order as `YYYY-MM-DD` strings. Each date must also be within five trading steps of the pinned snapshot's last usable close. `method`, `method_version`, and `preprocessing_version` are nonempty strings identifying the calculation and the version of the rules that prepare the prices for it. The shared `error` field is `null` on a request.

In this synthetic calendar, snapshot `118` ends on Friday, January 3. Monday's session has ended by the time the request arrives, so the selected dates run Tuesday through Friday. Monday still uses one step of the five-step limit.

```json
{
  "job_id": "forecast-example-1",
  "snapshot_id": 118,
  "selected_dates": ["2025-01-07", "2025-01-08", "2025-01-09", "2025-01-10"],
  "method": "last_close",
  "method_version": "1",
  "preprocessing_version": "1",
  "error": null
}
```

### Result

Each result includes the job and snapshot IDs, method and version, preprocessing version, status, `data_through`, and the shared `error` field. On `success`, `error` is `null` and `data_through` is the last usable close date from the pinned snapshot. The result includes `currency` set to `INR` and `bands`, with one row per selected date in the same order. Every row has finite numeric values ordered `lower <= middle <= upper`.

```json
{
  "status": "success",
  "job_id": "forecast-example-1",
  "snapshot_id": 118,
  "method": "last_close",
  "method_version": "1",
  "preprocessing_version": "1",
  "data_through": "2025-01-03",
  "error": null,
  "currency": "INR",
  "bands": [
    {"date": "2025-01-07", "lower": 239.40, "middle": 247.10, "upper": 254.80},
    {"date": "2025-01-08", "lower": 237.20, "middle": 247.10, "upper": 257.00},
    {"date": "2025-01-09", "lower": 235.80, "middle": 247.10, "upper": 258.40},
    {"date": "2025-01-10", "lower": 233.15, "middle": 247.10, "upper": 261.05}
  ]
}
```

On `unavailable` or `failed`, `data_through` is the last usable close date when known and `null` otherwise. The `error` field contains `code` and `message`. Use the stable code to classify the outcome and its associated plain-language message to explain it. Exclude raw exception text from results. `unavailable` and `failed` omit `currency` and `bands`. [Shared error format](component-interactions.md#shared-error-format)

| Status | Error code | When to use it | Message |
|---|---|---|---|
| `unavailable` | `snapshot_unavailable` | The pinned history cannot be used. | The saved price history for this forecast is unavailable. |
| `unavailable` | `forecast_dates_unsupported` | A selected date falls outside the supported forecast steps. | The selected dates are outside the supported forecast window. |
| `failed` | `forecast_failed` | The forecast calculation or output validation fails unexpectedly. | The forecast could not be calculated. |

```json
{
  "status": "unavailable",
  "job_id": "forecast-example-1",
  "snapshot_id": 118,
  "method": "last_close",
  "method_version": "1",
  "preprocessing_version": "1",
  "data_through": null,
  "error": {
    "code": "snapshot_unavailable",
    "message": "The saved price history for this forecast is unavailable."
  }
}
```
