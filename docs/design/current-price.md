# Today View and Current Price

## 1. Problem statement

Show the latest available price for the current NSE trading day in INR, with its time in IST, market status, and change from the previous close when comparable. When today's price is unavailable, a dated earlier close can provide context. Use the existing stock lookup, NSE calendar, and saved daily closes. A missing Today result leaves Earlier and Next usable. [Beta experience](../product/brief.md#beta-experience) · [Component boundaries](component-interactions.md#component-map)

## 2. Agreed behavior

- Once today's verified close is saved, show it as **Today's close** with the NSE calendar's session close time in IST. The timestamp describes the session close.
- During today's session and after it ends while the close is pending, show the most recent usable quote from that session as **Last available price**, with the source timestamp in IST. Delayed data is acceptable for the beta. The scheduled refresh publishes the verified daily close. [Saved closes and refresh](market-data-and-calendar.md#scheduled-refresh)
- If the app has no price for today, say so. When an earlier verified close is available, show it as **Last verified close** with its actual trading date. If there is no usable quote or saved close, show **Price unavailable**.
- Use **Market closed today** when the NSE calendar has no session that day and **Market closed** outside a scheduled session's hours.

```mermaid
flowchart TD
    Today["Today request for a verified ticker"] --> Check{"Today's verified close saved?"}
    Check -->|Yes| Close["Show Today's close and session close time"]
    Check -->|No| Session{"Today's NSE session has started?"}
    Session -->|Yes| Quote{"Usable quote from today's session?"}
    Quote -->|Yes| Last["Show Last available price and source timestamp"]
    Quote -->|No| Fallback{"Earlier verified close available?"}
    Session -->|No| Fallback
    Fallback -->|Yes| Dated["Explain Today's price is unavailable and show dated last verified close"]
    Fallback -->|No| Unavailable["Show Price unavailable"]
```

## 3. Provider read and comparison

For private development, start with an on-demand yfinance history read for recent regular-session data. Use the newest five-minute bar with a timestamp and a finite, positive close in INR. Display the timestamp supplied by the provider as the bar time in the NSE timezone. Use yfinance's existing caching and a short provider timeout. Empty data, rate limiting, or timeout triggers the Today fallback. Earlier and Next can still return their results. [yfinance history options](https://ranaroussi.github.io/yfinance/reference/yfinance.price_history.html#yfinance.scrapers.history.PriceHistory.history) · [yfinance caching](https://ranaroussi.github.io/yfinance/advanced/caching.html)

Find the session immediately preceding the displayed observation's trading session, using the NSE calendar. Use its verified saved close only when the prices are on the same share scale. Calculate the INR difference and percentage relative to that close. A displayed Friday close during a Sunday request compares with the session before Friday. Omit the change if that baseline is missing or a pending split makes comparability uncertain. [Stock split rules](market-data-and-calendar.md#stock-splits)

Pass one price, its source, its trading date, the market status, and any available comparison with its baseline date. Carry the source observation timestamp for a quote and the calendar session close time for today's verified close as distinct facts. When no price can be shown, return a reason through the [shared error format](component-interactions.md#shared-error-format). The agent design owns tool names, tool count, and any agent-facing interval parameters.

## 4. Verification

| Fixture | Check |
|---|---|
| Open session with delayed provider bars | Show the most recent usable observation with its original bar time. A later fetch leaves the displayed timestamp unchanged. |
| Holiday, weekend, or before the session opens | Show the applicable market status. If there is an earlier verified close, show it with its trading date and a change against the preceding session when comparable. |
| Session ended and today's close is still pending | If today's session has an eligible quote, show **Last available price** with its source timestamp. Otherwise explain that today's price is unavailable and show a dated earlier close if one is saved. |
| Today's verified close has been saved | Show **Today's close** with the session close time from the NSE calendar, including special sessions. |
| Missing previous close or a pending split | Omit the change when a comparable baseline cannot be established. |
| Slow or empty provider response in a combined request | Show the dated saved close when available. Show **Price unavailable** when there is no usable price. Earlier and Next can still return their results. |

Use controlled fixtures to verify the display and fallback. Set the provider timeout within the request budget during implementation. Measure provider lag if tester feedback shows that Today needs a fresher update. [Beta data source decision](../product/brief.md#open-decisions)
