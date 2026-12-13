"""Run the Earlier, Today and Next analysis tools with synthetic market data."""

import argparse
import json
from collections.abc import Sequence
from dataclasses import asdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from stock_advisor.analysis import AnalysisService, ForecastHttpClient
from stock_advisor.market_data.calendar import NSE_TIMEZONE, TradingCalendar, TradingSession
from stock_advisor.market_data.catalog import Stock, StockCatalog
from stock_advisor.market_data.repository import DailyClose, PriceSnapshot
from stock_advisor.market_data.today import QuoteBatch, QuoteObservation


_TICKER = "DEMO"
_SOURCE = "synthetic:analysis_demo"
_PRICE_BASIS = "synthetic_split_adjusted"
DEMO_AS_OF = datetime(2025, 7, 10, 10, 5, tzinfo=NSE_TIMEZONE)


def _moment(day: date, hour: int, minute: int) -> datetime:
    return datetime.combine(day, time(hour, minute), NSE_TIMEZONE)


def _fixtures(*, with_gap: bool) -> tuple[Stock, TradingCalendar, PriceSnapshot]:
    start = DEMO_AS_OF.date() - timedelta(days=200)
    days = [start + timedelta(days=offset) for offset in range(222)]
    calendar = TradingCalendar({
        day: TradingSession(day, _moment(day, 9, 15), _moment(day, 15, 30))
        if day.weekday() < 5 else None
        for day in days
    })
    dates = [day for day in days if day < DEMO_AS_OF.date() and day.weekday() < 5][-129:]
    closes = tuple(
        DailyClose(day, Decimal("100") + Decimal(index % 13) / 2 + Decimal(index) / 10)
        for index, day in enumerate(dates)
        if not with_gap or index != len(dates) - 5
    )
    stock = Stock(_TICKER, "Synthetic demonstration stock", _TICKER, ())
    snapshot = PriceSnapshot(
        snapshot_id=1, ticker=stock.ticker, data_through_date=dates[-1],
        published_at=_moment(dates[-1], 16, 30), source=_SOURCE, source_symbol=stock.provider_symbol,
        adjustment_policy=_PRICE_BASIS, closes=closes, splits_verified=True,
    )
    return stock, calendar, snapshot


def _json_default(value: object) -> str:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Unsupported analysis JSON value: {type(value).__name__}")


def build_demo_service(forecast_url: str, *, with_gap: bool = False) -> AnalysisService:
    stock, calendar, snapshot = _fixtures(with_gap=with_gap)

    def read_snapshot(ticker: str, *, effective_split_dates: Sequence[date]) -> PriceSnapshot | None:
        return snapshot if ticker == snapshot.ticker else None

    def fetch_quotes(
        _stock: Stock, _sessions: tuple[TradingSession, ...], _as_of: datetime,
    ) -> QuoteBatch:
        quote = QuoteObservation(_moment(DEMO_AS_OF.date(), 10, 0), Decimal("119.25"))
        return QuoteBatch((quote,), _SOURCE, _PRICE_BASIS)

    return AnalysisService(
        catalog=StockCatalog({stock.ticker: stock}), calendar=calendar, read_snapshot=read_snapshot,
        fetch_quotes=fetch_quotes, forecast=ForecastHttpClient(forecast_url),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--forecast-url", default="http://127.0.0.1:8000/forecast")
    parser.add_argument("--gap", action="store_true", help="Leave one completed trading date missing")
    args = parser.parse_args()
    service = build_demo_service(args.forecast_url, with_gap=args.gap)
    history = service.get_price_history(
        _TICKER, start=DEMO_AS_OF.date() - timedelta(days=14), end=DEMO_AS_OF.date(),
        as_of=DEMO_AS_OF, include_today=True,
    )
    assert history.today is not None
    forecast = service.get_forecast(
        _TICKER, as_of=DEMO_AS_OF, deadline_at=datetime.now(timezone.utc) + timedelta(seconds=5),
    )
    output = {
        "data": "synthetic", "as_of": DEMO_AS_OF, "earlier": asdict(history.earlier),
        "today": asdict(history.today), "next": asdict(forecast),
    }
    print(json.dumps(output, default=_json_default, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
