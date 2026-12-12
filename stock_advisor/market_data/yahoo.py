"""Fetch daily closes and intraday prices for private development through Yahoo Finance."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from math import isfinite

import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFRateLimitError

from .calendar import NSE_TIMEZONE, TradingSession
from .catalog import Stock
from .repository import DailyClose, validate_closing_price
from .today import QuoteBatch, QuoteObservation, QuoteUnavailableError


YAHOO_SOURCE = "yahoo_finance"
YAHOO_ADJUSTMENT_POLICY = "provider_close_split_adjusted"
DEFAULT_YAHOO_QUOTE_TIMEOUT = 3.0
_QUOTE_LOOKBACK = timedelta(days=6)


class YahooDataError(RuntimeError):
    """Yahoo Finance could not supply a usable batch of daily closes."""


def fetch_yahoo_closes(
    stock: Stock, dates: tuple[date, ...], *, timeout: float = 10.0
) -> tuple[DailyClose, ...]:
    """Fetch exactly the calendar-selected dates and return them in trading order."""
    if not dates:
        return ()
    if not isfinite(timeout) or timeout <= 0:
        raise ValueError("Yahoo Finance timeout must be finite and positive")

    requested = tuple(sorted(set(dates)))
    symbol = stock.provider_symbol
    try:
        history = yf.Ticker(symbol).history(
            start=requested[0].isoformat(),
            end=(requested[-1] + timedelta(days=1)).isoformat(),
            interval="1d",
            actions=True,
            auto_adjust=False,
            repair=False,
            timeout=timeout,
        )
    except YFRateLimitError as exc:
        raise YahooDataError(f"Yahoo Finance rate-limited the request for {symbol}") from exc
    except Exception as exc:
        raise YahooDataError(f"Yahoo Finance request failed for {symbol}") from exc

    return _normalize_history(history, requested, symbol)


def fetch_yahoo_quotes(
    stock: Stock, sessions: tuple[TradingSession, ...], as_of: datetime,
    *, timeout: float = DEFAULT_YAHOO_QUOTE_TIMEOUT,
) -> QuoteBatch:
    """Fetch recent five-minute bars on the same price basis as the daily closes."""
    if not isfinite(timeout) or timeout <= 0:
        raise ValueError("Yahoo Finance timeout must be finite and positive")
    if as_of.utcoffset() is None:
        raise ValueError("Yahoo Finance quotes require a timezone-aware as_of timestamp")
    if not sessions:
        return QuoteBatch((), YAHOO_SOURCE, YAHOO_ADJUSTMENT_POLICY)

    as_of = as_of.astimezone(NSE_TIMEZONE)
    start_date = max(sessions[0].trading_date, as_of.date() - _QUOTE_LOOKBACK)
    start = datetime.combine(start_date, time.min, NSE_TIMEZONE)
    # Yahoo's end bound is exclusive. Starting at midnight retains split notices.
    end = min(sessions[-1].close_at, as_of)
    if end <= start:
        return QuoteBatch((), YAHOO_SOURCE, YAHOO_ADJUSTMENT_POLICY)

    symbol = stock.provider_symbol
    try:
        history = yf.Ticker(symbol).history(
            start=start, end=end, interval="5m", prepost=False, actions=True,
            auto_adjust=False, repair=False, timeout=timeout,
        )
    except Exception as exc:
        raise QuoteUnavailableError(f"Yahoo Finance intraday request failed for {symbol}") from exc

    return _normalize_quote_history(history, start, end, symbol)


def _normalize_quote_history(
    history: pd.DataFrame, start: datetime, end: datetime, symbol: str
) -> QuoteBatch:
    if not isinstance(history, pd.DataFrame):
        raise QuoteUnavailableError(f"Yahoo Finance returned invalid intraday history for {symbol}")
    if history.empty:
        return QuoteBatch((), YAHOO_SOURCE, YAHOO_ADJUSTMENT_POLICY)
    if (
        not history.columns.is_unique or "Close" not in history.columns
        or not isinstance(history.index, pd.DatetimeIndex) or history.index.tz is None
    ):
        raise QuoteUnavailableError(f"Yahoo Finance returned invalid intraday bars for {symbol}")

    history = history.loc[(history.index >= start) & (history.index < end)]
    timestamps = history.index.tz_convert(NSE_TIMEZONE)
    split_dates = ()
    if "Stock Splits" in history.columns:
        has_split = history["Stock Splits"].fillna(0).ne(0)
        split_dates = tuple(sorted(set(timestamps[has_split.to_numpy()].date)))

    observations = []
    for timestamp, raw_price in zip(timestamps, history["Close"]):
        try:
            price = Decimal(str(raw_price))
        except InvalidOperation:
            continue
        if price.is_finite() and price > 0:
            observations.append(QuoteObservation(timestamp.to_pydatetime(), price))
    return QuoteBatch(tuple(observations), YAHOO_SOURCE, YAHOO_ADJUSTMENT_POLICY, split_dates)


def _normalize_history(
    history: pd.DataFrame, dates: tuple[date, ...], symbol: str
) -> tuple[DailyClose, ...]:
    if not isinstance(history, pd.DataFrame):
        raise YahooDataError(f"Yahoo Finance returned an invalid history response for {symbol}")
    if history.empty:
        raise YahooDataError(f"Yahoo Finance returned no daily closes for {symbol}")
    if not history.columns.is_unique or "Close" not in history.columns:
        raise YahooDataError(f"Yahoo Finance returned invalid daily close columns for {symbol}")
    if (
        not isinstance(history.index, pd.DatetimeIndex)
        or history.index.tz is None
        or history.index.hasnans
    ):
        raise YahooDataError(f"Yahoo Finance returned invalid daily timestamps for {symbol}")

    local_dates = history.index.tz_convert(NSE_TIMEZONE).date
    if "Stock Splits" in history.columns:
        in_range = (local_dates >= dates[0]) & (local_dates <= dates[-1])
        splits = history.loc[in_range, "Stock Splits"]
        if splits.fillna(0).ne(0).any():
            raise YahooDataError(f"Yahoo Finance reported a stock split in the date range for {symbol}")

    requested = set(dates)
    closes: dict[date, DailyClose] = {}
    for trading_date, price in zip(local_dates, history["Close"]):
        if trading_date not in requested:
            continue
        if trading_date in closes:
            raise YahooDataError(
                f"Yahoo Finance returned duplicate closes for {symbol} on {trading_date}"
            )
        try:
            close = DailyClose(trading_date, Decimal(str(price)))
            validate_closing_price(close)
        except (InvalidOperation, ValueError) as exc:
            raise YahooDataError(
                f"Yahoo Finance returned an invalid close for {symbol} on {trading_date}"
            ) from exc
        closes[trading_date] = close

    missing = requested.difference(closes)
    if missing:
        missing_dates = ", ".join(day.isoformat() for day in sorted(missing))
        raise YahooDataError(f"Yahoo Finance is missing daily closes for {symbol} on {missing_dates}")
    return tuple(closes[trading_date] for trading_date in dates)
