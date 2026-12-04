CREATE TABLE tickers (
    ticker_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    symbol text NOT NULL UNIQUE,
    current_snapshot_id bigint
);

CREATE TABLE price_snapshots (
    snapshot_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticker_id bigint NOT NULL REFERENCES tickers (ticker_id),
    data_through_date date NOT NULL,
    published_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    source text NOT NULL,
    source_symbol text NOT NULL,
    adjustment_policy text NOT NULL,
    UNIQUE (ticker_id, snapshot_id)
);

ALTER TABLE tickers
    ADD CONSTRAINT current_snapshot_belongs_to_ticker
    FOREIGN KEY (ticker_id, current_snapshot_id)
    REFERENCES price_snapshots (ticker_id, snapshot_id);

CREATE TABLE daily_closes (
    ticker_id bigint NOT NULL REFERENCES tickers (ticker_id),
    trading_date date NOT NULL,
    closing_price numeric NOT NULL CHECK (
        closing_price > 0 AND closing_price::text NOT IN ('NaN', 'Infinity')
    ),
    PRIMARY KEY (ticker_id, trading_date)
);

CREATE TABLE stock_split_completions (
    ticker_id bigint NOT NULL,
    ex_date date NOT NULL,
    verified_snapshot_id bigint NOT NULL,
    PRIMARY KEY (ticker_id, ex_date),
    FOREIGN KEY (ticker_id, verified_snapshot_id)
        REFERENCES price_snapshots (ticker_id, snapshot_id)
);
