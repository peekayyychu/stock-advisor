import asyncio
import json
import os
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from importlib.util import find_spec
from threading import Barrier
from unittest.mock import Mock, patch
from uuid import uuid4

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

    def post(
        self, analysis, model, *, path="/chat", as_of=_AS_OF, messages=None,
        content_type="application/json", expected_status=200, terminal="RUN_FINISHED", **extra,
    ):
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
                return await asyncio.wait_for(
                    client.post(path, json=payload, headers={"content-type": content_type}), timeout=10
                )

        response = asyncio.run(request())
        self.assertEqual(response.status_code, expected_status, response.text)
        if expected_status != 200:
            return response.json()
        self.assertIn("text/event-stream", response.headers["content-type"])
        events = [json.loads(line.removeprefix("data:").strip()) for line in response.text.splitlines()
                  if line.startswith("data:")]
        self.assertTrue(events)
        self.assertEqual(events[-1]["type"], terminal, events[-1].get("message"))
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
        from pydantic_ai.messages import ToolReturnPart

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
        for messages, _ in model.requests[1:]:
            for message in messages:
                for part in message.parts:
                    if isinstance(part, ToolReturnPart):
                        self.assertIsNone(part.metadata)

    def test_malformed_forecast_widget_leaves_history_and_today_available(self):
        for bad_point in ({"date": "2025-02-30"}, {"upper": 0.0}):
            with self.subTest(bad_point=bad_point):
                analysis = self.make_analysis()
                model = ScriptedModel(self.combined_call(), "The chart could not be displayed.")
                get_forecast = analysis.get_forecast

                def malformed_forecast(*args, **kwargs):
                    result = get_forecast(*args, **kwargs)
                    widget = dict(result.widget)
                    widget["bands"] = [{**widget["bands"][0], **bad_point}]
                    return replace(result, widget=widget)

                with patch.object(analysis, "get_forecast", side_effect=malformed_forecast):
                    events = self.post(analysis, model)

                self.assertEqual([widget["type"] for widget in self.widgets(events)], ["history"])
                results = model.tool_results()
                self.assertEqual(results["get_price_history"]["today"]["status"], "success")
                self.assertEqual(results["get_forecast"]["error"]["code"], "widget_unavailable")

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

    def test_dojo_agentic_chat_route_streams_stock_widgets(self):
        analysis = self.make_analysis()
        model = ScriptedModel([("next", "get_forecast", {"ticker": "DEMO"})], None)

        events = self.post(analysis, model, path="/agentic_chat", content_type="application/json; charset=utf-8")

        self.assertEqual(events[0]["type"], "RUN_STARTED")
        self.assertEqual(events[0]["threadId"], "test-thread")
        self.assertEqual(events[0]["runId"], "test-run")
        self.assertEqual([widget["type"] for widget in self.widgets(events)], ["forecast"])
        self.forecast.assert_called_once()

    def test_unsupported_content_type_is_rejected_before_model_call(self):
        analysis = self.make_analysis()
        model = ScriptedModel([], "Please choose one view.")

        self.post(analysis, model, content_type="text/plain", expected_status=415)

        self.assertEqual(model.requests, [])

    def test_trailing_non_text_message_cannot_replay_an_earlier_question(self):
        analysis = self.make_analysis()
        model = ScriptedModel([], "Please choose one view.")
        earlier_message = {"id": "q1", "role": "user", "content": "Show DEMO price history."}

        for trailing_message in (
            {"id": "empty", "role": "user", "content": " "},
            {"id": "tool", "role": "tool", "toolCallId": "old", "content": "Old tool result."},
            {"id": "unknown", "role": "future-role", "content": "Unknown message type."},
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

    def test_follow_up_keeps_visible_conversation_text(self):
        from pydantic_ai.messages import TextPart, UserPromptPart

        analysis = self.make_analysis()
        model = ScriptedModel([], "Please choose a date.")
        conversation = [
            {"id": "user-1", "role": "user", "content": "Tell me about DEMO."},
            {"id": "assistant-1", "role": "assistant", "content": "DEMO has three views."},
            {"id": "user-2", "role": "user", "content": "How about its earlier prices?"},
        ]

        self.post(analysis, model, messages=conversation)

        messages, _ = model.requests[0]
        self.assertEqual(
            [
                part.content
                for message in messages
                for part in message.parts
                if isinstance(part, (UserPromptPart, TextPart))
            ],
            [message["content"] for message in conversation],
        )

    def test_provider_failure_emits_one_redacted_run_error(self):
        analysis = self.make_analysis()
        model = ScriptedModel([], "")
        marker = "provider-private-test-marker"
        with patch.object(model, "respond", side_effect=RuntimeError(marker)):
            events = self.post(analysis, model, terminal="RUN_ERROR")

        self.assertEqual([event["type"] for event in events], ["RUN_STARTED", "RUN_ERROR"])
        self.assertNotIn(marker, json.dumps(events))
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


@unittest.skipUnless(HAS_CHAT_DEPENDENCIES, "Install requirements-chat.txt for chat adapter tests")
class PostgreSQLChatDemoTests(unittest.TestCase):
    def setUp(self):
        dsn = os.getenv("STOCK_ADVISOR_TEST_DATABASE_URL")
        if not dsn:
            self.skipTest("Set STOCK_ADVISOR_TEST_DATABASE_URL to run PostgreSQL checks")

        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo

        from stock_advisor.market_data.repository import PriceRepository

        schema = "chat_demo_test_" + uuid4().hex
        schema_name = sql.Identifier(schema)
        admin = psycopg.connect(dsn, autocommit=True)
        self.addCleanup(admin.close)
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema_name))
        self.addCleanup(admin.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(schema_name))

        schema_dsn = make_conninfo(dsn, options=f"-c search_path={schema}")
        self.database = psycopg.connect(schema_dsn, autocommit=True)
        self.addCleanup(self.database.close)
        self.repository = PriceRepository(self.database)
        self.enterContext(patch.dict(os.environ, {
            "STOCK_ADVISOR_DATABASE_URL": schema_dsn,
            "STOCK_ADVISOR_CHAT_MODEL": "",
        }))

    def initialize_database(self):
        from scripts import analysis_demo

        with patch("sys.argv", ["analysis_demo", "--init-db"]), patch("builtins.print"):
            analysis_demo.main()

    def test_database_initialization_preserves_the_first_publication_on_retry(self):
        self.initialize_database()
        original = self.repository.read_snapshot("DEMO")
        self.assertIsNotNone(original)
        self.assertEqual(len(original.closes), 129)

        self.initialize_database()

        self.assertEqual(self.repository.read_snapshot("DEMO"), original)
        self.assertEqual(
            self.database.execute("SELECT migration_name FROM stock_advisor_schema_migrations").fetchall(),
            [("001_market_data.sql",)],
        )
        self.assertEqual(self.database.execute("SELECT count(*) FROM price_snapshots").fetchone(), (1,))
        self.assertEqual(self.database.execute("SELECT symbol FROM tickers").fetchall(), [("DEMO",)])

    def test_chat_uses_the_saved_close_in_earlier_and_next(self):
        from starlette.testclient import TestClient

        from stock_advisor.chat import demo

        self.initialize_database()
        original = self.repository.read_snapshot("DEMO")
        self.assertIsNotNone(original)
        with patch("sys.argv", ["stock_advisor.chat.demo"]), patch.object(demo.uvicorn, "run") as run:
            demo.main()
        run.assert_called_once()

        date = original.closes[-1].trading_date
        price = Decimal("163.25")
        self.database.execute(
            """
            UPDATE daily_closes
            SET closing_price = %s
            WHERE trading_date = %s AND ticker_id = (SELECT ticker_id FROM tickers WHERE symbol = 'DEMO')
            """,
            (price, date),
        )

        with (
            patch("scripts.analysis_demo.ForecastHttpClient.__call__", side_effect=successful_forecast) as forecast,
            TestClient(run.call_args.args[0]) as client,
        ):
            response = client.post("/agentic_chat", json={
                "threadId": "test-db-thread",
                "runId": "test-db-run",
                "messages": [{"id": "request", "role": "user", "content": "Show Earlier, Today and Next for DEMO."}],
                "state": {},
                "tools": [],
                "context": [],
                "forwardedProps": {},
            })

        self.assertEqual(response.status_code, 200, response.text)
        events = [json.loads(line.removeprefix("data:")) for line in response.text.splitlines()
                  if line.startswith("data:")]
        self.assertTrue(events)
        self.assertEqual(events[-1]["type"], "RUN_FINISHED", events[-1].get("message"))
        widgets = {widget["type"]: widget for widget in ChatAdapterTests.widgets(events)}
        self.assertEqual(set(widgets), {"history", "forecast"})
        changed_close = {"date": date.isoformat(), "close": float(price)}
        self.assertEqual(widgets["history"]["closes"][-1], changed_close)
        self.assertEqual(widgets["forecast"]["closes"][-1], changed_close)
        forecast.assert_called_once()
        request = forecast.call_args.args[0]
        self.assertEqual(request["snapshot_id"], original.snapshot_id)
        self.assertEqual(request["closes"][-1], changed_close)
        reply = "".join(event["delta"] for event in events if event["type"] == "TEXT_MESSAGE_CONTENT")
        self.assertIn("Synthetic data.", reply)
        self.assertIn("119.25", reply)
