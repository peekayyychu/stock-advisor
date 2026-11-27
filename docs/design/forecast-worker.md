# Forecast Service

## 1. Problem statement

Given a checked copy of an NSE stock's daily closing prices and selected future trading dates, return a middle estimate and a price band for each target close. The main API uses one coherent PostgreSQL price window for the forecast and chart. It checks history, freshness, and splits and resolves the target dates and their trading-step offsets using the NSE calendar. [Forecast date selection](market-data-and-calendar.md#forecast-date-selection) · [Forecast-only flow](component-interactions.md#forecast-only-flow)

The forecast service accepts those inputs on a private `POST /forecast` endpoint and returns the result on the same HTTP call. It computes from the supplied inputs and keeps request data only for the call. The snapshot ID identifies the source of the prices. The service needs neither PostgreSQL nor an NSE calendar. Use the last-close method with bands based on historical price moves as the beta default. [Price refresh](market-data-and-calendar.md#scheduled-refresh) · [Reading forecast prices](database-design.md#5-read-a-forecasts-exact-inputs)

## 2. Testing mechanism

```mermaid
flowchart LR
    Synthetic["Made-up closing prices"] -->|"Ordered prices and five steps"| Smoke["CPU smoke test"]
    Fixtures["Fixed prices and NSE calendar examples"] -->|"Known inputs and expected results"| WorkerTests["API and forecast service tests"]
    History["Saved historical NSE prices"] -->|"Prices through each cutoff date"| Models["Chronos and last-close baseline"]
    Models -->|"Forecasts for dates after the cutoff"| Evaluation["Compare price error, interval score, and runtime"]
    History -->|"Actual closes after each cutoff"| Evaluation
    Evaluation -->|"Summary and individual forecasts"| Reports["Timestamped text report and CSV"]
    Reports --> Decision["Choose settings and check them on later dates"]
```

### CPU smoke test

Load `amazon/chronos-bolt-small` once on CPU, pass it a short sequence of made-up closes, and ask for five steps at P10, P50, and P90. Check that it returns five sets of three finite, ordered values. This checks model loading and the library call for the Chronos benchmark. [Chronos Bolt Small model card](https://huggingface.co/amazon/chronos-bolt-small)

On Windows, run these commands from the repository root in PowerShell using the existing Python 3.12 environment. Install the packages once, then run the [smoke-test script](../../scripts/smoke_forecast.py). The script downloads the model weights if they are missing from the local cache. [PyTorch installation guide](https://pytorch.org/get-started/locally/) · [Chronos package requirements](https://pypi.org/project/chronos-forecasting/)

```powershell
.\.venv\Scripts\python.exe -m pip install --index-url https://download.pytorch.org/whl/cpu torch
.\.venv\Scripts\python.exe -m pip install chronos-forecasting
.\.venv\Scripts\python.exe scripts\smoke_forecast.py
```

With the virtual environment active and PowerShell already in `scripts`, run `python smoke_forecast.py`.

### Forecast tests with fixed data

Use small, repeatable examples. Check the dates and errors independently from forecast accuracy.

- Resolve dates and step offsets at the API with the NSE calendar. Cover weekends, holidays, missing closes, and missing calendar coverage. Resolve a request just before close and deliver it to the service just after close. Check that the dates and steps are the ones resolved at request time.
- With Friday as the last usable close, ask for the next five closes after Monday's session ends. Check that the API sends Tuesday through Friday as steps two through five and labels the result partial. Explain the missing close during the grace period and add the stale-data label once Monday's close is late. After the close is saved, a fresh request for the same dates gets full coverage. A requested date beyond the five-step window can yield a labeled near-term alternative.
- Check that insufficient history, a missing close in the required window, two late closes, an effective split awaiting verification, or no eligible future close yields an unavailable reason at the API before it calls the forecast service. A call with an unsupported step yields `forecast_dates_unsupported` at the service.
- Publish a new snapshot during the API's price read. Check that the returned snapshot ID and all close rows come from one coherent window. Publish another snapshot after the API has copied the window and during the forecast call. The service must use the 128 supplied closes and the chart must use the API's original copy of up to 129 closes. Check that the service runs with no database or calendar access.
- Check that the successful HTTP response echoes the identifiers and returns one finite, ordered band per target date. Check that a calculation error or invalid output yields `forecast_failed`. Reject requests that omit `error` or send a non-null error field. [Forecast endpoint](#4-forecast-api-request-and-result)
- Hold the calculation slot open and verify that a second call returns `forecast_busy`. Exercise a deadline that expires before work starts and one that expires during calculation. Check for `forecast_timeout`, no late band delivery, and no overlapping calculation if timed-out work has yet to stop.
- Interrupt an HTTP call with a crash or disconnect. Check that a fresh **Retry** rechecks access and quota and sends a new request. During a graceful model rollout, check that the old process drains its active call and reports its own revision, and that the replacement reports its revision after loading and warming its model.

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
- Compare the P50 error, the share of actual closes inside the P10–P90 band, the band's width, and the interval score. Report results by forecast length. Record warm CPU time and peak memory separately from download and startup. Measure end-to-end HTTP latency separately.
- Use an earlier evaluation period to choose settings and keep a later period for checking that choice. Set acceptance thresholds before scoring the later period.

## 3. Beta forecast method

Use the last-close method for the initial five-session forecast with 128 completed daily closes. The most recent close is the middle estimate for each step. Use the historical-move calculation above for the bands.

Support up to five trading steps from the last usable close. A trading step counts each NSE session after the last supplied close, including a finished session with a missing close. The API selects each target date and computes its one-based step. The service calculates through the highest requested step and returns bands for the selected dates only. The analysis service retains the original request and uses the coverage details to explain a partial forecast or near-term alternative. [Forecast date selection](market-data-and-calendar.md#forecast-date-selection)

This choice comes from the 2026-06-01 through 2026-10-30 backtest. Five NSE stocks shared 22 cutoff dates, for 550 comparisons. Both scores below are percentages of the last close, with lower values preferred.

| Method | Mean absolute middle-estimate error | Mean interval score |
|---|---:|---:|
| Last close | 1.96% | 9.65% |
| Chronos Bolt Small | 1.99% | 9.85% |

The last-close bands scored better on four of the five stocks and 18 of the 22 cutoff dates. This evidence covers steps one through five on the selected stocks and dates. Evaluate any additional steps before enabling them.

Keep Chronos Bolt Small as a benchmark. A future open-source model can become an alternative or replace the default after a comparison on a separate date range. Use the same forecast service contract for each method. Report the revision that served each calculation.

## 4. Forecast API request and result

The main API calls `POST /forecast` over the private application network. It retains the original request and coverage decision. The forecast service returns a result for exactly the supplied targets, whether the API labels them full, partial, or a near-term alternative. [Shared contracts](component-interactions.md#shared-contracts)

```mermaid
sequenceDiagram
    participant A as Analysis service
    participant F as Private forecast service
    A->>F: POST /forecast with copied closes, targets, identifiers, and deadline
    F->>F: Validate inputs and check deadline and capacity
    alt Invalid input, expired deadline, or no slot available
        F-->>A: Typed error with request and snapshot IDs when valid
    else Request admitted
        F->>F: Calculate through highest target step and validate bands
        alt Valid result before deadline
            F-->>A: Bands for supplied dates with serving method and revision
        else Calculation fails or deadline expires
            F-->>A: Typed failure or timeout
        end
    end
```

### Request

| Field | Required value |
|---|---|
| `request_id` | Opaque nonempty ID for this forecast call. The main API generates it. |
| `snapshot_id` | Positive integer identifying the saved price window used by the main API. |
| `deadline_at` | Absolute deadline as an RFC 3339 UTC timestamp. The caller and service both apply it. |
| `closes` | Exactly 128 rows, each with `date` as `YYYY-MM-DD` and a finite, positive `close` in INR. The API verifies they are consecutive NSE sessions and sorts them from oldest to newest. |
| `targets` | One to five rows, each with `date` as `YYYY-MM-DD` and `step` as an integer from 1 to 5. Each date follows the final close, and dates and steps both increase strictly. The API calculates the step for each date with the NSE calendar. |
| `error` | `null`. |

The service validates the supplied dates, step order and range, and price values. It uses each supplied step as an offset into the calculation. Personal inputs and user identity stay in the main API.

For example, snapshot `118` ends on Friday, January 3. On Monday evening before the new close arrives, the API selects these targets. Monday counts as step one even though it is past the time when the request can forecast it.

```json
[
  {"date": "2025-01-07", "step": 2},
  {"date": "2025-01-08", "step": 3},
  {"date": "2025-01-09", "step": 4},
  {"date": "2025-01-10", "step": 5}
]
```

### Result

Echo the request and snapshot IDs when valid. Include `status`, `data_through` from the last supplied close when known, and the shared `error` field. Include the actual `method`, `method_version`, `model_revision`, and `preprocessing_version` used. Set those fields to `null` when no method runs. Last close has a method version and a `null` model revision.

A success has `error: null`, `currency: "INR"`, and one band per target date in the supplied order. All band values are finite and ordered `lower <= middle <= upper`. The API checks the returned identifiers and dates before pairing the bands with its saved price copy.

```json
{
  "status": "success",
  "request_id": "forecast-example-1",
  "snapshot_id": 118,
  "method": "last_close",
  "method_version": "1",
  "model_revision": null,
  "preprocessing_version": "1",
  "data_through": "2025-01-03",
  "error": null,
  "currency": "INR",
  "bands": [
    {"date": "2025-01-07", "lower": 239.40, "middle": 247.10, "upper": 254.80},
    {"date": "2025-01-08", "lower": 235.80, "middle": 247.10, "upper": 258.40},
    {"date": "2025-01-09", "lower": 233.15, "middle": 247.10, "upper": 261.05},
    {"date": "2025-01-10", "lower": 230.20, "middle": 247.10, "upper": 264.00}
  ]
}
```

An unsuccessful response omits `currency` and `bands`. Use `null` for `data_through` if unknown and populate the shared error object with a stable code and safe message. [Shared error format](component-interactions.md#shared-error-format)

| Status | Error code | When to use it | Message |
|---|---|---|---|
| `unavailable` | `forecast_dates_unsupported` | A target step falls outside the supported range. | The selected dates are outside the supported forecast window. |
| `failed` | `forecast_input_invalid` | The forecast input fails validation. | The forecast inputs could not be used. |
| `busy` | `forecast_busy` | The calculation slot is occupied. | The forecast service is busy. Try again. |
| `timeout` | `forecast_timeout` | The deadline has passed before the forecast result is available. | The forecast took too long. Try again. |
| `failed` | `forecast_failed` | The calculation or its result validation fails unexpectedly. | The forecast could not be calculated. |

## 5. Capacity and model lifecycle

Start with one forecast service replica and one active calculation. Return `forecast_busy` when the slot is occupied. Stop waiting at the request deadline and drop late results. If a timed-out calculation is still running, keep its slot occupied until it exits. Determine the deadline and deployment grace period from measured CPU time and end-to-end latency. If the call is interrupted, the browser can ask the main API to start a fresh authorized request. [Interrupted forecast](component-interactions.md#interrupted-forecast)

Last close needs only the copied prices. If a model is enabled later, supply the weights locally and load and warm the configured revision once per process before readiness. Keep that instance in the process for its lifetime. During a graceful rollout, stop admitting new calls on the terminating process and give it time to finish the active calculation within the request deadline. A crash may interrupt the call. The response names the revision that served it, even during a rollout. [Kubernetes readiness](https://kubernetes.io/docs/concepts/workloads/pods/probes/#readiness-probe) · [Pod termination](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/#pod-termination)

```mermaid
flowchart LR
    Local["Configured local model weights"] --> Warm["Load and warm once in each process"]
    Warm --> Ready["Mark process ready to serve this revision"]
    Ready --> Drain["Stop admitting traffic during graceful termination"]
    Drain --> Finish["Finish the active call within its deadline"]
    Finish --> Stop["Stop the process"]
```
