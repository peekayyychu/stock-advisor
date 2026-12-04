"""A bounded schedule of NSE trading sessions in exchange-local time."""

import csv
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo


NSE_TIMEZONE = ZoneInfo("Asia/Kolkata")


class CalendarCoverageError(LookupError):
    """The schedule cannot establish whether a date is a trading day."""


@dataclass(frozen=True)
class TradingSession:
    trading_date: date
    open_at: datetime
    close_at: datetime

    def is_open_at(self, instant: datetime) -> bool:
        if instant.utcoffset() is None:
            raise ValueError("Trading session checks require a timezone-aware instant")
        return self.open_at <= instant < self.close_at


class TradingCalendar:
    def __init__(self, days: dict[date, Optional[TradingSession]]) -> None:
        if not days:
            raise ValueError("Trading calendar is empty")
        self.coverage_start = min(days)
        self.coverage_end = max(days)
        if len(days) != (self.coverage_end - self.coverage_start).days + 1:
            raise ValueError("Trading calendar must explicitly cover every date in its range")
        self._days = dict(sorted(days.items()))

    @classmethod
    def from_csv(cls, path: Path) -> "TradingCalendar":
        days: dict[date, Optional[TradingSession]] = {}
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if sorted(reader.fieldnames or ()) != ["close_local", "date", "open_local"]:
                raise ValueError(f"{path}: invalid trading calendar columns")

            for row in reader:
                try:
                    if None in row or any(value is None for value in row.values()):
                        raise ValueError("invalid calendar record")
                    trading_date = date.fromisoformat(row["date"])
                    if trading_date in days:
                        raise ValueError(f"duplicate trading calendar date {trading_date}")
                    days[trading_date] = _parse_session(
                        trading_date, row["open_local"], row["close_local"]
                    )
                except ValueError as exc:
                    raise ValueError(f"{path}:{reader.line_num}: {exc}") from exc
        return cls(days)

    def session_on(self, trading_date: date) -> Optional[TradingSession]:
        try:
            return self._days[trading_date]
        except KeyError:
            raise CalendarCoverageError(
                f"No trading calendar coverage for {trading_date}. "
                f"Available dates are {self.coverage_start} through {self.coverage_end}."
            ) from None

    def sessions_between(self, start: date, end: date) -> tuple[TradingSession, ...]:
        """Return sessions in the inclusive date range, ordered oldest first."""
        if start > end:
            raise ValueError("Trading calendar range must start on or before its end date")
        self.session_on(start)
        self.session_on(end)
        return tuple(
            session
            for trading_date, session in self._days.items()
            if start <= trading_date <= end and session is not None
        )


def _parse_session(
    trading_date: date, open_local: str, close_local: str
) -> Optional[TradingSession]:
    if not open_local and not close_local:
        return None
    if not open_local or not close_local:
        raise ValueError("a trading session needs both opening and closing times")
    opens = time.fromisoformat(open_local)
    closes = time.fromisoformat(close_local)
    if opens.tzinfo is not None or closes.tzinfo is not None:
        raise ValueError("session times must be local to NSE without an offset")
    if opens >= closes:
        raise ValueError("a trading session must close after it opens")
    return TradingSession(
        trading_date,
        datetime.combine(trading_date, opens, NSE_TIMEZONE),
        datetime.combine(trading_date, closes, NSE_TIMEZONE),
    )
