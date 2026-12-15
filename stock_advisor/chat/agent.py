"""Pydantic AI tools for the deterministic stock analysis service."""

import asyncio
import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from math import isfinite

from pydantic import StrictInt
from pydantic_ai import Agent, CustomEvent, ModelRetry, RunContext
from pydantic_ai.models import Model

from stock_advisor.analysis import AnalysisResult, AnalysisService
from stock_advisor.market_data.calendar import NSE_TIMEZONE


INSTRUCTIONS = """Help the user understand one supported NSE stock at a time.
Use the stock named in the request or an unambiguous stock from the conversation.
Ask a clarifying question when the stock is unclear. Explain that the beta covers supported individual NSE stocks.
Use tools for stock prices and forecasts, and use only the facts, coverage, and reasons they return.
Resolve relative dates in IST using the server's receipt time. Use the requested time range.
Use get_price_history for Earlier. When Earlier and Today are both requested, set include_today on that call.
For Today without Earlier, use get_current_price. Use get_forecast for Next.
For Next without a specified date or session count, omit both dates and next_sessions.
Ask for missing inputs for the affected view and continue with independently usable views.
When more than one independent tool is necessary, call those tools in the same model response.
When the tool sends a widget, it appears directly in the browser with its own labels and explanation.
Return no text if widgets alone answer the request. Write a short reply for facts or errors that need explanation.
For Today, distinguish the source observation time, today's official session close time, and a dated earlier fallback.
Report a comparable change when the Today result supplies one.
For an unavailable forecast, explain the returned reason and include data_through when provided.
"""
_WIDGET_TYPES = {"earlier": "history", "next": "forecast"}


@dataclass(kw_only=True)
class StockWidgetEvent(CustomEvent, name="stock_widget"):
    widget: dict

    def to_payload(self) -> dict:
        return self.widget


@dataclass
class ChatRun:
    analysis: AnalysisService
    received_at: datetime
    forecast_timeout: timedelta
    ticker: str | None = None
    needs_text: bool = False
    has_widget: bool = False

    def claim_stock(self, ticker: str) -> str:
        stock = self.analysis.catalog.lookup_stock(ticker)
        if stock is None:
            raise ModelRetry("That ticker is unsupported. Ask for a supported NSE stock if needed.")
        if self.ticker is not None and self.ticker != stock.ticker:
            raise ModelRetry("Use one NSE ticker for all tools in this request.")
        self.ticker = stock.ticker
        return stock.ticker


def create_agent(model: Model | str, *, extra_instructions: str | None = None) -> Agent[ChatRun, str | None]:
    instructions = [INSTRUCTIONS, extra_instructions] if extra_instructions else [INSTRUCTIONS]
    agent = Agent(model, deps_type=ChatRun, output_type=str | None, instructions=instructions)

    @agent.instructions
    def receipt_in_ist(ctx: RunContext[ChatRun]) -> str:
        timestamp = ctx.deps.received_at.astimezone(NSE_TIMEZONE).isoformat()
        return f"The server received this request at {timestamp} (IST)."

    @agent.tool
    async def get_price_history(
        ctx: RunContext[ChatRun], ticker: str, start: date, end: date | None = None,
        chart: bool | None = None, include_today: bool = False,
    ) -> dict:
        """Read saved NSE closing prices for an exact date or an inclusive range.

        Set chart to true for a requested graph or false for a requested plain-text answer.
        Set include_today when the user also asks for today's update.
        """
        if end is not None and end < start:
            raise ModelRetry("The end date must be on or after the start date.")
        run = ctx.deps
        canonical = run.claim_stock(ticker)
        views = await asyncio.to_thread(
            run.analysis.get_price_history, canonical, start=start, end=end, chart=chart,
            include_today=include_today, as_of=run.received_at,
        )
        results = [views.earlier]
        if views.today is not None:
            results.append(views.today)
        return await _tool_return(ctx, canonical, results, combined=True)

    @agent.tool
    async def get_current_price(ctx: RunContext[ChatRun], ticker: str) -> dict:
        """Read today's timestamped NSE price or a clearly dated verified fallback."""
        run = ctx.deps
        canonical = run.claim_stock(ticker)
        result = await asyncio.to_thread(run.analysis.get_current_price, canonical, as_of=run.received_at)
        return await _tool_return(ctx, canonical, [result])

    @agent.tool
    async def get_forecast(
        ctx: RunContext[ChatRun], ticker: str, dates: list[date] | None = None,
        next_sessions: StrictInt | None = None,
    ) -> dict:
        """Forecast dated future NSE closes. Omit dates and next_sessions to target tomorrow in IST."""
        if dates is not None and (not dates or next_sessions is not None):
            raise ModelRetry("Provide a nonempty list of forecast dates or a session count.")
        if next_sessions is not None and next_sessions < 1:
            raise ModelRetry("The forecast session count must be a positive integer.")
        run = ctx.deps
        canonical = run.claim_stock(ticker)
        result = await asyncio.to_thread(
            run.analysis.get_forecast, canonical, dates=dates, next_sessions=next_sessions,
            as_of=run.received_at, deadline_at=datetime.now(timezone.utc) + run.forecast_timeout,
        )
        return await _tool_return(ctx, canonical, [result])

    @agent.output_validator
    def require_text_when_needed(ctx: RunContext[ChatRun], output: str | None) -> str | None:
        if (not output or not output.strip()) and (ctx.deps.needs_text or not ctx.deps.has_widget):
            raise ModelRetry("Respond with text to explain the available facts, limitation, or clarification needed.")
        return output

    return agent


