# Stock Advisor Execution Plan

**Current priority:** Build and verify the market-data, current-price, and forecast components independently. Start with the trading calendar and saved prices. Resume agent design once the components can return results and failures through their own interfaces. [Product brief](product/brief.md) · [Component design order](design/component-interactions.md#low-level-design-order)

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
| Market data and price storage | Documented | Define trading dates, scheduled refresh, handling for gaps and splits, and the PostgreSQL read that supplies one coherent set of closes. [Market data](design/market-data-and-calendar.md) · [Database design](design/database-design.md) |
| Private forecast service | Documented | Define the forecast method, coverage limits, JSON request and result, and overload and interruption behavior. Use host measurements to set numeric capacity and timeout limits. [Forecast service](design/forecast-worker.md) |
| Current-price updates | Documented | Today accepts delayed prices with their source timestamps. A missing quote falls back to the last verified close when available. [Today price design](design/current-price.md) |
| Agent, chat, and charts | Paused | Review orchestration, routing, specialist context, and widget events once the underlying components are ready. [Analysis and chat draft](design/analysis-and-chat.md) |
| Invite access | Planned | Decide how testers join, where requests are authorized, and how revocation takes effect. |
| Deployment and operations | Planned | Decide how the app and database run on K3s, how to keep access private, and how the host recovers from an outage. Finalize the schedules for maintenance jobs. [Jobs and triggers](design/scheduled-jobs.md) |

### Forecast service design

1. **Decided.** Run the forecast behind a private HTTP API with one forecast replica and one active calculation at a time. The analysis service reads a consistent copy of the closes, sends the forecast inputs, and receives the result on the same call. It uses its copy of the closes to build the chart. [Forecast-only flow](design/component-interactions.md#forecast-only-flow)
2. **Decided.** Bound request time and capacity. An interrupted forecast can be requested again through the usual invite and quota checks. An enabled ML model stays loaded in its forecast process, and a replacement pod loads its configured version before becoming ready. [Deployment and operations](design/high-level.md#deployment-and-operations)
3. **Verify during implementation.** Exercise a concurrent price refresh, a burst of requests, a rollout, and an interrupted forecast on the intended host. Use the results to set capacity and timeout limits. The [durable queue design](design/forecast-job-service.md) is kept for reference.

**A component is ready to build when** its inputs, outputs, failure behavior, and verification cases are agreed. Revisit parked findings when they block the component in progress. Scenario sizing remains subject to its beta review gate. [Design review](design/design-review.md) · [Beta access and data](product/brief.md#progress-so-far)

## 2. Build and test components

1. **Prices and calendar.** Start with a fixed trading calendar and stock catalog, an empty PostgreSQL database with migrations, and a labeled synthetic price history for one stock. Verify ticker lookup and one coherent read of dated closes and snapshot metadata. Then add scheduled refresh and verify gap recovery and snapshot stability against PostgreSQL. [Market data](design/market-data-and-calendar.md) · [Database design](design/database-design.md)
2. **Forecast execution.** Build the last-close method and its private HTTP API. Exercise the result and failure contracts directly with fixed price windows. Verify deadlines, overload, invalid outputs, and rollout behavior as the service is deployed. [Forecast service](design/forecast-worker.md)
3. **Current price.** Exercise the Today path directly with controlled quote and calendar inputs. Verify timestamps, market status, and fallback to the verified close. [Today price design](design/current-price.md)

**Ready to resume agent design when** history, Today, and forecast each run through their own entry point and pass the agreed contract and failure checks with controlled inputs. Use those working interfaces to settle the chat tools, routing, context isolation, and widget delivery. [Analysis and chat draft](design/analysis-and-chat.md) · [Agent workflow](agent-workflow.md)

## 3. Stitch the user flow together

After agent design resumes, settle and build the chat tools, invite checks, and widget stream before connecting the full user flow.

1. **First complete request.** Connect an authenticated chat request to price lookup, the forecast API, and the chart using labeled synthetic data. Check that the chart uses the same closes as the forecast and that raw price series stay out of the LLM context.
2. **All three views.** Verify Earlier, Today, and Next on their own and in a single request. Check that a missing view leaves the other results usable.
3. **Fallbacks.** Exercise a partial forecast, a near-term alternative, and an interrupted request. Check that the app explains each case and that Retry checks invite access again.

**Ready to prepare deployment when** the full beta flow can be demonstrated and verified locally, including the main fallback cases.

## 4. Get ready for deployment

1. **Local rehearsal.** Package the app and deploy it to `kind` with repeatable configuration and a test dataset.
2. **Target host rehearsal.** Deploy to K3s on the Ubuntu host. Check private access, invite revocation, health checks, logging, and behavior under a small load.
3. **Release check.** Practice rollback and database restore. Verify the data source before enabling real prices for invitees. Use a clearly labeled synthetic dataset while that decision is pending. [Deployment and launch checks](design/high-level.md#delivery-and-launch-checks)

**Ready to invite testers when** access, load, recovery, and release checks pass on the target host, and the beta has a verified data source or a clearly labeled synthetic dataset.
