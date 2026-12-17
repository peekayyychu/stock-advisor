# Analysis Tools, Chat, and Widgets

**Status.** The local Pydantic AI adapter accepts text conversations and streams stock widgets over AG-UI. The vendored AG-UI Dojo app builds and runs on the host, with its CopilotKit runtime forwarding requests to the containerized adapter. Beta-model routing checks are pending. [Run instructions](../../README.md#launch-the-full-local-app) · [Open details](#7-open-details)

## 1. Problem statement

An invitee can ask for earlier prices, today's update, and a forecast for one stock in the same message. The browser needs dated, authoritative values to render the requested results. The chat model needs a small set of facts and instructions for each tool so it can explain the result or a limitation. A missing quote or forecast should leave other available results visible. A successful forecast must still use the saved price window specified in the forecast contract. [Beta experience](../product/brief.md#beta-experience) · [Forecast-only flow](component-interactions.md#forecast-only-flow)

## 2. Design decision

**Agreed.** The history tool reads saved daily closes for the requested date or range. It calls the current-price interface once when the request also asks for Today. A separate tool handles forecast intent. The application forwards validated widget payloads to the authorized browser unchanged, as a single event per widget. The agent formulates any results that need a chat answer from compact facts and statuses. When the forecast is unavailable, the agent states the reason in chat and the price results remain visible. [Today behavior](current-price.md#2-agreed-behavior)

**Trade-off.** A combined request needs one call for history and Today, and the application can deliver that result while the separate forecast is pending. The quote read can take longer than the history read, so the combined result keeps independent statuses and uses the current-price path's deadline and fallback. Direct widget delivery preserves the numbers and dates produced by the tool and keeps chart arrays out of model context. The application and browser share responsibility for validating and rendering the widget schema.

**Working assumptions.** Keep the existing tool names. When Earlier and Today are both requested, the agent uses the combined history tool once for that stock.

## 3. Tool inputs, outputs, and agent instructions

The API verifies invite access, quota, and the requested stock. Resolve ambiguous stocks with the invitee. Use the same validated ticker for tools in a combined request. Clarify missing inputs for the affected result and proceed with independently usable requests. The analysis service orchestrates market data, current-price, and forecast calls. The adapter handles model instructions and browser delivery. [Stock lookup](market-data-and-calendar.md#2-stock-lookup) · [Component boundaries](component-interactions.md#component-map)

Use only the returned dates, prices, and reasons when describing tool results.

**Dates.** Resolve relative dates from the server's original receipt time in IST (`Asia/Kolkata`). Today refers to the current IST date. Next without a stated date or horizon targets tomorrow's calendar date in IST. Honor any date or horizon the user specifies and use the NSE calendar to determine which requested future closes can be forecast. [Forecast date selection](market-data-and-calendar.md#forecast-date-selection)

**Earlier.** Look up the requested trading date or read saved closes within the requested range. The store keeps up to 129 verified closes per stock. For a single date, report whether the market was closed or the close is unavailable if the lookup yields no price. For a range, report any missing trading sessions and limits of the saved history. A range ending today includes today's close once it is verified and saved. Earlier-only requests use the saved history. [Saved price window](market-data-and-calendar.md#forecast-service-inputs-and-results)

**Today.** Show the latest available price for the current NSE trading day. Use the source timestamp for an intraday quote and the session close time for today's verified close. Show times in IST. When today's price is unavailable, identify any fallback as the last verified close and give its actual trading date. [Today display and fallback rules](current-price.md#2-agreed-behavior)

| Tool | Input and application result | Instruction given to the agent |
|---|---|---|
| `get_price_history` | Verified ticker, requested date or range, and whether Today was requested. Returns the saved-close result and, when requested, a separate Today result or status. | Use for Earlier. Honor the requested presentation and report limitations from the result. When Today is included, use its returned label and time or close date. |
| `get_current_price` | Verified ticker. Returns the same Today result or status used by the history tool for combined requests. | Use for Today on its own or alongside Next. Use the returned label and the observation time, session close time, or dated fallback. Mention a change when the tool supplies a comparable change. Explain unavailability using the returned reason. |
| `get_forecast` | Verified ticker and requested forecast dates or horizon, defaulting to tomorrow in IST. Uses a coherent copy of saved closes to resolve coverage and calculate the forecast. Returns an annotated forecast widget or a typed status. | Use when the user asks for a forecast. A usable result carries its dates, coverage, and explanation in the widget. For an unavailable result, explain the reason in chat and include the last usable close date if provided. |

Price widgets carry the stock, INR units, and the exact data needed by the renderer. History carries dated daily closes and gap markers. Today carries a source-timestamped quote, today's verified close with its session close time, or a dated fallback. It also carries market status and a comparison when available. A forecast widget carries its own history and forecast series, the requested and returned dates, the data-through date, and the method and coverage labels. An unavailable forecast carries its error code, user-facing message, and data-through date when known. It produces a chat explanation only. The separate interrupted forecast path keeps its **Retry** action and starts a fresh authorized request. [Shared error format](component-interactions.md#shared-error-format) · [Interrupted forecast](component-interactions.md#interrupted-forecast)

### Earlier result

Choose the presentation based on what the user asks for and the saved closes available. A request for a specific price can be answered in chat. A request for a historical chart or price movement can use a chart of the saved series. These rules apply to the Earlier part of a combined request as well.

| Request | Facts for the model | Result in the browser |
|---|---|---|
| A specific closing price with a saved close | Stock, requested trading date, and exact saved close in INR. | Chat answer with the date and price. |
| Historical graph or price movement, with saved closes | Compact coverage or status if a separate chat answer is needed. | Daily-close chart with the stock, INR units, requested dates, and available closes in trading-date order. Mark missing trading sessions and show any limit on the dates covered. |
| Date or range with no saved close | Stock, requested date or range, and the reason when known, such as a closed session, missing close, or a date outside the saved history. | Chat explanation. |

For a partially covered range, show the available closes and use the NSE calendar to identify missing trading sessions. Regular non-trading days are expected. If today's session is still underway or the close is pending, describe that at the end of the range. Keep the daily series in the browser payload and use the shared error format for an unavailable result. [Shared error format](component-interactions.md#shared-error-format)

### Next result

Plot the verified closes used for the forecast as historical context. For every returned target date, plot the middle estimate and both edges of the forecast range. Label the history and estimate and shade the range between its edges. For a one-day forecast, show the estimate as a point and the range as an interval. The chart shows the last verified close date and the actual forecast dates. It explains any partial coverage or near-term alternative, including when the requested date is a market holiday. If the forecast is unavailable, pass the reason and last usable close date, when known, to the model for chat.

**Proposed chart wording.** Label the middle estimate **Last close estimate** and the band **Historical-move range**. Explain that the estimate starts from the last verified close and that the width uses the 80th percentile of absolute historical moves over the same number of trading sessions. This describes the historical sample. Measuring future coverage requires separate evaluation. [Forecast band review](design-review.md#fw-02--the-baselines-historical-move-band-needs-clearer-labels--high)

### Widget delivery

The analysis tool prepares and validates the widget payload. The adapter wraps each widget in one event for the authorized run and forwards its fields and values unchanged. The browser chooses a registered renderer from the widget type. The widget carries its own labels and explanation. When a result needs a chat reply, the adapter gives the model compact facts and status. Browser-only data stays outside the model's tool result and conversation history. The server links any private forecast identifiers to the run internally. [Model summary and browser events](component-interactions.md#shared-contracts) · [Pydantic AI AG-UI events](https://pydantic.dev/docs/ai/integrations/ui/ag-ui/)

Dojo's CopilotKit runtime calls `POST /agentic_chat` on the Pydantic AI adapter. The standalone Vite frontend uses `POST /chat` on the same adapter. As each tool completes, the adapter emits one `CUSTOM` event named `stock_widget` per chart. The event's `value` carries the analysis widget unchanged, with `type` set to `history` or `forecast`. The tool returns compact facts and status to the model. The local adapter replays only the visible user and assistant text on follow-up requests. Authenticated server-side conversation history is planned for beta access.

```mermaid
flowchart LR
    Browser -->|POST /api/copilotkit/pydantic-ai| Dojo[Host Dojo and CopilotKit runtime]
    subgraph Compose[Docker Compose]
        Chat[Chat API] --> DB[(PostgreSQL)]
        Chat --> Forecast[Forecast API]
    end
    Dojo -->|AG-UI POST /agentic_chat on port 8080| Chat
```

```mermaid
flowchart LR
    Tool["Analysis tool result"] -->|"Compact facts and status"| Agent["Agent adapter with tool instructions"]
    Agent -->|"Model-facing result"| Model["Chat model"]
    Model -->|"Explanation"| Agent
    Agent -->|"Chat text"| Browser["Authorized browser"]
    Tool -->|"Validated widget payload when available"| Stream["Adapter adds run metadata"]
    Stream -->|"Unchanged widget payload"| Browser
```

## 4. Combined price request

> Show me this stock over the last month, today's price, and the next five trading sessions.

The conversation has an established stock. The agent selects `get_price_history` and `get_forecast` in one model response. The tools run concurrently with the same verified ticker. The history tool reads saved closes and fetches the latest available Today result. The browser displays the daily chart and Today update as soon as the price result is ready. The delayed quote shows its source timestamp. The forecast tool checks its own saved price window. If it finds a gap, the agent explains that a required daily close is missing and the price chart and Today update remain visible. A usable forecast yields its own widget with a coverage explanation.

```mermaid
sequenceDiagram
    actor B as Invitee browser
    participant A as API and agent adapter
    participant H as History tool
    participant M as Market data and calendar
    participant Q as Current-price path
    participant F as Forecast tool

    B->>A: Ask for history, Today, and forecast
    A->>A: Authorize, select both tools, and verify the ticker
    par Earlier and Today
        A->>H: Request last month of closes and Today
        H->>M: Read daily closes for the requested month
        H->>Q: Fetch the Today result
        Q-->>H: Timestamped observation, dated close, or unavailable status
        H-->>A: Price result and compact facts
        A-->>B: Send price widget data
    and Next
        A->>F: Request next five trading sessions
        F->>M: Read forecast inputs and resolve dates
        alt Usable forecast returned
            F-->>A: Forecast widget and coverage facts
            A-->>B: Send forecast widget data
        else Forecast unavailable
            F-->>A: Unavailable status and reason
        end
    end
    opt A result needs a chat reply
        A-->>B: Provide the text answer or explain unavailability
    end
```

If the Today read times out or returns no usable quote, it can supply a dated verified close under the existing fallback rules. If the read has neither a usable quote nor a verified close, the result still carries usable history. If history is unavailable and Today succeeds, the Today result is still visible. The forecast makes its own eligibility decision using saved daily closes. [Today fallback](current-price.md#2-agreed-behavior) · [Forecast date selection](market-data-and-calendar.md#forecast-date-selection)

## 5. Routing and specialist context

**Requirement.** Adding a research capability must keep its instructions, tool definitions, source material, and intermediate results out of unrelated model requests. Measure token use across the whole request, including routing, specialist calls, and any final chat response. A shorter chat prompt can still cost more if the added calls repeat context.

**Beta decision.** Use one Pydantic AI agent with the three price tools in one toolset. Put shared routing rules in the agent instructions and tool-specific guidance in the tool descriptions. The first model request handles intent and tool selection together, using the user message and relevant conversation state such as an established stock. When the stock is ambiguous, ask the user to clarify before reading prices. For results that need a chat answer, the same agent uses compact facts and statuses to write the reply. [Pydantic AI agent instructions](https://pydantic.dev/docs/ai/core-concepts/agent/#instructions) · [Function tools](https://pydantic.dev/docs/ai/tools-toolsets/tools/)

Select all independent tools with usable inputs in one model response. The application validates their arguments and uses the same canonical ticker for the run. Pydantic AI runs independent calls concurrently when the model emits them together. For Earlier and Today together, `get_price_history` handles both with one Today lookup. If Next is also requested, `get_forecast` can run alongside it. An unavailable result leaves the other tools free to finish. Verify this behavior with the model configured for the beta. [Concurrent tool calls](https://pydantic.dev/docs/ai/tools-toolsets/tools/#limiting-concurrent-tool-calls)

A future fundamentals agent can own its instructions, company-document retrieval, and news tools. Prepare the company documents for retrieval ahead of time and give the specialist the relevant passages and dated sources for the question. Return findings and source references for chat to present. A request for today's price uses only the price path. A request for today's price and an explanation of the company's operating margin can use both paths, each with its own inputs. [Product scope for the next iteration](../product/brief.md#next-iteration)

```mermaid
flowchart LR
    Chat["Chat request and relevant conversation state"] --> Route["Select requested capabilities"]
    Route -->|"Validated ticker and requested price views"| Prices["Price and forecast tools"]
    Route -->|"Validated ticker and fundamentals question"| Fundamentals["Future fundamentals agent"]
    Sources["Company filings and news tools"] -->|"Relevant passages and dated sources"| Fundamentals
    Prices -->|"Compact facts and status"| Answer["Chat response"]
    Fundamentals -->|"Findings and source references"| Answer
    Prices -->|"Unchanged widget payloads"| Browser["Browser"]
    Answer --> Browser
```

## 6. Verification and implementation order

| Fixture | Expected behavior |
|---|---|
| Combined Earlier, Today, and successful Next | The model selects history and forecast in the same response. Both calls start before either finishes. The history call fetches Today once. Both use the resolved ticker. The browser receives both results in either completion order. |
| Same request with a required forecast close missing | History and Today still appear. The forecast widget count is zero. Chat mentions the missing close. |
| Today read yields an older verified close or no usable result | The browser displays the actual verified close date or the unavailable status. The usable history chart still appears in both cases. |
| Earlier on its own for one date | Read the requested date from saved history. Chat gives the exact dated close or the reason it is unavailable. Today lookup count is zero. |
| Earlier chart request for a range with a missing trading session | Show the available dated closes and mark the gap and coverage in the chart. Today lookup count is zero. |
| Today-only or forecast-only request | Today-only uses the Today tool alone. Forecast-only uses the forecast tool alone and renders a forecast widget if available. |
| Today and Next together, including a follow-up | The Today and forecast tools run concurrently for the same verified stock. An ambiguous stock prompts a clarification before either tool reads prices. |
| Widget sent to the browser followed by continued chat | Compare the tool's widget against its single event payload. A recording model adapter sees only compact facts and status in the immediate tool result and subsequent history. An invalid widget or a mismatched run cannot reach the renderer. |
| Default Next around midnight IST | Resolve tomorrow from the IST receipt date, including when it differs from the UTC date. Plot the three forecast values for that date when eligible. An explicit date or horizon takes precedence. |
| Partial or near-term forecast, and then a separate interrupted run | Show the dates actually covered and the data-through date for the usable result. The interrupted run shows **Retry**. Rechecking access after revocation denies retry before any forecast call. |
| Price-only question after a fundamentals discussion, once fundamentals is available | The price path can resolve a reference to the prior stock. No fundamentals instructions, tool definitions, filings, news results, or intermediate messages reach the price request's model calls. |

The local AG-UI demo verifies the tool results through `POST /chat` with synthetic fixtures and the private forecast API. The stream tests compare widget payloads at the producer and client boundaries and check that chart series stay outside model-facing results. Verify the combined, standalone, and unavailable flows in the browser, then exercise the interrupted flow once authenticated Retry is available.

Record missed and unnecessary tool calls, total model requests, input and output tokens, and end-to-end latency for single-view, mixed-view, and follow-up requests. Use these measurements if a separate routing step is considered later.

## 7. Open details

- Verify that the browser renders both charts in either completion order and keeps a usable chart when the other view is unavailable. The local demo shows charts for the latest turn and presents Today in the streamed reply. Final beta placement is open.
- Select the beta model and verify stock clarification, requested dates, and parallel tool selection. The local runner accepts a provider and model for free-text tests with synthetic prices.
- Finalize the forecast band's method-specific wording before fixing chart labels or agent copy. Use the forecast-band review as the source for that decision. [Forecast band review](design-review.md#fw-02--the-baselines-historical-move-band-needs-clearer-labels--high)
