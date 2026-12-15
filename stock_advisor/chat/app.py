"""Local AG-UI application factory for the stock chat adapter."""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from datetime import datetime, timedelta, timezone
from math import isfinite

from ag_ui.core import AssistantMessage, BaseEvent, RunAgentInput, RunErrorEvent, UserMessage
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
    extra_instructions: str | None = None,
) -> Starlette:
    if not isfinite(forecast_timeout) or forecast_timeout <= 0:
        raise ValueError("Forecast timeout must be finite and positive")
    timeout = timedelta(seconds=forecast_timeout)
    agent = create_agent(model, extra_instructions=extra_instructions)

    async def chat(request: Request) -> Response:
        received_at = clock() if clock is not None else datetime.now(timezone.utc)
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            return JSONResponse({"error": "Expected an application/json request."}, status_code=415)
        if received_at.utcoffset() is None:
            raise RuntimeError("The server receipt clock must provide a timezone-aware datetime")
        try:
            run_input = _text_conversation(await request.body())
        except ValueError:
            return JSONResponse({"error": "Expected an AG-UI run ending in a user text message."}, status_code=422)
        adapter = AGUIAdapter(
            agent=agent, run_input=run_input, accept=request.headers.get("accept"),
            default_ui_visibility="redacted",
        )
        run = ChatRun(analysis, received_at, timeout)
        return adapter.streaming_response(_redact_run_errors(adapter, run))

    return Starlette(routes=[
        Route("/chat", chat, methods=["POST"]),
        Route("/agentic_chat", chat, methods=["POST"]),
    ])


async def _redact_run_errors(adapter: AGUIAdapter, run: ChatRun) -> AsyncIterator[BaseEvent]:
    async with aclosing(adapter.run_stream(deps=run)) as events:
        async for event in events:
            if isinstance(event, RunErrorEvent):
                yield RunErrorEvent(message="The chat run could not finish.", timestamp=event.timestamp)
            else:
                yield event


def _text_conversation(body: bytes) -> RunAgentInput:
    payload = json.loads(body)
    submitted_messages = payload.get("messages") if isinstance(payload, dict) else None
    # Native AG-UI parsing can drop unfamiliar roles. Check the submitted final turn before filtering.
    if (
        not isinstance(submitted_messages, list) or not submitted_messages
        or not isinstance(submitted_messages[-1], dict) or submitted_messages[-1].get("role") != "user"
    ):
        raise ValueError("Missing incoming user text")
    run_input = AGUIAdapter.build_run_input(body)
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
    version = {"protocol_version": run_input.protocol_version} if hasattr(run_input, "protocol_version") else {}
    return RunAgentInput(
        thread_id=run_input.thread_id, run_id=run_input.run_id,
        messages=messages, tools=[], context=[], state={}, forwarded_props={}, **version,
    )
