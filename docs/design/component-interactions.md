# Component Boundaries and Interactions

This document expands the [high-level design](high-level.md) into ownership boundaries and shared contracts for the low-level designs. The beta targets NSE daily bars, private access, and zero additional spend. Interface names below describe responsibilities. The low-level designs will define the exact schemas and implementation.

## Component map

```mermaid
flowchart LR
    Browser["Chat and charts"]
    Provider["Market-data provider"]
    LLM["Configured LLM"]

    subgraph API["API workload"]
        Access["Access and session policy"]
        Agent["Agent and AG-UI adapter"]
        Analysis["Analysis service"]
        Market["Market data and calendar"]
        Quotes["Current quote read path"]
        Risk["Scenario calculator"]
        Access -->|"Authorized run"| Agent
        Agent -->|"History chart with Today, Today only, or forecast tool request"| Analysis
        Analysis -->|"Ticker lookup, history, and forecast dates"| Market
        Analysis -->|"Today price read"| Quotes
        Analysis -->|"Optional scenario inputs"| Risk
        Risk -->|"Scenario result"| Analysis
    end

    Snapshots["PostgreSQL price snapshots"]
    Forecast["Private CPU forecast service"]
    Refresh["Scheduled price refresh"]
    Browser -->|"Authenticated chat request"| Access
    Agent -->|"AG-UI stream with tool-produced widgets"| Browser
    Agent -->|"Messages and compact tool summary"| LLM
    LLM -->|"Clarification, tool call or explanation"| Agent
    Refresh -->|"Request due daily bars"| Provider
    Provider -->|"Completed daily bars"| Refresh
    Refresh -->|"Publish validated snapshots"| Snapshots
    Market -->|"Read one coherent price window"| Snapshots
    Analysis -->|"POST /forecast with copied closes, targets, and deadline"| Forecast
    Forecast -->|"Typed bands or error on the same HTTP call"| Analysis
```

| Component | Owns | Main handoff |
|---|---|---|
| Chat and charts | Conversation UI, progress, error display, and charts rendered from structured data | Sends user messages. Consumes AG-UI text, progress, and chart events. |
| Access and session policy | Invite enrollment and revocation, authenticated run ownership, per-user quotas, and feature authorization | Supplies an authenticated principal and allowed capabilities before a run starts. |
| Agent and AG-UI adapter | Intent extraction, clarification, typed tool selection and invocation, per-tool instructions, and browser stream | Gives the LLM compact results and forwards validated widget payloads unchanged to the browser. |
| Analysis service | Validation, orchestration, and widget assembly for each tool | Reads saved closes for Earlier and adds Today when both are requested. For a forecast, keeps the price window in memory through the private HTTP call and builds the chart from that copy. The phase-one runner can call the same operations without chat. |
| Market data and calendar | Canonical symbol lookup, NSE sessions, snapshot identity, and freshness rules | Reads a coherent price window from PostgreSQL. Provides the snapshot ID, data-through session, freshness outcome, and target dates with trading-step offsets. |
| Current quote read path | Latest available price and market status for the Today view | Returns today's quote with its source time, today's verified close with the session close time, a dated fallback, or an unavailable status. Uses the [Today display and fallback rules](current-price.md). |
| Scheduled price refresh | Provider calls, price validation, missed-session recovery, and split checks | Publishes checked daily bars and updates the current snapshot after the close and publication grace period. |
| Private CPU forecast service | Checking capacity and deadline, running the configured method on supplied inputs, and validating bands | Accepts `POST /forecast` and returns typed bands or an error on the same call. The beta uses last close. Offline evaluation compares it with candidate models. |
| Scenario calculator | Deterministic sizing from explicit downside assumptions, reference price, and loss budget | Produces hypothetical whole-share counts and the assumptions behind them. Runs only for authorized, complete scenario requests. |
| Platform and operations | K3s manifests, private access, secrets, resource limits, telemetry, rollout, and recovery | Provides the runtime and operational controls for the main API, forecast service, PostgreSQL, and scheduled refresh. |

