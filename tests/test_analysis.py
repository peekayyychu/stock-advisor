import json
import sys
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from io import BytesIO, StringIO
from unittest.mock import Mock, patch

from stock_advisor.analysis import AnalysisService
from stock_advisor.forecast.baseline import forecast_last_close
from stock_advisor.forecast.contract import request_context, validate_request
from stock_advisor.market_data.calendar import NSE_TIMEZONE, TradingCalendar, TradingSession
from stock_advisor.market_data.catalog import Stock, StockCatalog
from stock_advisor.market_data.repository import DailyClose, PriceSnapshot
from stock_advisor.market_data.today import QuoteBatch, QuoteObservation


LAST_CLOSE = date(2025, 1, 31)
MONDAY = date(2025, 2, 3)
TUESDAY = date(2025, 2, 4)
SOURCE = "synthetic:analysis-test"
PRICE_BASIS = "synthetic_close"


def market_time(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), NSE_TIMEZONE)


def forecast_response(payload):
    forecast = validate_request(payload, request_context(payload))
    bands = forecast_last_close(forecast.closes, forecast.targets[-1].step)
    returned_bands = []
    for target in forecast.targets:
        lower, middle, upper = bands[target.step - 1]
        returned_bands.append({
            "date": target.date.isoformat(),
            "lower": lower,
            "middle": middle,
            "upper": upper,
        })
    return {
        "status": "success",
        "request_id": payload["request_id"],
        "snapshot_id": payload["snapshot_id"],
        "data_through": payload["closes"][-1]["date"],
        "method": "last_close",
        "method_version": "1",
        "model_revision": None,
        "preprocessing_version": "1",
        "currency": "INR",
        "error": None,
        "bands": returned_bands,
    }


