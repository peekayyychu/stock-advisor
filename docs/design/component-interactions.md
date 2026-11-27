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
        Agent -->|"History, current price, or forecast tool request"| Analysis
        Analysis -->|"Ticker lookup, history, and forecast dates"| Market
        Analysis -->|"Today view only"| Quotes
        Analysis -->|"Optional scenario inputs"| Risk
        Risk -->|"Scenario result"| Analysis
    end

    subgraph Shared["Shared runtime state"]
        Snapshots["PostgreSQL price snapshots"]
        Jobs["Forecast jobs and results"]
    end

    Worker["CPU forecast worker"]
    Refresh["Scheduled price refresh"]
    Browser -->|"Authenticated chat request"| Access
    Agent -->|"AG-UI stream with typed chart data"| Browser
    Agent -->|"Messages and compact tool summary"| LLM
    LLM -->|"Clarification, tool call or explanation"| Agent
    Refresh -->|"Request due daily bars"| Provider
    Provider -->|"Completed daily bars"| Refresh
    Refresh -->|"Publish validated snapshots"| Snapshots
    Market -->|"Read saved snapshot and freshness"| Snapshots
    Analysis -->|"Forecast only, submit job with fixed dates"| Jobs
    Jobs -->|"Result or job status"| Analysis
    Worker -->|"Claim job and publish result"| Jobs
    Worker -->|"Read exact snapshot by ID"| Snapshots
```

| Component | Owns | Main handoff |
|---|---|---|
| Chat and charts | Conversation UI, progress, error display, and charts rendered from structured data | Sends user messages. Consumes AG-UI text, progress, and chart events. |
| Access and session policy | Invite enrollment and revocation, authenticated run ownership, per-user quotas, and feature authorization | Supplies an authenticated principal and allowed capabilities before a run starts. |
| Agent and AG-UI adapter | Intent extraction, clarification, typed tool selection and invocation, and browser stream | Uses the existing chat model to choose the requested tools. Gives the LLM compact results and sends authoritative chart and scenario data to the browser. |
| Analysis service | Validation and orchestration for each requested view | Accepts one typed tool request per view. Returns each result or status independently. The phase-one runner can call the same operations without chat. |
| Market data and calendar | Canonical symbol lookup, NSE sessions, snapshot identity, and freshness rules | Returns a reference to an immutable normalized snapshot, its data-through session, and its freshness status from PostgreSQL. |
| Current quote read path | Latest available quote and its timestamp for the Today view | Returns a quote with its change from the previous close, or an unavailable status. Data source, storage, and freshness policy remain open. |
| Scheduled price refresh | Provider calls, price validation, missed-session recovery, and split checks | Publishes checked daily bars and updates the current snapshot after the close and publication grace period. |
| Forecast jobs and results | Work admission, bounded queue, worker leases, and per-job result lookup | Returns a handle for the accepted job or an overload error. Exposes job claim and completion operations to the worker. |
| CPU forecast worker | Preparing model inputs, running the configured forecast method, validating bands, and offline evaluation | Reads the pinned snapshot and produces the typed forecast result. The beta uses the last-close method. The evaluation harness compares the same method with candidate models. |
| Scenario calculator | Deterministic sizing from explicit downside assumptions, reference price, and loss budget | Produces hypothetical whole-share counts and the assumptions behind them. Runs only for authorized, complete scenario requests. |
| Platform and operations | K3s manifests, private access, secrets, resource limits, telemetry, rollout, and recovery | Provides the runtime and operational controls for the API, worker, and shared state. |

These are logical boundaries. Market lookup, analysis, scenario calculation, and chat run within the API workload. Forecasting runs in a separate worker using Procrastinate with PostgreSQL. Price updates run as a Kubernetes CronJob. PostgreSQL also stores the price history. [Forecast job service](forecast-job-service.md) · [Scheduled jobs](scheduled-jobs.md)

## Analysis request and response

The existing chat LLM selects one or more tools during intent extraction. The API validates each typed request and verifies the ticker with `lookup_stock()` before reading data. Ask for clarification if the stock is ambiguous or if a selected tool needs a missing input. A missing input for one view can leave other views usable. If someone asks about an index, explain that the beta covers individual stocks.

| Tool | Inputs | Result |
|---|---|---|
| `get_price_history` | Ticker and requested history range | Saved daily closes in INR for the range, with the date through which history is available. |
| `get_current_price` | Ticker | Latest available stock price in INR, its update time, and the change from the previous close when comparable. Returns unavailable when the quote is missing. |
| `get_forecast` | Ticker and requested forecast dates or period | Forecast bands in INR with the requested and returned dates, any limits, and the input data-through date. Returns a typed pending or unavailable status when appropriate. This is the only tool that uses the forecast job service. |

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
        else One or more views selected
            loop For each selected tool
                A->>S: Typed tool request
                S->>M: Validate ticker
                alt Missing or invalid inputs for this view
                    S-->>A: Clarification or typed error
                else History requested
                    S->>M: Read saved closes for the range
                    M-->>S: Daily closes or unavailable
                    S-->>A: History result or status
                else Today requested
                    S->>Q: Read latest available quote
                    Q-->>S: Timestamped quote or unavailable
                    S-->>A: Current price result or status
                else Forecast requested
                    S->>S: Run forecast-only flow
                    S-->>A: Forecast result or status
                end
                A-->>U: View-specific payload or status
            end
        end
    end
```

