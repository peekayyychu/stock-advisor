import asyncio
import json
import unittest
from contextlib import suppress
from datetime import date, datetime, timedelta, timezone
from importlib.util import find_spec
from threading import Event
from unittest.mock import patch


HAS_FORECAST_DEPENDENCIES = find_spec("fastapi") and find_spec("httpx")
CALCULATION = "stock_advisor.forecast.api.forecast_last_close"


@unittest.skipUnless(HAS_FORECAST_DEPENDENCIES, "Install FastAPI and httpx for forecast API tests")
class ForecastApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from httpx import ASGITransport, AsyncClient

        from stock_advisor.forecast.api import app

        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(self.client.aclose)

    @staticmethod
    def request(deadline_seconds=30):
        first = date(2025, 1, 1)
        days = [
            first + timedelta(days=offset)
            for offset in range(190)
            if (first + timedelta(days=offset)).weekday() < 5
        ][:128]
        closes = [
            {"date": day.isoformat(), "close": 200 * 1.01**index}
            for index, day in enumerate(days)
        ]
        targets = [
            {"date": (days[-1] + timedelta(days=step + 1)).isoformat(), "step": step}
            for step in (2, 5)
        ]
        deadline = datetime.now(timezone.utc) + timedelta(seconds=deadline_seconds)
        return {
            "request_id": "forecast-api-test",
            "snapshot_id": 42,
            "deadline_at": deadline.isoformat().replace("+00:00", "Z"),
            "closes": closes,
            "targets": targets,
            "error": None,
        }

    def assert_error(self, response, http_status, status, code, request=None):
        self.assertEqual(response.status_code, http_status, response.text)
        body = response.json()
        self.assertEqual(body["status"], status)
        self.assertEqual(set(body["error"]), {"code", "message"})
        self.assertEqual(body["error"]["code"], code)
        self.assertTrue(body["error"]["message"])
        self.assertNotIn("bands", body)
        self.assertNotIn("currency", body)
        if request is not None:
            self.assertEqual(body["request_id"], request["request_id"])
            self.assertEqual(body["snapshot_id"], request["snapshot_id"])
            self.assertEqual(body["data_through"], request["closes"][-1]["date"])
        return body

    async def test_health_endpoint(self):
        response = await self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)

    async def test_forecast_returns_bands_for_supplied_dates_and_steps(self):
        payload = self.request()
        response = await self.client.post("/forecast", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["status"], "success")
        self.assertIsNone(body["error"])
        self.assertEqual(body["request_id"], payload["request_id"])
        self.assertEqual(body["snapshot_id"], payload["snapshot_id"])
        self.assertEqual(body["data_through"], payload["closes"][-1]["date"])
        self.assertEqual(body["method"], "last_close")
        self.assertEqual(body["method_version"], "1")
        self.assertIsNone(body["model_revision"])
        self.assertEqual(body["preprocessing_version"], "1")
        self.assertEqual(body["currency"], "INR")
        self.assertEqual(
            [band["date"] for band in body["bands"]],
            [target["date"] for target in payload["targets"]],
        )

        last_close = payload["closes"][-1]["close"]
        for band, target in zip(body["bands"], payload["targets"]):
            # Every historical move for a given step has the same relative size.
            radius = last_close * (1.01**target["step"] - 1)
            self.assertAlmostEqual(band["lower"], last_close - radius)
            self.assertAlmostEqual(band["middle"], last_close)
            self.assertAlmostEqual(band["upper"], last_close + radius)

    async def test_invalid_inputs_fail_before_calculation(self):
        payload = self.request()
        closes = payload["closes"]
        targets = payload["targets"]
        invalid_cases = {
            "omitted error": {key: value for key, value in payload.items() if key != "error"},
            "non-null error": payload | {"error": {"code": "prior_error"}},
            "wrong close count": payload | {"closes": closes[1:]},
            "out-of-order closes": payload | {"closes": [closes[1], closes[0], *closes[2:]]},
            "boolean price": payload | {"closes": [closes[0] | {"close": True}, *closes[1:]]},
            "string price": payload | {"closes": [closes[0] | {"close": "20"}, *closes[1:]]},
            "zero price": payload | {"closes": [closes[0] | {"close": 0}, *closes[1:]]},
            "out-of-range price": payload | {"closes": [closes[0] | {"close": 10**400}, *closes[1:]]},
            "noncanonical date": payload | {"closes": [closes[0] | {"date": "20250101"}, *closes[1:]]},
            "naive deadline": payload | {"deadline_at": "2025-06-30T12:00:00"},
            "non-UTC deadline": payload | {"deadline_at": "2025-06-30T12:00:00+05:30"},
            "repeated target step": payload | {"targets": [targets[0], targets[1] | {"step": 2}]},
            "out-of-order targets": payload | {"targets": list(reversed(targets))},
            "empty targets": payload | {"targets": []},
            "target overlaps history": payload | {"targets": [{"date": closes[-1]["date"], "step": 1}]},
        }
        with patch(CALCULATION) as calculate:
            for label, invalid in invalid_cases.items():
                with self.subTest(label=label):
                    response = await self.client.post("/forecast", json=invalid)
                    body = self.assert_error(response, 400, "failed", "forecast_input_invalid", payload)
                    self.assertIsNone(body["method"])
                    self.assertIsNone(body["method_version"])
                    self.assertIsNone(body["model_revision"])
                    self.assertIsNone(body["preprocessing_version"])
            calculate.assert_not_called()

    async def test_invalid_identifiers_and_nonfinite_price_are_rejected(self):
        payload = self.request()
        response = await self.client.post(
            "/forecast", json=payload | {"request_id": " ", "snapshot_id": True}
        )
        body = self.assert_error(response, 400, "failed", "forecast_input_invalid")
        self.assertIsNone(body["request_id"])
        self.assertIsNone(body["snapshot_id"])
        self.assertEqual(body["data_through"], payload["closes"][-1]["date"])

        payload["closes"][0]["close"] = float("inf")
        response = await self.client.post(
            "/forecast",
            content=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )
        self.assert_error(response, 400, "failed", "forecast_input_invalid")

    async def test_malformed_or_non_json_requests_receive_typed_errors(self):
        for content, content_type in (
            ("{", "application/json"),
            ('{"snapshot_id": 1, "snapshot_id": 2}', "application/json"),
            (json.dumps(self.request()), "text/plain"),
        ):
            with self.subTest(content_type=content_type, content=content[:32]):
                response = await self.client.post(
                    "/forecast", content=content, headers={"Content-Type": content_type}
                )
                body = self.assert_error(response, 400, "failed", "forecast_input_invalid")
                self.assertIsNone(body["request_id"])
                self.assertIsNone(body["snapshot_id"])
                self.assertIsNone(body["data_through"])

    async def test_out_of_range_step_returns_unsupported_dates(self):
        payload = self.request()
        payload["targets"][-1]["step"] = 6
        response = await self.client.post("/forecast", json=payload)
        self.assert_error(response, 400, "unavailable", "forecast_dates_unsupported", payload)

    async def test_calculator_failure_or_invalid_output_returns_typed_error(self):
        payload = self.request()
        cases = (
            {"side_effect": RuntimeError("private calculation details")},
            {"return_value": [(0, 1, float("inf"))] * 5},
            {"return_value": [(2, 1, 3)] * 5},
            {"return_value": [(0, 1, 2)]},
        )
        for outcome in cases:
            with self.subTest(outcome=outcome), patch(CALCULATION, **outcome) as calculate:
                response = await self.client.post("/forecast", json=payload)
                self.assert_error(response, 500, "failed", "forecast_failed", payload)
                self.assertNotIn("private calculation details", response.text)
                calculate.assert_called_once()

    async def test_expired_request_does_not_start_calculation(self):
        payload = self.request(deadline_seconds=-10)
        with patch(CALCULATION) as calculate:
            response = await self.client.post("/forecast", json=payload)
            body = self.assert_error(response, 504, "timeout", "forecast_timeout", payload)
            self.assertIsNone(body["method"])
            calculate.assert_not_called()

    async def test_timeout_keeps_the_slot_occupied_until_calculation_exits(self):
        from stock_advisor.forecast.baseline import forecast_last_close

        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = Event()

        def pause_calculation(closes, horizon):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(timeout=5):
                raise TimeoutError("The test did not release the calculation")
            return forecast_last_close(closes, horizon)

        with patch(CALCULATION, side_effect=pause_calculation) as calculate:
            first = self.request(deadline_seconds=1)
            call = asyncio.create_task(self.client.post("/forecast", json=first))
            try:
                await asyncio.wait_for(started.wait(), timeout=2)
                second = self.request() | {"request_id": "while-running"}
                response = await self.client.post("/forecast", json=second)
                self.assert_error(response, 503, "busy", "forecast_busy", second)
                timed_out = await asyncio.wait_for(call, timeout=3)
                body = self.assert_error(timed_out, 504, "timeout", "forecast_timeout", first)
                self.assertEqual(body["method"], "last_close")

                third = self.request() | {"request_id": "after-timeout"}
                response = await self.client.post("/forecast", json=third)
                self.assert_error(response, 503, "busy", "forecast_busy", third)
                calculate.assert_called_once()
            finally:
                release.set()
                if not call.done():
                    call.cancel()
                    with suppress(asyncio.CancelledError):
                        await call

            retry_deadline = loop.time() + 2
            response = await self.client.post("/forecast", json=self.request())
            while response.status_code == 503 and loop.time() < retry_deadline:
                await asyncio.sleep(0.01)
                response = await self.client.post("/forecast", json=self.request())
            self.assertEqual(response.status_code, 200, response.text)
