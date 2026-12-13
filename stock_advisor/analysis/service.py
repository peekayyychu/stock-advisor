"""Deterministic Earlier, Today and Next tools for chat and local runs."""

from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from psycopg import Error as DatabaseError

from stock_advisor.market_data.calendar import (
    CalendarCoverageError, NSE_TIMEZONE, TradingCalendar, TradingSession,
)
from stock_advisor.market_data.catalog import Stock, StockCatalog
from stock_advisor.market_data.refresh import DEFAULT_PUBLICATION_GRACE
from stock_advisor.market_data.repository import DailyClose, PriceSnapshot
from stock_advisor.market_data.today import ErrorDetail, QuoteBatch, SnapshotReader, get_today_price

from .forecast import ForecastUnavailable, plan_forecast
from .forecast_client import ForecastClientError, validate_forecast_result


@dataclass(frozen=True)
class AnalysisResult:
    view: str
    status: str
    facts: dict
    widget: dict | None = None
    error: ErrorDetail | None = None


@dataclass(frozen=True)
class HistoryResults:
    earlier: AnalysisResult
    today: AnalysisResult | None = None


class AnalysisService:
    def __init__(
        self,
        *,
        catalog: StockCatalog,
        calendar: TradingCalendar,
        read_snapshot: SnapshotReader,
        fetch_quotes: Callable[[Stock, tuple[TradingSession, ...], datetime], QuoteBatch],
        forecast: Callable[[dict], object],
    ) -> None:
        self.catalog = catalog
        self.calendar = calendar
        self.read_snapshot = read_snapshot
        self.fetch_quotes = fetch_quotes
        self.forecast = forecast

    def get_price_history(
        self, ticker: str, *, start: date, as_of: datetime, end: date | None = None,
        chart: bool | None = None, include_today: bool = False,
        split_ex_dates: Sequence[date] = (),
    ) -> HistoryResults:
        _require_aware(as_of)
        end = start if end is None else end
        if start > end:
            raise ValueError("The history range must start on or before its end date")
        earlier = self._get_earlier(ticker, start, end, as_of, chart, split_ex_dates)
        today = self.get_current_price(ticker, as_of=as_of, split_ex_dates=split_ex_dates) if include_today else None
        return HistoryResults(earlier, today)

    def get_current_price(
        self, ticker: str, *, as_of: datetime, split_ex_dates: Sequence[date] = (),
    ) -> AnalysisResult:
        current = get_today_price(
            ticker, catalog=self.catalog, calendar=self.calendar, read_snapshot=self.read_snapshot,
            fetch_quotes=self.fetch_quotes, as_of=as_of, split_ex_dates=split_ex_dates,
        )
        facts = {
            "ticker": current.ticker, "currency": current.currency,
            "market_status": current.market_status, "price_label": current.price_label,
            "price": current.price,
            "trading_date": current.trading_date,
            "observed_at": current.observed_at,
            "session_close_at": current.session_close_at,
            "fallback_reason": current.fallback_reason,
            "change": asdict(current.change) if current.change is not None else None,
        }
        return AnalysisResult("today", "unavailable" if current.error else "success", facts, error=current.error)

    def get_forecast(
        self, ticker: str, *, as_of: datetime, deadline_at: datetime,
        dates: Sequence[date] | None = None, next_sessions: int | None = None,
        split_ex_dates: Sequence[date] = (),
    ) -> AnalysisResult:
        _require_aware(as_of)
        _require_aware(deadline_at)
        if dates is not None and (not dates or next_sessions is not None):
            raise ValueError("Specify a nonempty list of dates or a session count")
        if next_sessions is not None and (type(next_sessions) is not int or next_sessions < 1):
            raise ValueError("The forecast session count must be a positive integer")
        stock = self.catalog.lookup_stock(ticker)
        if stock is None:
            return _unavailable("next", _stock_facts(ticker), "ticker_unsupported", "That NSE ticker is unsupported.")
        facts = _stock_facts(stock.ticker)
        try:
            snapshot = self._read(stock, as_of, split_ex_dates)
        except DatabaseError:
            return _unavailable("next", facts, "price_history_unavailable", "The saved price history could not be read.")
        except CalendarCoverageError:
            return _calendar_unavailable("next", facts)
        if snapshot is None:
            return _unavailable("next", facts, "price_history_insufficient", "A forecast needs 128 saved daily closes.")
        try:
            plan = plan_forecast(snapshot, self.calendar, as_of, dates, next_sessions)
        except ForecastUnavailable as exc:
            if exc.data_through is not None:
                facts["data_through"] = exc.data_through.isoformat()
            return _unavailable("next", facts, exc.code, str(exc))

        closes = [_close_row(close) for close in plan.closes]
        facts.update(
            data_through=closes[-1]["date"], requested_dates=[day.isoformat() for day in plan.requested_dates],
            stale=plan.stale,
        )
        payload = {
            "request_id": uuid4().hex, "snapshot_id": snapshot.snapshot_id,
            "deadline_at": deadline_at.astimezone(timezone.utc).isoformat(),
            "closes": closes, "targets": [
                {"date": target.date.isoformat(), "step": target.step} for target in plan.targets
            ], "error": None,
        }
        try:
            result = validate_forecast_result(self.forecast(payload), payload)
        except ForecastClientError as exc:
            return AnalysisResult("next", exc.status, facts, error=exc.detail)
        facts.update(
            returned_dates=[target.date.isoformat() for target in plan.targets],
            coverage=plan.coverage, coverage_note=plan.coverage_note,
        )
        last_close_method = result["method"] == "last_close"
        widget = {
            "type": "forecast", **facts, "closes": closes, "bands": result["bands"],
            "method": result["method"], "method_version": result["method_version"],
            "model_revision": result.get("model_revision"), "preprocessing_version": result["preprocessing_version"],
            "series_labels": {
                "closes": "Verified closes", "middle": "Middle estimate",
                "range": "Historical-move range" if last_close_method else "Forecast range",
            },
            "range_explanation": (
                "The middle estimate is the last verified close. The range uses the 80th percentile "
                "of absolute historical moves over the same number of sessions."
                if last_close_method else None
            ),
            "error": None,
        }
        return AnalysisResult("next", "success", facts, widget)

    def _read(self, stock: Stock, as_of: datetime, split_ex_dates: Sequence[date]) -> PriceSnapshot | None:
        today = as_of.astimezone(NSE_TIMEZONE).date()
        effective = {day for day in split_ex_dates if day < today}
        if today in split_ex_dates:
            session = self.calendar.session_on(today)
            if session is not None and session.open_at <= as_of:
                effective.add(today)
        return self.read_snapshot(stock.ticker, effective_split_dates=tuple(sorted(effective)))

    def _get_earlier(
        self, ticker: str, start: date, end: date, as_of: datetime,
        chart: bool | None, split_ex_dates: Sequence[date],
    ) -> AnalysisResult:
        stock = self.catalog.lookup_stock(ticker)
        facts = _stock_facts(stock.ticker if stock else ticker)
        facts.update(start=start.isoformat(), end=end.isoformat())
        if stock is None:
            return _unavailable("earlier", facts, "ticker_unsupported", "That NSE ticker is unsupported.")
        if start == end:
            facts["date"] = start.isoformat()
            try:
                session = self.calendar.session_on(start)
            except CalendarCoverageError:
                return _calendar_unavailable("earlier", facts)
            if session is None:
                return _unavailable("earlier", facts, "market_closed_on_date", "The NSE market was closed on that date.")
            if session.close_at > as_of:
                return _unavailable("earlier", facts, "close_pending", "The trading session has not closed yet.")
        try:
            snapshot = self._read(stock, as_of, split_ex_dates)
            local_date = as_of.astimezone(NSE_TIMEZONE).date()
            includes_today = start <= local_date <= end
            calendar_covers_today = self.calendar.coverage_start <= local_date <= self.calendar.coverage_end
            current_session = (
                self.calendar.session_on(local_date) if includes_today and calendar_covers_today else None
            )
        except DatabaseError:
            return _unavailable("earlier", facts, "price_history_unavailable", "The saved price history could not be read.")
        except CalendarCoverageError:
            return _calendar_unavailable("earlier", facts)
        if snapshot is None:
            return _unavailable("earlier", facts, "price_history_unavailable", "No verified closes are saved for this stock.")
        completed_through = local_date
        if includes_today and not calendar_covers_today or (
            current_session is not None and current_session.close_at > as_of
        ):
            completed_through = local_date - timedelta(days=1)
        closes = tuple(close for close in snapshot.closes if start <= close.trading_date <= min(end, completed_through))
        today_close_pending = (
            current_session is not None and current_session.close_at + DEFAULT_PUBLICATION_GRACE > as_of
            and all(close.trading_date != local_date for close in closes)
        )
        facts["today_close_pending"] = today_close_pending
        if not closes:
            if today_close_pending:
                return _unavailable("earlier", facts, "close_pending", "Today's verified close is pending publication.")
            return _unavailable("earlier", facts, "price_history_unavailable", "No verified close is saved for the requested dates.")
        if start == end and chart is not True:
            facts["close"] = closes[0].closing_price
            return AnalysisResult("earlier", "success", facts)
        return self._earlier_range(snapshot, closes, start, end, completed_through, as_of, chart, facts)

    def _earlier_range(
        self, snapshot: PriceSnapshot, closes: tuple[DailyClose, ...], start: date, end: date,
        completed_through: date, as_of: datetime, chart: bool | None, facts: dict,
    ) -> AnalysisResult:
        earliest = snapshot.closes[0].trading_date
        first_checked = max(start, earliest, self.calendar.coverage_start)
        last_checked = min(end, completed_through, self.calendar.coverage_end)
        sessions = self.calendar.sessions_between(first_checked, last_checked) if first_checked <= last_checked else ()
        returned = {close.trading_date for close in closes}
        missing = [session.trading_date.isoformat() for session in sessions
                   if session.close_at + DEFAULT_PUBLICATION_GRACE <= as_of and session.trading_date not in returned]
        facts.update(
            first_returned=closes[0].trading_date.isoformat(), data_through=closes[-1].trading_date.isoformat(),
            missing_close_count=len(missing), saved_history_start=earliest.isoformat(),
            starts_before_saved_history=start < earliest,
            calendar_coverage_limited=(start < self.calendar.coverage_start or end > self.calendar.coverage_end),
            extends_past_completed_sessions=end > completed_through,
        )
        if chart is False:
            facts.update(first_close=float(closes[0].closing_price), last_close=float(closes[-1].closing_price))
            return AnalysisResult("earlier", "success", facts)
        widget = {"type": "history", **facts, "closes": [_close_row(close) for close in closes],
                  "missing_dates": missing, "error": None}
        return AnalysisResult("earlier", "success", facts, widget)


def _require_aware(instant: datetime) -> None:
    if instant.utcoffset() is None:
        raise ValueError("Analysis timestamps require a timezone offset")


def _stock_facts(ticker: str) -> dict:
    return {"ticker": ticker.strip().upper(), "currency": "INR"}


def _close_row(close: DailyClose) -> dict:
    return {"date": close.trading_date.isoformat(), "close": float(close.closing_price)}


def _unavailable(view: str, facts: dict, code: str, message: str) -> AnalysisResult:
    return AnalysisResult(view, "unavailable", facts, error=ErrorDetail(code, message))


def _calendar_unavailable(view: str, facts: dict) -> AnalysisResult:
    return _unavailable(view, facts, "calendar_unavailable", "The NSE calendar does not cover the needed dates.")
