import json
import sys
import unittest
from contextlib import redirect_stdout
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from importlib.util import find_spec
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from stock_advisor.market_data.calendar import NSE_TIMEZONE, TradingCalendar
from stock_advisor.market_data.catalog import StockCatalog


FIXTURES = Path(__file__).resolve().parents[1] / "stock_advisor" / "market_data" / "fixtures"
SOURCE = "yahoo_finance"
PRICE_BASIS = "provider_close_split_adjusted"
FRIDAY = date(2025, 1, 31)
SPECIAL_SESSION = date(2025, 2, 1)
MONDAY = date(2025, 2, 3)


def nse_time(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=NSE_TIMEZONE)


class TodayPriceTests(unittest.TestCase):
    def setUp(self):
        from stock_advisor.market_data.repository import PriceRepository
        from stock_advisor.market_data.today import QuoteBatch

        self.calendar = TradingCalendar.from_csv(FIXTURES / "synthetic_nse_calendar.csv")
        self.catalog = StockCatalog.from_csv(FIXTURES / "stocks.csv")
        self.repository = Mock(spec=PriceRepository)
        self.repository.read_snapshot.return_value = None
        self.fetch_quotes = Mock(return_value=QuoteBatch((), SOURCE, PRICE_BASIS))

    def save(self, *closes):
        from stock_advisor.market_data.repository import DailyClose, PriceSnapshot

        snapshot = PriceSnapshot(
            snapshot_id=1,
            ticker="INFY",
            data_through_date=closes[-1][0],
            published_at=nse_time(closes[-1][0], 16, 30),
            source=SOURCE,
            source_symbol="INFY.NS",
            adjustment_policy=PRICE_BASIS,
            closes=tuple(DailyClose(day, Decimal(price)) for day, price in closes),
            splits_verified=True,
        )
        self.repository.read_snapshot.return_value = snapshot
        return snapshot

    def quotes(self, *observations, split_dates=()):
        from stock_advisor.market_data.today import QuoteBatch, QuoteObservation

        self.fetch_quotes.return_value = QuoteBatch(
            tuple(QuoteObservation(when, Decimal(price)) for when, price in observations),
            SOURCE,
            PRICE_BASIS,
            split_dates,
        )

    def get_price(self, as_of, *, ticker=" infy ", split_ex_dates=()):
        from stock_advisor.market_data.today import get_today_price

        return get_today_price(
            ticker,
            catalog=self.catalog,
            calendar=self.calendar,
            read_snapshot=self.repository.read_snapshot,
            fetch_quotes=self.fetch_quotes,
            as_of=as_of,
            split_ex_dates=split_ex_dates,
        )

    def test_open_market_returns_newest_eligible_quote_with_original_time(self):
        self.save((FRIDAY, "100"), (SPECIAL_SESSION, "110"))
        original_time = nse_time(MONDAY, 10, 5).astimezone(ZoneInfo("America/New_York"))
        self.quotes(
            (nse_time(MONDAY, 10), "118"),
            (nse_time(MONDAY, 11), "999"),
            (nse_time(MONDAY, 9, 10), "999"),
            (original_time, "121"),
            (nse_time(MONDAY, 10, 6), "NaN"),
            (nse_time(MONDAY, 10, 7), "0"),
        )

        first = self.get_price(nse_time(MONDAY, 10, 10))
        later = self.get_price(nse_time(MONDAY, 10, 15))

        self.assertEqual(first.ticker, "INFY")
        self.assertEqual(first.market_status, "market_open")
        self.assertEqual(first.price_label, "Last available price")
        self.assertEqual(first.source, SOURCE)
        self.assertEqual(first.currency, "INR")
        self.assertEqual(first.price, Decimal("121"))
        self.assertEqual(first.observed_at.isoformat(), "2025-02-03T10:05:00+05:30")
        self.assertEqual(later.observed_at, first.observed_at)
        self.assertEqual(first.change.baseline_date, SPECIAL_SESSION)
        self.assertEqual(first.change.amount, Decimal("11"))
        self.assertEqual(first.change.percent, Decimal("10"))
        self.assertIsNone(first.error)

    def test_holiday_uses_the_preceding_session_of_the_displayed_close(self):
        thursday = date(2025, 1, 23)
        friday = date(2025, 1, 24)
        self.save((thursday, "100"), (friday, "95"))

        result = self.get_price(nse_time(date(2025, 1, 27), 10))

        self.assertEqual(result.market_status, "market_closed_today")
        self.assertEqual(result.trading_date, friday)
        self.assertEqual(result.price, Decimal("95"))
        self.assertIsNone(result.observed_at)
        self.assertEqual(result.change.baseline_date, thursday)
        self.assertEqual(result.change.amount, Decimal("-5"))
        self.assertEqual(result.change.percent, Decimal("-5"))
        self.fetch_quotes.assert_not_called()

    def test_special_session_bounds_and_pending_close(self):
        self.save((FRIDAY, "100"))
        opening = nse_time(SPECIAL_SESSION, 10)
        closing = nse_time(SPECIAL_SESSION, 12)
        self.quotes((opening, "102"), (closing, "999"))

        before = self.get_price(opening - timedelta(seconds=1))
        self.assertEqual(before.market_status, "market_closed")
        self.assertEqual(before.trading_date, FRIDAY)
        self.fetch_quotes.assert_not_called()

        opened = self.get_price(opening)
        closed = self.get_price(closing)
        self.assertEqual(opened.market_status, "market_open")
        self.assertEqual(closed.market_status, "market_closed")
        self.assertEqual(closed.price, Decimal("102"))
        self.assertEqual(closed.change.baseline_date, FRIDAY)
        self.assertEqual(closed.observed_at, opening)
        self.assertEqual(self.fetch_quotes.call_count, 2)

    def test_stale_or_unavailable_provider_data_uses_last_verified_close(self):
        from stock_advisor.market_data.today import QuoteUnavailableError

        self.save((FRIDAY, "100"), (SPECIAL_SESSION, "110"))
        self.quotes((nse_time(SPECIAL_SESSION, 11, 55), "109"))
        as_of = nse_time(MONDAY, 10)

        stale = self.get_price(as_of)
        self.fetch_quotes.side_effect = QuoteUnavailableError("private provider error")
        unavailable = self.get_price(as_of)

        for result in (stale, unavailable):
            self.assertEqual(result.trading_date, SPECIAL_SESSION)
            self.assertEqual(result.price, Decimal("110"))
            self.assertIsNone(result.observed_at)
            self.assertIsNone(result.error)

    def test_unsaved_prior_session_quote_does_not_replace_dated_fallback(self):
        self.save((FRIDAY, "100"))
        self.quotes((nse_time(SPECIAL_SESSION, 11, 55), "109"))

        result = self.get_price(nse_time(MONDAY, 10))

        self.assertEqual(result.price, Decimal("100"))
        self.assertEqual(result.trading_date, FRIDAY)
        self.assertEqual(result.price_label, "Last verified close")
        self.assertIsNone(result.observed_at)
        self.assertIsNone(result.session_close_at)
        self.assertEqual(result.fallback_reason, "Today's price is unavailable.")
        _, sessions, _ = self.fetch_quotes.call_args.args
        self.assertEqual(tuple(session.trading_date for session in sessions), (MONDAY,))

    def test_verified_same_day_close_uses_calendar_time_for_special_session(self):
        self.save((FRIDAY, "100"), (SPECIAL_SESSION, "110"))

        result = self.get_price(nse_time(SPECIAL_SESSION, 17))

        self.assertEqual(result.price_label, "Today's close")
        self.assertEqual(result.trading_date, SPECIAL_SESSION)
        self.assertEqual(result.price, Decimal("110"))
        self.assertEqual(result.session_close_at, nse_time(SPECIAL_SESSION, 12))
        self.assertIsNone(result.observed_at)
        self.assertIsNone(result.fallback_reason)
        self.fetch_quotes.assert_not_called()

    def test_replay_during_session_excludes_same_day_and_later_saved_closes(self):
        thursday = date(2025, 1, 30)
        self.save(
            (thursday, "100"), (FRIDAY, "105"), (SPECIAL_SESSION, "110"), (MONDAY, "999")
        )

        result = self.get_price(nse_time(SPECIAL_SESSION, 11))

        self.assertEqual(result.trading_date, FRIDAY)
        self.assertEqual(result.price, Decimal("105"))
        self.assertEqual(result.change.baseline_date, thursday)

    def test_source_and_exact_previous_session_control_comparability(self):
        self.quotes((nse_time(MONDAY, 9, 30), "121"))
        self.save((FRIDAY, "100"))
        as_of = nse_time(MONDAY, 10)

        missing_baseline = self.get_price(as_of)
        baseline = self.save((SPECIAL_SESSION, "110"))
        self.repository.read_snapshot.return_value = replace(baseline, source="synthetic:fixture")
        other_source = self.get_price(as_of)

        for result in (missing_baseline, other_source):
            self.assertEqual(result.price, Decimal("121"))
            self.assertIsNone(result.change)

    def test_effective_split_dates_are_checked_in_the_single_snapshot_read(self):
        snapshot = self.save((FRIDAY, "100"))
        self.repository.read_snapshot.return_value = replace(snapshot, splits_verified=False)
        self.quotes((nse_time(SPECIAL_SESSION, 10, 5), "55"))

        result = self.get_price(
            nse_time(SPECIAL_SESSION, 10, 10), split_ex_dates=(SPECIAL_SESSION, MONDAY)
        )

        self.repository.read_snapshot.assert_called_once_with(
            "INFY", effective_split_dates=(SPECIAL_SESSION,)
        )
        self.assertEqual(result.price, Decimal("55"))
        self.assertIsNone(result.change)

    def test_provider_split_notice_preserves_price_and_suppresses_change(self):
        self.save((SPECIAL_SESSION, "110"))
        self.quotes((nse_time(MONDAY, 9, 30), "55"), split_dates=(MONDAY,))

        result = self.get_price(nse_time(MONDAY, 10))

        self.assertEqual(result.price, Decimal("55"))
        self.assertIsNone(result.change)
        self.assertIsNone(result.error)

    def test_no_price_returns_shared_error_object(self):
        from stock_advisor.market_data.today import QuoteUnavailableError

        self.fetch_quotes.side_effect = QuoteUnavailableError("private provider error")

        result = self.get_price(nse_time(MONDAY, 10))

        self.assertEqual(result.market_status, "market_open")
        self.assertIsNone(result.price)
        self.assertEqual(set(asdict(result.error)), {"code", "message"})
        self.assertEqual(result.error.code, "price_unavailable")
        self.assertNotIn("private provider error", result.error.message)

    def test_database_error_still_allows_an_independent_quote(self):
        from psycopg import OperationalError

        self.repository.read_snapshot.side_effect = OperationalError("private database error")
        self.quotes((nse_time(MONDAY, 9, 30), "121"))
        as_of = nse_time(MONDAY, 10)

        quote = self.get_price(as_of)
        self.quotes()
        unavailable = self.get_price(as_of)

        self.assertEqual(quote.price, Decimal("121"))
        self.assertIsNone(quote.change)
        self.assertIsNone(quote.error)
        self.assertIsNone(unavailable.price)
        self.assertEqual(unavailable.error.code, "price_history_unavailable")
        self.assertNotIn("private database error", unavailable.error.message)

    def test_uncovered_date_reports_calendar_unavailable(self):
        result = self.get_price(nse_time(date(2025, 2, 4), 10))

        self.assertEqual(result.error.code, "calendar_unavailable")
        self.fetch_quotes.assert_not_called()

    def test_unsupported_ticker_never_reaches_market_data_sources(self):
        result = self.get_price(nse_time(MONDAY, 10), ticker="IN")

        self.assertEqual(result.error.code, "ticker_unsupported")
        self.repository.read_snapshot.assert_not_called()
        self.fetch_quotes.assert_not_called()

    @unittest.skipUnless(find_spec("yfinance"), "Install yfinance to run the Today command check")
    def test_cli_closes_the_database_read_before_fetching_the_quote(self):
        from scripts import today_price

        self.save((SPECIAL_SESSION, "110"))
        self.quotes((nse_time(MONDAY, 9, 30), "121"))
        output = StringIO()
        args = [
            "today_price", "--dsn", "postgresql:///fixture", "--calendar",
            str(FIXTURES / "synthetic_nse_calendar.csv"), "--as-of",
            nse_time(MONDAY, 10).isoformat(),
        ]

        with patch.object(today_price.psycopg, "connect") as connect:
            def fetch_after_read(stock, sessions, as_of, *, timeout):
                connect.return_value.__exit__.assert_called_once()
                return self.fetch_quotes(stock, sessions, as_of)

            with patch.multiple(
                today_price,
                PriceRepository=Mock(return_value=self.repository),
                fetch_yahoo_quotes=fetch_after_read,
            ), patch.object(sys, "argv", args), redirect_stdout(output):
                today_price.main()

        result = json.loads(output.getvalue())
        self.assertEqual(result["price"], "121")
        self.assertEqual(result["observed_at"], "2025-02-03T09:30:00+05:30")
        self.assertEqual(result["change"]["baseline_date"], "2025-02-01")
        self.assertIsNone(result["error"])