A request for last month's history and the next five sessions selects the history and forecast tools. If the forecast cannot run because the latest closes are late, the analysis service still returns the available history. The interface can show the chart alongside the forecast's unavailable status. Each view carries its own date or timestamp. The browser gets structured series and numbers, and the LLM gets compact facts for its explanation.

### Forecast-only flow

```mermaid
sequenceDiagram
    participant A as API and agent
    participant S as Analysis service
    participant M as Market data
    participant D as Snapshot store
    participant J as Forecast jobs and results
    participant W as CPU worker

    A->>S: Validated get_forecast request and server receipt time
    S->>M: Resolve requested dates and select supported dates
    M->>D: Read current saved snapshot
    D-->>M: Snapshot reference or unavailable
    M-->>S: Snapshot ID, selected dates, coverage and freshness or failure
    alt Unusable history or no supported future dates
        S-->>A: Forecast unavailable with error code, message and last usable date if known
    else Supported dates available
        S->>J: Submit job with snapshot ID and fixed selected dates
        alt Job accepted
            J-->>S: Job handle
            S-->>A: Forecast progress
            par API waits within request deadline
                S->>J: Wait for result
            and Worker processes pending job
                W->>J: Claim job with lease and read fixed inputs
                W->>D: Read pinned snapshot
                W->>J: Publish result or shared error
            end
            J-->>S: Result, failure or still pending
        else Queue full or insufficient time before the deadline
            J-->>S: Typed admission error
        end
        S-->>A: Forecast result with coverage and any limitations, or typed status
    end
```

The market data and calendar component resolves and selects dates once from the server's request time and the saved snapshot. If all requested dates fit, return the full forecast. If only some fit, return them as a partial forecast. If none fit and the history is usable, provide the supported near-term dates automatically. The analysis service keeps the original request and coverage information so the chat and chart can label what was returned and explain any limitation. The worker receives only the selected dates, which stay fixed even if the market closes while the job waits. Beta requests each get their own forecast job. Forecast result caching and deduplication across requests are deferred.

The API and worker read saved daily prices. The scheduled refresh handles provider calls independently. A concurrent refresh cannot change the snapshot used for an accepted job. The request can stop waiting before the worker finishes, and the job can finish within its deadline. When a forecast result is available, the analysis service can apply the enabled scenario calculator for authorized requests with complete inputs.

### Interrupted forecast

If the stream ends before a pending forecast returns a result, the browser shows **Forecast interrupted** and a **Retry** button. Retry sends the forecast request again through the normal invite and quota checks. If it is accepted, it gets a new job with the target dates resolved from the new request time. The original job may finish within its existing deadline. The beta defers reconnecting to an earlier job and recovering its result. Browser run references identify events within a stream, and the worker's job ID stays on the server.

```mermaid
sequenceDiagram
    actor U as Invitee
    participant B as Browser
    participant A as API
    participant J as Forecast job service

    A-->>B: Forecast pending
    Note over B: Stream ends before the forecast arrives
    B-->>U: Show Forecast interrupted and Retry
    Note over J: Original job may finish within its deadline
    U->>B: Select Retry
    B->>A: Send a fresh request
    A->>A: Check current invite and quota
    alt Request allowed
        A->>J: Submit a new forecast job
    else Access denied or request limited
        A-->>B: Return access or quota status
    end
```

