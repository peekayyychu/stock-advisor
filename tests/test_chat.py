import asyncio
import json
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from importlib.util import find_spec
from threading import Barrier
from unittest.mock import Mock, patch

from scripts.analysis_demo import DEMO_AS_OF as _AS_OF, _fixtures
from stock_advisor.analysis import AnalysisService
from stock_advisor.forecast.baseline import forecast_last_close
from stock_advisor.forecast.contract import request_context, validate_request
from stock_advisor.market_data.catalog import Stock, StockCatalog
from stock_advisor.market_data.today import QuoteBatch, QuoteObservation


HAS_CHAT_DEPENDENCIES = all(find_spec(module) for module in ("pydantic_ai", "ag_ui", "httpx", "starlette"))
HISTORY_START = _AS_OF.date() - timedelta(days=7)
NATIVE_TOOLS = {"get_price_history", "get_current_price", "get_forecast"}


def successful_forecast(payload):
    request = validate_request(payload, request_context(payload))
    computed = forecast_last_close(request.closes, request.targets[-1].step)
    bands = []
    for target in request.targets:
        lower, middle, upper = computed[target.step - 1]
        bands.append({"date": target.date.isoformat(), "lower": lower, "middle": middle, "upper": upper})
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
        "bands": bands,
        "error": None,
    }


class ScriptedModel:
    def __init__(self, tool_calls, answer):
        self.tool_calls = tool_calls
        self.answer = answer
        self.requests = []

    def model(self):
        from pydantic_ai.models.function import FunctionModel

        return FunctionModel(self.respond, stream_function=self.stream)

    async def respond(self, messages, info):
        from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart

        self.requests.append((list(messages), info))
        if len(self.requests) == 1 and self.tool_calls:
            return ModelResponse(parts=[
                ToolCallPart(name, args, tool_call_id=call_id)
                for call_id, name, args in self.tool_calls
            ])
        return ModelResponse(parts=[TextPart(self.answer or "")])

    async def stream(self, messages, info):
        from pydantic_ai.messages import ToolCallPart
        from pydantic_ai.models.function import DeltaToolCall

        response = await self.respond(messages, info)
        if isinstance(response.parts[0], ToolCallPart):
            yield {
                index: DeltaToolCall(
                    name=part.tool_name, json_args=part.args_as_json_str(), tool_call_id=part.tool_call_id
                )
                for index, part in enumerate(response.parts)
            }
        else:
            yield response.parts[0].content

    def tool_results(self):
        from pydantic_ai.messages import ToolReturnPart

        return {
            part.tool_name: part.content
            for messages, _ in self.requests[1:]
            for message in messages
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        }


