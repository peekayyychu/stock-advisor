"""Select the latest available NSE price from a quote and a saved snapshot."""

import logging
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Optional, Protocol

from psycopg import Error as DatabaseError

from .calendar import CalendarCoverageError, NSE_TIMEZONE, TradingCalendar, TradingSession
from .catalog import Stock, StockCatalog
from .repository import PriceSnapshot


_LOGGER = logging.getLogger(__name__)


class MarketStatus(str, Enum):
    OPEN = "market_open"
    CLOSED = "market_closed"
    CLOSED_TODAY = "market_closed_today"


class TodayError(Enum):
    UNSUPPORTED_TICKER = ("ticker_unsupported", "That NSE ticker is unsupported.")
    CALENDAR_UNAVAILABLE = (
        "calendar_unavailable", "The NSE trading calendar is unavailable for this date.",
    )
    HISTORY_UNAVAILABLE = (
        "price_history_unavailable", "The saved price history could not be read.",
    )
    PRICE_UNAVAILABLE = (
        "price_unavailable", "No usable quote or verified closing price is available.",
    )


class QuoteUnavailableError(RuntimeError):
    """A provider could not supply intraday observations."""


@dataclass(frozen=True)
class QuoteObservation:
    observed_at: datetime
    price: Decimal


@dataclass(frozen=True)
class QuoteBatch:
    observations: tuple[QuoteObservation, ...]
    source: str
    adjustment_policy: str
    split_dates: tuple[date, ...] = ()


@dataclass(frozen=True)
class PriceChange:
    baseline_date: date
    amount: Decimal
    percent: Decimal


@dataclass(frozen=True)
class ErrorDetail:
    code: str
    message: str


@dataclass(frozen=True)
class TodayResult:
    ticker: str
    market_status: Optional[MarketStatus] = None
    currency: str = "INR"
    price: Optional[Decimal] = None
    price_label: str = "Price unavailable"
    source: Optional[str] = None
    observed_at: Optional[datetime] = None
    trading_date: Optional[date] = None
    change: Optional[PriceChange] = None
    error: Optional[ErrorDetail] = None
    session_close_at: Optional[datetime] = None
    fallback_reason: Optional[str] = None

    @classmethod
    def unavailable(
        cls, ticker: str, reason: TodayError, market_status: Optional[MarketStatus] = None
    ) -> "TodayResult":
        return cls(ticker=ticker, market_status=market_status, error=ErrorDetail(*reason.value))


class SnapshotReader(Protocol):
    def __call__(
        self, ticker: str, *, effective_split_dates: Sequence[date]
    ) -> Optional[PriceSnapshot]: ...


def get_today_price(
    ticker: str,
    *,
    catalog: StockCatalog,
    calendar: TradingCalendar,
    read_snapshot: SnapshotReader,
    fetch_quotes: Callable[[Stock, tuple[TradingSession, ...], datetime], QuoteBatch],
    as_of: datetime,
    split_ex_dates: Sequence[date] = (),
) -> TodayResult:
    """Read a saved close or a quote for the current exchange date."""
    if as_of.utcoffset() is None:
        raise ValueError("Today requires a timezone-aware as_of timestamp")

    stock = catalog.lookup_stock(ticker)
    if stock is None:
        return TodayResult.unavailable(ticker.strip().upper(), TodayError.UNSUPPORTED_TICKER)

    as_of = as_of.astimezone(NSE_TIMEZONE)
    today = as_of.date()
    try:
        session = calendar.session_on(today)
    except CalendarCoverageError:
        return TodayResult.unavailable(stock.ticker, TodayError.CALENDAR_UNAVAILABLE)

    if session is None:
        market_status = MarketStatus.CLOSED_TODAY
    elif session.is_open_at(as_of):
        market_status = MarketStatus.OPEN
    else:
        market_status = MarketStatus.CLOSED

    effective_split_dates = tuple(sorted({
        ex_date for ex_date in split_ex_dates
        if ex_date < today or (ex_date == today and session is not None and session.open_at <= as_of)
    }))
    history_error = None
    try:
        snapshot = read_snapshot(stock.ticker, effective_split_dates=effective_split_dates)
    except DatabaseError:
        _LOGGER.debug("Could not read the saved price snapshot for %s", stock.ticker, exc_info=True)
        snapshot = None
        history_error = TodayError.HISTORY_UNAVAILABLE

    sessions = calendar.sessions_between(calendar.coverage_start, today)
    completed_dates = {item.trading_date for item in sessions if item.close_at <= as_of}
    saved = {} if snapshot is None else {
        close.trading_date: close.closing_price for close in snapshot.closes
        if close.trading_date in completed_dates or close.trading_date < calendar.coverage_start
    }
    saved_date = max(saved, default=None)
    batch = None
    quote = None
    if session is not None and session.open_at <= as_of and saved_date != today:
        try:
            batch = fetch_quotes(stock, (session,), as_of)
        except QuoteUnavailableError:
            _LOGGER.debug("Could not read an intraday quote for %s", stock.ticker, exc_info=True)
        else:
            quote = _select_quote(batch, session, as_of)

    if batch is not None and quote is not None:
        observed_date = quote.observed_at.date()
        change = None
        if snapshot is not None and snapshot.splits_verified and (
            snapshot.source, snapshot.adjustment_policy, snapshot.source_symbol
        ) == (batch.source, batch.adjustment_policy, stock.provider_symbol):
            unchecked_splits = set(batch.split_dates).difference(effective_split_dates)
            change = _calculate_change(quote.price, observed_date, sessions, saved, unchecked_splits)
        return TodayResult(
            ticker=stock.ticker, market_status=market_status, price=quote.price,
            price_label="Last available price", source=batch.source, observed_at=quote.observed_at,
            trading_date=observed_date, change=change,
        )

    if snapshot is not None and saved_date is not None:
        change = None
        if snapshot.splits_verified:
            change = _calculate_change(saved[saved_date], saved_date, sessions, saved)
        session_close_at = session.close_at if session is not None and saved_date == today else None
        return TodayResult(
            ticker=stock.ticker, market_status=market_status, price=saved[saved_date],
            price_label="Today's close" if session_close_at else "Last verified close",
            source=snapshot.source, trading_date=saved_date,
            change=change,
            session_close_at=session_close_at,
            fallback_reason=None if session_close_at else "Today's price is unavailable.",
        )

    return TodayResult.unavailable(
        stock.ticker, history_error or TodayError.PRICE_UNAVAILABLE, market_status
    )


def _select_quote(
    batch: QuoteBatch, session: TradingSession, as_of: datetime
) -> Optional[QuoteObservation]:
    latest = None
    for observation in batch.observations:
        if (
            observation.observed_at.utcoffset() is None
            or not observation.price.is_finite()
            or observation.price <= 0
        ):
            continue
        observed_at = observation.observed_at.astimezone(NSE_TIMEZONE)
        if observed_at > as_of or not session.is_open_at(observed_at):
            continue
        if latest is None or observed_at > latest.observed_at:
            latest = QuoteObservation(observed_at, observation.price)
    return latest


def _calculate_change(
    price: Decimal,
    trading_date: date,
    sessions: tuple[TradingSession, ...],
    saved: dict[date, Decimal],
    unchecked_splits: Collection[date] = (),
) -> Optional[PriceChange]:
    previous = next(
        (item.trading_date for item in reversed(sessions) if item.trading_date < trading_date), None,
    )
    if previous is None or previous not in saved:
        return None
    if any(previous < ex_date for ex_date in unchecked_splits):
        return None
    baseline = saved[previous]
    amount = price - baseline
    return PriceChange(previous, amount, amount * 100 / baseline)
