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

## Import and refresh Yahoo Finance closes

For private development, use a separate local PostgreSQL database and a verified NSE calendar CSV. The calendar uses `date,open_local,close_local` columns and covers every date in the requested range. Leave both time fields empty on closed dates. The calendar must cover the run date and, on refresh, the oldest saved close. [NSE market hours and holidays](https://betanseapi.nseindia.com/resources/exchange-communication-holidays)

```sh
python -m pip install -r requirements-yahoo-market-data.txt
python -m scripts.yahoo_market_data --dsn 'postgresql:///stock_advisor_yahoo_dev' \
  --calendar /path/to/nse-calendar.csv
```

The first run imports up to 129 due closes for `INFY`. Later runs fetch newly due closes and gaps in the saved history. The command uses the current time by default. Pass `--as-of` with an explicit UTC offset to replay a past run date. It uses Yahoo's `Close` field with automatic dividend adjustment disabled and records the provider and price basis on the snapshot. An incomplete batch, a reported split in the fetch range, or a change to the last saved close leaves the existing publication in place. [Yahoo history options](https://ranaroussi.github.io/yfinance/reference/yfinance.price_history.html) · [Split verification design](docs/design/market-data-and-calendar.md#stock-splits)
