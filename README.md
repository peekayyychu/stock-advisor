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

## Check the Today price

Use the Yahoo Finance dependencies and the development database initialized above. The command prints one INR price, its market status, and either the original NSE bar timestamp or the saved close's trading date. It includes a change only when a comparable previous close is available. A provider timeout or missing quote can fall back to the last verified close. [Today price design](docs/design/current-price.md)

```sh
python -m scripts.today_price --dsn 'postgresql:///stock_advisor_yahoo_dev' \
  --calendar /path/to/nse-calendar.csv --ticker INFY
```

For a network-free check, seed the synthetic market-data demo first, then use its calendar to read the February 1 close on the following Sunday. `--as-of` sets the time used to check session eligibility and bar timestamps. Historical checks use the currently stored snapshot and the bars Yahoo returns today. Pass `--split-ex-date YYYY-MM-DD` for each confirmed split date to consider when checking the change.

```sh
python -m scripts.today_price --dsn 'postgresql:///stock_advisor_dev' \
  --calendar stock_advisor/market_data/fixtures/synthetic_nse_calendar.csv \
  --as-of '2025-02-02T12:00:00+05:30'
```

## Run the private forecast service

The forecast service lives in this repository and runs as its own container. It takes a copied price window and target dates from the caller and uses the same last-close calculation as the backtest. It has one calculation slot and needs no database, Yahoo Finance credentials, or model weights. [Request and response contract](docs/design/forecast-worker.md#4-forecast-api-request-and-result)

```sh
docker compose up --build --wait forecast
docker compose ps forecast
```

Compose runs the service on an internal network with no published host port. Services on that network can call `http://forecast:8000/forecast`. Compose checks `GET /healthz` for readiness. [Docker Compose networking](https://docs.docker.com/compose/how-tos/networking/)

To run the API locally on loopback and exercise the contract tests with Python 3.12, install the service and test dependencies. In a separate terminal, run the tests against the in-process application.

```sh
python -m pip install -r requirements-forecast.txt 'httpx>=0.28,<1'
python -m uvicorn stock_advisor.forecast.api:app --host 127.0.0.1 --port 8000 --workers 1
```

```sh
python -m unittest discover -s tests -p test_forecast_api.py -v
```

## Run the synthetic analysis demo

Install the market-data and forecast dependencies, then start the forecast service on loopback.

```sh
python -m pip install -r requirements-market-data.txt -r requirements-forecast.txt
python -m uvicorn stock_advisor.forecast.api:app --host 127.0.0.1 --port 8000 --workers 1
```

In another terminal, run Earlier, Today, and Next together with labeled synthetic prices. The demo prints the compact facts for chat and the separate data for rendering charts. It uses in-memory price fixtures and the private HTTP forecast contract.

```sh
python -m scripts.analysis_demo
```

Add `--gap` to use a fixture with a missing trading close in the forecast window. The history and Today results are still available, and the forecast result explains why it could not run.

```sh
python -m scripts.analysis_demo --gap
```

## Run the synthetic AG-UI adapter

Docker Compose builds the browser demo and starts it with the adapter and private forecast service. The adapter reaches the forecast service through the internal Docker network.

```sh
docker compose --profile chat up --build --wait
```

Open [the local stock demo](http://127.0.0.1:8080/) and select **Run demo** to see Earlier, Today, and Next. The browser uses the AG-UI client from `web/`; the server streams the result from `POST /chat`.

On Windows with Docker Desktop, `docker.exe compose --profile chat up --build --wait` runs the same stack if the WSL CLI cannot reach the engine.

To run directly, use Python 3.12 and install the chat dependencies. Start the forecast service in one terminal and the adapter in another.

```sh
python -m pip install -r requirements-chat.txt
python -m uvicorn stock_advisor.forecast.api:app --host 127.0.0.1 --port 8000 --workers 1
```

```sh
python -m stock_advisor.chat.demo
```

Post an AG-UI turn to see the event stream. The demo uses a scripted model and labeled synthetic prices, so it needs no model provider credentials. The stream includes one `stock_widget` event for each complete chart, plus ordinary chat text for the price summary or an unavailable view.

```sh
curl --no-buffer http://127.0.0.1:8080/chat \
  -H 'Content-Type: application/json' \
  -d '{"threadId":"demo","runId":"demo-1","messages":[{"id":"q1","role":"user","content":"Show Earlier, Today, and Next for DEMO"}]}'
```

For a direct Python run, start the adapter with `--gap` to exercise a missing close. This run can return the useful price results without contacting the forecast service.