These are logical boundaries. Market lookup, analysis, scenario calculation, and chat run within the main API workload. The main API reads saved prices from PostgreSQL and invokes the separate forecast service over private HTTP. Price updates run as a Kubernetes CronJob. [Forecast service](forecast-worker.md) · [Scheduled jobs](scheduled-jobs.md)

## Analysis request and response

One Pydantic AI agent selects tools during intent extraction and follows instructions specific to each tool's result. The API validates each typed request and verifies the ticker with `lookup_stock()` before reading data. Independent tools selected together run concurrently for the verified ticker. Ask for clarification if the stock is ambiguous or if a selected tool needs a missing input. A missing input for one view can leave other views usable. If someone asks about an index, explain that the beta covers individual stocks. [Routing decision](analysis-and-chat.md#5-routing-and-specialist-context)

| Tool | Inputs | Result |
|---|---|---|
| `get_price_history` | Ticker, requested date or range, and whether Today was requested | Saved daily closes in INR for the requested dates, with coverage or unavailable status. Adds a separate Today result when requested. |
| `get_current_price` | Ticker | Latest available price for the current trading day or a dated fallback, in INR. Includes market status and the change from the previous close when comparable. Use for Today on its own or alongside Next. |
| `get_forecast` | Ticker and a requested date or horizon, defaulting to tomorrow in IST | Forecast widget with bands in INR, requested and returned dates, limits, and the input data-through date. When unavailable, return a typed reason for chat. Can stream progress while the private forecast call is in flight. |

```mermaid
sequenceDiagram
    actor U as Invitee browser
    participant A as API and agent
    participant S as Analysis service
    participant M as Market data
    participant Q as Current quote read path

    U->>A: Chat request and session
    A->>A: Authorize and enforce quota
    alt Access denied or request limited
        A-->>U: Access or quota error
    else Access granted
        A->>A: Use chat model to select tools
        alt Ticker is ambiguous
            A-->>U: Clarify the stock
        else One or more tools selected
            Note over A,S: One tool path shown. Independent calls run concurrently.
            A->>S: Typed tool request
            S->>M: Validate ticker
            alt Missing or invalid inputs for this view
                S-->>A: Clarification or typed error
            else History chart requested
                S->>M: Read saved closes for the range
                M-->>S: Daily closes or unavailable
                opt Today also requested
                    S->>Q: Read the Today update for the same ticker
                    Q-->>S: Today's price with its time, dated fallback, or unavailable
                end
                S-->>A: Price widget for available data and compact facts
                A-->>U: Forward the widget payload unchanged when present
            else Current price requested
                S->>Q: Read latest available quote
                Q-->>S: Today's price with its time, dated fallback, or unavailable
                S-->>A: Current price result or status
                A-->>U: Deliver Today result or status
            else Forecast requested
                S->>S: Run forecast-only flow
                alt Forecast available
                    S-->>A: Forecast widget and compact coverage facts
                    A-->>U: Forward the widget payload unchanged
                else Forecast unavailable
                    S-->>A: Typed forecast reason
                end
            end
            opt A result needs a chat reply
                A-->>U: Provide the text answer or explain unavailability
            end
        end
    end
```

For a request covering Earlier, Today, and Next, the agent calls the history-chart and forecast tools concurrently. The history-chart tool includes Today, so the agent makes one Today read through that tool. If the forecast is unavailable, the chat states the reason and the price widget stays visible. The adapter can add stream metadata around a widget. The LLM receives only compact facts and status from each tool.

### Forecast-only flow

