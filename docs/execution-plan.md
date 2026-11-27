# Stock Advisor Execution Plan

**Current phase:** Technical design. **Current checkpoint:** Forecast job service. The standalone forecast experiments have run. The other phases below are planned. [Product brief](product/brief.md) · [Component design order](design/component-interactions.md#low-level-design-order)

```mermaid
flowchart LR
    Design["Finish technical design"] --> Build["Build and test components"]
    Build --> Integrate["Stitch the user flow together"]
    Integrate --> Deploy["Get ready for deployment"]
```

## 1. Finish technical design

| Checkpoint | Status | What this checkpoint settles |
|---|---|---|
| Beta scope and architecture | Documented | Agree on the three stock views, component responsibilities, and the overall request flow. [Product brief](product/brief.md) · [High-level design](design/high-level.md) |
| Market data and price storage | Documented | Define trading dates, scheduled refresh, handling for gaps and splits, and the proposed PostgreSQL tables for versioned prices. [Market data](design/market-data-and-calendar.md) · [Database design](design/database-design.md) |
| Forecast worker | Documented | Define the forecast method, five-step limit, partial and near-term coverage, JSON request and result, and expected errors. [Worker contract](design/forecast-worker.md#4-worker-request-and-result) |
| Forecast job service | In progress | Queue admission, FIFO retries, and deadline policy are decided. Settle result retrieval, retention, and when each job can release its price snapshot. [Forecast job service](design/forecast-job-service.md) |
| Current-price updates | Planned | Decide what data the Today view reads, how often it updates, and what to show when it is stale or missing. |
| Analysis service, chat, and charts | Planned | Define the three tool contracts and the stream to the browser. Show available results independently, label forecast coverage, and keep chart series out of the LLM context. |
| Invite access | Planned | Decide how testers join, where requests are authorized, and how revocation takes effect. |
| Deployment and operations | Planned | Decide how the app and database run on K3s, how to keep access private, and how the host recovers from an outage. Finalize the schedules for maintenance jobs. [Jobs and triggers](design/scheduled-jobs.md) |

### Forecast job service design order

1. **Decided.** Use Procrastinate with PostgreSQL. Save the job and its snapshot protection in one transaction. [Forecast admission](design/forecast-job-service.md#3-forecast-admission)
2. **Decided.** Start with one worker, a bounded queue, and FIFO claims for ready jobs, including retries. Allow one automatic retry for a transient failure or a stalled worker if the original deadline still allows it. Use load measurements to set the queue cap, deadline, and runtime budget. [Job states and worker concurrency](design/forecast-job-service.md#4-job-states-and-worker-concurrency)
3. Specify when to release the snapshot and how the API gets the result it needs to build the chart. Turn the normal and failure paths into checks for implementation.

**Ready to build when** each required beta flow has agreed inputs, outputs, failure behavior, and verification cases. Revisit parked findings when they block the active checkpoint. Scenario sizing remains subject to its beta review gate. [Design review](design/design-review.md) · [Beta access and data](product/brief.md#progress-so-far)

## 2. Build and test components

1. **Prices and calendar.** Build the calendar, ticker lookup, PostgreSQL storage, and scheduled refresh. Bring up an empty database with migrations and fixed test data. Verify gap recovery and snapshot stability against PostgreSQL.
2. **Forecast execution.** Build the forecast method and worker, then the job service. Exercise admission, claims, failures, and cleanup using the agreed contracts.
3. **Application components.** Build the current-price path, three analysis tools, invite checks, and chat and charts. Verify each through its normal entry point with controlled inputs. [Agent workflow](agent-workflow.md)

**Ready to integrate when** each component runs through its normal entry point and passes checks for its contract and key failure cases.

## 3. Stitch the user flow together

1. **First complete request.** Connect an authenticated chat request to price lookup, forecast execution, and the chart using labeled synthetic data. Check that the chart matches the worker's output and raw price series stay out of the LLM context.
2. **All three views.** Verify Earlier, Today, and Next on their own and in a single request. Check that a missing view leaves the other results usable.
3. **Fallbacks.** Exercise a partial forecast, a near-term alternative, and an interrupted request. Check that the app explains each case and that Retry checks invite access again.

**Ready to prepare deployment when** the full beta flow can be demonstrated and verified locally, including the main fallback cases.

## 4. Get ready for deployment

1. **Local rehearsal.** Package the app and deploy it to `kind` with repeatable configuration and a test dataset.
2. **Target host rehearsal.** Deploy to K3s on the Ubuntu host. Check private access, invite revocation, health checks, logging, and behavior under a small load.
3. **Release check.** Practice rollback and database restore. Verify the data source before enabling real prices for invitees. Use a clearly labeled synthetic dataset while that decision is pending. [Deployment and launch checks](design/high-level.md#delivery-and-launch-checks)

**Ready to invite testers when** access, load, recovery, and release checks pass on the target host, and the beta has a verified data source or a clearly labeled synthetic dataset.
