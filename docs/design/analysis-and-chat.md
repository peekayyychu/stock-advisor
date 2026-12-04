# Analysis Tools, Chat, and Widgets

**Status:** Paused while the market-data, current-price, and forecast components are built and verified independently. Resume this design using their working interfaces. [Execution plan](../execution-plan.md#2-build-and-test-components)

## 1. Problem statement

An invitee can ask for earlier prices, today's update, and a forecast for one stock in the same message. The browser needs dated, authoritative values to render the requested results. The chat model needs a small set of facts and instructions for each tool so it can explain the result or a limitation. A missing quote or forecast should leave other available results visible. A successful forecast must still use the saved price window specified in the forecast contract. [Beta experience](../product/brief.md#beta-experience) · [Forecast-only flow](component-interactions.md#forecast-only-flow)

## 2. Design decision

**Agreed.** The history-chart tool reads saved daily closes for the requested period and also fetches Today through the current-price interface. A separate tool handles forecast intent. The application forwards validated widget payloads to the authorized browser unchanged. A widget is structured data that the browser renders with an application-owned component. The agent receives a compact result and follows instructions specific to the tool. When the forecast is unavailable, the agent states the reason in chat and the price results remain visible. [Current-price interface](current-price.md#3-provider-read-and-comparison)

**Trade-off.** A combined request needs one call for history and Today, and the application can deliver that result while the separate forecast is pending. The combined tool adds a potentially slower quote read to history requests, so its history and Today statuses stay independent and the quote read uses the current-price path's deadline and fallback. Direct widget delivery preserves the numbers and dates produced by the tool and keeps chart arrays out of model context. The application and browser share responsibility for validating and rendering the widget schema.

**Working assumptions.** Keep the existing tool names and retain `get_current_price` for Today-only requests. When history and Today are both requested, the agent uses the combined history tool once for that stock.

## 3. Tool inputs, outputs, and agent instructions

The API verifies invite access, quota, and the requested stock. Resolve ambiguous stocks with the invitee. Use the same validated ticker for tools in a combined request. Clarify missing inputs for the affected result and proceed with independently usable requests. The analysis service orchestrates market data, current-price, and forecast calls. The adapter handles model instructions and browser delivery. [Stock lookup](market-data-and-calendar.md#2-stock-lookup) · [Component boundaries](component-interactions.md#component-map)

Use only the returned dates, prices, and reasons when describing tool results.

| Tool | Input and application result | Instruction given to the agent |
|---|---|---|
| `get_price_history` | Verified ticker and requested history range. Reads saved daily closes and calls the current-price path once. Returns separate history and Today results or statuses. The history result carries the dates covered and any gaps. | Use for a dated history chart and for a combined history and Today request. Refer to the displayed history range and explain any material gap or unavailable result the user asked for. Use the returned Today label and time or close date when mentioning the update. |
| `get_current_price` | Verified ticker. Returns the same Today result or status used by the history tool. | Use for Today-only requests. Say when the price was observed, or give the date of a verified close. Mention a change only if the tool supplies a comparable change. Explain unavailability using the returned reason. |
| `get_forecast` | Verified ticker and requested forecast dates or horizon. Uses the server's receipt time and its own coherent copy of saved closes to resolve coverage and calculate the forecast. Returns a forecast widget or a typed status. | Use when the user asks for a forecast. State the dates covered and the last usable close date. Explain partial or near-term coverage and freshness as supplied by the tool. For an unavailable result, explain the reason in chat and include the last usable close date if provided. |

Price widgets carry the stock, INR units, and the exact data needed by the renderer. History carries dated daily closes and gap markers. Today carries a timestamped observation or dated verified close, market status, and a comparison when available. A forecast widget carries its own history and forecast series, the requested and returned dates, the data-through date, and the method and coverage labels. An unavailable forecast carries its error code, user-facing message, and data-through date when known. It produces a chat explanation only. The separate interrupted forecast path keeps its **Retry** action and starts a fresh authorized request. [Shared error format](component-interactions.md#shared-error-format) · [Interrupted forecast](component-interactions.md#interrupted-forecast)

### Widget delivery

The analysis tool prepares and validates an application-owned widget payload. The adapter wraps it in an event for the authorized run and forwards its fields and values unchanged. The browser chooses its renderer from the widget type. Only registered types with valid data reach that renderer. The adapter supplies the model with the tool's compact facts and status. The model can use these facts in prose, and browser-only data stays outside both the immediate tool message and model-facing history. The server links any private forecast identifiers to the run internally. [Model summary and browser events](component-interactions.md#shared-contracts)

```mermaid
flowchart LR
    Tool["Analysis tool result"] -->|"Compact facts and status"| Agent["Agent adapter with tool instructions"]
    Agent -->|"Model-facing result"| Model["Chat model"]
    Model -->|"Explanation"| Agent
    Agent -->|"Chat text"| Browser["Authorized browser"]
    Tool -->|"Validated widget payload when available"| Stream["Adapter adds run metadata"]
    Stream -->|"Unchanged widget payload"| Browser
```

## 4. Infosys example

> Show me Infosys over the last month, today's price, and the next five trading sessions.

The agent calls `get_price_history` for Infosys and the requested month. The history tool reads saved closes and fetches the latest available Today result. The browser displays the daily chart and Today update as soon as the price result is ready. In this example the quote is delayed, so the update shows its source timestamp. The forecast tool separately checks its saved price window. Here a gap makes the forecast unavailable. The agent replies, “The forecast is unavailable because a required daily close is missing.” The price chart and Today update remain visible. A usable forecast instead yields a widget and a chat explanation of its coverage.

```mermaid
sequenceDiagram
    actor B as Invitee browser
    participant A as API and agent adapter
    participant H as History tool
    participant M as Market data and calendar
    participant Q as Current-price path
    participant F as Forecast tool

    B->>A: Ask for Infosys history, Today, and forecast
    A->>A: Check access and resolve the ticker
    A->>H: Request last month of closes
    H->>M: Read daily closes for the requested month
    H->>Q: Fetch the Today result
    Q-->>H: Timestamped observation, dated close, or unavailable status
    H-->>A: Price result and compact facts
    A-->>B: Send price widget data
    A->>F: Request next five trading sessions
    F->>M: Read forecast inputs and resolve dates
    alt Usable forecast returned
        F-->>A: Forecast widget and coverage facts
        A-->>B: Send the widget and explain the coverage
    else Forecast unavailable
        F-->>A: Unavailable status and reason
        A-->>B: Explain unavailability in chat
    end
```

If the Today read times out or returns no usable quote, it can supply a dated verified close under the existing fallback rules. If the read has neither a usable quote nor a verified close, the result still carries usable history. If history is unavailable and Today succeeds, the Today result is still visible. The forecast makes its own eligibility decision using saved daily closes. [Today fallback](current-price.md#2-agreed-behavior) · [Forecast date selection](market-data-and-calendar.md#forecast-date-selection)

## 5. Routing and specialist context

**Requirement.** Adding a research capability must keep its instructions, tool definitions, source material, and intermediate results out of unrelated model requests. Measure token use across the whole request, including routing, specialist calls, and any final chat response. A shorter chat prompt can still cost more if the added calls repeat context.

**Proposed flow.** Route using the user message, relevant conversation state such as the current stock, and short descriptions of available capabilities. A request can select more than one capability. Dispatch each selected capability through the application using the validated stock and the relevant part of the request. The routing mechanism is open. Candidate implementations include a Pydantic AI agent selecting tools or a separate classifier such as Laya. Pydantic AI supports a separate specialist run with its own message history. [Pydantic AI agent delegation and hand-off](https://pydantic.dev/docs/ai/guides/multi-agent-applications/)

A future fundamentals agent can own its instructions, company-document retrieval, and news tools. Prepare the company documents for retrieval ahead of time and give the specialist the relevant passages and dated sources for the question. Return findings and source references for chat to present. A request for today's price uses only the price path. A request for today's price and an explanation of Infosys's operating margin can use both paths, each with its own inputs. [Product scope for the next iteration](../product/brief.md#next-iteration)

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
| Infosys history, Today, and successful forecast | One history call fetches Today once. One forecast call uses the resolved ticker and its saved close window. The browser receives the authoritative widgets and labels. |
| Same request with a required forecast close missing | History and Today still appear. The forecast widget count is zero. Chat mentions the missing close. |
| Today read yields an older verified close or no usable result | The browser displays the actual verified close date or the unavailable status. The usable history chart still appears in both cases. |
| Today-only or forecast-only request | Today-only uses the Today tool alone. Forecast-only uses the forecast tool alone and renders a forecast widget if available. |
| Widget sent to the browser followed by continued chat | Compare the tool's widget against the event payload. A recording model adapter sees only compact facts and status in the immediate tool result and subsequent history. An invalid widget or a mismatched run cannot reach the renderer. |
| Partial or near-term forecast, and then a separate interrupted run | Show the dates actually covered and the data-through date for the usable result. The interrupted run shows **Retry**. Rechecking access after revocation denies retry before any forecast call. |
| Price-only question after a fundamentals discussion, once fundamentals is available | The price path can resolve a reference to the prior stock. No fundamentals instructions, tool definitions, filings, news results, or intermediate messages reach the price request's model calls. |

After the handoff details are agreed, implement the typed tool results and model-facing instructions against controlled fixtures. Connect the browser event adapter and validate payload equality and isolation. Then verify the combined, standalone, unavailable, and interrupted flows through the normal chat entry point.

## 7. Open details

- Confirm whether a history-only request also displays the Today result it fetches. For a combined request, the draft layout shows the Today quote beside the daily-close chart so its timestamp can remain distinct from the chart's trading dates. Final placement is open.
- Map the widget payload and per-view statuses to concrete AG-UI event names and run fields. Agree on how results appear when they arrive in a different order. Keep the widget fields independent of the event envelope.
- Finalize the forecast band's method-specific wording before fixing chart labels or agent copy. Use the forecast-band review as the source for that decision. [Forecast band review](design-review.md#fw-02--the-baselines-historical-move-band-needs-clearer-labels--high)
- Compare routing options on labeled single-view, mixed-view, and follow-up requests. Record missed and extra selections, input and output tokens by stage, and end-to-end latency before choosing a router.
