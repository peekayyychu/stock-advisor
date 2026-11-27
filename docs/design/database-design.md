# Database Design and Table Schemas

## 1. What the database needs to do

Keep a small, checked history of completed daily closes in INR for each supported NSE stock. The analysis service must read the current publication and its price window together. It keeps a copy for the request, selects 128 consecutive closes for the forecast, and uses the same copy for the chart. A refresh can publish while the forecast is running.

## 2. Storage decision

Use one shared PostgreSQL table for current daily prices. Each row holds one ticker's close on one trading date. The pair `(ticker_id, trading_date)` is the primary key, which uniquely identifies that row. PostgreSQL indexes the pair so the analysis service can fetch recent closes for a ticker in one query. Fifty stocks need at most 6,450 current close rows at 129 each.

A snapshot ID identifies the publication that supplied a ticker's data. Each publication records its source, latest verified trading date, and adjustment policy. Unchanged current price rows can stay in place when a refresh publishes a new snapshot. In-flight forecasts carry the snapshot ID and hold their inputs in memory for the lifetime of the request.

## 3. Proposed table schemas

These names and types are a starting point for implementation. A foreign key links a row to a row in another table. Make `(ticker_id, snapshot_id)` unique in `price_snapshots` so a foreign key can check that a snapshot belongs to the ticker in the referencing row.

| Table | Purpose and columns | Keys and rules |
|---|---|---|
| `tickers` | `ticker_id bigint`, `symbol text`, `current_snapshot_id bigint` | Primary key `ticker_id`. Give each supported stock a stable ID. Reference `price_snapshots` by ticker and snapshot ID. The current snapshot is empty until the first successful import. |
| `price_snapshots` | `snapshot_id bigint`, `ticker_id bigint`, `data_through_date date`, `published_at timestamptz`, `source text`, `source_symbol text`, `adjustment_policy text` | Primary key `snapshot_id`, generated in increasing order for each ticker's publications. Reference `tickers`. `data_through_date` is the newest verified trading date. Published rows are immutable. |
| `daily_closes` | `ticker_id bigint`, `trading_date date`, `closing_price numeric` | Primary key `(ticker_id, trading_date)`. Reference `tickers`. The date is the NSE trading date. Store a finite, positive close in INR. |
| `stock_split_completions` | `ticker_id bigint`, `ex_date date`, `verified_snapshot_id bigint` | Primary key `(ticker_id, ex_date)`. Reference `price_snapshots` by ticker and snapshot ID. Each row records which publication passed the split check. Confirmed split dates and ratios still come from the split CSV. |

```mermaid
erDiagram
    TICKERS ||--o{ PRICE_SNAPSHOTS : publishes
    TICKERS ||--o{ DAILY_CLOSES : owns
    PRICE_SNAPSHOTS ||--o{ STOCK_SPLIT_COMPLETIONS : verifies
```

## 4. Publish prices and trim history

