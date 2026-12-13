# Stock Advisor Product Brief

Use this brief as the product manager's starting context. It records the problem we want to solve, the beta decisions we've made, and the evidence we have so far.

## Base problem

**Working hypothesis.** A person researching an Indian stock needs a clear picture of how it moved before, how it is doing today, and where it might close over the next few trading sessions. They need to know which observations are current and how uncertain the outlook is.

The first audience is a small, invited group interested in researching Indian stocks. The audience and its needs still need validation with testers. The original project goal also includes learning how to deploy and operate an open-source service on existing hardware with zero additional spend.

## Beta experience

A tester can ask about a supported stock such as Infosys. The NIFTY 50 members form the candidate list. Prices and forecast ranges are in Indian rupees (INR). The overall-market view is deferred. Testers can ask for any of the following views together or separately.

| View | What it shows |
|---|---|
| Earlier | Saved closing prices or a historical chart, depending on what the user asks for and the dates available. Explain any gaps or limits. |
| Today | The latest available price for the current NSE trading day, its time in IST, and its change since the previous close when comparable. |
| Next | A chart of the middle estimate and full price range for each forecast date, with the saved closes used as context. Show the dates covered and explain the range and any limits. |

The beta's Today view shows one snapshot per stock. Charts show daily closes. A chart of movement within the current session is a later feature candidate.

Today can show a delayed quote from the current session with its source timestamp, including after the session ends while the verified close is pending. Once today's verified close is saved, show it with the session close time. If today's price is unavailable, say so and give the last verified close with its actual trading date when available. [Today design](../design/current-price.md)

Say **Market closed today** when the NSE calendar has no session scheduled for the day. Outside the hours of a scheduled session, say **Market closed**.

Interpret dates in IST. Next defaults to tomorrow's calendar date and uses the user's requested date or horizon when supplied, within the five-trading-step forecast limit. When the forecast can cover only some requested dates, show those dates as a **partial forecast**. When none of the requested dates fit, automatically show a clearly labeled **near-term forecast** if one is available. In both cases, explain which dates the user asked for, what the forecast actually covers, and why the coverage changed. If the saved history fails the forecast checks or there are no supported future dates, show why the forecast is unavailable and the last usable close date when available.

```mermaid
flowchart LR
    User["Invitee"] -->|"Ask about a stock"| Resolve["Identify the stock"]
    Resolve -->|"Several possible matches"| Confirm["Ask the tester to confirm"]
    Confirm -->|"Confirmed match"| Choose["Identify the requested views"]
    Resolve -->|"One clear match"| Choose
    Resolve -->|"Outside beta coverage"| Unsupported["Explain which stocks the beta covers"]
    Choose -->|"Earlier"| History["Show past daily closes"]
    Choose -->|"Today"| Current["Show latest update and its time"]
    Choose -->|"Next"| Read["Check saved closes and forecast step limit"]
    Read -->|"All requested dates fit"| Result["Show dated estimates and bands"]
    Read -->|"Some requested dates fit"| Partial["Show partial forecast and explain omitted dates"]
    Read -->|"None fit but a near-term forecast is available"| Alternative["Show near-term dates and explain the change"]
    Read -->|"Unusable history or no supported dates"| Explain["Explain why the forecast is unavailable"]
    Result --> Label["Show last close date and stale-data label when needed"]
    Partial --> Label
    Alternative --> Label
```

## Progress so far

| Area | What we've achieved |
|---|---|
| **Release scope** | Defined an invite-only beta for selected NSE stocks. The beta covers past daily closes, one current-session update, and a five-session outlook. Brokerage integration and trade execution are outside this release. |
| **Trust and fallback behavior** | Agreed on how to clarify ambiguous tickers, show the date of the prices used, label a forecast when one close is late, and pause forecasts when two are late or a known split is awaiting checked prices. |
| **Forecast evidence** | Ran the CPU smoke test and a real-price backtest across five stocks and 22 shared forecast start dates, for 550 matched comparisons. The last-close method scored slightly better overall on both middle-estimate error and price bands. We chose it as the beta default and kept Chronos Bolt Small as a benchmark. |
| **Beta access and data** | Chose private access on existing hardware. The design uses clearly labeled made-up data for invitees until a source permits saving and showing real prices. Hypothetical position sizing for invitees depends on review of the proposed experience. |

The standalone stock forecast tests have run. The chat, charts, stock picker, scheduled refresh, current-session view, and private deployment are at the design stage. See the [system design](../design/high-level.md) and the [stock forecast comparison](../design/forecast-worker.md#3-beta-forecast-method).

## Next iteration

Add fundamental and technical analysis to support longer-term stock research. Keep the beta price forecast to the next five trading sessions.

## Open decisions

- Verify whether the beta's data source covers the selected stocks and permits the intended use.

## What to learn from testers

- Can they find the stock and get the dates they were asking about?
- Can they explain what the price band means and identify the last usable close?
- Can they tell which dates are covered when the forecast is partial or shows a different period? Can they understand when and why a forecast is unavailable or uses older prices?
- Can they tell how recent today's update is? Do they also need to see the path prices took during the session?
