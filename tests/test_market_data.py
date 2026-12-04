import os
import unittest
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from stock_advisor.market_data.calendar import (
    NSE_TIMEZONE,
    CalendarCoverageError,
    TradingCalendar,
    TradingSession,
)
from stock_advisor.market_data.catalog import StockCatalog


FIXTURES = Path(__file__).resolve().parents[1] / "stock_advisor/market_data/fixtures"
CALENDAR_CSV = FIXTURES / "synthetic_nse_calendar.csv"


class MarketDataFixtureTests(unittest.TestCase):
    def setUp(self):
        self.calendar = TradingCalendar.from_csv(CALENDAR_CSV)

    def test_calendar_distinguishes_closed_dates_from_uncovered_dates(self):
        self.assertIsNone(self.calendar.session_on(date(2025, 1, 27)))
        with self.assertRaises(CalendarCoverageError):
            self.calendar.session_on(date(2025, 2, 4))
        with self.assertRaises(CalendarCoverageError):
            self.calendar.sessions_between(date(2025, 2, 3), date(2025, 2, 4))

    def test_calendar_rejects_a_missing_date_between_covered_dates(self):
        with TemporaryDirectory() as directory:
            calendar_csv = Path(directory) / "incomplete_calendar.csv"
            calendar_csv.write_text(
                "date,open_local,close_local\n"
                "2025-01-20,09:15,15:30\n"
                "2025-01-22,09:15,15:30\n",
                encoding="utf-8",
            )

            with self.assertRaises(ValueError):
                TradingCalendar.from_csv(calendar_csv)

    def test_special_session_uses_local_hours_and_excludes_the_close_instant(self):
        sessions = self.calendar.sessions_between(date(2025, 2, 1), date(2025, 2, 2))
        self.assertEqual(
            [session.trading_date for session in sessions], [date(2025, 2, 1)]
        )
        session = sessions[0]
        self.assertEqual(session.open_at.utcoffset(), timedelta(hours=5, minutes=30))
        open_at = datetime(2025, 2, 1, 4, 30, tzinfo=timezone.utc)
        close_at = datetime(2025, 2, 1, 6, 30, tzinfo=timezone.utc)
        self.assertEqual(session.open_at, open_at)
        self.assertEqual(session.close_at, close_at)
        self.assertFalse(session.is_open_at(open_at - timedelta(seconds=1)))
        self.assertTrue(session.is_open_at(open_at))
        self.assertTrue(session.is_open_at(close_at - timedelta(seconds=1)))
        self.assertFalse(session.is_open_at(close_at))
        with self.assertRaises(ValueError):
            session.is_open_at(datetime(2025, 2, 1, 10))

    def test_catalog_validates_tickers_without_selecting_from_free_text(self):
        catalog = StockCatalog.from_csv(FIXTURES / "stocks.csv")

        stock = catalog.lookup_stock("  infy ")

        self.assertEqual(stock.ticker, "INFY")
        self.assertEqual(stock.provider_symbol, "INFY.NS")
        self.assertIsNone(catalog.lookup_stock("INF"))
        self.assertIsNone(catalog.lookup_stock("Infosys"))
        self.assertIsNone(catalog.lookup_stock("NIFTY 50"))


