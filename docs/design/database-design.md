# Database Design and Table Schemas

## 1. What the database needs to do

Keep a small, checked history of completed daily closes in INR for each supported NSE stock. A forecast needs 128 closes in order. When a job waits in the queue, its inputs must stay available even if the next close arrives or the provider revises older prices after a split.

## 2. Storage decision

Use one shared PostgreSQL table for current daily prices. Each row holds one ticker's close on one trading date. The pair `(ticker_id, trading_date)` is the primary key, which uniquely identifies that row. PostgreSQL indexes the pair, so the worker can fetch recent closes for a ticker in one query. Fifty stocks need at most 6,450 current close rows at 129 each.

A snapshot ID identifies a published version of one ticker's daily history. A new snapshot gets its own small record and shares unchanged price rows with previous snapshots. Keep earlier price values only while accepted work needs them. This adds some work to refresh and cleanup, but avoids either rewriting an array of 128 prices on each update or copying the full history for every snapshot.

## 3. Proposed table schemas

These names and types are a starting point for implementation. A foreign key links a row to a row in another table. Make `(ticker_id, snapshot_id)` unique in `price_snapshots` so a foreign key can check that a snapshot belongs to the ticker in the referencing row.

| Table | Purpose and columns | Keys and rules |
|---|---|---|
| `tickers` | `ticker_id bigint`, `symbol text`, `current_snapshot_id bigint` | Primary key `ticker_id`. Give each supported stock a stable ID. The current snapshot is empty until the first successful import. |
| `price_snapshots` | `snapshot_id bigint`, `ticker_id bigint`, `data_through_date date`, `published_at timestamptz`, `source text`, `source_symbol text`, `adjustment_policy text` | Primary key `snapshot_id`, generated in increasing order for each ticker's publications. Reference `tickers`. `data_through_date` is the newest verified trading date. Published rows are immutable. |
| `daily_closes` | `ticker_id bigint`, `trading_date date`, `closing_price numeric`, `valid_from_snapshot_id bigint` | Primary key `(ticker_id, trading_date)`. The last column records which snapshot first used this value. The date is the NSE trading date. Store a finite, positive close in INR. |
| `daily_close_versions` | `ticker_id bigint`, `trading_date date`, `closing_price numeric`, `valid_from_snapshot_id bigint`, `valid_until_snapshot_id bigint` | Primary key `(ticker_id, trading_date, valid_from_snapshot_id)`. Keep a superseded or aged-out INR close here when an active job needs it. The start ID is inclusive. The end ID is the first snapshot that stopped using the row. For a ticker and date, version ranges cannot overlap. |
| `forecast_snapshot_pins` | `job_id text`, `ticker_id bigint`, `snapshot_id bigint`, `expires_at timestamptz` | Primary key `job_id`. A *pin* records that a job still needs access to a version. Use the job's deadline for expiry. This is the retention record. Queue storage and job states belong to the job service design. |
| `stock_split_completions` | `ticker_id bigint`, `ex_date date`, `verified_snapshot_id bigint` | Primary key `(ticker_id, ex_date)`. Each row records which snapshot passed the split check. Confirmed split dates and ratios still come from the split CSV. |

```mermaid
erDiagram
    TICKERS ||--o{ PRICE_SNAPSHOTS : publishes
    TICKERS ||--o{ DAILY_CLOSES : owns
    TICKERS ||--o{ DAILY_CLOSE_VERSIONS : owns
    PRICE_SNAPSHOTS ||--o{ FORECAST_SNAPSHOT_PINS : protects
    PRICE_SNAPSHOTS ||--o{ STOCK_SPLIT_COMPLETIONS : verifies
```

## 4. Publish prices and trim history

