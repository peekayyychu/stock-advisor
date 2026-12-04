"""Import or refresh Yahoo Finance daily closes for private development."""

import argparse
import json
import os
from dataclasses import asdict
from datetime import date, datetime, timezone
from functools import partial
from pathlib import Path

import psycopg

from stock_advisor.market_data.calendar import CalendarCoverageError, NSE_TIMEZONE, TradingCalendar
from stock_advisor.market_data.catalog import Stock, StockCatalog
from stock_advisor.market_data.refresh import DEFAULT_PUBLICATION_GRACE, RefreshResult, refresh_daily_closes
from stock_advisor.market_data.repository import (
    RETAINED_CLOSE_COUNT,
    DailyClose,
    PriceRepository,
    SnapshotChangedError,
    migrate,
)
from stock_advisor.market_data.yahoo import (
    YAHOO_ADJUSTMENT_POLICY,
    YAHOO_SOURCE,
    YahooDataError,
    fetch_yahoo_closes,
)


DEFAULT_CATALOG = (
    Path(__file__).resolve().parents[1] / "stock_advisor" / "market_data" / "fixtures" / "stocks.csv"
)


def _import_or_refresh(
    repository: PriceRepository, stock: Stock, calendar: TradingCalendar, as_of: datetime
) -> RefreshResult:
    current = repository.read_snapshot(stock.ticker)
    if current is None:
        today = as_of.astimezone(NSE_TIMEZONE).date()
        sessions = calendar.sessions_between(calendar.coverage_start, today)
        dates = tuple(
            session.trading_date
            for session in sessions
            if session.close_at + DEFAULT_PUBLICATION_GRACE <= as_of
        )[-RETAINED_CLOSE_COUNT:]
        if not dates:
            raise ValueError("The calendar has no daily closes due at the requested time")
        closes = fetch_yahoo_closes(stock, dates)
        snapshot = repository.seed_initial_history(
            stock,
            calendar,
            closes,
            source=YAHOO_SOURCE,
            source_symbol=stock.provider_symbol,
            adjustment_policy=YAHOO_ADJUSTMENT_POLICY,
        )
        return RefreshResult(snapshot, dates)

    if (current.source, current.source_symbol, current.adjustment_policy) != (
        YAHOO_SOURCE, stock.provider_symbol, YAHOO_ADJUSTMENT_POLICY,
    ):
        raise ValueError(f"Use a separate development database for Yahoo Finance prices for {stock.ticker}")
    fetch_closes = partial(_fetch_checked_closes, anchor=current.closes[-1])
    return refresh_daily_closes(repository, stock, calendar, fetch_closes, as_of=as_of)


def _fetch_checked_closes(
    stock: Stock, dates: tuple[date, ...], *, anchor: DailyClose
) -> tuple[DailyClose, ...]:
    """Recheck the last saved close within the same provider request as the new dates."""
    closes = fetch_yahoo_closes(stock, (*dates, anchor.trading_date))
    for close in closes:
        if close.trading_date == anchor.trading_date and close != anchor:
            raise YahooDataError(f"Yahoo Finance revised the saved close for {anchor.trading_date}")
    return tuple(close for close in closes if close.trading_date != anchor.trading_date)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", default=os.environ.get("STOCK_ADVISOR_DATABASE_URL"))
    parser.add_argument("--calendar", type=Path, required=True, help="Verified NSE trading calendar CSV")
    parser.add_argument("--ticker", default="INFY", help="NSE ticker in the checked-in catalog")
    parser.add_argument("--as-of", type=datetime.fromisoformat, metavar="TIMESTAMP")
    args = parser.parse_args()
    if not args.dsn:
        parser.error("set STOCK_ADVISOR_DATABASE_URL or pass --dsn")

    as_of = args.as_of if args.as_of is not None else datetime.now(timezone.utc)
    if as_of.utcoffset() is None:
        parser.error("--as-of needs an explicit UTC offset")
    if as_of > datetime.now(timezone.utc):
        parser.error("--as-of must not be in the future")

    catalog = StockCatalog.from_csv(DEFAULT_CATALOG)
    stock = catalog.lookup_stock(args.ticker)
    if stock is None:
        parser.error(f"unsupported ticker: {args.ticker}")

    try:
        calendar = TradingCalendar.from_csv(args.calendar)
        calendar.session_on(as_of.astimezone(NSE_TIMEZONE).date())
        with psycopg.connect(args.dsn) as connection:
            migrate(connection)
            result = _import_or_refresh(PriceRepository(connection), stock, calendar, as_of)
    except (CalendarCoverageError, OSError, SnapshotChangedError, ValueError, YahooDataError) as exc:
        parser.exit(1, f"Yahoo daily-close update failed: {exc}\n")

    payload = {**asdict(result.snapshot), "requested_dates": result.requested_dates, "error": None}
    print(json.dumps(payload, indent=2, default=str))


if __name__ == "__main__":
    main()
