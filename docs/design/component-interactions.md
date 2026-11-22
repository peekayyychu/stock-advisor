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
        Risk["Scenario calculator"]
        Access -->|"Authorized run"| Agent
        Agent -->|"Validated tool request"| Analysis
        Analysis -->|"Symbol and data-through session"| Market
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
    Analysis -->|"Join job or read result"| Jobs
    Jobs -->|"Result or job status"| Analysis
    Worker -->|"Claim job and publish result"| Jobs
    Worker -->|"Read exact snapshot by ID"| Snapshots
```

| Component | Owns | Main handoff |
|---|---|---|
| Chat and charts | Conversation UI, progress, error display, and charts rendered from structured data | Sends user messages. Consumes AG-UI text, progress, and chart events. |
| Access and session policy | Invite enrollment and revocation, authenticated run ownership, per-user quotas, and feature authorization | Supplies an authenticated principal and allowed capabilities before a run starts. |
| Agent and AG-UI adapter | Intent extraction, clarification, typed tool invocation, and browser stream | Calls the analysis service and gives the LLM a compact result. Serializes authoritative chart and scenario data for the browser. |
| Analysis service | Validation and orchestration after intent extraction, including market lookup, forecast reuse or submission, and optional scenario calculation | Accepts a typed analysis request and produces a summary and a separate chart payload. Emits progress or a typed failure. The phase-one runner calls this boundary without chat. |
| Market data and calendar | Canonical symbol lookup, NSE sessions, snapshot identity, and freshness rules | Returns a reference to an immutable normalized snapshot, its data-through session, and its freshness status from PostgreSQL. |
| Scheduled price refresh | Provider calls, price validation, missed-session recovery, and split checks | Publishes checked daily bars and updates the current snapshot after the close and publication grace period. |
| Forecast jobs and results | Work admission, deduplication, bounded queue, worker leases, and result lookup | Returns a cached result, a handle to pending work, or an overload error. Exposes job claim and completion operations to the worker. |
| CPU forecast worker | Preparing model inputs, running the configured forecast method, validating bands, and offline evaluation | Reads the pinned snapshot and produces the typed forecast result. The beta uses the last-close method. The evaluation harness compares the same method with candidate models. |
| Scenario calculator | Deterministic sizing from explicit downside assumptions, reference price, and loss budget | Produces hypothetical whole-share counts and the assumptions behind them. Runs only for authorized, complete scenario requests. |
| Platform and operations | K3s manifests, private access, secrets, resource limits, telemetry, rollout, and recovery | Provides the runtime and operational controls for the API, worker, and shared state. |

These are logical boundaries. Market lookup, analysis, scenario calculation, and chat run within the API workload. Forecasting runs in the separate worker. Price updates run as a scheduled Kubernetes job. PostgreSQL stores the price history. The queue technology remains open.

## Analysis request and response

```mermaid
sequenceDiagram
    actor U as Invitee browser
    participant A as API and agent
    participant S as Analysis service
    participant M as Market data
    participant D as Snapshot store
    participant J as Forecast jobs and results
    participant W as CPU worker

    U->>A: Chat request and session
    A->>A: Authorize, enforce quota and validate intent
    alt Access denied or request limited
        A-->>U: Access or quota error
    else Required forecast inputs missing
        A-->>U: Clarification
    else Valid forecast request
        A->>S: Symbol, horizon and authorized scenario inputs
        S->>M: Resolve symbol and trading sessions
        M->>D: Read current saved snapshot
        D-->>M: Snapshot reference or unavailable
        alt No usable snapshot
            M-->>S: Typed market-data failure
        else Usable snapshot
            M-->>S: Snapshot ID, sessions and freshness
            S->>J: Find result, join job or submit
            alt Cached result
                J-->>S: Forecast result
            else Pending or newly accepted
                J-->>S: Job handle
                S-->>A: Pending progress
                A-->>U: AG-UI progress
                par API waits within request deadline
                    S->>J: Wait for result
                and Worker processes pending job
                    W->>J: Claim job with lease
                    W->>D: Read pinned snapshot
                    W->>J: Publish result or failure
                end
                J-->>S: Result, failure or still pending
            else Queue full and no matching job
                J-->>S: Overloaded
            end
        end
        alt Forecast result available
            S->>S: Calculate scenario if authorized and complete
            S-->>A: Compact model summary and separate chart payload
            A-->>U: Structured charts and streamed explanation
        else Error or deadline elapsed
            S-->>A: Typed error or pending status
            A-->>U: Status with retry guidance where applicable
        end
    end
