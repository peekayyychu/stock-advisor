# Stock Advisor

Stock Advisor is an open-source chat app we’re building for people researching Indian stocks. The planned invite-only beta will cover selected NSE-listed stocks, with prices and forecasts in Indian rupees. Users will be able to explore charts of past daily closes, see the latest available price and when it was updated, and view forecast ranges for up to five trading sessions.

This is also a learning project about designing, deploying, and operating a service on existing hardware with no additional spend.

See the [execution plan](docs/execution-plan.md) for the current phase and what comes next.

## Run the market-data demo

Use Python 3.9 or later and an empty local PostgreSQL development database. The demo applies the migrations, imports a labeled synthetic price history for Infosys (`INFY`), and prints the snapshot and dated closes as JSON. It uses a fixed sample calendar with a holiday and a special session and runs without network access to a price provider.

```sh
python -m pip install -r requirements-market-data.txt
python -m scripts.market_data_demo --dsn 'postgresql:///stock_advisor_dev'
```

Run the manual refresh against the same database at the fixture's next publication time. It adds the synthetic February 3 close at 16:30 NSE time. A repeat at the same timestamp keeps the snapshot ID and reports an empty `requested_dates` list.

```sh
python -m scripts.market_data_demo --dsn 'postgresql:///stock_advisor_dev' \
  --refresh-at '2025-02-03T16:30:00+05:30'
```

The demo also accepts the DSN through `STOCK_ADVISOR_DATABASE_URL`. To run both the calendar and database checks, set `STOCK_ADVISOR_TEST_DATABASE_URL` to a test database where the connection role can create schemas, then run `python -m unittest discover -s tests -v`.