```mermaid
sequenceDiagram
    participant A as Main API and agent
    participant S as Analysis service
    participant M as Market data and calendar
    participant D as PostgreSQL price store
    participant F as Private forecast service

    A->>S: Validated get_forecast request and server receipt time
    S->>M: Read saved prices and resolve forecast targets
    M->>D: Read snapshot ID and up to 129 closes in one coherent window
    D-->>M: Copied price window and snapshot metadata
    M->>M: Check freshness and split status and select dates with NSE steps
    alt Unusable history or no supported future dates
        M-->>S: Unavailable reason and last usable date if known
    else Supported dates and steps available
        M-->>S: Price window, snapshot ID, targets, coverage, and freshness
        S->>S: Keep original window and select latest 128 consecutive closes
        S-->>A: Forecast progress
        S->>F: POST /forecast with 128 closes, dates and steps, IDs, and deadline
        alt Valid result before deadline
            F-->>S: Bands with echoed IDs and serving method versions
            S->>S: Verify identifiers and dates and build chart from the saved copy
        else Forecast service returns a typed error
            F-->>S: Busy, timeout, unavailable, or calculation failure
        else Deadline expires or the HTTP call is interrupted
            S->>S: Map the transport outcome to a typed forecast status
        end
    end
    S-->>A: Forecast chart and coverage or typed status
```

Market data and calendar reads the snapshot ID and up to 129 saved closes as one coherent PostgreSQL window. It uses the saved closes and the server's original request time to check history, freshness, and splits and resolve the future dates once. Each target also gets its one-based NSE trading-step offset from the last usable close. A finished session with a missing close still consumes a step. The analysis service sends the latest 128 consecutive closes from that window to the private forecast service. The service uses the supplied numbers and offsets for calculation.

If all requested dates fit, return the full forecast. If only some fit, return them as a partial forecast. If none fit and the history is usable, provide the supported near-term dates automatically. The analysis service keeps the original request and coverage information so the chart can explain what was returned and why. Preserve the freshness label and data-through date of the forecast input.

