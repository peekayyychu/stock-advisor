import argparse
import csv
import sys
from datetime import date, datetime, timedelta, timezone
from io import StringIO
from math import isfinite
from pathlib import Path
from statistics import mean, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import NamedTuple


LOOKBACK = 128
HORIZON = 5
NSE_TIMEZONE = timezone(timedelta(hours=5, minutes=30))
BAND_MISS_WEIGHT = 10  # 2 / 0.20 for an 80% prediction interval.
MODEL_ID = "amazon/chronos-bolt-small"
RESULTS_DIR = Path(__file__).resolve().parents[1] / "backtest-results"


class BandScore(NamedTuple):
    absolute_error: float
    inside: bool
    width: float
    interval_score: float


def select_window(bars, cutoff_index):
    split_at = cutoff_index + 1
    past = bars[max(0, split_at - LOOKBACK):split_at]
    actual = bars[split_at:split_at + HORIZON]
    if len(past) != LOOKBACK or len(actual) != HORIZON:
        raise ValueError(
            f"Need {LOOKBACK} closes through the cutoff and {HORIZON} after it. "
            f"Received {len(past)} and {len(actual)}."
        )
    for day, close, split in past + actual:
        if not isfinite(close) or close <= 0:
            raise ValueError(f"Missing or invalid closing price for {day}.")
        if split != 0:
            raise ValueError(f"Stock split reported for {day}. Choose a split-free window.")
    return past, actual


def fetch_bars(ticker, start, end):
    import yfinance as yf
    from yfinance.exceptions import YFRateLimitError

    yf.config.network.retries = 1
    yf.config.debug.hide_exceptions = False

    try:
        history = yf.Ticker(ticker).history(
            start=start.isoformat(),
            end=end.isoformat(),
            interval="1d",
            actions=True,
            auto_adjust=False,
            keepna=True,
            timeout=30,
        )
    except YFRateLimitError:
        raise SystemExit(f"Yahoo Finance rate-limited {ticker} (HTTP 429). Try again later.")
    except Exception as error:
        if isinstance(error, TimeoutError) or getattr(error, "code", None) == 28:
            raise SystemExit(
                f"Yahoo Finance timed out while fetching {ticker}. "
                "Check your connection and try again."
            ) from error
        raise SystemExit(f"Could not fetch daily prices for {ticker}: {error}") from error

    required_columns = {"Close", "Stock Splits"}
    if history.empty or not required_columns.issubset(history.columns):
        raise SystemExit(f"No usable daily price and split data returned for {ticker}.")

    prices = history.sort_index()[["Close", "Stock Splits"]]
    return [
        (timestamp.date(), close, split)
        for timestamp, close, split in prices.itertuples(name=None)
    ]


def forecast_chronos(model, closes):
    import torch

    context = torch.tensor(closes, dtype=torch.float32)
    started_at = perf_counter()
    forecast, _ = model.predict_quantiles(
        context,
        prediction_length=HORIZON,
        quantile_levels=[0.1, 0.5, 0.9],
    )
    inference_time = perf_counter() - started_at
    if forecast.shape != (1, HORIZON, 3) or not torch.isfinite(forecast).all():
        raise ValueError("Chronos returned missing or invalid forecast values.")
    if (forecast.diff(dim=-1) < 0).any():
        raise ValueError("Chronos returned quantiles out of order.")
    return forecast[0].tolist(), inference_time


def forecast_baseline(closes):
    last_close = closes[-1]
    bands = []
    for step in range(1, HORIZON + 1):
        moves = [abs(end / start - 1) for start, end in zip(closes, closes[step:])]
        radius = last_close * quantiles(moves, n=5, method="inclusive")[-1]
        bands.append((max(0.0, last_close - radius), last_close, last_close + radius))
    return bands


def score_band(actual, forecast):
    lower, middle, upper = forecast
    width = upper - lower
    miss = max(lower - actual, actual - upper, 0.0)
    return BandScore(abs(actual - middle), miss == 0.0, width, width + BAND_MISS_WEIGHT * miss)


def print_scores(label, scores, report):
    actual_error, inside, width, interval_score = zip(*scores)
    print(
        f"{label:<10} {len(scores):>5} {mean(actual_error):>12.2f} "
        f"{mean(inside):>11.1%} {mean(width):>12.2f} {mean(interval_score):>14.2f}",
        file=report,
    )


