"""Choose forecast targets and preserve the snapshot used to calculate them."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from stock_advisor.forecast.contract import CLOSE_COUNT, MAX_STEP, Target
from stock_advisor.market_data.calendar import (
    CalendarCoverageError, NSE_TIMEZONE, TradingCalendar, TradingSession,
)
from stock_advisor.market_data.refresh import DEFAULT_PUBLICATION_GRACE
from stock_advisor.market_data.repository import DailyClose, PriceSnapshot


class ForecastUnavailable(ValueError):
    def __init__(self, code: str, message: str, data_through: date | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.data_through = data_through


@dataclass(frozen=True)
class ForecastPlan:
    closes: tuple[DailyClose, ...]
    targets: tuple[Target, ...]
    requested_dates: tuple[date, ...]
    coverage: str
    coverage_note: str | None
    stale: bool


def plan_forecast(
    snapshot: PriceSnapshot,
    calendar: TradingCalendar,
    as_of: datetime,
    dates: Sequence[date] | None,
    next_sessions: int | None,
) -> ForecastPlan:
    today = as_of.astimezone(NSE_TIMEZONE).date()
    data_through = None
    try:
        current_session = calendar.session_on(today)
        closes = tuple(
            close for close in snapshot.closes
            if close.trading_date < today or (
                close.trading_date == today and current_session is not None
                and current_session.close_at <= as_of
            )
        )[-CLOSE_COUNT:]
        data_through = closes[-1].trading_date if closes else None
        _check_window(snapshot, closes, calendar, data_through)
        assert data_through is not None
        later_sessions = calendar.sessions_between(data_through, calendar.coverage_end)[1:]
        late_count = sum(
            session.close_at + DEFAULT_PUBLICATION_GRACE <= as_of for session in later_sessions
        )
        if late_count >= 2:
            raise ForecastUnavailable(
                "price_history_stale", "At least two trading closes are overdue.", data_through
            )
        eligible = tuple(
            Target(session.trading_date, step)
            for step, session in enumerate(later_sessions[:MAX_STEP], start=1)
            if session.close_at > as_of
        )
        requested = _requested_dates(today, later_sessions, as_of, dates, next_sessions)
        matching = tuple(target for target in eligible if target.date in requested)
        if len(later_sessions) < MAX_STEP and len(matching) != len(requested):
            raise CalendarCoverageError("The calendar does not establish the full forecast window.")
        if not eligible:
            raise ForecastUnavailable(
                "forecast_dates_unavailable", "No eligible future close remains in the forecast window.",
                data_through,
            )
        if len(matching) == len(requested):
            return ForecastPlan(closes, matching, requested, "full", None, late_count == 1)

        covered = {target.date for target in matching}
        omitted = tuple(day for day in requested if day not in covered)
        note = _coverage_note(omitted, calendar, as_of)
        return ForecastPlan(
            closes, matching or eligible, requested, "partial" if matching else "near_term",
            note, late_count == 1,
        )
    except CalendarCoverageError as exc:
        raise ForecastUnavailable(
            "calendar_unavailable", "The NSE calendar does not cover the dates needed for this forecast.",
            data_through,
        ) from exc


def _check_window(
    snapshot: PriceSnapshot,
    closes: tuple[DailyClose, ...],
    calendar: TradingCalendar,
    data_through: date | None,
) -> None:
    if not snapshot.splits_verified:
        raise ForecastUnavailable(
            "stock_split_pending", "The saved prices are awaiting stock split verification.", data_through
        )
    if len(closes) < CLOSE_COUNT:
        raise ForecastUnavailable(
            "price_history_insufficient", "A forecast needs 128 saved daily closes.", data_through
        )
    assert data_through is not None
    expected = tuple(
        session.trading_date
        for session in calendar.sessions_between(closes[0].trading_date, data_through)
    )
    if tuple(close.trading_date for close in closes) != expected:
        raise ForecastUnavailable(
            "price_history_gap", "A required trading day's closing price is missing.", data_through
        )


def _requested_dates(
    today: date,
    later_sessions: tuple[TradingSession, ...],
    as_of: datetime,
    dates: Sequence[date] | None,
    next_sessions: int | None,
) -> tuple[date, ...]:
    if dates is not None:
        return tuple(sorted(set(dates)))
    if next_sessions is None:
        return (today + timedelta(days=1),)
    upcoming = tuple(session.trading_date for session in later_sessions if session.close_at > as_of)
    if len(upcoming) < next_sessions:
        raise CalendarCoverageError("The calendar does not cover the requested number of sessions.")
    return upcoming[:next_sessions]


def _coverage_note(dates: tuple[date, ...], calendar: TradingCalendar, as_of: datetime) -> str:
    if len(dates) == 1:
        day = dates[0]
        if calendar.coverage_start <= day <= calendar.coverage_end:
            session = calendar.session_on(day)
            if session is None:
                return f"The NSE market is closed on {day.isoformat()}."
            if session.close_at <= as_of:
                return f"The session on {day.isoformat()} has already ended."
        return f"{day.isoformat()} falls outside the available forecast window."
    return "Some requested dates fall outside the available future trading sessions."