```

The API and worker read saved prices. The scheduled refresh handles provider calls independently. A concurrent refresh cannot change the snapshot used for an accepted job. The request can stop waiting before the worker finishes. Shared work can finish within its job deadline and be reused after a browser disconnect.

## Shared contracts

| Contract | Producer → consumer | Required semantics |
|---|---|---|
| Analysis request | Agent tool or phase-one runner → analysis service | Canonicalizable ticker and bounded horizon. Resolve calendar horizons to exchange sessions and return the selected end date. Scenario parameters are optional and require an explicit loss budget and validated downside assumptions. |
| Market snapshot | Market data → analysis service and forecast worker | Immutable snapshot ID, provider and symbol, exchange, INR, ordered completed session dates, explicit adjustment policy, and normalized bars. Return freshness relative to the requested analysis separately from snapshot identity. Retain referenced snapshots for at least the lifetime of accepted jobs. |
| Forecast identity and job | Analysis service → job service → worker | Key includes symbol, snapshot ID, resolved forecast horizon, forecast method and revision, and preprocessing version. Lookup and admission coalesce concurrent work for the same key. Claims expire and completion must reject an obsolete claim. Retry transient failures within a bounded policy. Keep personal inputs out of the job payload and key. |
| Forecast result | Worker → job service → analysis service | Forecast identity, method and revision, ordered future sessions, finite lower, middle, and upper values in quote currency, and input provenance. Validate the order of the band and middle estimate. The result is reusable across authorized runs. |
| Scenario result | Scenario calculator → analysis service | Explicit loss budget, reference price, downside assumptions, hypothetical whole-share outputs, and calculation basis. Keep this result local to the authorized analysis. |
| Model summary and browser events | Analysis service and AG-UI adapter → LLM and browser | The LLM receives selected scalar facts and status. Browser events carry an authorized run reference, progress, as-of date, units, series, and authoritative numeric outputs. Keep browser-only payloads out of model-facing tool results and chat history sent to the provider. |
| Failure and pending status | Responsible component → analysis service → API or phase-one runner | Distinguish invalid input, unavailable data, overload, pending work, and terminal failure. Communicate retryability. A stream timeout does not change a job's state. |

## Low-level design order

1. **Market data and calendar.** Define snapshot identity, session and adjustment rules, and fixture coverage. Use the [scheduled refresh](market-data-and-calendar.md#scheduled-refresh) to fetch all due completed bars and apply freshness rules at read time.
2. **[Forecast worker and evaluation](forecast-worker.md).** Define forecast schemas and key inputs with the market-data design. Specify the baseline, backtest split, CPU benchmarks, and behavior for invalid model output.
3. **Scenario calculator and forecast job service.** Design these independently once the shared price and forecast contracts are stable. The scenario design owns sizing rules and edge cases. The job design owns admission, claims, retries, and retention.
4. **Analysis service, access, and chat UI.** Define the strict JSON orchestration contract first. Then map it to tool calls and AG-UI events, including authorization and output isolation.
5. **Platform and operations.** Design private ingress and deployment in parallel with the above. Finalize workload sizing and storage choices with benchmark results and the job service's durability needs.

Before beta launch, settle the private networking and identity tooling, data-source permissions, scenario feature review, and measured staleness, latency, and load thresholds. Low-level designs can proceed with synthetic fixtures and explicit assumptions while those decisions are pending.
