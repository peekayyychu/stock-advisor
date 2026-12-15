"use client";

import { useEffect, useRef, useState } from "react";
import {
  CopilotChat,
  CopilotKitProvider,
  useAgent,
  useCopilotKit,
} from "@copilotkit/react-core/v2";
import "@copilotkit/react-core/v2/styles.css";
import { isStockWidget, renderStockWidget, type StockWidget } from "./widgets.mjs";
import "./widgets.css";

const agentId = "agentic_chat";

export default function StockChat() {
  return (
    <CopilotKitProvider runtimeUrl="/api/copilotkit/pydantic-ai" showDevConsole={false}>
      <Connection />
    </CopilotKitProvider>
  );
}

function Connection() {
  const { copilotkit } = useCopilotKit();
  if (!copilotkit.agents?.[agentId]) {
    return <p className="m-auto text-sm" role="status">Connecting to Stock Advisor…</p>;
  }
  return <Chat />;
}

function Chat() {
  const { agent } = useAgent({ agentId, updates: [] });
  const [widgets, setWidgets] = useState<Partial<Record<StockWidget["type"], StockWidget>>>({});

  useEffect(() => {
    let running = false;
    const subscription = agent.subscribe({
      onRunStartedEvent: () => {
        running = true;
        setWidgets({});
      },
      onCustomEvent: ({ event }) => {
        const widget: unknown = event.value;
        if (running && event.name === "stock_widget" && isStockWidget(widget)) {
          setWidgets((current) => ({ ...current, [widget.type]: widget }));
        }
      },
      onRunFinishedEvent: () => { running = false; },
      onRunErrorEvent: () => { running = false; },
    });
    return () => subscription.unsubscribe();
  }, [agent]);

  return (
    <div className="mx-auto flex h-full w-full max-w-6xl flex-col px-3 py-3">
      <p className="mb-2 text-sm text-muted-foreground">Stock Advisor demo · Synthetic data</p>
      {(widgets.history || widgets.forecast) && (
        <section
          aria-label="Charts for the latest request"
          className="mb-2 grid max-h-[45%] shrink-0 grid-cols-1 items-start gap-2 overflow-auto md:grid-cols-2"
        >
          {widgets.history && <Chart widget={widgets.history} />}
          {widgets.forecast && <Chart widget={widgets.forecast} />}
        </section>
      )}
      <CopilotChat agentId={agentId} className="min-h-0 flex-1 rounded-lg" />
    </div>
  );
}

function Chart({ widget }: { widget: StockWidget }) {
  const slot = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!slot.current) return;
    const chart = renderStockWidget(slot.current, widget);
    return () => chart.destroy();
  }, [widget]);

  return (
    <article className="stock-widget rounded-lg border p-3">
      <h2 className="mb-2 font-semibold">
        {widget.type === "history" ? "Earlier" : "Next"} · {widget.ticker}
      </h2>
      <div ref={slot} />
    </article>
  );
}
