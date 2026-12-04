import unittest
from datetime import date
from decimal import Decimal
from importlib.util import find_spec
from unittest.mock import patch

from stock_advisor.market_data.catalog import Stock


@unittest.skipUnless(find_spec("yfinance"), "Install yfinance to run the Yahoo adapter checks")
class YahooCloseTests(unittest.TestCase):
    def setUp(self):
        from stock_advisor.market_data import yahoo

        self.yahoo = yahoo
        self.stock = Stock("INFY", "Infosys", "INFY.NS", ())
        self.first_day = date(2025, 1, 20)
        self.last_day = date(2025, 1, 22)
        ticker_patch = patch.object(yahoo.yf, "Ticker")
        self.ticker = ticker_patch.start()
        self.addCleanup(ticker_patch.stop)
        self.history = self.ticker.return_value.history

    def test_fetches_a_range_and_uses_nse_dates_and_close_prices(self):
        from stock_advisor.market_data.repository import DailyClose

        self.history.return_value = self.frame(
            ["2025-01-19T18:30Z", "2025-01-20T18:30Z", "2025-01-21T18:30Z"],
            [1350.125, 1000, 1488.5],
            adjusted=[100, 101, 102],
        )

        closes = self.yahoo.fetch_yahoo_closes(
            self.stock, (self.last_day, self.first_day), timeout=3.5
        )

        self.ticker.assert_called_once_with("INFY.NS")
        self.history.assert_called_once()
        options = self.history.call_args.kwargs
        self.assertEqual(options["start"], "2025-01-20")
        self.assertEqual(options["end"], "2025-01-23")
        self.assertEqual(options["interval"], "1d")
        self.assertEqual(options["timeout"], 3.5)
        self.assertFalse(options["auto_adjust"])
        self.assertFalse(options["repair"])
        self.assertTrue(options["actions"])
        self.assertEqual(
            closes,
            (
                DailyClose(self.first_day, Decimal("1350.125")),
                DailyClose(self.last_day, Decimal("1488.5")),
            ),
        )

    def test_empty_request_skips_yahoo(self):
        self.assertEqual(self.yahoo.fetch_yahoo_closes(self.stock, ()), ())
        self.ticker.assert_not_called()

    def test_empty_and_partial_responses_raise_yahoo_data_error(self):
        for days, prices in (([], []), (["2025-01-19T18:30Z"], [1350.125])):
            with self.subTest(days=days):
                self.history.return_value = self.frame(days, prices)
                with self.assertRaises(self.yahoo.YahooDataError):
                    self.yahoo.fetch_yahoo_closes(self.stock, (self.first_day, self.last_day))

    def test_duplicate_or_invalid_prices_raise_yahoo_data_error(self):
        timestamp = "2025-01-19T18:30Z"
        for prices in ([1350, 1350], [float("nan")], [float("inf")], [0], [-1]):
            with self.subTest(prices=prices):
                self.history.return_value = self.frame([timestamp] * len(prices), prices)
                with self.assertRaises(self.yahoo.YahooDataError):
                    self.yahoo.fetch_yahoo_closes(self.stock, (self.first_day,))

    def test_split_on_an_interstitial_trading_date_blocks_the_batch(self):
        self.history.return_value = self.frame(
            ["2025-01-19T18:30Z", "2025-01-20T18:30Z", "2025-01-21T18:30Z"],
            [1350, 675, 710],
            splits=[0, 2, 0],
        )

        with self.assertRaisesRegex(self.yahoo.YahooDataError, "(?i)split"):
            self.yahoo.fetch_yahoo_closes(self.stock, (self.first_day, self.last_day))

    def test_rate_limit_and_timeout_are_wrapped(self):
        from yfinance.exceptions import YFRateLimitError

        for error in (TimeoutError("test timeout"), YFRateLimitError()):
            with self.subTest(error=type(error).__name__):
                self.history.side_effect = error
                with self.assertRaises(self.yahoo.YahooDataError) as result:
                    self.yahoo.fetch_yahoo_closes(self.stock, (self.first_day,))
                self.assertIs(result.exception.__cause__, error)

    @staticmethod
    def frame(timestamps, prices, *, adjusted=None, splits=None):
        import pandas as pd

        data = {"Close": prices}
        if adjusted is not None:
            data["Adj Close"] = adjusted
        if splits is not None:
            data["Stock Splits"] = splits
        return pd.DataFrame(data, index=pd.to_datetime(timestamps, utc=True))