## Shared contracts

Every application-owned DTO sent as a standalone message carries the [shared `error` field](#shared-error-format). This applies to requests, responses, and progress payloads.

| Contract | Producer → consumer | Required semantics |
|---|---|---|
| Analysis tool request | Agent tool or phase-one runner → analysis service | Tool-specific inputs and a canonicalizable ticker. `get_forecast` takes requested dates or a period. The calendar selects dates that fit the beta limit. Scenario parameters are optional and require an explicit loss budget and validated downside assumptions. |
| Analysis tool result | Analysis service → agent adapter or phase-one runner | A result or typed status for the requested view, with its date or timestamp when available. Forecasts include the requested and returned coverage, whether the forecast is full, partial, or a near-term alternative, and any limitation. Preserve successful views when another requested view is unavailable. |
| Market snapshot | Market data → analysis service and forecast worker | Immutable snapshot ID, provider and symbol, exchange, INR, ordered completed session dates, explicit adjustment policy, and normalized bars. Return freshness relative to the requested analysis separately from snapshot identity. Retain referenced snapshots for at least the lifetime of accepted jobs. |
| Forecast job | Analysis service → job service → worker | Job ID, pinned snapshot ID, fixed ordered selected dates, method and revision, and preprocessing version. The job service keeps the original deadline. An eligible automatic retry uses the same job inputs and the same FIFO queue. Completion must reject an obsolete claim or an expired job. Keep personal inputs out of the job payload. [Worker contract](forecast-worker.md#4-worker-request-and-result) · [Forecast job service](forecast-job-service.md) |
| Forecast result | Worker → job service → analysis service | Job and snapshot IDs, status, method and revision, preprocessing version, and data-through date when known. Success includes ordered dates covered and finite lower, middle, and upper values in INR. Unavailable or failed results carry the shared error object. Validate the order of the band and middle estimate. |
| Scenario result | Scenario calculator → analysis service | Explicit loss budget, reference price, downside assumptions, hypothetical whole-share outputs, and calculation basis. Keep this result local to the authorized analysis. |
| Model summary and browser events | Analysis service and AG-UI adapter → LLM and browser | The LLM receives selected scalar facts and status. Browser events carry an authorized run reference, progress, as-of date, units, series, and authoritative numeric outputs. Keep browser-only payloads out of model-facing tool results and chat history sent to the provider. |
| Failure and pending status | Responsible component → analysis service → API or phase-one runner | Distinguish invalid input, unavailable data, overload, pending work, and terminal failure. Use the shared error object for unsuccessful results and communicate retryability. If the stream ends with a forecast pending, the browser offers a fresh request. The original job retains its deadline. |

### Shared error format

The `error` field is required and nullable. Requests and successful or pending results carry `"error": null`. Unsuccessful results carry an error object with exactly two fields. Its `code` is a stable `snake_case` enum value that describes why the operation could not complete. Its `message` is the plain-language explanation associated with that code. Define the code and default message together in one application contract. Code and tests use the enum value for decisions. Keep database details and raw exception text in internal diagnostics.

`status` and `data_through` are separate fields that each DTO declares when it needs them. The app may use those fields to give the error message context. The shared error object has the same shape even when those fields are absent.

For example, the analysis service can return this result when a required close is missing before a job starts.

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
2. **[Forecast worker and evaluation](forecast-worker.md).** Define forecast schemas and key inputs with the market-data design. Specify the baseline, backtest split, CPU benchmarks, and behavior for invalid model output.
3. **Scenario calculator and forecast job service.** Design these independently once the shared price and forecast contracts are stable. The scenario design owns sizing rules and edge cases. The job design owns admission, claims, retries, and retention. [Forecast job service](forecast-job-service.md)
4. **Analysis service, access, and chat UI.** Define the strict JSON orchestration contract first. Then map it to tool calls and AG-UI events, including authorization and output isolation.
5. **Platform and operations.** Design private ingress and deployment in parallel with the above. Finalize workload sizing and storage choices with benchmark results and the job service's durability needs.

Before beta launch, settle the private networking and identity tooling, data-source permissions, scenario feature review, and measured staleness, latency, and load thresholds. Low-level designs can proceed with synthetic fixtures and explicit assumptions while those decisions are pending.
