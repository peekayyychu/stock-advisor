"""Import or refresh synthetic Infosys closes in PostgreSQL."""

import argparse
import csv
import json
import os
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import psycopg

from stock_advisor.market_data.calendar import CalendarCoverageError, TradingCalendar
from stock_advisor.market_data.catalog import Stock, StockCatalog
from stock_advisor.market_data.refresh import refresh_daily_closes
from stock_advisor.market_data.repository import (
    DailyClose,
    PriceRepository,
    SnapshotChangedError,
    migrate,
)


FIXTURE_DIR = Path(__file__).resolve().parents[1] / "stock_advisor" / "market_data" / "fixtures"
DEMO_TICKER = "INFY"
DEMO_SOURCE = "synthetic"


def _load_fixture_closes(filename: str) -> tuple[DailyClose, ...]:
    with (FIXTURE_DIR / filename).open(encoding="utf-8", newline="") as stream:
        return tuple(
            DailyClose(date.fromisoformat(row["date"]), Decimal(row["close_inr"]))
            for row in csv.DictReader(stream)
        )


def _fetch_fixture_closes(stock: Stock, dates: tuple[date, ...]) -> tuple[DailyClose, ...]:
    if stock.ticker != DEMO_TICKER:
        raise ValueError(f"No synthetic closes are available for {stock.ticker}")
    closes = _load_fixture_closes("synthetic_infy_closes.csv") + _load_fixture_closes(
        "synthetic_infy_refresh_closes.csv"
    )
    return tuple(close for close in closes if close.trading_date in dates)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dsn",
        default=os.environ.get("STOCK_ADVISOR_DATABASE_URL"),
        help="PostgreSQL connection info (defaults to STOCK_ADVISOR_DATABASE_URL)",
    )
    parser.add_argument("--ticker", default=DEMO_TICKER, help="NSE ticker of the synthetic history")
    parser.add_argument(
        "--refresh-at",
        type=datetime.fromisoformat,
        metavar="TIMESTAMP",
        help="Refresh an existing demo snapshot at an ISO timestamp with an explicit UTC offset",
    )
    args = parser.parse_args()
    if not args.dsn:
        parser.error("set STOCK_ADVISOR_DATABASE_URL or pass --dsn")

    catalog = StockCatalog.from_csv(FIXTURE_DIR / "stocks.csv")
    stock = catalog.lookup_stock(args.ticker)
    if stock is None or stock.ticker != DEMO_TICKER:
        parser.error(f"unsupported demo ticker: {args.ticker}")

    calendar = TradingCalendar.from_csv(FIXTURE_DIR / "synthetic_nse_calendar.csv")
    with psycopg.connect(args.dsn) as connection:
        migrate(connection)
        repository = PriceRepository(connection)
        snapshot = repository.read_snapshot(stock.ticker)
        if snapshot is not None and (
            snapshot.source != DEMO_SOURCE
            or snapshot.source_symbol != DEMO_TICKER
            or snapshot.adjustment_policy != DEMO_SOURCE
        ):
            parser.exit(1, "The existing snapshot does not belong to the synthetic demo.\n")

        if args.refresh_at is not None:
            try:
                result = refresh_daily_closes(
                    repository, stock, calendar, _fetch_fixture_closes, as_of=args.refresh_at
                )
            except (CalendarCoverageError, SnapshotChangedError, ValueError) as exc:
                parser.exit(1, f"Refresh failed: {exc}\n")
            payload = asdict(result.snapshot)
            payload["requested_dates"] = result.requested_dates
        else:
            if snapshot is None:
                repository.seed_initial_history(
                    stock,
                    calendar,
                    _load_fixture_closes("synthetic_infy_closes.csv"),
                    source=DEMO_SOURCE,
                    adjustment_policy=DEMO_SOURCE,
                )
                snapshot = repository.read_snapshot(stock.ticker)
                if snapshot is None:
                    raise RuntimeError("The published demo snapshot could not be read")
            payload = asdict(snapshot)
    print(json.dumps(payload, indent=2, default=str))


if __name__ == "__main__":
    main()