class PostgreSQLMarketDataTests(unittest.TestCase):
    def setUp(self):
        dsn = os.getenv("STOCK_ADVISOR_TEST_DATABASE_URL")
        if not dsn:
            self.skipTest("Set STOCK_ADVISOR_TEST_DATABASE_URL to run PostgreSQL checks")

        import psycopg
        from psycopg import sql

        from stock_advisor.market_data.repository import PriceRepository, migrate

        schema = "market_data_test_" + uuid4().hex
        schema_name = sql.Identifier(schema)
        admin = psycopg.connect(dsn, autocommit=True)
        self.addCleanup(admin.close)
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema_name))
        self.addCleanup(
            admin.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(schema_name)
        )

        self.writer = psycopg.connect(dsn, options=f"-c search_path={schema}")
        self.addCleanup(self.writer.close)
        migrate(self.writer)
        self.writer.commit()
        reader = psycopg.connect(dsn, options=f"-c search_path={schema}", autocommit=True)
        self.addCleanup(reader.close)

        self.write_repository = PriceRepository(self.writer)
        self.read_repository = PriceRepository(reader)
        self.stock = StockCatalog.from_csv(FIXTURES / "stocks.csv").lookup_stock("INFY")
        self.calendar = TradingCalendar.from_csv(CALENDAR_CSV)

    def seed(self):
        from stock_advisor.market_data.repository import DailyClose

        return self.write_repository.seed_initial_history(
            self.stock,
            self.calendar,
            (
                DailyClose(date(2025, 2, 1), Decimal("120.50")),
                DailyClose(date(2025, 1, 31), Decimal("119.25")),
            ),
            source="synthetic:market-data-test",
            adjustment_policy="none",
        )

    def test_snapshot_and_closes_become_visible_together_after_commit(self):
        with self.writer.transaction():
            seeded = self.seed()
            self.assertIsNone(self.read_repository.read_snapshot("INFY"))

        snapshot = self.read_repository.read_snapshot("INFY")
        self.assertEqual(snapshot, seeded)
        self.assertEqual(snapshot.ticker, "INFY")
        self.assertEqual(snapshot.exchange, "NSE")
        self.assertEqual(snapshot.currency, "INR")
        self.assertEqual(snapshot.source, "synthetic:market-data-test")
        self.assertEqual(snapshot.source_symbol, "INFY")
        self.assertEqual(snapshot.data_through_date, date(2025, 2, 1))
        self.assertIsNotNone(snapshot.published_at.utcoffset())
        self.assertEqual(
            [(close.trading_date, close.closing_price) for close in snapshot.closes],
            [
                (date(2025, 1, 31), Decimal("119.25")),
                (date(2025, 2, 1), Decimal("120.50")),
            ],
        )
        self.assertTrue(snapshot.splits_verified)
        self.assertFalse(
            self.read_repository.read_snapshot(
                "INFY", effective_split_dates=[date(2025, 2, 1)]
            ).splits_verified
        )
        self.assertEqual(self.seed().snapshot_id, snapshot.snapshot_id)

    def test_rolled_back_seed_leaves_no_publication(self):
        with self.assertRaisesRegex(RuntimeError, "roll back the publication"):
            with self.writer.transaction():
                self.seed()
                raise RuntimeError("roll back the publication")

        self.assertIsNone(self.read_repository.read_snapshot("INFY"))
        self.assertEqual(self.seed(), self.read_repository.read_snapshot("INFY"))

    def test_initial_history_retains_the_newest_129_trading_closes(self):
        from stock_advisor.market_data.repository import DailyClose

        days = {}
        closes = []
        for offset in range(180):
            day = date(2024, 1, 1) + timedelta(days=offset)
            if day.weekday() >= 5:
                days[day] = None
                continue
            days[day] = TradingSession(
                day,
                datetime.combine(day, time(9, 15), NSE_TIMEZONE),
                datetime.combine(day, time(15, 30), NSE_TIMEZONE),
            )
            closes.append(DailyClose(day, Decimal(100 + offset)))

        self.assertGreater(len(closes), 129)
        seeded = self.write_repository.seed_initial_history(
            self.stock,
            TradingCalendar(days),
            reversed(closes),
            source="synthetic:retention-test",
            adjustment_policy="none",
        )

        snapshot = self.read_repository.read_snapshot("INFY")
        self.assertEqual(snapshot, seeded)
        self.assertEqual(snapshot.closes, tuple(closes[-129:]))
        self.assertEqual(snapshot.data_through_date, closes[-1].trading_date)
        saved_count = self.writer.execute("SELECT count(*) FROM daily_closes").fetchone()
        self.assertEqual(saved_count, (129,))

    def test_invalid_closes_leave_no_publication(self):
        from stock_advisor.market_data.repository import DailyClose

        cases = (
            DailyClose(date(2025, 1, 27), Decimal("100")),
            DailyClose(date(2025, 1, 31), Decimal("0")),
            DailyClose(date(2025, 1, 31), Decimal("NaN")),
            DailyClose(date(2025, 1, 31), Decimal("Infinity")),
        )
        for close in cases:
            with self.subTest(close=close):
                with self.assertRaises(ValueError):
                    self.write_repository.seed_initial_history(
                        self.stock,
                        self.calendar,
                        (close,),
                        source="synthetic:market-data-test",
                        adjustment_policy="none",
                    )
                self.assertIsNone(self.read_repository.read_snapshot("INFY"))