1. The initial import loads up to the latest **129 verified closes per ticker**. Each later successful refresh keeps the newest 129 *saved trading closes*. Count rows per ticker and order them by trading date. A normal day adds one row and drops the 130th. A catch-up run can add several closes and drop several old rows.
2. Fetch and validate data before beginning the database transaction. For each ticker, briefly lock its registry row so two refreshes cannot publish over each other. Recheck the snapshot the refresh was based on before applying changes. Insert the snapshot, update current prices, preserve any old rows active jobs need, trim the live window, and update the current snapshot pointer in one transaction. When a split passes validation, record its completion in that same transaction.
3. A failed refresh leaves the previous history in place. A replay with the same checked data and split status needs no new snapshot. When one expected close is late, the API can use the prior history with a stale-data label if the method covers the requested dates. At two late closes or an effective split awaiting verification, new forecasts are unavailable. [Market-data freshness and split rules](market-data-and-calendar.md#3-price-history-and-stock-splits)

```mermaid
flowchart LR
    Source["Price source"] -->|"Completed closes"| Validate["Refresh validates prices and split adjustments"]
    Validate -->|"Failed validation or unchanged state"| Keep["Keep the current snapshot"]
    Validate -->|"Verified changes"| Publish["One PostgreSQL transaction per ticker"]
    Pins["Active forecast pins"] -->|"History still in use"| Publish
    Publish -->|"Latest 129 closes and new snapshot pointer"| Current["Current history"]
    Publish -->|"Changed or aged-out rows still needed"| Earlier["Earlier price rows"]
    Publish -->|"Verified split if applicable"| Split["Split completion record"]
```

## 5. Read a forecast's exact inputs

The analysis service checks the current snapshot's eligibility. At admission, the job service saves the snapshot pin and defers the Procrastinate task in one PostgreSQL transaction. The job becomes runnable after both writes commit. Retries use the job's existing pin. Admission, refresh, and cleanup take the same per-ticker lock when they check or change this protection, so cleanup cannot remove prices between validating the assigned snapshot and protecting it. Release the pin when the forecast and chart have captured the inputs they need and the job is finished, or let the pin expire at the job deadline. The worker must stop using the snapshot after expiry. [Forecast admission](forecast-job-service.md#3-forecast-admission)

The basic query for *current* prices shows what the primary key supports. Here ticker `7` stands for Infosys.

```sql
SELECT trading_date, closing_price
FROM daily_closes
WHERE ticker_id = 7
ORDER BY trading_date DESC
LIMIT 128;
```

For a queued forecast, check that the pin is active and read its snapshot's ticker and data-through date. In the same query, combine eligible current rows with eligible earlier rows. A row is eligible if its date is on or before the data-through date and the snapshot ID falls in the row's version range. A current row has no end ID. Select the newest 128 eligible closes and pass them to the method in oldest-to-newest order. Report unavailable if the worker cannot recover the required inputs.

```mermaid
sequenceDiagram
    participant A as Analysis service
    participant D as PostgreSQL
    participant J as Forecast job service
    participant W as Forecast worker
    A->>J: Submit forecast with selected dates and assigned snapshot ID
    J->>D: Validate the snapshot, save the pin, and enqueue in one transaction
    D-->>J: Commit both writes before the job becomes runnable
    J->>W: Claim the job with those inputs
    W->>D: Read closes visible to the pinned version
    D-->>W: Up to 128 dated closes
    W-->>J: Publish result with its snapshot ID or report unavailable
    J->>D: Release protection when work is complete
```

**Example.** Snapshot `42` ends on Monday and includes a ₹1,000 Infosys close. If Tuesday adds an ordinary close, snapshot `43` shares 127 of Monday's 128 forecast inputs. If Tuesday brings a verified 2-for-1 split, `43` uses Monday's adjusted ₹500 close. A queued job pinned to `42` still reads ₹1,000 for Monday from the earlier row. The split check controls when new forecasts can resume. A pre-split forecast must stay identified as pre-split.

## 6. Cleanup and verification

- Reclaim earlier price rows as pins finish or expire. Run cleanup with the refresh and allow cleanup to run again if a job finishes later. Keep snapshot metadata while a stored result, split completion, or price row references it. The retention period for completed forecasts and any requirement to replay them after their pins expire are open design decisions.
- Verify that the 130th current close ages out only after a verified newer close is saved. Cover a skipped refresh and a catch-up with several missed closes.
- Queue a job, publish a normal update, then publish a verified split. Check that it still sees the same 128 dates and values, that a new job uses the adjusted prices, and that cleanup reclaims old rows when they are no longer needed.
- Test a refresh that fails halfway through, two concurrent refresh attempts for the same ticker, a job admitted during cleanup, and expiry while a worker is waiting. Verify that clients see one complete published history at a time.
