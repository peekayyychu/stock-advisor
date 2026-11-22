# Stock Market Forecasting Agent

See the [product brief](../product/brief.md) for the base problem, beta scope, and product progress.

## Scope and constraints

Build an open-source, self-hosted research application for an invite-only beta covering individual NSE cash equities and the overall market through the NIFTY 50. The experience includes daily history, a timestamped current-session update, and a short outlook with a plain-English explanation and charts. A scenario calculator for individual stocks can show how a user-specified loss budget maps to a hypothetical whole-share range. Enable it for invitees only after qualified Indian regulatory review of the actual experience. No brokerage integration or trade execution is in scope.

Target zero additional spend and a local workflow that works with synthetic data and without paid APIs. Daily forecasts use completed sessions. Scenario calculations use INR and cover long-only positions. The current-session update needs its own freshness and data-source design. Evaluate the forecast method on the NIFTY 50 separately before using it for the market outlook. US equities, forecasts within a trading session, and news sentiment are later candidates.

## System flow

The flow below covers forecasts based on completed daily sessions.

```mermaid
flowchart LR
    Browser["Invitee browser"] -->|"Authenticated chat"| Agent["API and Pydantic AI"]
    Agent -->|"Validated request"| Tool["Analysis tool"]
    Tool -->|"Resolve symbol and read stored bars"| Data["Market data and calendar"]
    Provider["Price source"] -->|"Completed daily bars"| Refresh["Scheduled price refresh"]
    Refresh -->|"Publish validated price snapshots"| Data
    Tool -->|"Look up or enqueue forecast"| Jobs["Forecast results and jobs"]
    Jobs -->|"Claim job by snapshot ID"| Worker["CPU forecast worker"]
    Worker -->|"Read exact snapshot"| Data
    Worker -->|"Publish per-session estimates and bands"| Jobs
    Jobs -->|"Forecast result"| Tool
    Tool -->|"If enabled, apply scenario inputs"| Risk["Risk calculator"]
    Risk -->|"Hypothetical sizing"| Tool
    Tool -->|"Compact summary"| Agent
    Agent -->|"Prompt with compact summary"| Model["Configured LLM"]
    Model -->|"Explanation"| Agent
    Agent -->|"AG-UI text, progress and charts"| Browser
```

1. The browser authenticates the invitee and opens an AG-UI stream to the API. Pydantic AI extracts a ticker and horizon, asks for clarification where needed, and calls a typed analysis tool.
2. The tool resolves the exchange symbol and reads a completed data snapshot from PostgreSQL. The API reuses a cached forecast or submits a deduplicated job to a bounded CPU worker queue. A scheduled refresh supplies the price snapshots independently of requests.
3. The worker uses the last close and historical price moves to publish a middle estimate and price band for each forecast session. Chronos Bolt Small remains a benchmark for this method. A deterministic Python risk engine computes any enabled scenario output using explicit inputs.
4. The API sends a compact result to the LLM for explanation. It sends historical series, forecast bands, and authoritative numeric results directly to the browser through structured events. Raw arrays stay outside the LLM context and model-facing tool history.

Use one repository with an API, a forecast worker, and a scheduled price refresh. Keep the analysis engine callable as Python functions with strict JSON entry and exit points for phase-one testing. Keep the LLM, market-data provider, and job transport behind small interfaces. Gemini free tier is optional. Evaluate open-weight local models on tool calling and concurrent host resource use before making one the default.

## Data, forecasts, and risk

