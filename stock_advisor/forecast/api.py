"""Private HTTP entry point for the forecast calculation."""

import asyncio
import json
import logging
from datetime import datetime, timezone
from math import isfinite
from threading import Event, Lock

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from .baseline import forecast_last_close
from .contract import (
    ForecastError,
    ForecastRequest,
    RequestContext,
    UnsupportedDates,
    request_context,
    validate_request,
)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_LOGGER = logging.getLogger(__name__)
_BODY_LIMIT = 32 * 1024
_CALCULATION_SLOT = Lock()


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/forecast")
async def forecast(request: Request) -> JSONResponse:
    context = RequestContext()
    try:
        payload = await _read_json(request)
        context = request_context(payload)
        forecast_input = validate_request(payload, context)
    except UnsupportedDates:
        return _error(context, ForecastError.UNSUPPORTED_DATES)
    except (ClientDisconnect, OverflowError, RecursionError, ValueError):
        return _error(context, ForecastError.INVALID_INPUT)

    if _seconds_remaining(forecast_input) <= 0:
        return _error(context, ForecastError.TIMEOUT)
    if not _CALCULATION_SLOT.acquire(blocking=False):
        return _error(context, ForecastError.BUSY)

    started = Event()
    try:
        future = asyncio.get_running_loop().run_in_executor(None, _calculate, forecast_input, started)
    except RuntimeError:
        _CALCULATION_SLOT.release()
        _LOGGER.exception("Could not start forecast calculation")
        return _error(context, ForecastError.FAILED)

    # A deadline or cancelled request stops waiting. The worker owns the slot until it exits.
    done, _ = await asyncio.wait((future,), timeout=max(0.0, _seconds_remaining(forecast_input)))
    if not done or _seconds_remaining(forecast_input) <= 0:
        return _error(context, ForecastError.TIMEOUT, started.is_set())
    bands = future.result()
    if bands is None:
        return _error(context, ForecastError.FAILED, started.is_set())
    return JSONResponse({
        **_result_fields(context, "success", method_ran=True),
        "currency": "INR",
        "bands": bands,
        "error": None,
    })


async def _read_json(request: Request) -> object:
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if content_type != "application/json":
        raise ValueError("Forecast requests must use application/json")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _BODY_LIMIT:
            raise ValueError("Forecast request body is too large")
        body.extend(chunk)
    return json.loads(body.decode("utf-8"), object_pairs_hook=_distinct_json_fields)


def _distinct_json_fields(fields: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in fields:
        if key in result:
            raise ValueError("Duplicate field in forecast request")
        result[key] = value
    return result


def _calculate(forecast_input: ForecastRequest, started: Event) -> list[dict[str, str | float]] | None:
    try:
        if _seconds_remaining(forecast_input) <= 0:
            return None
        started.set()
        horizon = forecast_input.targets[-1].step
        forecast_bands = forecast_last_close(forecast_input.closes, horizon)
        if len(forecast_bands) != horizon:
            raise ValueError("Forecast returned the wrong number of bands")
        for lower, middle, upper in forecast_bands:
            values = (lower, middle, upper)
            if not all(type(value) in (int, float) and isfinite(value) for value in values):
                raise ValueError("Forecast returned invalid band values")
            if not lower <= middle <= upper:
                raise ValueError("Forecast returned an unordered band")

        bands = []
        for target in forecast_input.targets:
            lower, middle, upper = forecast_bands[target.step - 1]
            bands.append({
                "date": target.date.isoformat(), "lower": lower, "middle": middle, "upper": upper,
            })
        return bands
    except Exception:
        _LOGGER.exception("Forecast calculation failed")
        return None
    finally:
        _CALCULATION_SLOT.release()


def _seconds_remaining(forecast_input: ForecastRequest) -> float:
    return (forecast_input.deadline - datetime.now(timezone.utc)).total_seconds()


def _error(context: RequestContext, error: ForecastError, method_ran: bool = False) -> JSONResponse:
    http_status, status, code, message = error.value
    return JSONResponse(
        {**_result_fields(context, status, method_ran), "error": {"code": code, "message": message}},
        status_code=http_status,
    )


def _result_fields(context: RequestContext, status: str, method_ran: bool) -> dict[str, str | int | None]:
    return {
        "status": status,
        "request_id": context.request_id,
        "snapshot_id": context.snapshot_id,
        "method": "last_close" if method_ran else None,
        "method_version": "1" if method_ran else None,
        "model_revision": None,
        "preprocessing_version": "1" if method_ran else None,
        "data_through": context.data_through.isoformat() if context.data_through else None,
    }