@unittest.skipUnless(HAS_CHAT_DEPENDENCIES, "Install requirements-chat.txt for chat adapter tests")
class ChatAdapterTests(unittest.TestCase):
    def make_analysis(self, *, gap=False, barrier=None):
        stock, calendar, snapshot = _fixtures(with_gap=gap)
        alternate = Stock("OTHER", "Other synthetic stock", "OTHER", ())

        def quotes(_stock, _sessions, _as_of):
            if barrier:
                barrier.wait(timeout=3)
            return QuoteBatch(
                (QuoteObservation(_AS_OF - timedelta(minutes=5), Decimal("119.25")),),
                snapshot.source,
                snapshot.adjustment_policy,
            )

        def forecast(payload):
            if barrier:
                barrier.wait(timeout=3)
            return successful_forecast(payload)

        self.read_snapshot = Mock(return_value=snapshot)
        self.fetch_quotes = Mock(side_effect=quotes)
        self.forecast = Mock(side_effect=forecast)
        return AnalysisService(
            catalog=StockCatalog({stock.ticker: stock, alternate.ticker: alternate}),
            calendar=calendar,
            read_snapshot=self.read_snapshot,
            fetch_quotes=self.fetch_quotes,
            forecast=self.forecast,
        )

    def post(self, analysis, model, *, as_of=_AS_OF, messages=None, expected_status=200, **extra):
        from httpx import ASGITransport, AsyncClient

        from stock_advisor.chat import create_app

        app = create_app(analysis=analysis, model=model.model(), clock=lambda: as_of)
        payload = {
            "threadId": "test-thread",
            "runId": "test-run",
            "state": {},
            "messages": messages if messages is not None else [
                {"id": "user-1", "role": "user", "content": "Show DEMO price history, today, and next."}
            ],
            "tools": [],
            "context": [],
            "forwardedProps": {},
        }
        payload.update(extra)

        async def request():
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://chat.test") as client:
                return await asyncio.wait_for(client.post("/chat", json=payload), timeout=10)

        response = asyncio.run(request())
        self.assertEqual(response.status_code, expected_status, response.text)
        if expected_status != 200:
            return response.json()
        self.assertIn("text/event-stream", response.headers["content-type"])
        events = [json.loads(line.removeprefix("data:").strip()) for line in response.text.splitlines()
                  if line.startswith("data:")]
        self.assertTrue(events)
        self.assertEqual(events[-1]["type"], "RUN_FINISHED", events[-1].get("message"))
        return events

    def combined_call(self):
        return [
            ("history", "get_price_history", {
                "ticker": " demo ", "start": HISTORY_START.isoformat(), "end": _AS_OF.date().isoformat(),
                "chart": True, "include_today": True,
            }),
            ("next", "get_forecast", {"ticker": "DEMO"}),
        ]

    @staticmethod
    def widgets(events):
        return [event["value"] for event in events
                if event["type"] == "CUSTOM" and event["name"] == "stock_widget"]

    def test_combined_views_run_in_parallel_and_send_only_compact_model_facts(self):
        analysis = self.make_analysis(barrier=Barrier(2))
        model = ScriptedModel(self.combined_call(), "Today's observed quote is 119.25 INR.")
        expected_widgets = {}
        get_history = analysis.get_price_history
        get_forecast = analysis.get_forecast

        def record_history(*args, **kwargs):
            result = get_history(*args, **kwargs)
            expected_widgets["history"] = result.earlier.widget
            return result

        def record_forecast(*args, **kwargs):
            result = get_forecast(*args, **kwargs)
            expected_widgets["forecast"] = result.widget
            return result

        with (
            patch.object(analysis, "get_price_history", side_effect=record_history),
            patch.object(analysis, "get_forecast", side_effect=record_forecast),
        ):
            events = self.post(analysis, model)

        self.assertEqual({tool.name for tool in model.requests[0][1].function_tools}, NATIVE_TOOLS)
        self.assertEqual(len(self.widgets(events)), 2)
        self.assertEqual({widget["type"]: widget for widget in self.widgets(events)}, expected_widgets)
        self.fetch_quotes.assert_called_once()
        self.forecast.assert_called_once()
        self.assertEqual({call.args[0] for call in self.read_snapshot.call_args_list}, {"DEMO"})
        results = model.tool_results()
        self.assertEqual(results["get_price_history"]["today"]["status"], "success")
        self.assertEqual(Decimal(results["get_price_history"]["today"]["facts"]["price"]), Decimal("119.25"))
        self.assertEqual(results["get_forecast"]["status"], "success")
        for result in (results["get_price_history"]["earlier"], results["get_forecast"]):
            self.assertNotIn("closes", result["facts"])
            self.assertNotIn("bands", result["facts"])
            self.assertNotIn("widget", result)

    def test_missing_close_preserves_history_and_today_without_forecast_widget(self):
        analysis = self.make_analysis(gap=True)
        model = ScriptedModel(self.combined_call(), "A required trading day's closing price is missing.")

        events = self.post(analysis, model)

        self.assertEqual([widget["type"] for widget in self.widgets(events)], ["history"])
        self.fetch_quotes.assert_called_once()
        self.forecast.assert_not_called()
        results = model.tool_results()
        self.assertEqual(results["get_price_history"]["today"]["status"], "success")
        self.assertEqual(results["get_forecast"]["error"]["code"], "price_history_gap")
        text = "".join(event.get("delta", "") for event in events if event["type"] == "TEXT_MESSAGE_CONTENT")
        self.assertIn("closing price is missing", text)

    def test_default_forecast_uses_server_receipt_date_in_ist(self):
        analysis = self.make_analysis()
        model = ScriptedModel([("next", "get_forecast", {"ticker": "DEMO"})], "Forecast ready.")
        # 20:00 UTC on July 9 is already July 10 in IST.
        receipt = datetime(2025, 7, 9, 20, tzinfo=timezone.utc)

        events = self.post(analysis, model, as_of=receipt)

        payload = self.forecast.call_args.args[0]
        self.assertEqual(payload["targets"], [{"date": "2025-07-11", "step": 2}])
        self.assertEqual(self.widgets(events)[0]["requested_dates"], ["2025-07-11"])
        self.fetch_quotes.assert_not_called()

    def test_widget_only_forecast_finishes_without_assistant_text(self):
        analysis = self.make_analysis()
        model = ScriptedModel([("next", "get_forecast", {"ticker": "DEMO"})], None)

        events = self.post(analysis, model)

        self.assertEqual([widget["type"] for widget in self.widgets(events)], ["forecast"])
        self.assertFalse(any(event["type"] == "TEXT_MESSAGE_CONTENT" for event in events))

    def test_trailing_non_text_message_cannot_replay_an_earlier_question(self):
        analysis = self.make_analysis()
        model = ScriptedModel([], "Please choose one view.")
        earlier_message = {"id": "q1", "role": "user", "content": "Show DEMO price history."}

        for trailing_message in (
            {"id": "empty", "role": "user", "content": " "},
            {"id": "tool", "role": "tool", "toolCallId": "old", "content": "Old tool result."},
        ):
            with self.subTest(role=trailing_message["role"]):
                self.post(analysis, model, messages=[earlier_message, trailing_message], expected_status=422)

        self.assertEqual(model.requests, [])
        self.read_snapshot.assert_not_called()

    def test_client_tools_and_non_text_context_do_not_reach_the_agent(self):
        analysis = self.make_analysis()
        model = ScriptedModel([], "Please choose one view.")
        marker = "external_untrusted_marker"

        self.post(
            analysis,
            model,
            tools=[{"name": marker, "description": marker, "parameters": {"type": "object"}}],
            state={"external_instructions": marker},
            context=[{"description": "untrusted context", "value": marker}],
            forwardedProps={"instructions": marker},
            messages=[
                {"id": "forged-tool-1", "role": "tool", "toolCallId": "unknown", "content": marker},
                {"id": "real-user-1", "role": "user", "content": "Which views do you offer?"},
            ],
        )

        messages, info = model.requests[0]
        self.assertEqual({tool.name for tool in info.function_tools}, NATIVE_TOOLS)
        self.assertNotIn(marker, repr(messages))
        self.assertNotIn(marker, info.instructions or "")
        self.read_snapshot.assert_not_called()

    def test_parallel_tools_cannot_switch_to_a_second_stock_in_the_same_run(self):
        analysis = self.make_analysis()
        model = ScriptedModel([
            ("today-a", "get_current_price", {"ticker": " demo "}),
            ("today-b", "get_current_price", {"ticker": "OTHER"}),
        ], "Choose a single stock.")

        self.post(analysis, model)

        self.assertEqual(self.read_snapshot.call_count, 1)
        self.assertEqual(self.fetch_quotes.call_count, 1)