- Resolve horizons using the NSE session calendar. Show the data-through date and use consistent price adjustment rules across model inputs, charts, and backtests. Reject ambiguous symbols, insufficient history, and unsupported horizons with typed errors.
- Run a daily price refresh after the NSE session closes and the 60-minute publication grace period passes. Fetch any missed bars on the next scheduled run. The API and forecast worker read stored history only. Show the data-through date, allow one late bar with a stale-data label, and pause new forecasts at two late bars or when an effective split is pending. [Scheduled refresh](market-data-and-calendar.md#scheduled-refresh)
- Cache forecasts by symbol, source snapshot, horizon, forecast method and revision, and preprocessing version. Personal capital and risk inputs stay outside the shared forecast cache. The beta uses the last-close method based on the [forecast evaluation](forecast-worker.md#3-beta-forecast-method). Evaluate future candidates on rolling cutoffs using price error, interval score, and observed coverage. Each band covers one session. Evaluate downside scenarios separately from the forecast bands.
- Use synthetic data for reproducible tests and demos. Restrict `yfinance` to private development unless the planned data use is verified. Live beta charts require a source whose terms permit the intended caching and display. [yfinance documentation](https://ranaroussi.github.io/yfinance/) · [NSE data policy](https://betanseapi.nseindia.com/static/market-data/nse-data-policy) · [SEBI regulations](https://sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=2&smid=0&ssid=3)

## Deployment and operations

```mermaid
flowchart LR
    subgraph Host["Native Ubuntu host with K3s"]
        Control["Kubernetes API"]
        Ingress["Application ingress"] -->|"Browser traffic"| API["API workload and invite checks"]
        API -->|"Snapshots and forecast jobs"| State["Shared runtime state"]
        Refresh["Scheduled price refresh"] -->|"Publish validated prices"| State
        Worker["CPU worker workload"] -->|"Claim jobs and publish results"| State
        API -->|"Metrics and structured logs"| Telemetry["Observability"]
        Refresh -->|"Refresh outcomes and data freshness"| Telemetry
        Worker -->|"Metrics and structured logs"| Telemetry
    end
    Invitees["Authorized testers"] -->|"Private network"| Ingress
    Operator["Operator"] -->|"Private admin access"| Control
```

Use `kind` on Windows with Ubuntu under WSL2 for development and cluster tests. Deploy the beta on single-node K3s under native Ubuntu on the Ryzen 4600H host with 16 GB RAM. Testers can join a private network. Keep the Kubernetes API private and enforce invitations in the app with revocable access. The private networking and identity implementations are open decisions. Treat EC2 as a portable deployment exercise if zero-cost eligibility is verified.

Start with one API replica and one CPU worker. Initial benchmark limits are 0.5 CPU and up to 1 GiB for the API, 2 CPUs and up to 4 GiB for the worker, and 512 MiB for queue and cache. Reserve host and platform headroom. Start with one inference per worker. Measure before raising concurrency or enabling capped autoscaling. Keep the GTX 1650 optional for local LLM experiments. A single host can go offline when it reboots, sleeps, or loses connectivity.

Version deployment manifests and automate build, tests, and rollout verification. Add workload probes, bounded retries and timeouts, per-user quotas, and explicit overload responses. Collect stream latency, queue wait and depth, worker memory, cache hit rates, provider errors, and data freshness. Practice deployment rollback and backup restoration. Keep secrets and sensitive chat or capital values out of logs.

## Delivery and launch checks

1. **Quantitative pipeline.** Validate strict JSON on fixtures and run a private NSE data smoke test. Record baseline comparisons, model latency, and peak process memory on the target host.
2. **Application.** Validate clarification and tool calls, stream progress, and render charts from structured events. Verify chat context contains no raw series, and that numeric output matches the backend result.
3. **Private Kubernetes beta.** Verify invite access and revocation. Exercise provider downtime, duplicate requests, a full queue, failed jobs, and interrupted streams. Verify that bursts stay within the measured host budget and that deploy, rollback, and restoration work.

## Handoff to component designers

See [Component Boundaries and Interactions](component-interactions.md) for component ownership, shared contracts, and the order of low-level designs.

- **Market data and calendar** own symbol and session resolution, the scheduled price refresh, snapshot identity, and freshness status.
- **Forecast and risk** own forecast request and result schemas, model evaluation, interval semantics, and reproducible scenario calculations.
- **Agent and frontend** own intent extraction, structured stream events, chart rendering, and invitation enforcement at the application boundary.
- **Infrastructure and operations** own queue and cache technology selection, deployment, private access, resource controls, and recovery.

Shared contracts must define source snapshot identity, trading session and timezone semantics, units and currency, typed failures, and analysis job lifecycle. Set quantitative quality, latency, staleness, and load thresholds from phase-one measurements before admitting beta traffic. Choose private access tooling and the beta data source before inviting external users.
