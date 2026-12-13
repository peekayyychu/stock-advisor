"""HTTP transport and response validation for the private forecast service."""

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPException
from math import isfinite
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from stock_advisor.forecast.contract import ForecastError
from stock_advisor.market_data.today import ErrorDetail


@dataclass(frozen=True)
class ForecastHttpClient:
    url: str

    def __call__(self, payload: dict) -> dict:
        deadline = datetime.fromisoformat(payload["deadline_at"])
        remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
        if remaining <= 0:
            raise ForecastClientError(ForecastError.TIMEOUT)
        request = Request(
            self.url, data=json.dumps(payload, allow_nan=False).encode(),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            try:
                response = urlopen(request, timeout=remaining)
            except HTTPError as exc:
                response = exc
            with response:
                status = response.getcode()
                body = response.read(16_385)
            if len(body) > 16_384:
                raise ValueError("Forecast response is too large")
            if datetime.now(timezone.utc) >= deadline:
                raise ForecastClientError(ForecastError.TIMEOUT)
            result = json.loads(body)
            if isinstance(result, dict) and result.get("status") == "success" and status != 200:
                raise ValueError("Forecast success must have a successful HTTP status")
        except (OSError, ValueError, HTTPException) as exc:
            cause = exc.reason if isinstance(exc, URLError) else exc
            error = ForecastError.TIMEOUT if isinstance(cause, TimeoutError) else ForecastError.FAILED
            raise ForecastClientError(error) from exc
        return result


class ForecastClientError(RuntimeError):
    def __init__(self, error: ForecastError) -> None:
        _, self.status, code, message = error.value
        super().__init__(message)
        self.detail = ErrorDetail(code, message)


def validate_forecast_result(result: object, payload: dict) -> dict:
    if (
        not isinstance(result, dict)
        or result.get("request_id") != payload["request_id"]
        or type(result.get("snapshot_id")) is not int
        or result["snapshot_id"] != payload["snapshot_id"]
        or result.get("data_through") != payload["closes"][-1]["date"]
    ):
        raise ForecastClientError(ForecastError.FAILED)
    if result.get("status") != "success":
        detail = result.get("error")
        if isinstance(detail, dict):
            for error in ForecastError:
                _, status, code, _ = error.value
                if detail.get("code") == code and result.get("status") == status:
                    raise ForecastClientError(error)
        raise ForecastClientError(ForecastError.FAILED)
    if (
        "error" not in result or result["error"] is not None or result.get("currency") != "INR"
        or not all(isinstance(result.get(key), str) and result[key] for key in (
            "method", "method_version", "preprocessing_version"
        ))
        or (result.get("model_revision") is not None and not isinstance(result["model_revision"], str))
    ):
        raise ForecastClientError(ForecastError.FAILED)
    bands = result.get("bands")
    targets = payload["targets"]
    if not isinstance(bands, list) or len(bands) != len(targets):
        raise ForecastClientError(ForecastError.FAILED)
    checked_bands = []
    for band, target in zip(bands, targets):
        if not isinstance(band, dict) or band.get("date") != target["date"]:
            raise ForecastClientError(ForecastError.FAILED)
        keys = ("lower", "middle", "upper")
        values = [band.get(key) for key in keys]
        try:
            valid_numbers = all(type(value) in (int, float) and isfinite(value) for value in values)
        except OverflowError:
            valid_numbers = False
        if not valid_numbers or not 0 <= values[0] <= values[1] <= values[2]:
            raise ForecastClientError(ForecastError.FAILED)
        checked_bands.append({"date": target["date"], **dict(zip(keys, values))})
    return {**result, "bands": checked_bands}
