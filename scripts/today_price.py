"""Read one NSE stock's Today price as JSON using Yahoo Finance and saved daily closes."""

import argparse
import json
import os
from collections.abc import Sequence
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal
from functools import partial
from math import isfinite
from pathlib import Path
from typing import Optional

import psycopg

from stock_advisor.market_data.calendar import TradingCalendar
from stock_advisor.market_data.catalog import StockCatalog
from stock_advisor.market_data.repository import PriceRepository, PriceSnapshot
from stock_advisor.market_data.today import get_today_price
from stock_advisor.market_data.yahoo import DEFAULT_YAHOO_QUOTE_TIMEOUT, fetch_yahoo_quotes


DEFAULT_CATALOG = (
    Path(__file__).resolve().parents[1] / "stock_advisor" / "market_data" / "fixtures" / "stocks.csv"
)


def _encode_json(value: object) -> str:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Unsupported Today JSON value: {type(value).__name__}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", default=os.environ.get("STOCK_ADVISOR_DATABASE_URL"))
    parser.add_argument("--calendar", required=True, type=Path, help="Verified NSE trading calendar CSV")
    parser.add_argument("--ticker", default="INFY", help="NSE ticker in the checked-in catalog")
    parser.add_argument("--as-of", type=datetime.fromisoformat, metavar="TIMESTAMP")
    parser.add_argument(
        "--split-ex-date", action="append", type=date.fromisoformat, default=[], metavar="YYYY-MM-DD",
        help="Confirmed split ex-date for this ticker. Repeat for additional dates.",
    )
    parser.add_argument(
        "--provider-timeout", default=DEFAULT_YAHOO_QUOTE_TIMEOUT, type=float, metavar="SECONDS",
        help="Yahoo Finance fetch timeout in seconds",
    )
    args = parser.parse_args()
    if not args.dsn:
        parser.error("set STOCK_ADVISOR_DATABASE_URL or pass --dsn")
    if not isfinite(args.provider_timeout) or args.provider_timeout <= 0:
        parser.error("--provider-timeout must be finite and positive")

    now = datetime.now(timezone.utc)
    as_of = args.as_of if args.as_of is not None else now
    if as_of.utcoffset() is None:
        parser.error("--as-of needs an explicit UTC offset")
    if as_of > now:
        parser.error("--as-of must not be in the future")

    try:
        catalog = StockCatalog.from_csv(DEFAULT_CATALOG)
        calendar = TradingCalendar.from_csv(args.calendar)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    def read_snapshot(
        ticker: str, *, effective_split_dates: Sequence[date]
    ) -> Optional[PriceSnapshot]:
        with psycopg.connect(args.dsn, autocommit=True) as connection:
            return PriceRepository(connection).read_snapshot(
                ticker, effective_split_dates=effective_split_dates
            )

    result = get_today_price(
        args.ticker, catalog=catalog, calendar=calendar, read_snapshot=read_snapshot,
        fetch_quotes=partial(fetch_yahoo_quotes, timeout=args.provider_timeout),
        as_of=as_of, split_ex_dates=args.split_ex_date,
    )

    print(json.dumps(asdict(result), indent=2, default=_encode_json))
    if result.error is not None:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
