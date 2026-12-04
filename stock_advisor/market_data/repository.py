"""Publish initial closing prices and read a coherent PostgreSQL price window."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional

from psycopg import Connection
from psycopg.rows import dict_row

from .calendar import TradingCalendar
from .catalog import Stock


RETAINED_CLOSE_COUNT = 129
_INITIAL_MIGRATION = "001_market_data.sql"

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
            cursor.execute(
                "SELECT ticker_id, current_snapshot_id FROM tickers WHERE symbol = %s FOR UPDATE",
                (stock.ticker,),
            )
            ticker_row = cursor.fetchone()
            if ticker_row["current_snapshot_id"] is not None:
                existing = self.read_snapshot(stock.ticker)
                if (
                    existing is not None
                    and existing.closes == history
                    and existing.source == source
                    and existing.source_symbol == source_symbol
                    and existing.adjustment_policy == adjustment_policy
                ):
                    return existing
                raise HistoryAlreadyPublishedError(f"Price history is already published for {stock.ticker}")

            ticker_id = ticker_row["ticker_id"]
            data_through_date = history[-1].trading_date
            cursor.execute(
                """
                INSERT INTO price_snapshots
                    (ticker_id, data_through_date, source, source_symbol, adjustment_policy)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING snapshot_id, published_at
                """,
                (ticker_id, data_through_date, source, source_symbol, adjustment_policy),
            )
            publication = cursor.fetchone()
            cursor.executemany(
                "INSERT INTO daily_closes (ticker_id, trading_date, closing_price) VALUES (%s, %s, %s)",
                [(ticker_id, close.trading_date, close.closing_price) for close in history],
            )
            cursor.execute(
                "UPDATE tickers SET current_snapshot_id = %s WHERE ticker_id = %s",
                (publication["snapshot_id"], ticker_id),
            )
        return PriceSnapshot(
            snapshot_id=publication["snapshot_id"],
            ticker=stock.ticker,
            data_through_date=data_through_date,
            published_at=publication["published_at"],
            source=source,
            source_symbol=source_symbol,
            adjustment_policy=adjustment_policy,
            closes=history,
            splits_verified=True,
        )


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
        if not close.closing_price.is_finite() or close.closing_price <= 0:
            raise ValueError(f"{close.trading_date} needs a finite, positive closing price")
    return tuple(history[-RETAINED_CLOSE_COUNT:])
