# Stock Advisor

Stock Advisor is an open-source chat app we’re building for people researching Indian stocks. The planned invite-only beta will cover selected NSE-listed stocks, with prices and forecasts in Indian rupees. Users will be able to explore charts of past daily closes, see the latest available price and when it was updated, and view forecast ranges for up to five trading sessions.

This is also a learning project about designing, deploying, and operating a service on existing hardware with no additional spend.

See the [execution plan](docs/execution-plan.md) for the current phase and what comes next.

## Launch the full local app

Build and serve the vendored AG-UI Dojo app on the host. Docker Compose runs PostgreSQL, the database initialization job, the Python chat API, and the forecast API. Dojo connects to the chat API through `127.0.0.1:8080`.

The [Dojo deployment record](docs/dojo-deployment-status.md) tracks the build and verification milestones.

Use Node.js 22.12 or later, Git, `tar`, and Docker with the Compose plugin. Run the commands from the repository root.

### Build Dojo

```sh
node scripts/dojo.mjs build --production
```

The build stages the vendored source and writes the Next.js output under `.dojo/`. The first build downloads the pinned pnpm release and workspace dependencies and can take several minutes. After changing the fork, the Stock Advisor integration, or the shared chart renderer, stop Dojo before rebuilding.

### Start the backend and Dojo

On Windows, start Docker Desktop and wait for `docker version` to show a `Server` section. The Dojo start command serves the existing Next.js build.

```sh
docker compose --profile chat up --build --wait
node scripts/dojo.mjs start
```

Keep the Dojo terminal open and send `Show Earlier, Today and Next for DEMO` in the Pydantic AI agentic chat. The scripted demo shows the synthetic Today price and the Earlier and Next charts without model provider credentials. [Open Stock Advisor in Dojo](http://127.0.0.1:3000/pydantic-ai/feature/agentic_chat)

If an earlier Dojo container still occupies port 8080, find it with `docker ps --filter label=com.docker.compose.service=dojo` and stop the container for this checkout with `docker stop <container-name>`. Then rerun the backend command.

### Check or stop the services

Use another terminal to check container state and logs.

```sh
docker compose --profile chat ps -a
docker compose --profile chat logs -f db db-init chat forecast
```

Press Ctrl+C in the Dojo terminal to stop the frontend. The following command stops the backend containers and keeps the database volume.

```sh
docker compose --profile chat down
```

### Run the Vite frontend

The standalone Vite frontend is also available. Its launcher builds `web/dist/`, starts the same Compose backend, and serves the frontend on port 5173.

```sh
node scripts/start-local.mjs
```

For hot reload with the backend already running, use `npm.cmd --prefix web run dev` in PowerShell or `npm --prefix web run dev` on macOS or Linux.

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

## Run the local PostgreSQL database

The chat Compose profile starts PostgreSQL 17 on the internal network and stores its data in the `stock_advisor_db` named volume. After PostgreSQL accepts TCP connections, `db-init` applies the market-data migration and seeds the synthetic `DEMO` closes. Chat starts after that job succeeds. Repeating initialization preserves the existing publication. Set `STOCK_ADVISOR_DEV_DB_PASSWORD` before first startup to choose a password for a new local volume. An existing volume keeps the password set in PostgreSQL.

Run the database initialization job by itself to create the schema and seed the synthetic `DEMO` prices. The job can be repeated safely. The second command checks how many daily closes are stored for each ticker.

```sh
docker compose --profile db run --build --rm db-init
docker compose --profile db exec db psql -U stock_advisor -d stock_advisor -c "SELECT symbol, count(*) FROM tickers JOIN daily_closes USING (ticker_id) GROUP BY symbol"
```

A fresh database returns 129 closes for `DEMO`. The `db-init` job runs `python -m scripts.analysis_demo --init-db` with `STOCK_ADVISOR_DATABASE_URL`. You can use the same command with an empty database you provisioned outside Compose. [Market-data migration](stock_advisor/market_data/migrations/001_market_data.sql)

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

To inspect the backend event stream directly against the running Compose stack, send the request below to port 8080. For a standalone Python run, use Python 3.12 and install the chat dependencies. Start the forecast service in one terminal and the adapter in another.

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

The direct Python run uses in-memory closes when `STOCK_ADVISOR_DATABASE_URL` is unset. In this mode, start the adapter with `--gap` to exercise a missing close. To use PostgreSQL from a direct run, initialize the demo database first and then pass `--dsn` or set `STOCK_ADVISOR_DATABASE_URL`.

For free-text testing against a configured model, install the matching Pydantic AI provider extra and set its credentials in the adapter process environment. Start the direct Python runner with `--model "provider:model"`, replacing the placeholder with its Pydantic AI identifier. `STOCK_ADVISOR_CHAT_MODEL` provides the same setting, and the CLI flag takes precedence. This still uses the fixed demo clock and synthetic `DEMO` prices.

Dojo can use this standalone Python adapter at the same loopback address. Follow [Build Dojo](#build-dojo) and run `node scripts/dojo.mjs start` after the adapter starts. For the Vite frontend, run `npm ci` and `npm run dev` from `web/`, then open the local URL Vite prints. In PowerShell, use `npm.cmd` for those two commands.
