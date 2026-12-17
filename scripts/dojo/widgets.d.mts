export interface StockWidget {
  type: "history" | "forecast";
  ticker: string;
}

export function isStockWidget(value: unknown): value is StockWidget;
export function renderStockWidget(slot: HTMLElement, widget: StockWidget): { destroy(): void };
