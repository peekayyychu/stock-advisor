"""Local AG-UI application factory for the stock chat adapter."""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from math import isfinite

from ag_ui.core import AssistantMessage, RunAgentInput, UserMessage
from pydantic import ValidationError
from pydantic_ai.models import Model
from pydantic_ai.ui.ag_ui import AGUIAdapter
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from stock_advisor.analysis import AnalysisService

from .agent import ChatRun, create_agent


def create_app(
    *, analysis: AnalysisService, model: Model | str,
    clock: Callable[[], datetime] | None = None, forecast_timeout: float = 5.0,
) -> Starlette:
    if not isfinite(forecast_timeout) or forecast_timeout <= 0:
        raise ValueError("Forecast timeout must be finite and positive")
    timeout = timedelta(seconds=forecast_timeout)
    agent = create_agent(model)

    async def chat(request: Request) -> Response:
        received_at = clock() if clock is not None else datetime.now(timezone.utc)
        if received_at.utcoffset() is None:
            raise RuntimeError("The server receipt clock must provide a timezone-aware datetime")
        try:
            run_input = _text_conversation(AGUIAdapter.build_run_input(await request.body()))
        except (ValidationError, ValueError):
            return JSONResponse({"error": "Expected an AG-UI run ending in a user text message."}, status_code=422)
        adapter = AGUIAdapter(
            agent=agent, run_input=run_input, accept=request.headers.get("accept"),
            default_ui_visibility="redacted",
        )
        run = ChatRun(analysis, received_at, timeout)
        return adapter.streaming_response(adapter.run_stream(deps=run))

    return Starlette(routes=[Route("/chat", chat, methods=["POST"])])


def _text_conversation(run_input: RunAgentInput) -> RunAgentInput:
    if not run_input.messages or not isinstance(run_input.messages[-1], UserMessage):
        raise ValueError("Missing incoming user text")
    last_message = run_input.messages[-1]
    messages: list[UserMessage | AssistantMessage] = []
    for message in run_input.messages:
        if isinstance(message, UserMessage):
            content = message.content
            if not isinstance(content, str):
                content = "\n".join(part.text for part in content if part.type == "text")
            if content and content.strip():
                messages.append(UserMessage(id=message.id, content=content))
            elif message is last_message:
                raise ValueError("Missing incoming user text")
        elif isinstance(message, AssistantMessage) and message.content and message.content.strip():
            messages.append(AssistantMessage(id=message.id, content=message.content))
    return RunAgentInput(
        thread_id=run_input.thread_id, run_id=run_input.run_id, protocol_version=run_input.protocol_version,
        messages=messages, tools=[], context=[], state={}, forwarded_props={},
    )
