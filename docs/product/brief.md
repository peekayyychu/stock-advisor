# Stock Advisor Product Brief

Use this brief as the product manager's starting context. It records the problem we want to solve, the beta decisions we've made, and the evidence we have so far.

## Base problem

**Working hypothesis.** A person researching Indian stocks needs a clear picture of how a stock or the overall market moved before, how it is doing today, and where it might close over the next few trading sessions. They need to know which observations are current and how uncertain the outlook is.

The first audience is a small, invited group interested in researching Indian stocks and the broader market. The audience and its needs still need validation with testers. The original project goal also includes learning how to deploy and operate an open-source service on existing hardware with zero additional spend.

## Beta experience

A tester can ask about a supported stock such as Infosys or about the overall market. Use the NIFTY 50 index as the first overall-market view. Testers can ask for any of the following views together or separately.

| View | What it shows |
|---|---|
| Earlier | A chart of daily closing prices for a stock or closing index levels for the NIFTY 50. |
| Today | The latest available price or index level, its change since the previous close, and the time of the update. |
| Next | A middle estimate and price band for each of the next five trading sessions. Show the last completed close used for the forecast and explain the bands in plain language. |

The beta's Today view shows one snapshot per stock or index. Charts show daily closes. A chart of movement within the current session is a later feature candidate.

```mermaid
flowchart LR
    User["Invitee"] -->|"Ask about a stock or the market"| Resolve["Identify the stock or NIFTY 50"]
    Resolve -->|"Several possible matches"| Confirm["Ask the tester to confirm"]
    Confirm -->|"Confirmed match"| Choose["Identify the requested views"]
    Resolve -->|"One clear match"| Choose
    Resolve -->|"Outside beta coverage"| Unsupported["Explain that the stock is unsupported"]
    Choose -->|"Earlier"| History["Show past daily closes"]
    Choose -->|"Today"| Current["Show latest update and its time"]
    Choose -->|"Next"| Read["Check saved completed daily closes"]
    Read -->|"Usable history"| Result["Show dated estimates, bands and last close date"]
    Read -->|"Stale but still usable"| Stale["Show the result with a stale-data label"]
    Read -->|"History unusable"| Explain["Explain why the forecast is unavailable"]
```

## Progress so far

| Area | What we've achieved |
|---|---|
| **Release scope** | Defined an invite-only beta for individual NSE stocks and the overall market through the NIFTY 50. Use the NIFTY 50 members as candidates for individual stock coverage too. The beta covers past daily closes, one current-session update, and a five-session outlook. Brokerage integration and trade execution are outside this release. |
| **Trust and fallback behavior** | Agreed on how to clarify ambiguous tickers, show the date of the prices used, label a forecast when one close is late, and pause forecasts when two are late or a known split is awaiting checked prices. |
| **Forecast evidence** | Ran the CPU smoke test and a real-price backtest across five stocks and 22 shared forecast start dates, for 550 matched comparisons. The last-close method scored slightly better overall on both middle-estimate error and price bands. We chose it as the beta default and kept Chronos Bolt Small as a benchmark. |
| **Beta access and data** | Chose private access on existing hardware. The design uses clearly labeled made-up data for invitees until a source permits saving and showing real prices. Hypothetical position sizing for invitees depends on review of the proposed experience. |

The standalone stock forecast tests have run. The chat, charts, stock picker, scheduled refresh, current-session view, and private deployment are at the design stage. Evaluate the NIFTY 50 forecast separately before serving it to testers. See the [system design](../design/high-level.md) and the [stock forecast comparison](../design/forecast-worker.md#3-beta-forecast-method).

## Open decisions

- Decide how fresh the current-session view needs to be. A timestamped hourly update is the starting proposal.
- Verify whether the beta's data source covers both the NIFTY 50 and individual stocks at the required freshness.

## What to learn from testers

- Can they find the stock or overall-market view and get the dates they were asking about?
- Can they explain what the price band means and identify the last usable close?
- When a forecast is unavailable or uses older prices, is the explanation clear enough for them to understand what happened?
- Can they tell how recent today's update is? Do they also need to see the path prices took during the session?
