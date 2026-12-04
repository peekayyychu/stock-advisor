import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from importlib.util import find_spec
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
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


def synthetic_weekday_history():
    from stock_advisor.market_data.repository import DailyClose

    days = {}
    closes = []
    for offset in range(190):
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
    return TradingCalendar(days), tuple(closes)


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


class RefreshServiceTests(unittest.TestCase):
    def setUp(self):
        from stock_advisor.market_data.repository import PriceRepository

        self.calendar = TradingCalendar.from_csv(CALENDAR_CSV)
        self.stock = StockCatalog.from_csv(FIXTURES / "stocks.csv").lookup_stock("INFY")
        self.repository = Mock(spec=PriceRepository)
        self.fetch_closes = Mock()

    def set_saved_closes(self, *dates):
        from stock_advisor.market_data.repository import DailyClose, PriceSnapshot

        snapshot = PriceSnapshot(
            snapshot_id=1,
            ticker=self.stock.ticker,
            data_through_date=dates[-1],
            published_at=datetime(2025, 2, 3, tzinfo=timezone.utc),
            source="synthetic:refresh-test",
            source_symbol=self.stock.ticker,
            adjustment_policy="none",
            closes=tuple(DailyClose(day, Decimal("100.00")) for day in dates),
            splits_verified=True,
        )
        self.repository.read_snapshot.return_value = snapshot
        return snapshot

    def refresh(self, as_of):
        from stock_advisor.market_data.refresh import refresh_daily_closes

        return refresh_daily_closes(
            self.repository, self.stock, self.calendar, self.fetch_closes, as_of=as_of
        )

    def test_holiday_requires_no_provider_call(self):
        snapshot = self.set_saved_closes(date(2025, 1, 24))

        result = self.refresh(datetime(2025, 1, 27, 11, tzinfo=timezone.utc))

        self.assertEqual(result.requested_dates, ())
        self.assertEqual(result.snapshot, snapshot)
        self.fetch_closes.assert_not_called()
        self.repository.publish_refresh.assert_not_called()

    def test_special_session_becomes_due_at_its_close_plus_grace(self):
        from stock_advisor.market_data.repository import DailyClose

        snapshot = self.set_saved_closes(date(2025, 1, 31))
        special_session = date(2025, 2, 1)
        close_with_grace = datetime(2025, 2, 1, 7, 30, tzinfo=timezone.utc)
        close = DailyClose(special_session, Decimal("122.00"))
        self.fetch_closes.return_value = (close,)

        before_grace = self.refresh(close_with_grace - timedelta(seconds=1))
        self.assertEqual(before_grace.snapshot, snapshot)
        self.assertEqual(before_grace.requested_dates, ())
        self.fetch_closes.assert_not_called()
        self.repository.publish_refresh.assert_not_called()

        at_grace = self.refresh(close_with_grace)
        self.assertEqual(at_grace.requested_dates, (special_session,))
        self.fetch_closes.assert_called_once_with(self.stock, (special_session,))
        self.repository.publish_refresh.assert_called_once_with(snapshot, (close,))

    def test_missing_calendar_coverage_stops_refresh_before_fetch(self):
        self.set_saved_closes(date(2025, 2, 3))

        with self.assertRaises(CalendarCoverageError):
            self.refresh(datetime(2025, 2, 4, 11, tzinfo=timezone.utc))

        self.fetch_closes.assert_not_called()
        self.repository.publish_refresh.assert_not_called()

    def test_bad_provider_batches_never_reach_publication(self):
        from stock_advisor.market_data.refresh import InvalidRefreshDataError
        from stock_advisor.market_data.repository import DailyClose

        self.set_saved_closes(date(2025, 1, 23))
        friday = DailyClose(date(2025, 1, 24), Decimal("101.00"))
        tuesday = DailyClose(date(2025, 1, 28), Decimal("102.00"))
        holiday = DailyClose(date(2025, 1, 27), Decimal("103.00"))
        invalid_tuesday = DailyClose(tuesday.trading_date, Decimal("Infinity"))
        cases = {
            "missing": (friday,),
            "duplicate": (friday, tuesday, tuesday),
            "unexpected": (friday, tuesday, holiday),
            "invalid": (friday, invalid_tuesday),
        }
        for case, closes in cases.items():
            with self.subTest(case=case):
                self.fetch_closes.return_value = closes
                with self.assertRaises(InvalidRefreshDataError):
                    self.refresh(datetime(2025, 1, 28, 11, tzinfo=timezone.utc))
                self.repository.publish_refresh.assert_not_called()


