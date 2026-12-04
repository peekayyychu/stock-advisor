"""Lookup supported stocks by their exact NSE ticker."""

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class Stock:
    ticker: str
    company_name: str
    provider_symbol: str
    nicknames: tuple[str, ...]


class StockCatalog:
    def __init__(self, stocks: dict[str, Stock]) -> None:
        self._stocks = stocks.copy()

    @classmethod
    def from_csv(cls, path: Path) -> "StockCatalog":
        stocks: dict[str, Stock] = {}
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            expected_fields = ["company_name", "nicknames", "provider_symbol", "ticker"]
            if sorted(reader.fieldnames or ()) != expected_fields:
                raise ValueError(f"{path}: invalid stock catalog columns")

            for row in reader:
                if None in row or any(value is None for value in row.values()):
                    raise ValueError(f"{path}:{reader.line_num}: invalid stock record")
                ticker = row["ticker"].strip().upper()
                company_name = row["company_name"].strip()
                provider_symbol = row["provider_symbol"].strip()
                if not ticker or not company_name or not provider_symbol:
                    raise ValueError(f"{path}:{reader.line_num}: incomplete stock record")
                if ticker in stocks:
                    raise ValueError(f"{path}:{reader.line_num}: duplicate ticker {ticker}")
                nicknames = tuple(
                    name.strip() for name in row["nicknames"].split("|") if name.strip()
                )
                stocks[ticker] = Stock(ticker, company_name, provider_symbol, nicknames)
        return cls(stocks)

    def lookup_stock(self, ticker: str) -> Optional[Stock]:
        return self._stocks.get(ticker.strip().upper())
