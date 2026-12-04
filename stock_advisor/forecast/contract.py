"""Input validation and error codes for the private forecast endpoint."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from math import isfinite


CLOSE_COUNT = 128
MAX_STEP = 5
_UTC_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:Z|\+00:00)",
    re.IGNORECASE,
)


class ForecastError(Enum):
    INVALID_INPUT = (
        400, "failed", "forecast_input_invalid", "The forecast inputs could not be used.",
    )
    UNSUPPORTED_DATES = (
        400, "unavailable", "forecast_dates_unsupported",
        "The selected dates are outside the supported forecast window.",
    )
    BUSY = (503, "busy", "forecast_busy", "The forecast service is busy. Try again.")
    TIMEOUT = (504, "timeout", "forecast_timeout", "The forecast took too long. Try again.")
    FAILED = (500, "failed", "forecast_failed", "The forecast could not be calculated.")


class UnsupportedDates(ValueError):
    """The request contained an integer step outside the supported window."""


@dataclass(frozen=True)
class RequestContext:
    request_id: str | None = None
    snapshot_id: int | None = None
    data_through: date | None = None


@dataclass(frozen=True)
class Target:
    date: date
    step: int


@dataclass(frozen=True)
class ForecastRequest:
    deadline: datetime
    closes: tuple[float, ...]
    targets: tuple[Target, ...]


def request_context(payload: object) -> RequestContext:
    if not isinstance(payload, dict):
        return RequestContext()
    request_id = payload.get("request_id")
    if isinstance(request_id, str) and request_id.strip():
        try:
            request_id.encode("utf-8")
        except UnicodeEncodeError:
            request_id = None
    else:
        request_id = None
    snapshot_id = payload.get("snapshot_id")
    rows = payload.get("closes")
    last_date = None
    if isinstance(rows, list) and rows and isinstance(rows[-1], dict):
        try:
            last_date = _parse_date(rows[-1].get("date"))
        except ValueError:
            pass
    return RequestContext(
        request_id,
        snapshot_id if type(snapshot_id) is int and snapshot_id > 0 else None,
        last_date,
    )


def validate_request(payload: object, context: RequestContext) -> ForecastRequest:
    required_fields = {"request_id", "snapshot_id", "deadline_at", "closes", "targets", "error"}
    if (
        not isinstance(payload, dict)
        or payload.keys() != required_fields
        or payload["error"] is not None
        or context.request_id is None
        or context.snapshot_id is None
    ):
        raise ValueError("Invalid forecast request fields")
    deadline_value = payload["deadline_at"]
    if not isinstance(deadline_value, str) or not _UTC_TIMESTAMP.fullmatch(deadline_value):
        raise ValueError("Deadline must be an RFC 3339 UTC timestamp")
    if deadline_value.lower().endswith("z"):
        deadline_value = deadline_value[:-1] + "+00:00"
    deadline = datetime.fromisoformat(deadline_value)

    rows = payload["closes"]
    if not isinstance(rows, list) or len(rows) != CLOSE_COUNT:
        raise ValueError("Invalid close count")
    previous_date = None
    closes = []
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"date", "close"}:
            raise ValueError("Invalid close row")
        trading_date = _parse_date(row["date"])
        if previous_date is not None and trading_date <= previous_date:
            raise ValueError("Close dates must increase")
        previous_date = trading_date
        value = row["close"]
        if type(value) not in (int, float):
            raise ValueError("Close must be a number")
        price = float(value)
        if not isfinite(price) or price <= 0:
            raise ValueError("Close must be a finite positive number")
        closes.append(price)

    assert previous_date is not None  # A valid request always supplies at least one close.
    targets = _parse_targets(payload["targets"], previous_date)
    return ForecastRequest(deadline, tuple(closes), targets)


def _parse_targets(rows: object, previous_date: date) -> tuple[Target, ...]:
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_STEP:
        raise ValueError("Invalid target count")
    previous_step = 0
    targets = []
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"date", "step"}:
            raise ValueError("Invalid target row")
        trading_date = _parse_date(row["date"])
        step = row["step"]
        if type(step) is not int:
            raise ValueError("Target step must be an integer")
        if not 1 <= step <= MAX_STEP:
            raise UnsupportedDates("Target step is outside the supported window")
        if trading_date <= previous_date or step <= previous_step:
            raise ValueError("Target dates and steps must increase")
        targets.append(Target(trading_date, step))
        previous_date = trading_date
        previous_step = step
    return tuple(targets)


def _parse_date(value: object) -> date:
    if not isinstance(value, str):
        raise ValueError("Trading date must be a string")
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError("Trading date must use YYYY-MM-DD")
    return result