The analysis service holds its copy of the up-to-129-close window in memory through the HTTP call. Once the response arrives, it verifies the identifiers and target dates and builds the forecast chart from that copy, even if a refresh published a different snapshot in the meantime. The browser receives the chart data through structured events. The LLM receives compact facts and status. When an eligible forecast result is available, the analysis service can apply the enabled scenario calculator for authorized requests with complete inputs. [Forecast service contract](forecast-worker.md#4-forecast-api-request-and-result) · [Interaction verification](forecast-worker.md#forecast-tests-with-fixed-data)

### Interrupted forecast

Make one forecast call per admitted request. A stream disconnect, service crash, or rollout that ends before the calculation finishes can interrupt the call. Show **Forecast interrupted** with a **Retry** button. A busy or timed-out call shows the corresponding reason. Each Retry starts a fresh request through the normal invite and quota checks. It resolves dates and steps from the new request time and reads a fresh coherent price window. Browser run references identify events within a stream. The private forecast request ID stays on the server. [Capacity and model lifecycle](forecast-worker.md#5-capacity-and-model-lifecycle)

```mermaid
sequenceDiagram
    actor U as Invitee
    participant B as Browser
    participant A as Main API
    participant F as Private forecast service

    A->>F: Send forecast inputs and deadline
    A-->>B: Forecast progress
    Note over B,F: Stream or private call ends before the forecast is delivered
    B-->>U: Show Forecast interrupted and Retry
    U->>B: Select Retry
    B->>A: Send a fresh request
    A->>A: Check current invite and quota
    alt Request allowed
        A->>A: Read prices again and resolve current targets
        A->>F: Send new request with current inputs and new ID
    else Access denied or request limited
        A-->>B: Return access or quota status
    end
```

## Shared contracts

Every application-owned DTO sent as a standalone message carries the [shared `error` field](#shared-error-format). This applies to requests, responses, and progress payloads.

| Contract | Producer → consumer | Required semantics |
|---|---|---|
| Analysis tool request | Agent tool or phase-one runner → analysis service | Tool-specific inputs and a canonicalizable ticker. `get_forecast` takes requested dates or a period. The calendar selects dates that fit the beta limit. Scenario parameters are optional and require an explicit loss budget and validated downside assumptions. |
| Analysis tool result | Analysis service → agent adapter or phase-one runner | Available results and typed statuses with their own dates or timestamps. The history tool includes a separate Today result when both views are requested. Forecasts include the requested and returned coverage, whether the forecast is full, partial, or a near-term alternative, and any limitation. Preserve successful views when another view is unavailable. |
| Market snapshot | Market data → analysis service | Immutable snapshot ID, provider and symbol, exchange, INR, ordered completed session dates, explicit adjustment policy, and up to 129 normalized closes from one coherent PostgreSQL read. Return freshness relative to the requested analysis separately from snapshot identity. The analysis service keeps this copy through the forecast and chart handoff. |
| Forecast request | Analysis service → private forecast service | `POST /forecast` carries opaque `request_id`, `snapshot_id`, `deadline_at`, exactly 128 `closes` with `date` and `close`, and ordered `targets` with `date` and `step`. The main API checks calendar, freshness, and split rules and supplies the offsets. User identity and personal inputs stay in the main API. [Forecast request](forecast-worker.md#request) |
| Forecast result | Private forecast service → analysis service | Return on the same HTTP call. Echo `request_id` and `snapshot_id` and report status, `data_through` when known, and actual method, model revision, and preprocessing version when used. Success includes one finite, ordered band in INR per target date. Unsuccessful responses carry the shared error object. [Forecast result](forecast-worker.md#result) |
| Scenario result | Scenario calculator → analysis service | Explicit loss budget, reference price, downside assumptions, hypothetical whole-share outputs, and calculation basis. Keep this result local to the authorized analysis. |
| Model summary and browser events | Analysis service and AG-UI adapter → LLM and browser | The LLM receives compact facts and status for results that need a chat reply. The browser receives each validated tool-produced widget payload unchanged in one authorized stream event. Keep widget payloads out of model-facing tool results and chat history sent to the provider. |
| Failure and pending status | Responsible component → analysis service → API or phase-one runner | Distinguish invalid input, unavailable data, busy, timeout, interruption, and calculation failure. Progress can show pending while the HTTP call is in flight. Use the shared error object for unsuccessful results. Report forecast unavailability in chat. An interrupted forecast offers a fresh request for Retry. |

### Shared error format

The `error` field is required and nullable. Requests and successful or pending results carry `"error": null`. Unsuccessful results carry an error object with exactly two fields. Its `code` is a stable `snake_case` enum value that describes why the operation could not complete. Its `message` is the plain-language explanation associated with that code. Define the code and default message together in one application contract. Code and tests use the enum value for decisions. Keep database details and raw exception text in internal diagnostics.

`status` and `data_through` are separate fields that each DTO declares when it needs them. The app may use those fields to give the error message context. The shared error object has the same shape even when those fields are absent.

For example, the analysis service can return this result when a required close is missing before it calls the forecast service.

```json
{
  "status": "unavailable",
  "data_through": "2026-06-03",
  "error": {
    "code": "price_history_gap",
    "message": "A required trading day's closing price is missing."
  }
}
```

A full, partial, or near-term forecast is a successful result with `error` set to `null`. Coverage details explain any limits. Pending results carry progress and set `error` to `null`.

## Low-level design order

1. **Market data and calendar.** Define snapshot identity, session and adjustment rules, and fixture coverage. Use the [scheduled refresh](market-data-and-calendar.md#scheduled-refresh) to fetch all due completed bars and apply freshness rules at read time.
2. **[Forecast service and evaluation](forecast-worker.md).** Define forecast schemas and key inputs with the market-data design. Specify the baseline, backtest split, CPU benchmarks, capacity, deadlines, and behavior for invalid output.
3. **[Current-price read path](current-price.md).** Verify the Today update and its fallback directly with controlled inputs.
4. **Agent, chat, and charts.** Resume once the market-data, forecast, and current-price interfaces work independently. Use those interfaces to settle routing, model context, and browser event delivery. [Execution plan](../execution-plan.md#2-build-and-test-components)
5. **Access, platform, and operations.** Define invite authorization, private ingress, and deployment. Use benchmark results to finalize workload sizing, forecast service deadlines, and the rollout drain period.

Scenario sizing design follows stable price and forecast contracts. Invitee use depends on the review described in the product brief. [Beta access and data](../product/brief.md#progress-so-far)

Before beta launch, settle the private networking and identity tooling, data-source permissions, scenario feature review, and measured forecast input staleness, latency, and load thresholds. Low-level designs can proceed with synthetic fixtures and explicit assumptions while those decisions are pending.
