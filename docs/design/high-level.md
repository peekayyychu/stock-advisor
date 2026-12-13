# Stock Market Forecasting Agent

See the [product brief](../product/brief.md) for the base problem, beta scope, and product progress.

## Scope and constraints

Build an open-source, self-hosted research application for an invite-only beta covering selected NSE stocks. The experience includes daily history, a timestamped current-session update, and a short outlook with a plain-English explanation and charts. Prices and forecasts use INR. A scenario calculator for individual stocks can show how a user-specified loss budget maps to a hypothetical whole-share range. Enable it for invitees only after qualified Indian regulatory review of the actual experience. No brokerage integration or trade execution is in scope.

Target zero additional spend and a local workflow that works with synthetic data and without paid APIs. Forecasts cover up to five trading sessions from the last saved close. Scenario calculations use INR and cover long-only positions. The current-session update needs its own freshness and data-source design. Plan fundamental and technical analysis for longer-term research in the next iteration. An overall-market view, US equities, forecasts within a trading session, and news sentiment are later candidates.

## System flow

The history tool fetches saved closes for the requested date or range and adds the current-price lookup when the request includes Today. A request for Today on its own can use the current-price tool. The agent calls the forecast tool when the user asks for an outlook. Each view can show its own result or status. The flow below covers the forecast branch. [Analysis request and response](component-interactions.md#analysis-request-and-response)

```mermaid
flowchart LR
    Browser["Invitee browser"] -->|"Authenticated chat"| Agent["API and Pydantic AI"]
    Agent -->|"Validated request"| Tool["Analysis tool"]
    Tool -->|"Resolve symbol and read stored bars"| Data["Market data and calendar"]
    Data -->|"One consistent copy of dated closes"| Tool
    Provider["Price source"] -->|"Completed daily bars"| Refresh["Scheduled price refresh"]
    Refresh -->|"Publish validated price snapshots"| Data
    Tool -->|"Private HTTP call with closes, snapshot ID, target dates and steps, deadline"| Forecast["CPU forecast API"]
    Forecast -->|"Dated estimates and bands or typed failure"| Tool
    Tool -->|"If enabled, apply scenario inputs"| Risk["Risk calculator"]
    Risk -->|"Hypothetical sizing"| Tool
    Tool -->|"Compact summary"| Agent
    Tool -->|"Widget built from the same closes and forecast bands"| Agent
    Agent -->|"Prompt with compact summary"| Model["Configured LLM"]
    Model -->|"Explanation"| Agent
    Agent -->|"AG-UI text, progress and unchanged widget payloads"| Browser
```

1. The browser authenticates the invitee and opens an AG-UI stream to the API. Pydantic AI extracts the ticker and requested views, asks for clarification where needed, and calls the matching typed tools.
2. The analysis tool resolves the symbol and reads the saved closes and their snapshot ID together from PostgreSQL. Market data and calendar uses the server's request time and the forecast step limit to select target dates and trading steps. The tool keeps the closes in memory for the chart and sends the forecast inputs to the private forecast API. A scheduled refresh supplies saved prices independently of requests. [Forecast-only flow](component-interactions.md#forecast-only-flow) · [Scheduled jobs](scheduled-jobs.md)
3. The forecast API calculates a middle estimate and price band for each target from the supplied closes. The chat API awaits the HTTP response within the request deadline. A busy service or interrupted call returns a status for the forecast view. **Retry** starts a fresh authorized request. A deterministic Python risk engine computes any enabled scenario output using explicit inputs. [Interrupted forecast](component-interactions.md#interrupted-forecast)
4. The API gives the LLM compact facts and status with instructions for the selected tool. The API forwards the tool's validated widget payload unchanged to the browser in a structured event. If a forecast is unavailable, chat explains the reason. Widget payloads stay outside the LLM context and model-facing tool history.

Use one repository with a chat API, a private forecast API, and a scheduled price refresh. Keep the forecast calculation callable as a Python function and exercise the same JSON contract in phase-one testing. Keep the LLM, market-data provider, and forecast client behind small interfaces. Gemini free tier is optional. Evaluate open-weight local chat models on tool calling and concurrent host resource use before making one the default.

### Beta forecast execution decision

The earlier design put forecasts in a PostgreSQL-backed queue and handed results back by job ID. We switched to a direct call because the beta runs a small last-close calculation over 128 daily prices, the result serves one active chat request, and a fresh authorized **Retry** is acceptable if that request is interrupted. Keeping the forecast in a separate process gives us resource isolation and practice deploying and operating a service boundary. [Beta forecast method](forecast-worker.md#3-beta-forecast-method) · [Earlier queued design](forecast-job-service.md)

| Option | Benefit | Cost |
|---|---|---|
| Calculate inside the chat API | The simplest request path, with one fewer service to deploy. | Forecast computation shares the chat process's CPU and memory budget. |
| **Private forecast API** | The chat API passes a copy of the closes and receives the result on the same call. The forecast service has its own resource limits, and the chat API uses that same copy for the chart. | Adds an HTTP call and a second deployment. An unexpected restart can interrupt the request. Each replica manages its own capacity, so multiple replicas would have no shared FIFO order. |
| Durable queue and separate result store | A bounded shared FIFO queue can absorb bursts and let a replacement worker retry accepted work. | Requires queue writes, snapshot pins, result retention, and recovery logic. Redis could hold the result payload, while PostgreSQL would still track jobs and pins and the application would have to reconcile writes across the two stores. |

The direct design starts with one active forecast per replica and a request deadline. At capacity it returns a busy status. Planned rollouts drain active calls within a grace period, and unexpected interruptions use the existing **Retry** flow. Revisit the durable queue if users need accepted forecasts to finish after disconnecting or if a future workload needs a shared backlog that can outlive the request. [Forecast service capacity](forecast-worker.md#5-capacity-and-model-lifecycle)

## Data, forecasts, and risk

- Resolve horizons using the NSE session calendar. If usable history supports only part of a request, return that part. If the requested dates fall entirely outside the supported range, automatically show a labeled near-term forecast when available. Explain the difference and show the data-through date. Return a typed reason if the history is unusable or there are no supported future dates. Use consistent price adjustments across model inputs, charts, and backtests. [Forecast-only flow](component-interactions.md#forecast-only-flow)
- Run a daily price refresh after the NSE session closes and the 60-minute publication grace period passes. Fetch any missed bars on the next scheduled run. The chat API uses saved history for forecasts. Allow one late bar with a stale-data label when the forecast can cover at least one future date within its five-step limit. Pause new forecasts at two late bars or when an effective split is pending. [Scheduled refresh](market-data-and-calendar.md#scheduled-refresh)
- Run forecasts fresh for each beta request. Send the forecast API only the price data and request details it needs. Keep personal capital and risk inputs in the analysis service. The beta uses last close and historical price moves. Chronos Bolt Small remains a benchmark. Evaluate future candidates on rolling cutoffs using price error, interval score, and observed coverage. Each band covers one session. Evaluate downside scenarios separately from the forecast bands. [Forecast evaluation](forecast-worker.md#3-beta-forecast-method)
- Use synthetic data for reproducible tests and demos. Restrict `yfinance` to private development unless the planned data use is verified. Live beta charts require a source whose terms permit the intended caching and display. [yfinance documentation](https://ranaroussi.github.io/yfinance/) · [NSE data policy](https://betanseapi.nseindia.com/static/market-data/nse-data-policy) · [SEBI regulations](https://sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=2&smid=0&ssid=3)

## Deployment and operations

```mermaid
flowchart LR
    subgraph Host["Native Ubuntu host with K3s"]
        Control["Kubernetes API"]
        Ingress["Application ingress"] -->|"Browser traffic"| API["Chat API and invite checks"]
        API -->|"Read price history"| State["PostgreSQL"]
        Refresh["Scheduled price refresh"] -->|"Publish validated prices"| State
        API -->|"Private forecast requests"| Forecast["CPU forecast API"]
        Forecast -->|"Forecast responses"| API
        API -->|"Metrics and structured logs"| Telemetry["Observability"]
        Refresh -->|"Refresh outcomes and data freshness"| Telemetry
        Forecast -->|"Timing, memory and failures"| Telemetry
    end
    Invitees["Authorized testers"] -->|"Private network"| Ingress
    Operator["Operator"] -->|"Private admin access"| Control
```

Use `kind` on Windows with Ubuntu under WSL2 for development and cluster tests. Deploy the beta on single-node K3s under native Ubuntu on the Ryzen 4600H host with 16 GB RAM. Testers can join a private network. Keep the Kubernetes API private and enforce invitations in the app with revocable access. The private networking and identity implementations are open decisions. Treat EC2 as a portable deployment exercise if zero-cost eligibility is verified.

Start with one chat API replica and one private forecast replica. Initial benchmark limits are 0.5 CPU and up to 1 GiB for the chat API and 2 CPUs and up to 4 GiB for the forecast API. Reserve host and platform headroom. Allow one forecast at a time per forecast replica initially, with bounded admission and an end-to-end deadline. Return a busy status when capacity is exhausted. Keep the forecast endpoint reachable only by the chat API. Measure before raising concurrency or adding replicas because both services share the host's CPU and memory. Keep the GTX 1650 optional for local LLM experiments. A single host can go offline when it reboots, sleeps, or loses connectivity.

If we enable a learned forecast model later, load its saved parameters from local storage once per process. Keep the model in memory and mark the replica ready after initialization succeeds. This removes per-request model startup work. Roll out a new revision in a new process. An in-flight forecast uses the revision that was loaded when it began and reports that revision in its response. The beta's last-close method has no model parameters to load.

For a planned update, start a ready replacement before draining the old replica when host capacity permits both to run briefly. Draining stops new requests from reaching the old replica and lets active forecasts finish within the shutdown grace period. If the host cannot fit overlapping replicas, the forecast API can be briefly unavailable during the update. A process crash can still interrupt the HTTP call. The chat API reports the interruption while the stream is open. If the stream ends first, the browser offers **Retry**. [Kubernetes connection draining](https://kubernetes.io/docs/tutorials/services/pods-and-endpoint-termination-flow/) · [Rolling deployments](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/#rolling-update-deployment)

```mermaid
flowchart LR
    Upgrade["Start forecast model upgrade"] --> Overlap{"Can host fit both replicas?"}
    Overlap -->|"Yes"| Warm["Start replacement and load configured model"]
    Warm --> Ready["Replacement passes readiness check"]
    Ready --> Drain["Stop sending new calls to old replica"]
    Overlap -->|"No"| DrainFirst["Drain old replica before replacement starts"]
    Drain --> Finish["Finish accepted calls within grace period"]
    DrainFirst --> Stop["Finish accepted calls and stop old replica"]
    Stop --> Load["Start replacement and load configured model"]
    Load --> Serve["Replacement accepts new requests once ready"]
    Finish --> Exit["Stop old replica"]
```

Version deployment manifests and automate build, tests, and rollout verification. Add workload probes, request timeouts, per-user quotas, and explicit overload responses. Collect stream and forecast latency, busy responses, interrupted requests, forecast CPU and memory, provider errors, and data freshness. Practice deployment rollback and backup restoration. Keep secrets and sensitive chat or capital values out of logs.

## Delivery and launch checks

1. **Quantitative pipeline.** Validate strict JSON on fixtures and run a private NSE data smoke test. Record baseline comparisons, model latency, and peak process memory on the target host.
2. **Application.** Validate clarification and tool calls, stream progress, and render charts from structured events. Verify chat context contains no raw series, and that numeric output matches the backend result.
3. **Private Kubernetes beta.** Verify invite access and revocation. Exercise provider downtime, forecast saturation, failed forecast calls, and interrupted streams. Confirm that an old replica drains during a rollout and that retrying an interrupted forecast rechecks invite access. Verify that bursts stay within the measured host budget and that deployment, rollback, and restoration work.

## Handoff to component designers

See [Component Boundaries and Interactions](component-interactions.md) for component ownership, shared contracts, and the order of low-level designs.

- **Market data and calendar** own symbol and session resolution, the scheduled price refresh, snapshot identity, and freshness status.
- **Forecast API** owns the calculation, request and result schemas, model evaluation, and interval semantics. **Analysis and risk** own request orchestration, chart data assembly, and reproducible scenario calculations.
- **Agent and frontend** own intent extraction, structured stream events, chart rendering, and invitation enforcement at the application boundary.
- **Infrastructure and operations** own deployment, private access, resource controls, rollouts, and recovery for the application workloads and PostgreSQL.

Shared contracts must define source snapshot identity, trading session and timezone semantics, units and currency, forecast deadlines, and typed failures. Every application DTO includes the same required, nullable `error` field. [Shared error format](component-interactions.md#shared-error-format)

Set quantitative forecast quality, forecast input staleness, latency, and load thresholds from phase-one measurements before admitting beta traffic. Choose private access tooling and the beta data source before inviting external users.
