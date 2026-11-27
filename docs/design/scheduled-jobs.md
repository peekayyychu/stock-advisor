# Scheduled Jobs and Triggers

This is the beta job inventory. Kubernetes CronJobs trigger scheduled price work. The PostgreSQL-backed Procrastinate queue handles user-requested forecasts. [Forecast job service](forecast-job-service.md)

| Work | How it runs | Trigger | What it does |
|---|---|---|---|
| Forecast | Procrastinate job | Accepted user forecast request | Run on the pinned price snapshot and selected dates. Ready forecasts and eligible retries use one FIFO queue. |
| Initial price history import | One-off run | Start before first use for a stock with no saved history. | Load and validate up to 129 daily closes per supported stock. |
| Daily close refresh | Kubernetes CronJob | After a scheduled NSE session ends and the configurable publication grace period has passed. Start with 60 minutes. | Check the local calendar and saved dates, fetch newly due and missing closes, verify splits when needed, and publish checked prices. |
| Daily close retention | Step in the refresh run | After verified prices are ready to publish. | Keep the newest 129 current closes per stock and preserve older rows that active jobs still need. |
| Current-price update for Today | Planned | Cadence and data source are open. Hourly updates are the starting proposal. | Supply the latest available price and its timestamp. |

```mermaid
flowchart LR
    Setup["First-time setup for a stock"] --> Import["One-off history import"]
    Import --> Store["PostgreSQL price history"]
    Clock["Scheduled trigger"] --> Refresh["Daily refresh job"]
    Calendar["Local NSE calendar and publication grace"] --> Refresh
    Store -->|"Saved trading dates"| Refresh
    Refresh -->|"Verified closes and retention update"| Store
    Request["Accepted forecast request"] --> Queue["Procrastinate FIFO queue"]
    Queue --> Worker["Forecast worker"]
    Store -->|"Pinned snapshot"| Worker
```

The refresh uses the local calendar to decide which closes are due, including holidays and special sessions. After a missed run, the next refresh checks the saved dates and tries to fill gaps. The deployment design will set the exact CronJob timetable. [Market-data refresh](market-data-and-calendar.md#scheduled-refresh)

Stalled forecast recovery and expiry are forecast job service responsibilities. The deployment design will set when the recovery checks run. [Forecast job service](forecast-job-service.md)