def select_windows(ticker, bars, first_cutoff, last_cutoff):
    dates = [day for day, _, _ in bars]
    if len(set(dates)) != len(dates):
        raise SystemExit(f"{ticker}: price history contains duplicate trading dates.")
    if first_cutoff not in dates:
        raise SystemExit(f"{ticker}: no close was returned for {first_cutoff}. Choose a trading date.")

    first_index = dates.index(first_cutoff)
    windows = []
    skipped = []
    for index in range(first_index, len(bars), HORIZON):
        if dates[index] > last_cutoff:
            break
        try:
            past, actual = select_window(bars, index)
        except ValueError as error:
            message = f"{ticker} skipped {dates[index]}: {error}"
            print(message, file=sys.stderr)
            skipped.append(message)
            continue
        windows.append((dates[index], past, actual))
    if not windows:
        raise SystemExit(f"{ticker}: no complete, split-free forecast windows were available.")
    return windows, skipped


def evaluate_stock(model, ticker, windows, skipped, show_dates, report, forecasts):
    chronos_scores = [[] for _ in range(HORIZON)]
    baseline_scores = [[] for _ in range(HORIZON)]
    normalized_scores = []
    inference_times = []
    print(f"\n{ticker} | cutoffs {windows[0][0]} to {windows[-1][0]}", file=report)
    print(f"Scored windows: {len(windows)} | skipped: {len(skipped)} | prices in INR", file=report)
    for message in skipped:
        print(message, file=report)
    if show_dates:
        print(
            f"{'Date':<12} {'P10':>10} {'P50':>10} {'P90':>10} {'Actual':>10} {'Last close':>10}",
            file=report,
        )

    for cutoff, past, actual in windows:
        closes = [close for _, close, _ in past]
        try:
            chronos, inference_time = forecast_chronos(model, closes)
        except ValueError as error:
            raise SystemExit(f"{ticker}: cannot score cutoff {cutoff}: {error}") from error
        baseline = forecast_baseline(closes)
        last_close = closes[-1]
        inference_times.append(inference_time)
        for index, ((day, close, _), band, baseline_band) in enumerate(zip(actual, chronos, baseline)):
            chronos_score = score_band(close, band)
            baseline_score = score_band(close, baseline_band)
            chronos_scores[index].append(chronos_score)
            baseline_scores[index].append(baseline_score)
            forecasts.writerow((
                ticker, cutoff.isoformat(), day.isoformat(), index + 1, last_close, close,
                *band, *baseline_band, *chronos_score, *baseline_score,
            ))
            normalized_scores.append(
                (
                    chronos_score.absolute_error / last_close,
                    baseline_score.absolute_error / last_close,
                    chronos_score.interval_score / last_close,
                    baseline_score.interval_score / last_close,
                )
            )
            if show_dates:
                p10, p50, p90 = band
                print(
                    f"{day.isoformat():<12} {p10:>10.2f} {p50:>10.2f} {p90:>10.2f} "
                    f"{close:>10.2f} {baseline_band[1]:>10.2f}",
                    file=report,
                )

    print("\nMean absolute P50 error, band coverage, width, and interval score", file=report)
    for label, by_step in (("Chronos", chronos_scores), ("Last close", baseline_scores)):
        print(f"\n{label}", file=report)
        print(
            f"{'Step':<10} {'N':>5} {'Error (INR)':>12} {'Inside band':>11} "
            f"{'Width (INR)':>12} {'Interval score':>14}",
            file=report,
        )
        print_scores("All", [score for step in by_step for score in step], report)
        for step, scores in enumerate(by_step, start=1):
            print_scores(str(step), scores, report)
    print(f"\nMean CPU forecast time after loading: {mean(inference_times):.3f}s", file=report)
    return len(normalized_scores), tuple(mean(metric) for metric in zip(*normalized_scores))


