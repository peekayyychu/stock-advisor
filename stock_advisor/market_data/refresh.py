"""Fill due gaps and append completed trading closes for one stock."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .calendar import NSE_TIMEZONE, TradingCalendar
from .catalog import Stock
from .repository import DailyClose, PriceRepository, PriceSnapshot, validate_closing_price


DEFAULT_PUBLICATION_GRACE = timedelta(hours=1)


class InvalidRefreshDataError(ValueError):
    """The source did not supply one valid close for each requested date."""


@dataclass(frozen=True)
class RefreshResult:
    snapshot: PriceSnapshot
    requested_dates: tuple[date, ...]


def refresh_daily_closes(
    repository: PriceRepository,
    stock: Stock,
    calendar: TradingCalendar,
    fetch_closes: Callable[[Stock, tuple[date, ...]], Iterable[DailyClose]],
    *,
    as_of: datetime,
    publication_grace: timedelta = DEFAULT_PUBLICATION_GRACE,
) -> RefreshResult:
    """Fetch due dates on the saved snapshot's price scale and publish a complete batch."""
    if as_of.utcoffset() is None:
        raise ValueError("Refresh requires a timezone-aware as_of timestamp")
    if publication_grace < timedelta(0):
        raise ValueError("Publication grace cannot be negative")

    local_date = as_of.astimezone(NSE_TIMEZONE).date()
    calendar.session_on(local_date)
    snapshot = repository.read_snapshot(stock.ticker)
    if snapshot is None:
        raise ValueError(f"Import initial price history for {stock.ticker} before refreshing")
    if local_date < snapshot.data_through_date:
        raise ValueError("Refresh date precedes the current snapshot's data-through date")

    saved_dates = {close.trading_date for close in snapshot.closes}
    sessions = calendar.sessions_between(min(saved_dates), local_date)
    requested_dates = tuple(
        session.trading_date
        for session in sessions
        if session.trading_date not in saved_dates
        and session.close_at + publication_grace <= as_of
    )
    if not requested_dates:
        return RefreshResult(snapshot, requested_dates)

    closes = _validate_batch(requested_dates, fetch_closes(stock, requested_dates))
    return RefreshResult(repository.publish_refresh(snapshot, closes), requested_dates)


def _validate_batch(
    requested_dates: tuple[date, ...], closes: Iterable[DailyClose]
) -> tuple[DailyClose, ...]:
    remaining = set(requested_dates)
    received: list[DailyClose] = []
    for close in closes:
        if close.trading_date not in remaining:
            raise InvalidRefreshDataError(f"Unexpected or duplicate close for {close.trading_date}")
        try:
            validate_closing_price(close)
        except ValueError as exc:
            raise InvalidRefreshDataError(str(exc)) from exc
        remaining.remove(close.trading_date)
        received.append(close)
    if remaining:
        missing = ", ".join(str(trading_date) for trading_date in sorted(remaining))
        raise InvalidRefreshDataError(f"Missing closes for {missing}")
    return tuple(received)
