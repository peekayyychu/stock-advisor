# Market Data and Calendar

## 1. Problem statement

When someone asks for a stock or market forecast, this part of the app must answer three questions.

1. **Which stock do they mean?** Resolve the listing on the National Stock Exchange of India (NSE). If a name matches more than one stock, ask the user to clarify.
2. **What price history do we actually have?** Use daily records from finished trading sessions and show the date of the newest usable record.
3. **Which dates should the forecast cover?** Use the NSE calendar so the forecast follows actual trading days, including holidays and special sessions. [NSE market timings and holidays](https://betanseapi.nseindia.com/resources/exchange-communication-holidays)

### Terms used here

| Term | Plain meaning |
|---|---|
| Instrument | A specific thing people can trade, such as a stock, bond, or option. In this project, it means the specific NSE-listed stock the user asked about. The ticker is the short code used to look it up. |
| Trading session | A period when the exchange is open for trading. We use the exchange's local date to identify the day. |
| Daily bar | One day's price record. It typically includes the opening, highest, lowest, and closing prices. The current day's record can still change while trading is open. |
| Snapshot | A published version of one ticker's daily price history. The forecast and its chart use the same version. |
| Snapshot ID | The label that identifies the publication supplying the prices copied for a request. Unchanged price rows can stay in place when the current snapshot changes. |
| Data-through date | The last trading day covered by the snapshot. |
| Stale data | History that is missing a newer record we expected the data source to have published by now. A Friday close can still be current on Sunday. |

### What this part of the app must do

```mermaid
flowchart LR
    Analysis["Analysis service"] -->|"Stock, forecast length and request time"| Market["Market data and calendar"]
    Catalog["Supported stocks list"] -->|"Company names and verified tickers"| Market
    Calendar["Local NSE calendar"] -->|"Trading dates and special hours"| Market
    Source["Price provider or made-up test data"] -->|"Daily price records"| Refresh["Scheduled price refresh"]
    Refresh -->|"Publish checked history"| Snapshot["Saved price history"]
    Snapshot -->|"Current snapshot and one consistent window of saved closes"| Market
    Market -->|"Copied closes, snapshot ID, forecast targets, and coverage details"| Analysis
    Market -->|"Unavailable reason and last usable close date when known"| Analysis
    Analysis -->|"128 copied closes and targets with trading steps"| Forecast["Private forecast API"]
    Forecast -->|"Forecast bands or typed failure"| Analysis
    Analysis -->|"Retained closes, data-through date, and forecast bands"| Chart["Chart"]
```

- **Find the right stock.** Keep track of which ticker each data source uses for that stock. Similar company names or a reused ticker must never cause the app to pick the wrong stock silently. Report when a stock is outside our coverage.
- **Know when a daily record is ready.** The exchange closing, the data source publishing the record, and the app receiving a usable copy can happen at different times. For example, if the market has closed but today's record has yet to arrive, the app still uses the previous close if policy allows it and shows that date.
- **Check the price history.** Sort the daily records by date, check that prices are valid, flag missing or duplicate records, and say whether earlier prices were adjusted, for example to account for a stock split. A holiday is an expected gap. If a record is missing on a scheduled trading day, flag the gap and explain the reason if we know it.
- **Keep the forecast and chart in sync.** The analysis service retains the price window it read for the current request. It sends a copy of the forecast inputs to the private forecast API and builds the chart from the retained prices. If the data source corrects a price later, publish the corrected history under a new ID for future requests.
- **Reuse saved data.** Refresh prices on a schedule after the close. The API reads the saved history for forecasts and charts. If the data source fails, use the last good history while it is within the agreed age limit. Tell the user when the data is stale or unavailable.

### Where prices and trading dates come from

- **Prices:** When you run the app for your own testing, use `yfinance` to download real historical prices from Yahoo Finance. Its configurable on-disk cache saves items such as time zones and cookies. Some past price requests also reuse responses within the running process. The scheduled job stores checked daily closes in PostgreSQL for forecasts and charts. [yfinance caching guide](https://ranaroussi.github.io/yfinance/advanced/caching.html) · [History lookup source](https://github.com/ranaroussi/yfinance/blob/main/yfinance/scrapers/history.py)
- **Trading dates:** Keep NSE stocks in scope and use a local calendar checked against the exchange's published schedules and notices. The app can look up holidays and special sessions offline. Direct NSE API calls and unofficial NSE wrappers are outside the beta design. [NSE capital-market holiday circular](https://archives.nseindia.com/content/circulars/CMTR71775.pdf) · [NSE market timings and holidays](https://betanseapi.nseindia.com/resources/exchange-communication-holidays)

### Scope

This component covers completed daily records for supported NSE stocks. Store closing prices in Indian rupees. Design the current-session update separately from this daily data path. Use made-up data for offline tests and for the invite-only beta until we confirm that a source allows us to save and show real prices to testers. The `yfinance` docs describe Yahoo Finance's API as intended for personal use. Inviting other people to use the app raises a separate question about how we can share the data. [yfinance documentation](https://ranaroussi.github.io/yfinance/) · [NSE data usage policy](https://betanseapi.nseindia.com/static/market-data/nse-data-policy)

### How we’ll know it works

| Example | What should happen |
|---|---|
| The user asks before today's close, just after close, or after the daily record arrives. | The app uses the last valid completed record and updates the displayed date only once the new record is usable. |
| The forecast crosses a weekend, holiday, or special session. | The dates follow the exchange calendar. If the calendar lacks the dates we need, the app explains that it cannot give a reliable answer. |
| Several people ask about the same stock at once. | Each request reads saved history. The number of requests does not change how often we call the data source. |
| The scheduled job misses a trading day. | The app labels the last good history if one close is late. The next scheduled refresh fetches the missing close and any newly due closes. |
| The source times out or sends incomplete data. | The app labels older data if it is still usable. If no saved copy meets the age limit, it reports that the data is unavailable. |
| Monday's session has ended, its record is missing, and the user asks for the next five closes. | With Friday's close still saved, show Tuesday through Friday in a week without holidays. Explain that the following Monday exceeds the step limit. Add a stale-data label once Monday's bar is late. If Tuesday's record also becomes due while Friday is still the last usable close, the forecast is unavailable. |
| The user asks for a date next month, beyond the five-step limit. | Show the available near-term session dates automatically and label them as an alternative. Explain why the requested date is outside the window. |
| A price correction arrives while a forecast call is in progress. | The forecast and its chart keep the closes copied for that request. A fresh request can use the corrected history. |
| A company name is ambiguous or the stock has too little usable history. | The app can ask which stock the user meant or explain why it lacks enough data. |

### Working rules for the first release

1. **Forecast dates.** “The next five sessions” means the next five market closes after the server receives the request. That includes today's close if the user asks before it happens. Before calling the forecast service, market data and calendar selects the supported dates from the request or supplies the next available closes as a clearly labeled alternative. It gives each selected date a trading step measured from the latest close in the copied window. [Forecast date selection](#forecast-date-selection)
2. **Stale prices.** Start with a configurable grace period of 60 minutes after the scheduled session close. A valid completed bar can be used as soon as it arrives. If it is still missing after the grace period, count it as one late bar. Count only completed trading sessions whose bars are due. Allow a forecast with one late bar when the remaining checks pass and at least one future close fits within the step limit. Mark the forecast as based on stale data and show the actual data-through date. With two or more late bars, report that a new forecast is unavailable. Weekends and holidays add no late bars unless the exchange scheduled a trading session.
3. **History length.** The beta requires 128 usable closes on consecutive NSE trading dates, ending at the last usable close. Compare the copied dates with the calendar before calling the forecast service. If a close is missing within that window, return unavailable for the forecast and show the gap in any requested history chart. Dates after the last usable close follow the stale-price rule above.
4. **Supported stocks.** Use the NIFTY 50 as the candidate list for the NSE-only beta. Start with the members for which we can verify the ticker and obtain enough usable history. The local stock list defines coverage. See [Stock lookup](#2-stock-lookup) for how chat and the picker use it. [NIFTY 50 index](https://www.niftyindices.com/indices/equity/broad-based-indices/nifty--50)

The 60-minute grace period and one-late-bar limit are proposed starting defaults. Review them using observed provider delays before beta launch. The detailed design still needs to define the price validation rules, how the local calendar and stock list stay up to date, and which price source can be used for invitees.

## 2. Stock lookup

Keep one local CSV of supported stocks. Each row contains the company name, known nicknames, NSE ticker, and the ticker used by the price provider. The backend uses this list for verification and gives chat and the stock picker the names and NSE tickers from the same list.

```mermaid
flowchart LR
    List["Supported stocks CSV"] -->|"Company names and NSE tickers"| Agent["Existing chat agent"]
    List -->|"Company names and NSE tickers"| Picker["Stock picker"]
    List -->|"Verified ticker records"| Lookup["Python lookup_stock"]
    Message["User message"] --> Agent
    Agent -->|"One clear ticker or confirmed choice"| Lookup
    Agent -->|"Uncertain match"| Confirm["Ask the user to confirm"]
    Confirm -->|"User selects a candidate"| Lookup
    Agent -->|"Stock outside the list"| Unsupported["Report unsupported stock"]
    Picker -->|"User selects a result"| Lookup
    Lookup -->|"Verified stock"| Prices["Saved price history lookup"]
    Lookup -->|"Ticker is missing or no longer supported"| Unsupported
```

- **Chat.** Give the existing LLM the compact list of company names and NSE tickers when it reads the request. It can propose one ticker, ask the user to choose among candidates, or report that the stock is outside our list. This uses the same model call that reads the user's forecast request. A nickname or typo can produce a suggestion. Ask for confirmation if the intended stock is unclear, even if the suggested ticker exists.
- **Stock picker.** Filter the same list by exact or partial name and ticker matches. Picking a row confirms the ticker and uses zero LLM calls.
- **Backend check.** Both paths call `lookup_stock(ticker)` before reading saved prices. The Python function checks the current list and returns a verified stock record with its NSE ticker and provider ticker, or an unsupported result. Verification confirms the ticker is supported. Whether the user meant that ticker is handled by the chat or picker step.

Test exact names and tickers, nicknames, typos, names that could refer to several stocks, and unsupported stocks. Verify that unclear requests and invalid tickers stop before the saved price lookup. Start with the above flow and use those tests to decide whether code-based typo matching is needed.

## 3. Price history and stock splits

### Scheduled refresh

Start with a one-time import of daily history for the supported stocks. After that, run a Kubernetes CronJob to refresh closes when the 60-minute publication grace period has passed. The local calendar determines the close for each session, including special sessions. The exact schedule configuration belongs to the deployment design. [Jobs and triggers](scheduled-jobs.md)

```mermaid
flowchart LR
    Calendar["Local NSE calendar"] -->|"Expected trading dates and publication times"| Refresh["Scheduled price refresh compares dates"]
    Store["PostgreSQL price history"] -->|"Saved trading dates per stock"| Refresh
    Refresh -->|"Request missing daily closes"| Provider["Price source"]
    Provider -->|"Completed daily closes"| Check["Validate dates, prices and splits"]
    Check -->|"Valid history"| Refresh
    Check -->|"Invalid or unavailable prices"| Keep["Leave that stock's saved history in place"]
    Refresh -->|"Save new rows and publish snapshot"| Store
    Store -->|"Read current window and data-through date"| Request["Analysis API"]
```

- **Find and fetch missing closes.** Read ticker IDs and trading dates from PostgreSQL and compare them with the local NSE calendar. Request missing closes within the retained window as well as newly due closes. For example, if Monday and Wednesday are saved and Tuesday was a trading day, fetch Tuesday on the next refresh. The same scheduled refresh performs the check and the fetch. Use `yfinance` for those fetches in private development. Pace provider calls and save verified closes per ticker as they become available.
- **Save only changed data.** Store an ordinary new daily close once. Apply split adjustments or corrections to the current rows and publish a new snapshot ID in the same transaction. Each forecast records the snapshot ID from its copied closes. See the [database design](database-design.md#4-publish-prices-and-trim-history) for the 129-close retention rule and publication steps.
- **Serve saved history.** The analysis service reads one consistent PostgreSQL price window for the request. Show the date of the last usable close. Label a usable forecast stale if one expected close is late. With two or more late closes, report that the forecast is unavailable. A known split that has taken effect pauses new forecasts until the history is checked. [Consistent read](database-design.md#5-read-a-forecasts-exact-inputs)

Test the initial import, a normal close, a missed run followed by a successful refresh, a holiday or special session, and an outage affecting one ticker. Test Tuesday missing between saved Monday and Wednesday closes. The history chart should mark the gap, and forecasts should resume once Tuesday's close is saved and the other checks pass. Publish a new snapshot after the API copies its window. Verify that the forecast and chart both use the copied closes and a fresh request uses the new snapshot.

### Stock splits

Keep a separate, manually maintained CSV of confirmed split notices. Each row records the NSE ticker, the ex-date (the day the stock starts trading on the new share scale), the split ratio, and a link to the notice. Add a row for each new split and keep the earlier ones. The stock lookup CSV still has one row per stock.

```mermaid
flowchart TD
    Scheduled["Scheduled price refresh"] --> Check{"Has a listed split taken effect?"}
    CSV["Split notices CSV"] --> Check
    Check -->|"No"| Normal["Use normal refresh and freshness rules"]
    Check -->|"Yes"| Done{"Is the current history verified for the split?"}
    Done -->|"Yes"| Normal
    Done -->|"No"| Refresh["Fetch the full history window via yfinance"]
    Normal -->|"A sharp move suggests a possible split"| Refresh
    Refresh --> Compare["Compare closing prices for the same dates"]
    Saved["Saved price history"] --> Compare
    Compare --> Confirmed{"Is there a confirmed split for this move?"}
    CSV --> Confirmed
    Confirmed -->|"No"| Review["Check the price anomaly without rescaling"]
    Confirmed -->|"Yes"| Valid{"Do the prices use the new share scale?"}
    Valid -->|"No"| Pause["Keep the split pending and pause new forecasts"]
    Valid -->|"Yes"| Save["Save the new snapshot and mark the split complete together"]
    Save --> Resume["Use the checked snapshot for new forecasts"]
```

- **Pending.** The database has no checked snapshot ID for the split. Once the split session begins, pause new forecasts for that stock until a full refresh passes validation. The usual one-late-day fallback does not apply across a pending split.
- **Complete.** Save the checked copy as a new snapshot, point the stock at that copy, and save its ID with the split's completion record in one database transaction. Either all three changes take effect or none do. Later refreshes must keep using the post-split share scale. A failed refresh leaves the pending split available for retry.
- **When to check.** The scheduled job fetches the full history window for a confirmed split that has taken effect and is still pending. A sharp move detected during ingestion can also trigger a full-window check. The move alone cannot confirm a split. Use the CSV to confirm the date and ratio.
- **How to verify the adjustment.** Fetch the full lookback window from Yahoo Finance through `yfinance`. Compare several saved pre-split closes with the refreshed closes for the same trading dates. For a confirmed 2-for-1 split, a saved ₹1,000 close should be about ₹500 in the refreshed history. Check whether the same conversion explains the changes across those dates and validate the completed bars on the new share scale. If we cannot verify the adjustment, keep the split pending and retry later. For the beta, publish the provider's checked prices so we apply no second adjustment. Treat unexplained changes without a confirmed split as price data anomalies. A real price drop can remain valid after the usual checks. [yfinance price repair](https://ranaroussi.github.io/yfinance/advanced/price_repair.html)

Test that a confirmed split with correctly adjusted prices creates one new snapshot, unadjusted or inconsistent prices leave the split pending, and a large drop without a confirmed split never causes rescaling. Test that an interrupted save leaves the split pending and that a second split for the same stock gets its own completion record.

## 4. Price history for the forecast model

The analysis service copies the current snapshot's price window and uses the NSE calendar to select dates and their steps. The private forecast API calculates a middle estimate and a band from the supplied prices. The beta uses the last-close method. Chronos Bolt Small uses the same history when we compare methods in backtests. See the [beta forecast method](forecast-worker.md#3-beta-forecast-method).

### Forecast date selection

Resolve relative dates in IST (`Asia/Kolkata`) from the original server receipt time. A Next request with no stated date or horizon targets tomorrow's calendar date. An explicit date or horizon sets the requested dates. The NSE calendar determines which requested dates qualify and records closed days for the coverage explanation.

Before calling the forecast service, check the copied price window, freshness, and pending splits. For a usable snapshot, count five NSE sessions from the data-through date. The first session after the latest saved close is step one. A session is eligible if its close falls within that window and is still in the future at the original request time. An already finished session still counts as a step when its close is missing. If the calendar cannot establish the required session order, report why the forecast is unavailable.

If any of the requested dates are eligible, select those dates. Mark the result as partial when the selection omits a requested date. If the requested dates do not overlap the eligible sessions, select all eligible dates in order and label them as a near-term alternative. If the snapshot fails any check or there are no eligible dates, return unavailable with a reason and the last usable close date when known. The analysis service retains the original request and the coverage details so the response can explain which dates it shows and why.

Use the [shared error format](component-interactions.md#shared-error-format) for unavailable results. The market data checks distinguish insufficient closes (`price_history_insufficient`), a missing trading date in the required window (`price_history_gap`), history past the staleness limit (`price_history_stale`), a known split awaiting verification (`stock_split_pending`), and missing calendar coverage (`calendar_unavailable`). Use `forecast_dates_unavailable` when usable history and a valid calendar leave no eligible future close. The analysis service can add the last usable close date to the explanation when known.

```mermaid
flowchart TD
    Request["Requested dates and original server receipt time"] --> Check{"Saved history passes calendar, continuity, freshness, and split checks?"}
    History["Saved snapshot and data-through date"] --> Check
    Calendar["NSE trading dates and session close times"] --> Check
    Check -->|"Yes"| Eligible{"Future closes within five trading steps?"}
    Check -->|"No"| Unavailable["Return reason and last usable date when known"]
    Eligible -->|"No"| Unavailable
    Eligible -->|"Yes"| Overlap{"Any requested dates are eligible?"}
    Overlap -->|"Yes"| Requested["Select eligible requested dates and mark full or partial coverage"]
    Overlap -->|"No"| Alternative["Select eligible near-term dates and label the alternative"]
    Requested --> Analysis["Return copied closes, snapshot ID, selected dates with steps, and coverage"]
    Alternative --> Analysis
```

Assume a week without holidays and Friday is the last usable close. After Monday's session ends, Monday counts as step one, even while the close is still being published. The next five future closes are Tuesday through the following Monday. The five-step limit permits Tuesday through Friday, so send those dates with steps two through five and show a partial forecast. For a request about a specific date next month, show Tuesday through Friday as a near-term alternative. If the same request is made after Monday's close is saved, the window extends through the following Monday.

### Forecast service inputs and results

```mermaid
flowchart LR
    History["Saved price history"] -->|"Current copied price window"| Analysis["Analysis service"]
    Calendar["NSE calendar"] -->|"Session order and target steps"| Analysis
    Analysis -->|"Snapshot ID, dated closes, and dates paired with steps"| Forecast["Private forecast API"]
    Forecast -->|"Ordered prices and trading steps"| Model["Configured forecast method"]
    Model -->|"Three price estimates per step"| Forecast
    Forecast -->|"Selected dates with three estimates per date"| Analysis
```

| Boundary | Minimum data for the first version |
|---|---|
| Saved history | One row per completed trading session with its date and split-adjusted closing price in INR. The snapshot records its ID, stock, source, date of the latest usable close, and how prices were adjusted. |
| Forecast API input | The analysis service sends the snapshot ID, 128 consecutive closes in `closes` with `date` and `close`, and `targets` with `date` and `step`. The service uses the supplied trading steps. |
| Forecast method input | Closing prices in order from oldest to newest and the trading steps from the last usable close. The Chronos benchmark also requests P10, P50, and P90. The numerical method works with values and steps. |
| Forecast result | The lower, middle, and upper estimates for each selected trading date, plus the snapshot ID and forecast method and version. |

Keep the latest 129 verified daily closes per ticker in the live window. The analysis service keeps the copied window in memory for the forecast and chart. Keep longer historical datasets for offline evaluation, where past forecasts can be compared with the prices that actually followed. Closing prices are enough for the beta forecast and a line chart. Add opening price, high, low, or volume when an agreed chart, risk calculation, or model requires them.

The beta uses the 128-close window from the first comparison. If we evaluate Chronos at longer horizons, its configured limits are 2,048 input observations and 64 future steps in one pass, including any steps needed to bridge late data. Evaluate each candidate's input needs and supported steps before enabling it in the forecast service. [Chronos Bolt Small configuration](https://huggingface.co/amazon/chronos-bolt-small/blob/main/config.json)
