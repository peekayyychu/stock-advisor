# Design Review Findings

Reviewed the high-level design, component interactions, market data and calendar, forecast worker, and database design, in that order. Used the architecture-designer skill for boundaries and operations, Python design and anti-pattern skills for complexity and responsibilities, and Python testing patterns for verification. The product brief defines the agreed user experience. Findings below describe risks or decisions visible in the documents. Each has an ID for follow-up.

**High** findings can affect correctness, privacy, or an agreed beta feature. **Medium** findings concern complexity, operations, or evidence needed to make an implementation decision. Suggested changes are proposals for discussion.

**Review paused.** Revisit an open finding when it blocks the design or implementation in progress.

## High-level design

### HLD-01 — Separate worker needs a tradeoff decision · Medium

The design commits to a dedicated worker workload, durable jobs, and a shared result path. The beta now runs a small last-close calculation. The backtest compared forecast quality and runtime, so it cannot tell us whether a separate workload improves responsiveness enough to justify queue, lease, and retention complexity. Keeping the worker can still serve the project's goal of learning how to operate distributed work. [Architecture and workload budgets](high-level.md#deployment-and-operations) · [Beta forecast method](forecast-worker.md#3-beta-forecast-method)

**Discuss and verify.** Compare a bounded calculation that runs off the API's async event loop with the separate worker. On the beta host, measure first response time and memory during concurrent chat and forecast requests. Record whether isolation, future model needs, or the learning goal justifies the extra workload.

### HLD-02 — Personal data boundary stops at the tool output · High

