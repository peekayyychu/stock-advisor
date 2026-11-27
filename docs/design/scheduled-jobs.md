# Scheduled Jobs and Triggers

Kubernetes CronJobs trigger scheduled price work. The chat API calls the private forecast API within each forecast request. [Forecast service](forecast-worker.md)

| Work | How it runs | Trigger | What it does |
|---|---|---|---|
| Initial price history import | One-off run | Start before first use for a stock with no saved history. | Load and validate up to 129 daily closes per supported stock. |
| Daily close refresh | Kubernetes CronJob | After a scheduled NSE session ends and the configurable publication grace period has passed. Start with 60 minutes. | Check the local calendar and saved dates, fetch newly due and missing closes, verify splits when needed, and publish checked prices. |
| Daily close retention | Step in the refresh run | After verified prices are ready to publish. | Keep the newest 129 current closes per stock. |

```mermaid
flowchart LR
    Setup["First-time setup for a stock"] --> Import["One-off history import"]
    Import --> Store["PostgreSQL price history"]
    Clock["Scheduled trigger"] --> Refresh["Daily refresh job"]
    Calendar["Local NSE calendar and publication grace"] --> Refresh
    Store -->|"Saved trading dates"| Refresh
    Refresh -->|"Verified closes and retention update"| Store
```

The refresh uses the local calendar to decide which closes are due, including holidays and special sessions. After a missed run, the next refresh checks the saved dates and tries to fill gaps. The deployment design will set the exact CronJob timetable. [Market-data refresh](market-data-and-calendar.md#scheduled-refresh)

Today reads the latest available price when a user requests it. The scheduled daily refresh supplies the saved close used for comparison and fallback. [Today design](current-price.md)
