"""Load one synthetic stock history and print the saved PostgreSQL snapshot."""

import argparse
import csv
import json
import os
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from pathlib import Path

import psycopg

from stock_advisor.market_data.calendar import TradingCalendar
from stock_advisor.market_data.catalog import StockCatalog
from stock_advisor.market_data.repository import DailyClose, PriceRepository, migrate


FIXTURE_DIR = Path(__file__).resolve().parents[1] / "stock_advisor" / "market_data" / "fixtures"
DEMO_TICKER = "INFY"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dsn",
        default=os.environ.get("STOCK_ADVISOR_DATABASE_URL"),
        help="PostgreSQL connection info (defaults to STOCK_ADVISOR_DATABASE_URL)",
    )
    parser.add_argument("--ticker", default=DEMO_TICKER, help="NSE ticker of the synthetic history")
    args = parser.parse_args()
    if not args.dsn:
        parser.error("set STOCK_ADVISOR_DATABASE_URL or pass --dsn")

    catalog = StockCatalog.from_csv(FIXTURE_DIR / "stocks.csv")
    stock = catalog.lookup_stock(args.ticker)
    if stock is None or stock.ticker != DEMO_TICKER:
        parser.error(f"unsupported demo ticker: {args.ticker}")

    calendar = TradingCalendar.from_csv(FIXTURE_DIR / "synthetic_nse_calendar.csv")
    with (FIXTURE_DIR / "synthetic_infy_closes.csv").open(encoding="utf-8", newline="") as stream:
        closes = tuple(
            DailyClose(date.fromisoformat(row["date"]), Decimal(row["close_inr"]))
            for row in csv.DictReader(stream)
        )

    with psycopg.connect(args.dsn) as connection:
        migrate(connection)
        repository = PriceRepository(connection)
        repository.seed_initial_history(
            stock, calendar, closes, source="synthetic", adjustment_policy="synthetic"
        )
        snapshot = repository.read_snapshot(stock.ticker)
        if snapshot is None:
            raise RuntimeError("The published demo snapshot could not be read")
    print(json.dumps(asdict(snapshot), indent=2, default=str))


if __name__ == "__main__":
    main()