class PostgreSQLMarketDataTests(unittest.TestCase):
    def setUp(self):
        dsn = os.getenv("STOCK_ADVISOR_TEST_DATABASE_URL")
        if not dsn:
            self.skipTest("Set STOCK_ADVISOR_TEST_DATABASE_URL to run PostgreSQL checks")

        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo

        from stock_advisor.market_data.repository import PriceRepository, migrate

        schema = "market_data_test_" + uuid4().hex
        schema_name = sql.Identifier(schema)
        admin = psycopg.connect(dsn, autocommit=True)
        self.addCleanup(admin.close)
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema_name))
        self.addCleanup(
            admin.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(schema_name)
        )

        self.schema_dsn = make_conninfo(dsn, options=f"-c search_path={schema}")
        self.writer = psycopg.connect(self.schema_dsn)
        self.addCleanup(self.writer.close)
        migrate(self.writer)
        self.writer.commit()
        reader = psycopg.connect(self.schema_dsn, autocommit=True)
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
        calendar, closes = synthetic_weekday_history()

        self.assertGreater(len(closes), 129)
        seeded = self.write_repository.seed_initial_history(
            self.stock,
            calendar,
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

    def test_refresh_recovers_internal_gap_and_newly_due_closes(self):
        from psycopg.pq import TransactionStatus

        from stock_advisor.market_data.refresh import refresh_daily_closes
        from stock_advisor.market_data.repository import DailyClose

        saved = tuple(
            DailyClose(date(2025, 1, day), Decimal(100 + day)) for day in (20, 22, 23, 24)
        )
        needed = tuple(
            DailyClose(date(2025, 1, day), Decimal(100 + day)) for day in (21, 28, 29)
        )
        prior = self.write_repository.seed_initial_history(
            self.stock,
            self.calendar,
            saved,
            source="synthetic:refresh-test",
            adjustment_policy="none",
        )
        copied = self.read_repository.read_snapshot(self.stock.ticker)
        requested_dates = tuple(close.trading_date for close in needed)
        as_of = datetime(2025, 1, 29, 11, tzinfo=timezone.utc)

        def fetch_closes(stock, dates):
            self.assertEqual(stock, self.stock)
            self.assertEqual(dates, requested_dates)
            self.assertEqual(self.writer.info.transaction_status, TransactionStatus.IDLE)
            return reversed(needed)

        with self.assertRaises(TimeoutError):
            refresh_daily_closes(
                self.write_repository,
                self.stock,
                self.calendar,
                Mock(side_effect=TimeoutError("Fixture unavailable")),
                as_of=as_of,
            )
        self.assertEqual(self.read_repository.read_snapshot(self.stock.ticker), prior)

        result = refresh_daily_closes(
            self.write_repository, self.stock, self.calendar, fetch_closes, as_of=as_of
        )

        self.assertEqual(result.requested_dates, requested_dates)
        self.assertGreater(result.snapshot.snapshot_id, prior.snapshot_id)
        self.assertEqual(result.snapshot.source, prior.source)
        self.assertEqual(result.snapshot.source_symbol, prior.source_symbol)
        self.assertEqual(result.snapshot.adjustment_policy, prior.adjustment_policy)
        self.assertEqual(result.snapshot.data_through_date, date(2025, 1, 29))
        self.assertEqual(
            result.snapshot.closes, tuple(sorted(saved + needed, key=lambda close: close.trading_date))
        )
        self.assertEqual(copied, prior)
        self.assertEqual(copied.closes, saved)
        self.assertEqual(self.read_repository.read_snapshot(self.stock.ticker), result.snapshot)

        unused_fetch = Mock()
        replay = refresh_daily_closes(
            self.write_repository, self.stock, self.calendar, unused_fetch, as_of=as_of
        )
        self.assertEqual(replay.requested_dates, ())
        self.assertEqual(replay.snapshot, result.snapshot)
        unused_fetch.assert_not_called()

    def test_refresh_retention_is_atomic_and_rolls_back_with_publication(self):
        calendar, closes = synthetic_weekday_history()
        prior = self.write_repository.seed_initial_history(
            self.stock,
            calendar,
            closes[:129],
            source="synthetic:refresh-retention-test",
            adjustment_policy="none",
        )
        additions = closes[129:131]

        with self.assertRaisesRegex(RuntimeError, "roll back refresh"):
            with self.writer.transaction():
                staged = self.write_repository.publish_refresh(prior, additions)
                self.assertEqual(staged.closes, closes[2:131])
                self.assertEqual(self.read_repository.read_snapshot(self.stock.ticker), prior)
                raise RuntimeError("roll back refresh")
        self.assertEqual(self.read_repository.read_snapshot(self.stock.ticker), prior)
        with self.writer.transaction():
            self.assertEqual(
                self.writer.execute("SELECT count(*) FROM price_snapshots").fetchone(), (1,)
            )

        result = self.write_repository.publish_refresh(prior, additions)

        self.assertEqual(self.read_repository.read_snapshot(self.stock.ticker), result)
        self.assertEqual(result.closes, closes[2:131])
        with self.writer.transaction():
            self.assertEqual(
                self.writer.execute("SELECT count(*), min(trading_date) FROM daily_closes").fetchone(),
                (129, closes[2].trading_date),
            )
        self.assertEqual(self.write_repository.publish_refresh(result, additions), result)

    def test_refresh_rechecks_snapshot_after_an_overlapping_publication(self):
        from stock_advisor.market_data.refresh import refresh_daily_closes
        from stock_advisor.market_data.repository import DailyClose, SnapshotChangedError

        prior = self.seed()
        day = date(2025, 2, 3)
        winner = DailyClose(day, Decimal("123.00"))
        stale = DailyClose(day, Decimal("124.00"))

        def fetch_while_other_run_publishes(stock, dates):
            self.assertEqual(dates, (day,))
            self.read_repository.publish_refresh(prior, (winner,))
            return (stale,)

        with self.assertRaises(SnapshotChangedError):
            refresh_daily_closes(
                self.write_repository,
                self.stock,
                self.calendar,
                fetch_while_other_run_publishes,
                as_of=datetime(2025, 2, 3, 11, tzinfo=timezone.utc),
            )

        current = self.read_repository.read_snapshot(self.stock.ticker)
        self.assertEqual(current.closes, prior.closes + (winner,))
        with self.assertRaises(ValueError):
            self.write_repository.publish_refresh(current, (stale,))
        self.assertEqual(self.read_repository.read_snapshot(self.stock.ticker), current)

    @unittest.skipUnless(find_spec("yfinance"), "Install yfinance to run the Yahoo CLI check")
    def test_yahoo_cli_preserves_snapshot_on_bad_batches_and_recovers_on_retry(self):
        import pandas as pd

        from scripts import yahoo_market_data
        from stock_advisor.market_data import yahoo

        argv = [
            "yahoo_market_data", "--dsn", self.schema_dsn, "--calendar", str(CALENDAR_CSV),
            "--ticker", self.stock.ticker, "--as-of",
        ]
        first = pd.DataFrame(
            {"Close": [1350.125]}, index=pd.to_datetime(["2025-01-19T18:30Z"], utc=True)
        )
        later = pd.DataFrame(
            {"Close": [1350.125, 1352.5, 1357]},
            index=pd.to_datetime(
                ["2025-01-19T18:30Z", "2025-01-20T18:30Z", "2025-01-21T18:30Z"], utc=True
            ),
        )
        changed_anchor = later.assign(Close=[675, 1352.5, 1357])
        with patch.object(yahoo.yf, "Ticker") as ticker:
            ticker.return_value.history.side_effect = [first, later.iloc[:2], changed_anchor, later]
            with patch("sys.argv", argv + ["2025-01-20T11:00:00+00:00"]), redirect_stdout(StringIO()):
                yahoo_market_data.main()
            saved = self.read_repository.read_snapshot(self.stock.ticker)
            self.assertEqual(saved.data_through_date, date(2025, 1, 20))
            self.assertEqual(saved.source_symbol, "INFY.NS")
            self.assertEqual(saved.source, yahoo.YAHOO_SOURCE)
            self.assertEqual(saved.adjustment_policy, yahoo.YAHOO_ADJUSTMENT_POLICY)

            with patch("sys.argv", argv + ["2025-01-22T11:00:00+00:00"]):
                for failure_type in ("missing close", "changed anchor"):
                    with self.subTest(failure=failure_type):
                        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as failure:
                            yahoo_market_data.main()
                        self.assertNotEqual(failure.exception.code, 0)
                        self.assertEqual(self.read_repository.read_snapshot(self.stock.ticker), saved)
                with redirect_stdout(StringIO()):
                    yahoo_market_data.main()

        refreshed = self.read_repository.read_snapshot(self.stock.ticker)
        self.assertGreater(refreshed.snapshot_id, saved.snapshot_id)
        self.assertEqual(refreshed.data_through_date, date(2025, 1, 22))
        self.assertEqual(
            [close.closing_price for close in refreshed.closes],
            [Decimal("1350.125"), Decimal("1352.5"), Decimal("1357")],
        )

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