async def _tool_return(
    ctx: RunContext[ChatRun], ticker: str, results: list[AnalysisResult], *, combined: bool = False,
) -> dict:
    run = ctx.deps
    compact = {}
    for result in results:
        value = {
            "view": result.view, "status": result.status, "facts": result.facts,
            "error": asdict(result.error) if result.error is not None else None,
        }
        if result.widget is not None:
            try:
                widget = _validated_widget(result, ticker)
            except (TypeError, ValueError, OverflowError):
                value.update(status="failed", error={
                    "code": "widget_unavailable", "message": "The chart could not be displayed.",
                })
                run.needs_text = True
            else:
                await ctx.emit(StockWidgetEvent(widget=widget))
                run.has_widget = True
        else:
            run.needs_text = True
        compact[result.view] = value
    return compact if combined else compact[results[0].view]


def _validated_widget(result: AnalysisResult, ticker: str) -> dict:
    widget = result.widget
    expected_type = _WIDGET_TYPES.get(result.view)
    if (
        not isinstance(widget, dict) or expected_type is None or widget.get("type") != expected_type
        or widget.get("ticker") != ticker or widget.get("currency") != "INR"
        or result.status != "success" or result.error is not None
    ):
        raise ValueError("Invalid stock widget")
    _check_series(widget.get("closes"), ("close",))
    if expected_type == "forecast":
        _check_series(widget.get("bands"), ("lower", "middle", "upper"))
    missing_dates = widget.get("missing_dates", [])
    if not isinstance(missing_dates, list):
        raise ValueError("Invalid missing dates")
    for value in missing_dates:
        _widget_date(value)
    json.dumps(widget, allow_nan=False)
    return widget


def _check_series(rows: object, price_fields: tuple[str, ...]) -> None:
    if not isinstance(rows, list) or not rows:
        raise ValueError("Missing chart series")
    previous = None
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid chart point")
        day = _widget_date(row.get("date"))
        if previous is not None and day <= previous:
            raise ValueError("Chart dates must be ordered and unique")
        prices = [row.get(field) for field in price_fields]
        if any(type(price) not in (int, float) or not isfinite(price) or price < 0 for price in prices):
            raise ValueError("Invalid chart price")
        if prices != sorted(prices):
            raise ValueError("Forecast values must be ordered")
        previous = day


def _widget_date(value: object) -> date:
    if not isinstance(value, str):
        raise ValueError("Invalid chart date")
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("Invalid chart date")
    return day