def print_stock_comparison(results, report):
    print("\nCross-stock comparison (% of last known close, lower is better)", file=report)
    print("P50 columns show mean absolute error. Band columns show mean interval score.", file=report)
    print(
        f"{'Stock':<14} {'N':>5} {'Chronos P50':>12} {'Baseline P50':>12} "
        f"{'Chronos band':>13} {'Baseline band':>13}",
        file=report,
    )
    counts, averages = zip(*results.values())
    combined = tuple(mean(metric) for metric in zip(*averages))
    for ticker, (count, metrics) in (*results.items(), ("Equal weight", (sum(counts), combined))):
        chronos_p50, baseline_p50, chronos_band, baseline_band = metrics
        print(
            f"{ticker:<14} {count:>5} {chronos_p50:>12.2%} {baseline_p50:>12.2%} "
            f"{chronos_band:>13.2%} {baseline_band:>13.2%}",
            file=report,
        )


def save_results(summary, forecast_csv):
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    with TemporaryDirectory(dir=RESULTS_DIR) as temporary:
        staging = Path(temporary)
        directory = RESULTS_DIR / f"{timestamp}-{staging.name}"
        (staging / "summary.txt").write_text(summary, encoding="utf-8")
        with (staging / "forecasts.csv").open("w", encoding="utf-8", newline="") as output:
            output.write(forecast_csv)
        staging.rename(directory)
    return directory


def main():
    parser = argparse.ArgumentParser(
        description="Compare five-step Chronos and last-close forecasts with actual NSE closes."
    )
    parser.add_argument("ticker", help="Yahoo Finance NSE ticker, for example INFY.NS")
    parser.add_argument("cutoff", type=date.fromisoformat, help="First trading date (YYYY-MM-DD)")
    parser.add_argument(
        "--rolling-until",
        type=date.fromisoformat,
        help="Last allowed cutoff date. Evaluate every five trading sessions through this date.",
    )
    parser.add_argument("--also", nargs="+", default=[], help="Additional Yahoo Finance NSE tickers.")
    args = parser.parse_args()
    tickers = list(dict.fromkeys(ticker.strip().upper() for ticker in [args.ticker, *args.also]))
    if any(not ticker.endswith(".NS") or len(ticker) <= len(".NS") for ticker in tickers):
        parser.error("Use Yahoo Finance NSE tickers ending in .NS.")
    today = datetime.now(NSE_TIMEZONE).date()
    last_cutoff = args.rolling_until or args.cutoff
    if not args.cutoff <= last_cutoff < today:
        parser.error("Choose a cutoff range in the past, with the end on or after the start.")

    start = args.cutoff - timedelta(days=365)
    end = min(today, last_cutoff + timedelta(days=30))
    batches = {}
    for ticker in tickers:
        if len(tickers) > 1:
            print(f"Fetching daily prices for {ticker}...", file=sys.stderr)
        bars = fetch_bars(ticker, start, end)
        batches[ticker] = select_windows(ticker, bars, args.cutoff, last_cutoff)

    from chronos import ChronosBoltPipeline

    model = ChronosBoltPipeline.from_pretrained(MODEL_ID, device_map="cpu")
    report = StringIO()
    print(f"Model: {MODEL_ID} | data: Yahoo Finance | {LOOKBACK} input closes", file=report)
    print(f"Requested cutoffs: {args.cutoff} to {last_cutoff} | forecast horizon: {HORIZON}", file=report)
    forecast_csv = StringIO(newline="")
    forecasts = csv.writer(forecast_csv)
    forecasts.writerow((
        "ticker", "cutoff_date", "forecast_date", "step", "last_close", "actual_close",
        "chronos_p10", "chronos_p50", "chronos_p90", "baseline_lower", "baseline_p50", "baseline_upper",
        "chronos_absolute_error", "chronos_inside_band", "chronos_band_width", "chronos_interval_score",
        "baseline_absolute_error", "baseline_inside_band", "baseline_band_width", "baseline_interval_score",
    ))
    results = {}
    for ticker, (windows, skipped) in batches.items():
        results[ticker] = evaluate_stock(
            model, ticker, windows, skipped, args.rolling_until is None, report, forecasts
        )
    if len(results) > 1:
        print_stock_comparison(results, report)
    try:
        directory = save_results(report.getvalue(), forecast_csv.getvalue())
    except OSError as error:
        raise SystemExit(f"Could not save backtest results in {RESULTS_DIR}: {error}") from error
    print(f"Saved summary.txt and forecasts.csv in {directory}")


if __name__ == "__main__":
    main()