The design keeps price arrays out of model-facing tool results and personal capital out of forecast jobs. A user can still type a capital amount or loss budget into a normal chat message, which the configured LLM could receive through the prompt or replayed history. The docs do not say which data may leave the host or how the scenario flow and LLM interface enforce that decision. [System flow](high-level.md#system-flow) · [Model and browser contracts](component-interactions.md#shared-contracts)

**Discuss and verify.** Define what can go to a hosted LLM, where sensitive scenario inputs are collected, and what the app retains. A separate local form is one option. Use a recording test adapter to inspect outbound messages, history, tool results, and logs when a request contains sensitive values.

### HLD-03 — Capacity and recovery checks lack pass criteria · Medium

The high-level design calls for measuring load and testing restoration. It gives CPU and memory limits for several workloads but leaves the PostgreSQL and host headroom budgets unassigned. A single host also makes the location of backups and what can be rebuilt consequential. [Deployment and operations](high-level.md#deployment-and-operations) · [Launch checks](high-level.md#delivery-and-launch-checks)

**Discuss and verify.** Agree on a small concurrent-use test, latency and memory pass criteria, how much state loss and downtime are acceptable, and what can be recreated from source. Include PostgreSQL and platform usage in the test. Restore a backup from storage that survives loss of the host before relying on it.

## Component interactions

### CI-01 — The component flow makes a forecast the entry point for every request · High

The product supports **Earlier**, **Today**, and **Next** together or separately. The original component contract required a horizon and only produced a chart after a forecast succeeded. A request for yesterday's closes or today's update could therefore prompt for forecast inputs. A failed forecast could also hide usable history in a combined request. [Beta experience](../product/brief.md#beta-experience)

**Addressed in design.** The existing chat model selects one or more of three typed tools. Each view returns its own data or status, and only the forecast tool uses the job queue. [Updated component flow](component-interactions.md#analysis-request-and-response)

**Verify in implementation.** Trace a history-only request that creates no forecast job, a Today-only request with no quote, and a combined request that returns usable history alongside an unavailable forecast.

### CI-02 — A forecast horizon can identify two different results · High

The original design reused forecasts by horizon even though the next five closes depend on the request time. Two requests on either side of an NSE close can both ask for five sessions and use the same price snapshot, yet should return different dates.

**Addressed in design.** Run each beta forecast request fresh and defer caching and deduplication across requests. Market data and calendar resolves the request once using the server's receipt time. The job carries the selected forecast dates and its pinned snapshot ID. [Forecast-only flow](component-interactions.md#forecast-only-flow) · [Forecast date rules](market-data-and-calendar.md#working-rules-for-the-first-release)

**Verify in implementation.** Compare requests just before and just after close with the snapshot held fixed. Start the first job after close and check that it still uses the dates it was assigned.

### CI-03 — The index and stocks use different units · High

The original market snapshot contract specified INR, while the proposed database schema also supported index points for NIFTY 50. A generic result formatter could have shown an index level as a rupee price or passed the index to the share-sizing path.

**Addressed in design.** Limit the first beta to supported NSE stocks and use INR for stock prices, forecasts, and scenario amounts. Use NIFTY 50 membership as the stock candidate list. Defer the overall-market view. [Beta experience](../product/brief.md#beta-experience) · [Shared contracts](component-interactions.md#shared-contracts) · [Database schemas](database-design.md#3-proposed-table-schemas)

**Verify in implementation.** Check INR labels in all three stock views. A request about the NIFTY 50 index should receive an out-of-scope response before reading prices or starting a forecast or scenario.

### CI-04 — Pending work has no defined path back to an authorized user · Medium

The original design let a forecast job continue after a timeout or disconnect, while the browser's next action and access check were undefined.

**Addressed in design.** Show **Forecast interrupted** with a **Retry** button. Retry submits a fresh request through the normal invite and quota checks. The original job can finish within its deadline. Reconnection and recovery of its result are deferred. [Interrupted forecast](component-interactions.md#interrupted-forecast)

**Verify in implementation.** End a stream while its forecast is pending. Check that Retry submits a new job for an authorized invitee. Revoke the invitation before retrying and check that access is denied before admission.

## Market data and calendar

### MD-01 — A recent close and 128 rows can hide a missing trading session · High

The original refresh fetched dates after the latest stored close. If Tuesday was missing and Wednesday was saved, fetching after Wednesday left Tuesday unresolved. Counting 128 rows could then treat Monday and Wednesday as consecutive sessions.

**Missing dates addressed in design.** The existing refresh compares saved dates with the NSE calendar and asks the provider for missing closes inside the window as well as newly due closes. Forecasts require 128 consecutive trading closes. History charts can show available records with gaps marked. Discovery of ordinary revisions to closes already saved remains open. [Scheduled refresh](market-data-and-calendar.md#scheduled-refresh) · [Forecast input rules](market-data-and-calendar.md#working-rules-for-the-first-release)

**Verify in implementation.** Save Monday and Wednesday while omitting a scheduled Tuesday close. Confirm the gap blocks forecasting until the refresh recovers Tuesday. Verify that a market holiday requires no close.

### MD-02 — Split protection is specified for new forecasts only · High

The split design pauses new forecasts after a known split takes effect. It leaves open how the API sees the split before the after-close refresh, what happens to an already queued result, and how Today compares a post-split quote with the previous close. Mixing ₹505 on the new share scale with an old ₹1,000 reference close shows a false drop. [Stock splits](market-data-and-calendar.md#stock-splits) · [Today view](../product/brief.md#beta-experience) · [Snapshot example](database-design.md#5-read-a-forecasts-exact-inputs)

**Discuss and verify.** Set one effective-split rule for the analysis and serving paths, including in-flight jobs, results that are ready but still awaiting delivery, and Today comparisons. Specify how the manually maintained CSV reaches those paths. Test the period from session open until a verified refresh and ensure that a pre-split result cannot appear as a current post-split result.

### MD-03 — Ticker validation checks membership but can miss the user's intent · Medium

`lookup_stock()` can reject an unsupported symbol. An LLM can still confidently choose the wrong supported symbol when two companies share an alias, or when it misreads a ticker typed exactly. The result would pass membership validation and show valid prices for the wrong stock. [Stock lookup](market-data-and-calendar.md#2-stock-lookup)

**Discuss and verify.** Preserve exact ticker and picker selections deterministically. Make ambiguous catalog aliases require confirmation and keep LLM suggestions for unclear text. Test a known alias collision and a model response that proposes the wrong supported ticker. This can use the existing model call.

### MD-04 — Refresh scheduling and retry limits need one owner · Medium

The design expects one Kubernetes job per trading session and allows catch-up. CronJob creation can be missed or duplicated. The deployment design also needs to decide whether the application, Kubernetes, or the provider client retries each failure, since overlapping retries can multiply provider calls and delay other tickers. [Scheduled refresh](market-data-and-calendar.md#scheduled-refresh) · [Kubernetes CronJob creation](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/#job-creation)

**Discuss and verify.** Treat the schedule as a trigger and derive due sessions from the local calendar. Set a per-run provider call and retry budget, assign retry ownership, and keep publishes safe to repeat. Exercise a special session, overlapping triggers, and recovery after the host was offline.

## Forecast worker

### FW-01 — A five-date request can require more than five model steps · High

The baseline evidence covers steps one through five. After Monday's market close, a user asks for the next five closes starting Tuesday. If Friday is still the last saved close, the fifth target is six trading steps after Friday. This can happen even before Monday's bar is officially late, while the publication grace period is still running. [Forecast date rules](market-data-and-calendar.md#working-rules-for-the-first-release) · [Test cases and evidence](forecast-worker.md#2-testing-mechanism) · [Beta forecast method](forecast-worker.md#3-beta-forecast-method)

**Addressed in design.** Cap the beta worker at five steps from the last usable close. Show any supported requested dates as a partial forecast. If none fit and a forecast is possible, automatically show the supported near-term dates and explain the difference. [Beta forecast method](forecast-worker.md#3-beta-forecast-method) · [Beta experience](../product/brief.md#beta-experience)

**Verify in implementation.** Ask for five new closes just after a session ends while its price is still missing. Check that four supported dates are shown as a partial forecast during the grace period and after it, while freshness allows. Publish the missing close and confirm the same requested dates fit in five steps. Ask for a date next month and check that the app automatically shows a labeled near-term forecast if available. Check that unusable history yields a reason and no forecast.

### FW-02 — The baseline's historical-move band needs clearer labels · High

The baseline uses a symmetric band from the 80th percentile of absolute past moves. That calculation does not estimate the lower and upper signed-return quantiles separately. Calling its edges P10 and P90 or promising 80% future coverage would overstate what the calculation supports. Both methods can still be assessed using the same interval score at the intended coverage level. [Band calculation](forecast-worker.md#backtest-on-real-prices) · [Interval score definition](https://sites.stat.washington.edu/raftery/Research/PDF/Gneiting2007jasa.pdf#page=12)

**Discuss and verify.** Define method-specific labels in the data contract and chart wording. Report observed coverage and lower and upper miss rates by forecast step. Check that an asymmetric set of historical returns and a poorly covered holdout produce language that matches the evidence.

### FW-03 — The first method comparison is useful for selection and hard to reproduce · Medium

The five-stock comparison uses one date range and the current runner saves scores and forecasts. It does not save all the input closes or the exact calendar and data revision behind the run. A later holdout remains important because the score differences are small. [Saved backtest reports](forecast-worker.md#backtest-on-real-prices) · [Beta comparison](forecast-worker.md#3-beta-forecast-method)

**Discuss and verify.** Where permitted, retain the exact input data privately along with a run manifest for the source, dates, adjustment rules, code, dependencies, and model revision. Pass the same calculation to the serving worker and the evaluation harness. Re-run the fixture without network calls and agree on holdout criteria before scoring additional stocks.

## Database design

### DB-01 — Queue admission and snapshot protection need a shared success rule · High

The original admission design recorded the pin and made the job runnable in separate steps. A crash between those writes could leave an unused pin. The per-ticker lock protects rows from cleanup, while the queue write needs the same commit as the pin.

**Addressed in design.** Save the pin and defer the Procrastinate task on the same PostgreSQL connection in one transaction. A successful commit makes both visible together. [Forecast admission](forecast-job-service.md#3-forecast-admission)

**Verify in implementation.** Use PostgreSQL to check that the worker can see accepted jobs and their pins after commit. Force a failure after each write and confirm that rollback leaves neither a pin nor a runnable job.

### DB-02 — The worker can finish before the chart is safe to build · High

The database prose says to protect the snapshot until the forecast and chart have captured their inputs. The sequence releases protection after the worker publishes its result. The component design gives chart construction to the analysis service, which may run after the worker publishes. A refresh in between can remove a needed old price or cause the chart to use a different version from the forecast. [Snapshot release sequence](database-design.md#5-read-a-forecasts-exact-inputs) · [Analysis service ownership](component-interactions.md#component-map)

```mermaid
sequenceDiagram
    participant W as Forecast worker
    participant J as Job service
    participant D as Price database
    participant A as Analysis service
    W->>J: Publish forecast for snapshot 42
    J->>D: Release protection for snapshot 42
    Note over D: Refresh and cleanup can remove old closes
    A->>D: Request history for the forecast chart
    D-->>A: Some snapshot 42 closes may be gone
```

**Discuss and verify.** Decide whether the job result carries the chart's history, or whether the analysis service protects the history until it has built the chart. Give one component responsibility for releasing protection. Test a finished forecast followed by a split, cleanup, and delayed chart retrieval.

### DB-03 — Version and lock guarantees need a real PostgreSQL test · Medium

The proposed schema stores current and retired versions in separate tables. It requires non-overlapping ranges and a single consistent read, but it leaves the enforcement path to implementation. The example query only reads current prices. PostgreSQL's default Read Committed isolation can show different committed states to two consecutive queries, so splitting the snapshot read into multiple queries can break the assumptions. [Schemas](database-design.md#3-proposed-table-schemas) · [Verification plan](database-design.md#6-cleanup-and-verification) · [PostgreSQL isolation](https://www.postgresql.org/docs/current/transaction-iso.html#XACT-READ-COMMITTED)

**Discuss and verify.** Assign one writer to enforce version ordering and range rules across both tables. Exercise the actual migrations, per-ticker lock, and pinned read against PostgreSQL using two independent connections. Check wrong-ticker references, duplicate retries, cleanup racing with admission, and a rollback during split publication.

### DB-04 — A price refresh finishes while a forecast is waiting · Parked

A new close can arrive after a job is accepted and before the worker starts. Using the newer close could turn a partial forecast into a full one. Defer deciding whether to read the latest verified history at worker start and recalculate coverage. Use the assigned snapshot and selected dates for the current job-service design. Revisit this if refresh timing regularly limits coverage in the beta. [Forecast-only flow](component-interactions.md#forecast-only-flow)