1. The initial import loads up to the latest **129 verified closes per ticker**. Each later successful refresh keeps the newest 129 *saved trading closes*. Count rows per ticker and order them by trading date. A normal day adds one row and drops the 130th. A catch-up run can add several closes and drop several old rows.
2. Fetch and validate data before beginning the database transaction. For each ticker, briefly lock its registry row to serialize concurrent publications. Recheck the snapshot the refresh was based on before applying changes. Insert the snapshot, update current prices, trim the live window, and update the current snapshot pointer in one transaction. When a split passes validation, record its completion in that same transaction.
3. A failed refresh leaves the previous history in place. A replay with the same checked data and split status needs no new snapshot. When one expected close is late, the API can use the prior history with a stale-data label if the method covers the requested dates. At two late closes or an effective split awaiting verification, new forecasts are unavailable. [Market-data freshness and split rules](market-data-and-calendar.md#3-price-history-and-stock-splits)

```mermaid
flowchart LR
    Source["Price source"] -->|"Completed closes"| Validate["Refresh validates prices and split adjustments"]
    Validate -->|"Failed validation or unchanged state"| Keep["Keep the current snapshot"]
    Validate -->|"Verified changes"| Publish["One PostgreSQL transaction per ticker"]
    Publish -->|"Latest 129 closes and new snapshot pointer"| Current["Current history"]
    Publish -->|"Verified split if applicable"| Split["Split completion record"]
```

## 5. Read a forecast's exact inputs

The analysis service reads the current snapshot ID, its metadata, and up to 129 closes in one SQL statement. Include the split completion check in that statement when eligibility depends on an effective split. Under PostgreSQL's default Read Committed isolation, the statement sees one committed database view even if a refresh commits while it runs. [PostgreSQL Read Committed isolation](https://www.postgresql.org/docs/current/transaction-iso.html#XACT-READ-COMMITTED)

For example, the query below takes a ticker ID as `$1` and a list of effective split dates from the local notices as `$2`. Pass an empty date array when the stock has no applicable split.

```sql
SELECT snapshot.snapshot_id, snapshot.data_through_date, snapshot.published_at,
       snapshot.source, snapshot.source_symbol, snapshot.adjustment_policy,
       closes.trading_date, closes.closing_price,
       NOT EXISTS (
           SELECT 1
           FROM unnest($2::date[]) AS required_split(ex_date)
           WHERE NOT EXISTS (
               SELECT 1
               FROM stock_split_completions AS completed
               WHERE completed.ticker_id = ticker.ticker_id
                 AND completed.ex_date = required_split.ex_date
           )
       ) AS splits_verified
FROM tickers AS ticker
JOIN price_snapshots AS snapshot
  ON snapshot.ticker_id = ticker.ticker_id
 AND snapshot.snapshot_id = ticker.current_snapshot_id
CROSS JOIN LATERAL (
    SELECT trading_date, closing_price
    FROM daily_closes
    WHERE ticker_id = ticker.ticker_id
      AND trading_date <= snapshot.data_through_date
    ORDER BY trading_date DESC
    LIMIT 129
) AS closes
WHERE ticker.ticker_id = $1
ORDER BY closes.trading_date;
```

Finish the database read before calling the forecast service. In memory, check the copied window for freshness, pending splits, and 128 consecutive closes ending at the data-through date. Select the dates and count their trading steps with the NSE calendar. Send the oldest-to-newest forecast inputs, selected dates and steps, and snapshot ID to the private forecast API. Use the retained copy to build the chart. If the window fails a forecast check, report why and return any independently available views. [Forecast date selection](market-data-and-calendar.md#forecast-date-selection) · [Forecast-only flow](component-interactions.md#forecast-only-flow)

```mermaid
sequenceDiagram
    participant A as Analysis service
    participant D as PostgreSQL
    participant F as Private forecast API
    A->>D: Read current snapshot and price window in one statement
    D-->>A: Snapshot ID, metadata, split status, and up to 129 dated closes
    A->>A: Keep a copy for the chart and select consecutive closes and target steps
    alt Forecast inputs are usable
        A->>F: Send snapshot ID, 128 dated closes, and selected dates and steps
        F-->>A: Return bands and source snapshot ID or a typed failure
        A->>A: Pair a successful result with the retained closes
    else Forecast inputs are unusable
        A->>A: Return the forecast reason and any available views
    end
```

**Example.** The API reads snapshot `42`, which includes a ₹1,000 Monday close. If a verified 2-for-1 split refresh publishes `43` during the forecast call, the current table now has Monday at ₹500. The in-flight calculation and its chart keep the ₹1,000 value from the copied `42` window. The split policy controls forecast eligibility, and any pre-split result that is shown keeps its original scale and data-through date.

## 6. Cleanup and verification

- Keep metadata referenced by the current snapshot pointer or a split completion. Cleanup can remove metadata after those references are gone. Keep longer history for offline evaluation in its existing separate datasets.
- Verify that the 130th close ages out only when publication commits. Cover a skipped refresh and a catch-up with several missed closes.
- Use two PostgreSQL connections to test a normal refresh and a verified split. Hold the refresh transaction open mid-write, then read the window from the second connection. Before commit it sees the previous metadata and closes. After commit a fresh read sees the new metadata and closes, together with the split completion if applicable.
- Hold a forecast call open, publish a refresh, and trim the old rows. Verify that the forecast uses its copied inputs and the chart still uses the same values. A fresh request uses the newly published window.
- Force a rollback halfway through a split refresh. Verify that the current pointer, prices, and split completion stay consistent. Race two refreshes for the same ticker and verify that the second refresh rechecks its starting snapshot after taking the ticker lock.