class AnalysisServiceTests(unittest.TestCase):
    def setUp(self):
        days = {}
        first = date(2024, 7, 1)
        last = date(2025, 2, 14)
        for offset in range((last - first).days + 1):
            day = first + timedelta(days=offset)
            days[day] = (
                TradingSession(day, market_time(day, 9, 15), market_time(day, 15, 30))
                if day.weekday() < 5
                else None
            )
        stock = Stock("DEMO", "Synthetic test stock", "DEMO.NS", ())
        closes = tuple(day for day, session in days.items() if session and day <= LAST_CLOSE)[-129:]
        self.snapshot = PriceSnapshot(
            snapshot_id=12,
            ticker=stock.ticker,
            data_through_date=LAST_CLOSE,
            published_at=market_time(LAST_CLOSE, 16, 30),
            source=SOURCE,
            source_symbol=stock.provider_symbol,
            adjustment_policy=PRICE_BASIS,
            closes=tuple(DailyClose(day, Decimal(100 + index)) for index, day in enumerate(closes)),
            splits_verified=True,
        )
        self.read_snapshot = Mock(return_value=self.snapshot)
        self.fetch_quotes = Mock(return_value=QuoteBatch(
            (QuoteObservation(market_time(MONDAY, 10), Decimal("230.12")),),
            SOURCE,
            PRICE_BASIS,
        ))
        self.forecast = Mock(side_effect=forecast_response)
        self.service = AnalysisService(
            catalog=StockCatalog({stock.ticker: stock}),
            calendar=TradingCalendar(days),
            read_snapshot=self.read_snapshot,
            fetch_quotes=self.fetch_quotes,
            forecast=self.forecast,
        )

    def next_view(self, *, as_of, **options):
        return self.service.get_forecast(
            "DEMO",
            as_of=as_of,
            deadline_at=datetime.now(timezone.utc) + timedelta(seconds=30),
            **options,
        )

    def test_earlier_exact_date_needs_no_widget_or_quote(self):
        views = self.service.get_price_history("DEMO", start=LAST_CLOSE, as_of=market_time(MONDAY, 10))

        self.assertIsNone(views.earlier.error)
        self.assertEqual(views.earlier.facts["date"], LAST_CLOSE.isoformat())
        self.assertEqual(views.earlier.facts["close"], self.snapshot.closes[-1].closing_price)
        self.assertIsNone(views.earlier.widget)
        self.assertIsNone(views.today)
        self.fetch_quotes.assert_not_called()
        self.forecast.assert_not_called()

    def test_earlier_historical_date_remains_usable_after_calendar_coverage_ends(self):
        as_of = market_time(date(2025, 2, 15), 10)

        views = self.service.get_price_history("DEMO", start=LAST_CLOSE, as_of=as_of)

        self.assertIsNone(views.earlier.error)
        self.assertEqual(views.earlier.facts["date"], LAST_CLOSE.isoformat())
        self.assertEqual(views.earlier.facts["close"], self.snapshot.closes[-1].closing_price)
        self.fetch_quotes.assert_not_called()

    def test_earlier_range_shows_saved_closes_when_today_is_outside_calendar(self):
        current_day = date(2025, 2, 15)

        views = self.service.get_price_history(
            "DEMO", start=LAST_CLOSE - timedelta(days=1), end=current_day,
            chart=True, as_of=market_time(current_day, 10),
        )

        self.assertIsNone(views.earlier.error)
        self.assertTrue(views.earlier.widget["calendar_coverage_limited"])
        self.assertEqual(views.earlier.widget["closes"], [
            {"date": close.trading_date.isoformat(), "close": float(close.closing_price)}
            for close in self.snapshot.closes[-2:]
        ])
        self.assertIsNone(views.today)
        self.fetch_quotes.assert_not_called()

    def test_earlier_distinguishes_pending_today_close_from_a_history_gap(self):
        views = self.service.get_price_history(
            "DEMO", start=LAST_CLOSE, end=MONDAY, chart=True, as_of=market_time(MONDAY, 16)
        )

        self.assertIsNone(views.earlier.error)
        self.assertTrue(views.earlier.widget["today_close_pending"])
        self.assertNotIn(MONDAY.isoformat(), views.earlier.widget["missing_dates"])
        self.fetch_quotes.assert_not_called()

    def test_default_next_is_tomorrow_in_ist_and_uses_exact_saved_history(self):
        # It is already Monday in IST, although UTC still says Sunday.
        result = self.next_view(as_of=datetime(2025, 2, 2, 20, tzinfo=timezone.utc))

        self.assertIsNone(result.error)
        wire = self.forecast.call_args.args[0]
        self.assertEqual(wire["targets"], [{"date": "2025-02-04", "step": 2}])
        self.assertEqual(wire["snapshot_id"], self.snapshot.snapshot_id)
        self.assertEqual(wire["closes"], [
            {"date": item.trading_date.isoformat(), "close": float(item.closing_price)}
            for item in self.snapshot.closes[-128:]
        ])
        self.assertEqual(result.facts["coverage"], "full")
        self.assertEqual(result.widget["closes"], wire["closes"])
        self.assertEqual(result.widget["bands"], forecast_response(wire)["bands"])
        self.assertNotIn("closes", result.facts)
        self.assertNotIn("bands", result.facts)

    def test_replaying_before_close_excludes_prices_published_later(self):
        self.read_snapshot.return_value = replace(
            self.snapshot,
            data_through_date=MONDAY,
            published_at=market_time(MONDAY, 16, 30),
            closes=(*self.snapshot.closes[1:], DailyClose(MONDAY, Decimal("999"))),
        )

        result = self.next_view(as_of=market_time(MONDAY, 10))

        self.assertIsNone(result.error)
        wire = self.forecast.call_args.args[0]
        self.assertEqual(wire["closes"][-1]["date"], LAST_CLOSE.isoformat())
        self.assertEqual(result.widget["closes"], wire["closes"])

    def test_gap_prevents_forecast_while_earlier_and_today_remain_usable(self):
        self.read_snapshot.return_value = replace(
            self.snapshot,
            closes=tuple(close for close in self.snapshot.closes if close.trading_date != date(2025, 1, 29)),
        )
        as_of = market_time(MONDAY, 10, 5)

        views = self.service.get_price_history(
            "DEMO", start=date(2025, 1, 27), end=LAST_CLOSE, chart=True, include_today=True, as_of=as_of
        )
        result = self.next_view(as_of=as_of)

        self.assertIsNone(views.earlier.error)
        self.assertIn("2025-01-29", views.earlier.widget["missing_dates"])
        self.assertIsNone(views.today.error)
        self.fetch_quotes.assert_called_once()
        self.assertEqual(result.error.code, "price_history_gap")
        self.assertIsNone(result.widget)
        self.forecast.assert_not_called()

    def test_five_requested_sessions_after_close_include_only_steps_two_through_five(self):
        result = self.next_view(as_of=market_time(MONDAY, 16, 29), next_sessions=5)

        self.assertIsNone(result.error)
        self.assertEqual(result.facts["coverage"], "partial")
        self.assertFalse(result.facts["stale"])
        wire = self.forecast.call_args.args[0]
        self.assertEqual(wire["targets"], [
            {"date": date(2025, 2, day).isoformat(), "step": step}
            for day, step in ((4, 2), (5, 3), (6, 4), (7, 5))
        ])
        self.assertEqual(result.widget["bands"], forecast_response(wire)["bands"])

    def test_one_late_close_keeps_forecast_usable_and_marks_it_stale(self):
        result = self.next_view(as_of=market_time(MONDAY, 16, 31))

        self.assertIsNone(result.error)
        self.assertTrue(result.facts["stale"])
        self.assertEqual(result.facts["data_through"], LAST_CLOSE.isoformat())
        self.assertIsNotNone(result.widget)

    def test_two_late_closes_make_forecast_unavailable(self):
        result = self.next_view(as_of=market_time(TUESDAY, 16, 31))

        self.assertEqual(result.error.code, "price_history_stale")
        self.assertIsNone(result.widget)
        self.forecast.assert_not_called()

    def test_explicit_closed_date_returns_labeled_near_term_alternative(self):
        closed = date(2025, 2, 8)

        result = self.next_view(as_of=market_time(MONDAY, 10), dates=(closed,))

        self.assertIsNone(result.error)
        self.assertEqual(result.facts["coverage"], "near_term")
        self.assertEqual(result.facts["requested_dates"], [closed.isoformat()])
        wire = self.forecast.call_args.args[0]
        self.assertEqual(wire["targets"], [
            {"date": date(2025, 2, day).isoformat(), "step": step}
            for step, day in enumerate(range(3, 8), 1)
        ])
        self.assertEqual(result.widget["bands"], forecast_response(wire)["bands"])

    def test_forecast_rejects_mismatched_identity_and_bands(self):
        def alter_identity(payload):
            return forecast_response(payload) | {"snapshot_id": payload["snapshot_id"] + 1}

        def alter_bands(payload):
            response = forecast_response(payload)
            return response | {"bands": [response["bands"][0] | {"date": LAST_CLOSE.isoformat()}]}

        for altered_response in (alter_identity, alter_bands):
            with self.subTest(altered_response=altered_response.__name__):
                self.forecast.side_effect = altered_response

                result = self.next_view(as_of=market_time(MONDAY, 10))

                self.assertIsNotNone(result.error)
                self.assertIsNone(result.widget)

    def test_forecast_service_busy_reports_no_returned_dates(self):
        def busy_response(payload):
            return {
                "status": "busy",
                "request_id": payload["request_id"],
                "snapshot_id": payload["snapshot_id"],
                "data_through": payload["closes"][-1]["date"],
                "error": {"code": "forecast_busy", "message": "The forecast service is busy."},
            }

        self.forecast.side_effect = busy_response

        result = self.next_view(as_of=market_time(MONDAY, 10))

        self.assertEqual(result.status, "busy")
        self.assertEqual(result.error.code, "forecast_busy")
        self.assertEqual(result.facts["requested_dates"], [TUESDAY.isoformat()])
        self.assertFalse(result.facts.get("returned_dates"))
        self.assertIsNone(result.widget)


