# Today View and Current Price

## 1. Problem statement

Show one price snapshot for a supported NSE stock in INR, with its observation time or trading date, market status, and change from the previous close when comparable. Use the existing stock lookup, NSE calendar, and saved daily closes. A missing Today result leaves Earlier and Next usable. [Beta experience](../product/brief.md#beta-experience) · [Component boundaries](component-interactions.md#component-map)

## 2. Agreed behavior

- During a scheduled session, show the latest available eligible price with its actual observation time. The open-market freshness policy is still open.
- When the market is closed, show the last verified close and its trading date. Use **Market closed today** when the NSE calendar has no session that day and **Market closed** outside a scheduled session's hours.
- If the latest completed session's verified close is still pending, a newer eligible quote may be shown as **Last available price** with its actual timestamp. Otherwise use the last verified close when available. The scheduled refresh still publishes the verified daily close. [Saved closes and refresh](market-data-and-calendar.md#scheduled-refresh)

```mermaid
flowchart TD
    Today["Today request for a verified ticker"] --> Check["Read NSE session and saved daily closes"]
    Check -->|Market open| Quote["Try a recent timestamped provider observation"]
    Check -->|Market closed and latest close pending| Pending["Try a newer provider observation"]
    Check -->|Market closed and close verified| Close{"Any verified close?"}
    Quote -->|Eligible observation| Show["Show one timestamped price"]
    Quote -->|Missing or stale| Fallback["Apply open-market fallback policy once agreed"]
    Pending -->|Eligible newer observation| Last["Show Last available price and timestamp"]
    Pending -->|No newer observation| Close
    Close -->|Yes| Dated["Show verified close and trading date"]
    Close -->|No| Unavailable["Report Today unavailable"]
```

## 3. Draft provider read and comparison

**Provider proposal.** For private development, make an on-demand yfinance history read for recent regular-session data. Start with the latest completed five-minute bar in the relevant NSE session and use its closing price if finite and positive. Use the provider's observation time in the NSE timezone. Confirm the provider's bar timestamp convention before deriving the bar end. The time we fetch a price says little about when the price was observed, especially if the feed is delayed. Use yfinance's existing caching and a short provider timeout. Empty data, rate limiting, or timeout affects the Today result only. Use labeled synthetic fixtures until the invitee data source is verified. [yfinance history options](https://ranaroussi.github.io/yfinance/reference/yfinance.price_history.html#yfinance.scrapers.history.PriceHistory.history) · [yfinance caching](https://ranaroussi.github.io/yfinance/advanced/caching.html)

**Comparison proposal.** Find the session immediately preceding the displayed observation's trading session, using the NSE calendar. Use its verified saved close only when the prices are on the same share scale. Calculate the INR difference and percentage relative to that close. For example, a displayed Friday close during a Sunday request compares with the session before Friday. Omit the change if that baseline is missing or a pending split makes comparability uncertain. [Stock split rules](market-data-and-calendar.md#stock-splits)

Pass one price, its source and observation time or trading date, the market status, and any available comparison with its baseline date. When no price can be shown, return a reason through the [shared error format](component-interactions.md#shared-error-format). The agent design owns tool names, tool count, and any agent-facing interval parameters.

## 4. Verification and open decisions

| Fixture | Check |
|---|---|
| Open session with a completed bar and a newer unfinished bar | The draft read selects the completed bar. A later fetch time leaves its observation time unchanged. |
| Holiday or weekend with a verified close | Show **Market closed today**, the actual trading date, and a change against the session preceding that displayed close when comparable. |
| Before or after trading hours on a scheduled day | Show **Market closed**. If the latest close is pending, a newer eligible observation uses **Last available price** and its own timestamp. |
| Missing previous close or a pending split | The draft comparison omits the change when a comparable baseline cannot be established. |
| Slow or empty provider response in a combined request | Today returns its available fallback or an unavailable reason. Earlier and Next can still return their results. |

Set the open-market freshness threshold and fallback for stale or missing observations after checking actual provider delay in private development. Verify the timestamp convention, choose a timeout within the request budget, and verify the invitee data source before showing real quotes.
