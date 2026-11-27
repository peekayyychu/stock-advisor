# Today View and Current Price

## 1. Problem statement

Show one price snapshot for a supported NSE stock in INR, with its observation time or trading date, market status, and change from the previous close when comparable. Use the existing stock lookup, NSE calendar, and saved daily closes. A missing Today result leaves Earlier and Next usable. [Beta experience](../product/brief.md#beta-experience) · [Component boundaries](component-interactions.md#component-map)

## 2. Agreed behavior

- During a scheduled session, show the latest usable provider price as **Last available price** with its source timestamp. Delayed data is acceptable for the beta. If the provider has no usable price newer than the last verified close, show the close with its trading date. If neither is available, show **Price unavailable**.
- When the market is closed, show the last verified close and its trading date. Use **Market closed today** when the NSE calendar has no session that day and **Market closed** outside a scheduled session's hours.
- If the latest completed session's verified close is still pending, a newer eligible quote may be shown as **Last available price** with its actual timestamp. Otherwise use the last verified close when available. The scheduled refresh still publishes the verified daily close. [Saved closes and refresh](market-data-and-calendar.md#scheduled-refresh)

```mermaid
flowchart TD
    Today["Today request for a verified ticker"] --> Check["Read NSE session and saved daily closes"]
    Check -->|Market open| Quote["Try a recent timestamped provider observation"]
    Check -->|Market closed and latest close pending| Pending["Try a newer provider observation"]
    Check -->|Market closed and close verified| Close{"Any verified close?"}
    Quote -->|Usable observation and no newer saved close| Last["Show Last available price and timestamp"]
    Quote -->|No newer usable observation| Close
    Pending -->|Eligible newer observation| Last
    Pending -->|No newer observation| Close
    Close -->|Yes| Dated["Show verified close and trading date"]
    Close -->|No| Unavailable["Report Today unavailable"]
```

## 3. Provider read and comparison

For private development, start with an on-demand yfinance history read for recent regular-session data. Use the newest five-minute bar with a timestamp and a finite, positive close in INR. Display the timestamp supplied by the provider as the bar time in the NSE timezone. Use yfinance's existing caching and a short provider timeout. Empty data, rate limiting, or timeout triggers the Today fallback. Earlier and Next can still return their results. [yfinance history options](https://ranaroussi.github.io/yfinance/reference/yfinance.price_history.html#yfinance.scrapers.history.PriceHistory.history) · [yfinance caching](https://ranaroussi.github.io/yfinance/advanced/caching.html)

Find the session immediately preceding the displayed observation's trading session, using the NSE calendar. Use its verified saved close only when the prices are on the same share scale. Calculate the INR difference and percentage relative to that close. A displayed Friday close during a Sunday request compares with the session before Friday. Omit the change if that baseline is missing or a pending split makes comparability uncertain. [Stock split rules](market-data-and-calendar.md#stock-splits)

Pass one price, its source and observation time or trading date, the market status, and any available comparison with its baseline date. When no price can be shown, return a reason through the [shared error format](component-interactions.md#shared-error-format). The agent design owns tool names, tool count, and any agent-facing interval parameters.

## 4. Verification

| Fixture | Check |
|---|---|
| Open session with delayed provider bars | Show the most recent usable observation with its original bar time. A later fetch leaves the displayed timestamp unchanged. |
| Holiday or weekend with a verified close | Show **Market closed today**, the actual trading date, and a change against the session preceding that displayed close when comparable. |
| Before or after trading hours on a scheduled day | Show **Market closed**. If the latest close is pending, a newer eligible observation uses **Last available price** and its own timestamp. |
| Missing previous close or a pending split | Omit the change when a comparable baseline cannot be established. |
| Slow or empty provider response in a combined request | Show the dated saved close when available. Show **Price unavailable** when there is no usable price. Earlier and Next can still return their results. |

Use controlled fixtures to verify the display and fallback. Set the provider timeout within the request budget during implementation. Measure provider lag if tester feedback shows that Today needs a fresher update. [Beta data source decision](../product/brief.md#open-decisions)