class AnalysisDemoTests(unittest.TestCase):
    def run_demo(self, *args):
        from scripts import analysis_demo

        output = StringIO()
        with patch.object(sys, "argv", ["analysis_demo", *args]), redirect_stdout(output):
            analysis_demo.main()
        return json.loads(output.getvalue())

    def test_demo_runs_all_views_through_the_private_http_contract(self):
        def respond(request, *, timeout):
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.get_header("Content-type"), "application/json")
            self.assertGreater(timeout, 0)
            wire = json.loads(request.data)
            response = BytesIO(json.dumps(forecast_response(wire)).encode())
            response.status = 200
            response.getcode = lambda: response.status
            return response

        with patch("stock_advisor.analysis.forecast_client.urlopen", side_effect=respond) as opener:
            result = self.run_demo("--forecast-url", "http://forecast.invalid/forecast")

        opener.assert_called_once()
        request = opener.call_args.args[0]
        self.assertEqual(request.full_url, "http://forecast.invalid/forecast")
        self.assertEqual(result["data"], "synthetic")
        self.assertIsNone(result["earlier"]["error"])
        self.assertIsNone(result["today"]["error"])
        self.assertIsNone(result["next"]["error"])
        self.assertEqual(result["next"]["widget"]["closes"], json.loads(request.data)["closes"])

    def test_demo_with_gap_skips_forecast_http_and_preserves_price_views(self):
        with patch("stock_advisor.analysis.forecast_client.urlopen") as opener:
            result = self.run_demo("--gap")

        opener.assert_not_called()
        self.assertIsNone(result["earlier"]["error"])
        self.assertIsNone(result["today"]["error"])
        self.assertEqual(result["next"]["error"]["code"], "price_history_gap")
        self.assertIsNone(result["next"]["widget"])
