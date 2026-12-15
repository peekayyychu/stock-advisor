# Stock Advisor Execution Plan

**Pick up next** by starting the full Compose stack and verifying that Dojo shows Earlier, Today, and Next from the PostgreSQL-backed synthetic demo. Then select a beta model and check free-text tool selection, ambiguous stocks, and parallel calls. [Synthetic AG-UI demo](../README.md#run-the-synthetic-ag-ui-adapter) · [Open details](design/analysis-and-chat.md#7-open-details)

```mermaid
flowchart LR
    Design["Settle each component contract"] --> Build["Build and verify market and forecast components"]
    Build --> Agent["Resume agent, chat, and chart design"]
    Agent --> Integrate["Stitch the user flow together"]
    Integrate --> Deploy["Get ready for deployment"]
```

## 1. Component design checkpoints

| Checkpoint | Status | What this checkpoint settles |
|---|---|---|
| Beta scope and architecture | Documented | Agree on the three stock views, component responsibilities, and the overall request flow. [Product brief](product/brief.md) · [High-level design](design/high-level.md) |
| Market data and price storage | PostgreSQL integration verified locally | Compose defines PostgreSQL 17 with a named volume and a `db-init` job. The job applies the market-data migration and publishes 129 synthetic `DEMO` closes. Repeat initialization preserves the snapshot. Gap recovery, retention, and coherent snapshot reads have local checks. CronJob scheduling is pending. [Market data](design/market-data-and-calendar.md) · [Database setup](../README.md#run-the-local-postgresql-database) |
| Private forecast service | Verified locally | `POST /forecast` shares the last-close calculation with the backtest. The service runs as its own container in this repo on an internal Compose network. The build, health check, and forecast call passed in Docker. Target-host checks are pending. [Forecast service](design/forecast-worker.md) · [Run instructions](../README.md#run-the-private-forecast-service) |
| Current-price updates | Verified locally | The Today path selects quotes from the current IST trading date, gives the session close time for today's verified close, and labels an earlier close as a dated fallback. [Today price design](design/current-price.md) · [Run instructions](../README.md#check-the-today-price) |
| Agent, chat, and charts | Database-backed API verified locally | Chat reads saved synthetic closes from PostgreSQL and streams text and chart events over AG-UI. The Dojo image connects its composer and the shared Stock Advisor chart renderer to that stream. Full Compose startup, the Dojo browser run, and beta model verification are pending. [Analysis and chat draft](design/analysis-and-chat.md) · [Run instructions](../README.md#run-the-synthetic-ag-ui-adapter) |
| Invite access | Planned | Decide how testers join, where requests are authorized, and how revocation takes effect. |
| Deployment and operations | Planned | Decide how the app and database run on K3s, how to keep access private, and how the host recovers from an outage. Finalize the schedules for maintenance jobs. [Jobs and triggers](design/scheduled-jobs.md) |

### Forecast service design

1. **Decided.** Run the forecast behind a private HTTP API with one forecast replica and one active calculation at a time. The analysis service reads a consistent copy of the closes, sends the forecast inputs, and receives the result on the same call. It uses its copy of the closes to build the chart. [Forecast-only flow](design/component-interactions.md#forecast-only-flow)
2. **Decided.** Bound request time and capacity. An interrupted forecast can be requested again through the usual invite and quota checks. An enabled ML model stays loaded in its forecast process, and a replacement pod loads its configured version before becoming ready. [Deployment and operations](design/high-level.md#deployment-and-operations)
3. **Verified locally.** All 31 tests passed, including forecast input validation, busy responses, and deadlines. A forecast call over the private Compose network returned the expected bands.
4. **Verify on the target host.** Exercise a concurrent price refresh, a burst of requests, a rollout, and an interrupted forecast. Use the results to set capacity and timeout limits. The [durable queue design](design/forecast-job-service.md) is kept for reference.

**A component is ready to build when** its inputs, outputs, failure behavior, and verification cases are agreed. Revisit parked findings when they block the component in progress. Scenario sizing remains subject to its beta review gate. [Design review](design/design-review.md) · [Beta access and data](product/brief.md#progress-so-far)

## 2. Build and test components

1. **Today price path verified.** Tests cover session status, delayed quote timestamps, missing quotes, saved-close fallback, and comparable previous closes. The synthetic CLI run returned the dated close and the live Yahoo run returned an `INFY.NS` five-minute bar. All 47 local tests passed, including PostgreSQL and forecast regressions. [Today run instructions](../README.md#check-the-today-price)
2. **Automated split recovery is deferred.** The Yahoo refresh leaves the previous snapshot intact if it detects a split in the requested range or a changed saved close. An affected ticker can stay stale until its history is handled manually or automated recovery is built. [Split design](design/market-data-and-calendar.md#stock-splits)
3. **Local analysis tools verified.** The synthetic demo exercised the private forecast API and the missing-close fallback. All 64 tests passed, including PostgreSQL integration and the IST date, price coverage, and forecast checks. [Analysis demo](../README.md#run-the-synthetic-analysis-demo)
4. **Database-backed chat verified locally.** All 78 tests passed against PostgreSQL 17.12 with zero skips. A loopback AG-UI request confirmed that a change to a saved close reached the Earlier chart and the private forecast API. The `db` and `chat` Compose configurations both validated. Docker Desktop did not start during verification, so container startup still needs a run. [Database setup](../README.md#run-the-local-postgresql-database)

The local adapter delivers compact facts to the agent and chart events to the client. Server-side conversation history, invite checks, and quotas are still pending. [Widget delivery](design/analysis-and-chat.md#widget-delivery) · [Agent workflow](agent-workflow.md)

## 3. Stitch the user flow together

After agent design resumes, settle and build the chat tools, invite checks, and widget stream before connecting the full user flow.

1. **First complete request.** Connect an authenticated chat request to price lookup, the forecast API, and the chart using labeled synthetic data. In the analysis layer, check saved-history continuity and freshness and resolve forecast dates and trading steps before the call. Check that the chart uses the same closes as the forecast and that raw price series stay out of the LLM context. [Forecast date rules](design/market-data-and-calendar.md#forecast-date-selection)
2. **All three views.** Verify Earlier, Today, and Next on their own and in a single request. Check that a missing view leaves the other results usable.
3. **Fallbacks.** Exercise a partial forecast, a near-term alternative, and an interrupted request. Check that the app explains each case and that Retry checks invite access again.

**Ready to prepare deployment when** the full beta flow can be demonstrated and verified locally, including the main fallback cases.

## 4. Get ready for deployment

1. **Local rehearsal.** Package the app and deploy it to `kind` with repeatable configuration and a test dataset.
2. **Target host rehearsal.** Deploy to K3s on the Ubuntu host. Check private access, invite revocation, health checks, logging, and behavior under a small load.
3. **Release check.** Practice rollback and database restore. Verify the data source before enabling real prices for invitees. Use a clearly labeled synthetic dataset while that decision is pending. [Deployment and launch checks](design/high-level.md#delivery-and-launch-checks)

**Ready to invite testers when** access, load, recovery, and release checks pass on the target host, and the beta has a verified data source or a clearly labeled synthetic dataset.
