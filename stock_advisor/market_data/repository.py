"""Publish closing prices and read a coherent PostgreSQL price window."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional

from psycopg import Connection, Cursor
from psycopg.rows import DictRow, dict_row

from .calendar import TradingCalendar
from .catalog import Stock


RETAINED_CLOSE_COUNT = 129
_INITIAL_MIGRATION = "001_market_data.sql"
_LOCK_TICKER = "SELECT ticker_id, current_snapshot_id FROM tickers WHERE symbol = %s FOR UPDATE"

_READ_SNAPSHOT = """
    SELECT snapshot.snapshot_id, snapshot.data_through_date, snapshot.published_at,
           snapshot.source, snapshot.source_symbol, snapshot.adjustment_policy,
           closes.trading_date, closes.closing_price,
           NOT EXISTS (
               SELECT 1
               FROM unnest(%s::date[]) AS required_split(ex_date)
               WHERE NOT EXISTS (
                   SELECT 1
                   FROM stock_split_completions AS completed
                   WHERE completed.ticker_id = ticker.ticker_id
                     AND completed.ex_date = required_split.ex_date
               )
           ) AS splits_verified
    FROM tickers AS ticker
    JOIN price_snapshots AS snapshot
      ON snapshot.ticker_id = ticker.ticker_id
     AND snapshot.snapshot_id = ticker.current_snapshot_id
    CROSS JOIN LATERAL (
        SELECT trading_date, closing_price
        FROM daily_closes
        WHERE ticker_id = ticker.ticker_id
          AND trading_date <= snapshot.data_through_date
        ORDER BY trading_date DESC
        LIMIT %s
    ) AS closes
    WHERE ticker.symbol = %s
    ORDER BY closes.trading_date
"""


@dataclass(frozen=True)
class DailyClose:
    trading_date: date
    closing_price: Decimal


@dataclass(frozen=True)
class PriceSnapshot:
    snapshot_id: int
    ticker: str
    data_through_date: date
    published_at: datetime
    source: str
    source_symbol: str
    adjustment_policy: str
    closes: tuple[DailyClose, ...]
    splits_verified: bool
    exchange: str = "NSE"
    currency: str = "INR"


class HistoryAlreadyPublishedError(ValueError):
    """The initial import would replace an existing publication."""


class SnapshotChangedError(RuntimeError):
    """The publication used to plan a refresh is no longer current."""


def migrate(connection: Connection) -> None:
    """Apply the first market-data migration once in the current schema."""
    migration = Path(__file__).with_name("migrations") / _INITIAL_MIGRATION
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtext('stock_advisor_migrations:' || current_schema()))"
        )
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS stock_advisor_schema_migrations (
                migration_name text PRIMARY KEY
            )
        """)
        cursor.execute(
            "SELECT 1 FROM stock_advisor_schema_migrations WHERE migration_name = %s",
            (_INITIAL_MIGRATION,),
        )
        if cursor.fetchone() is None:
            cursor.execute(migration.read_text(encoding="utf-8"), prepare=False)
            cursor.execute(
                "INSERT INTO stock_advisor_schema_migrations (migration_name) VALUES (%s)",
                (_INITIAL_MIGRATION,),
            )


class PriceRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def read_snapshot(
        self, ticker: str, effective_split_dates: Sequence[date] = ()
    ) -> Optional[PriceSnapshot]:
        """Copy the current snapshot metadata and dated closes in one query."""
        symbol = ticker.strip().upper()
        with self._connection.transaction(), self._connection.cursor(row_factory=dict_row) as cursor:
            return _read_snapshot(cursor, symbol, effective_split_dates)

    def seed_initial_history(
        self,
        stock: Stock,
        calendar: TradingCalendar,
        closes: Iterable[DailyClose],
        *,
        source: str,
        adjustment_policy: str,
        source_symbol: Optional[str] = None,
    ) -> PriceSnapshot:
        """Publish a ticker's first snapshot, or reuse an identical initial import."""
        source_symbol = stock.ticker if source_symbol is None else source_symbol
        if not all(field.strip() for field in (source, adjustment_policy, source_symbol)):
            raise ValueError("Price history requires source, source symbol, and adjustment policy")
        history = _validate_initial_history(calendar, closes)

        with self._connection.transaction(), self._connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                "INSERT INTO tickers (symbol) VALUES (%s) ON CONFLICT (symbol) DO NOTHING",
                (stock.ticker,),
            )
            ticker_row = cursor.execute(_LOCK_TICKER, (stock.ticker,)).fetchone()
            if ticker_row is None:
                raise RuntimeError(f"Could not lock the ticker registry entry for {stock.ticker}")
            if ticker_row["current_snapshot_id"] is not None:
                existing = _read_snapshot(cursor, stock.ticker)
                if (
                    existing is not None
                    and existing.closes == history
                    and existing.source == source
                    and existing.source_symbol == source_symbol
                    and existing.adjustment_policy == adjustment_policy
                ):
                    return existing
                raise HistoryAlreadyPublishedError(f"Price history is already published for {stock.ticker}")

            data_through_date = history[-1].trading_date
            snapshot_id, published_at = _publish_snapshot(
                cursor, ticker_row["ticker_id"], history,
                data_through_date=data_through_date,
                source=source,
                source_symbol=source_symbol,
                adjustment_policy=adjustment_policy,
            )
        return PriceSnapshot(
            snapshot_id=snapshot_id,
            ticker=stock.ticker,
            data_through_date=data_through_date,
            published_at=published_at,
            source=source,
            source_symbol=source_symbol,
            adjustment_policy=adjustment_policy,
            closes=history,
            splits_verified=True,
        )

    def publish_refresh(
        self, snapshot: PriceSnapshot, closes: Iterable[DailyClose]
    ) -> PriceSnapshot:
        """Add verified closes to the current snapshot and trim its saved window.

        The caller verifies that the dates are due and the closes use the
        current publication's source and adjustment basis before calling.
        """
        additions: dict[date, DailyClose] = {}
        for close in closes:
            if close.trading_date in additions:
                raise ValueError("Price history contains duplicate dates")
            validate_closing_price(close)
            additions[close.trading_date] = close

        with self._connection.transaction(), self._connection.cursor(row_factory=dict_row) as cursor:
            ticker_row = cursor.execute(_LOCK_TICKER, (snapshot.ticker,)).fetchone()
            if ticker_row is None or ticker_row["current_snapshot_id"] != snapshot.snapshot_id:
                raise SnapshotChangedError(f"The price snapshot changed for {snapshot.ticker}")
            current = _read_snapshot(cursor, snapshot.ticker)
            if current is None:
                raise RuntimeError(f"The published snapshot for {snapshot.ticker} has no saved prices")

            saved_dates = {close.trading_date: close for close in current.closes}
            for trading_date in saved_dates.keys() & additions.keys():
                if additions[trading_date] != saved_dates[trading_date]:
                    raise ValueError(f"A close is already saved at a different price for {trading_date}")

            history = additions | saved_dates
            retained_dates = sorted(history)[-RETAINED_CLOSE_COUNT:]
            new_closes = [history[day] for day in retained_dates if day not in saved_dates]
            if not new_closes:
                return current

            ticker_id = ticker_row["ticker_id"]
            data_through_date = retained_dates[-1]
            snapshot_id, published_at = _publish_snapshot(
                cursor, ticker_id, new_closes,
                data_through_date=data_through_date,
                source=current.source,
                source_symbol=current.source_symbol,
                adjustment_policy=current.adjustment_policy,
            )
            cursor.execute(
                "DELETE FROM daily_closes WHERE ticker_id = %s AND trading_date < %s",
                (ticker_id, retained_dates[0]),
            )
            return replace(
                current,
                snapshot_id=snapshot_id,
                published_at=published_at,
                data_through_date=data_through_date,
                closes=tuple(history[day] for day in retained_dates),
            )


def _read_snapshot(
    cursor: Cursor[DictRow], symbol: str, effective_split_dates: Sequence[date] = ()
) -> Optional[PriceSnapshot]:
    cursor.execute(_READ_SNAPSHOT, (list(effective_split_dates), RETAINED_CLOSE_COUNT, symbol))
    rows = cursor.fetchall()
    if not rows:
        return None
    first = rows[0]
    return PriceSnapshot(
        snapshot_id=first["snapshot_id"],
        ticker=symbol,
        data_through_date=first["data_through_date"],
        published_at=first["published_at"],
        source=first["source"],
        source_symbol=first["source_symbol"],
        adjustment_policy=first["adjustment_policy"],
        closes=tuple(DailyClose(row["trading_date"], row["closing_price"]) for row in rows),
        splits_verified=first["splits_verified"],
    )


def _publish_snapshot(
    cursor: Cursor[DictRow],
    ticker_id: int,
    new_closes: Iterable[DailyClose],
    *,
    data_through_date: date,
    source: str,
    source_symbol: str,
    adjustment_policy: str,
) -> tuple[int, datetime]:
    publication = cursor.execute(
        """
        INSERT INTO price_snapshots
            (ticker_id, data_through_date, source, source_symbol, adjustment_policy)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING snapshot_id, published_at
        """,
        (ticker_id, data_through_date, source, source_symbol, adjustment_policy),
    ).fetchone()
    if publication is None:
        raise RuntimeError("The new price snapshot could not be recorded")
    cursor.executemany(
        "INSERT INTO daily_closes (ticker_id, trading_date, closing_price) VALUES (%s, %s, %s)",
        [(ticker_id, close.trading_date, close.closing_price) for close in new_closes],
    )
    cursor.execute(
        "UPDATE tickers SET current_snapshot_id = %s WHERE ticker_id = %s",
        (publication["snapshot_id"], ticker_id),
    )
    return publication["snapshot_id"], publication["published_at"]


def _validate_initial_history(
    calendar: TradingCalendar, closes: Iterable[DailyClose]
) -> tuple[DailyClose, ...]:
    history = sorted(closes, key=lambda close: close.trading_date)
    if not history:
        raise ValueError("Price history must contain at least one closing price")
    if len({close.trading_date for close in history}) != len(history):
        raise ValueError("Price history contains duplicate dates")
    now = datetime.now(timezone.utc)
    for close in history:
        session = calendar.session_on(close.trading_date)
        if session is None or session.close_at > now:
            raise ValueError(f"{close.trading_date} is not a completed trading session")
        validate_closing_price(close)
    return tuple(history[-RETAINED_CLOSE_COUNT:])


def validate_closing_price(close: DailyClose) -> None:
    price = close.closing_price
    if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:
        raise ValueError(f"{close.trading_date} needs a finite, positive closing price")
