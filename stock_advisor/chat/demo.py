"""Serve AG-UI chat with synthetic prices and an optional configured model."""

import argparse
import os
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import uvicorn
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from starlette.requests import Request
from starlette.responses import RedirectResponse
from starlette.staticfiles import StaticFiles

from scripts.analysis_demo import DEMO_AS_OF, build_demo_service

from .app import create_app


def _respond(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
    results = {
        part.tool_name: part.content
        for part in messages[-1].parts
        if isinstance(part, ToolReturnPart)
    }
    if not results:
        today = DEMO_AS_OF.date()
        return ModelResponse(parts=[
            ToolCallPart("get_price_history", {
                "ticker": "DEMO", "start": (today - timedelta(days=14)).isoformat(),
                "end": today.isoformat(), "chart": True, "include_today": True,
            }),
            ToolCallPart("get_forecast", {"ticker": "DEMO"}),
        ])

    text = ["Synthetic data."]
    today = results["get_price_history"]["today"]
    if today["error"] is None:
        facts = today["facts"]
        text.append(f"Today’s observed price was ₹{facts['price']} at {facts['observed_at']}.")
    else:
        text.append(today["error"]["message"])
    forecast = results["get_forecast"]
    if forecast["error"] is not None:
        text.append(f"Forecast unavailable. {forecast['error']['message']}")
    return ModelResponse(parts=[TextPart(" ".join(text))])


async def _stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
    response = _respond(messages, info)
    calls = {
        index: DeltaToolCall(name=part.tool_name, json_args=part.args_as_json_str(), tool_call_id=part.tool_call_id)
        for index, part in enumerate(response.parts)
        if isinstance(part, ToolCallPart)
    }
    if calls:
        yield calls
    else:
        for part in response.parts:
            if isinstance(part, TextPart):
                yield part.content


async def _open_demo(_request: Request) -> RedirectResponse:
    return RedirectResponse("/")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="Address for the local demo server")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--forecast-url", default="http://127.0.0.1:8000/forecast")
    parser.add_argument(
        "--dsn", default=os.environ.get("STOCK_ADVISOR_DATABASE_URL"),
        help="PostgreSQL connection info (defaults to STOCK_ADVISOR_DATABASE_URL)",
    )
    parser.add_argument("--gap", action="store_true", help="Leave one completed trading date missing in memory")
    parser.add_argument("--web-dir", type=Path, help="Directory containing the built browser demo")
    parser.add_argument(
        "--model",
        default=os.environ.get("STOCK_ADVISOR_CHAT_MODEL"),
        help="Pydantic AI provider:model identifier. Defaults to the scripted model when unset.",
    )
    args = parser.parse_args()
    if args.gap and args.dsn:
        parser.error("--gap is available only for the in-memory demo")
    model = args.model or FunctionModel(_respond, stream_function=_stream)
    app = create_app(
        analysis=build_demo_service(args.forecast_url, with_gap=args.gap, dsn=args.dsn),
        model=model,
        clock=lambda: DEMO_AS_OF,
        extra_instructions=(
            "The demo supports only ticker DEMO. Its prices and forecasts are synthetic. "
            "Identify them as synthetic whenever you give price information in chat."
        ),
    )
    if args.web_dir is not None:
        app.add_route("/chat", _open_demo, methods=["GET"])
        app.mount("/", StaticFiles(directory=args.web_dir, html=True))
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
