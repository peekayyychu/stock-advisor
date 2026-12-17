# Repository Guidelines

## Agent Workflow

Read the [project agent workflow](docs/agent-workflow.md) before starting product, design, implementation, or verification work. It defines the handoffs and skills by role.

The lead agent delegates substantial tasks to the named roles in `.codex/agents/`. Use `product_manager` for beta scope and acceptance criteria, `high_level_designer` for system architecture, and `low_level_designer` for component designs. Use `coding_coordinator` for implementation that needs coordination. It assigns coding to `coding_agent` and independent verification to `testing_agent`. For a self-contained implementation or verification task, delegate directly to the relevant role. Handle quick explanations and small documentation edits directly.

Give each agent a focused brief with the relevant docs, agreed decisions, and expected result. For design, explain consequential choices in plain language and discuss them with the requester before recording a decision. Include Mermaid diagrams for interactions and data flows. The lead agent integrates and verifies the work before reporting back.

Use the [yfinance-data skill](.agents/skills/yfinance-data/SKILL.md) when designing, implementing, or verifying work that uses `yfinance` for Yahoo Finance data, including quotes, intraday and daily price history, and corporate actions. Include the skill path in relevant agent briefs.

### CodeGraph

Lead agents and subagents should start code exploration with CodeGraph when locating symbols, tracing calls, or checking the impact of a change. Start with a focused symbol lookup and follow callers or callees as needed. Pass relevant entry points and open questions in delegation briefs so subagents can focus their queries.

In this checkout, run the native Windows CLI from the repository root using the default `.codegraph/` index. Use `codegraph.cmd` in PowerShell so execution policy does not block the npm launcher. Check freshness with `codegraph.cmd status` and run `codegraph.cmd sync` if the index is stale.

Use `codegraph.cmd query <symbol>` for lookups and `codegraph.cmd callers <symbol>` or `codegraph.cmd callees <symbol>` to trace calls.

Confirm graph results against the current source before editing or reporting. Use `rg` for literal text, configuration and SQL, and continue with targeted searches and file reads if CodeGraph is unavailable or has incomplete coverage.

### Updating Agent Instructions

When the requester asks to change a specific agent’s instructions, the lead agent may edit `developer_instructions` in that role’s TOML file. Keep the change scoped to the requested role and behavior. Update the local source in `codex-agents/` and sync that role’s installed definition in `.codex/agents/`. If the local source is missing, use the installed definition as the starting point. If the installed definition is read-only, update the source and report that the installed copy still needs syncing. See the [agent setup workflow](docs/agent-workflow.md#project-setup) for where these files are kept.

## Project Structure

Stock Advisor is a planned chat app for researching NSE-listed stocks. The checkout contains product and design documents plus standalone development scripts. See the [execution plan](docs/execution-plan.md) for the current phase.

- `scripts/download_models.py` is a utility that warms the local Hugging Face cache by loading Amazon Chronos Bolt Small and FinBERT on CPU.
- `scripts/smoke_forecast.py` runs Chronos on synthetic closing prices and checks the forecast quantiles.
- `scripts/backtest_forecast.py` compares Chronos and last-close forecasts against historical NSE closing prices and writes reports to `backtest-results/`.
- `scripts/install_codex_assets.py` installs and updates project-local Codex roles and skills.
- `requirements.txt` lists Python dependencies and configures the PyTorch CPU wheel index.
- Keep downloaded weights and virtual environments out of commits.

## Development Commands

Run these commands from the repository root with your Python environment activated. Use `python3` if that is the command available in your environment.

- `python -m pip install -r requirements.txt` installs the dependencies.
- `python scripts/download_models.py` warms the model cache. The first run requires network access and disk space for the weights.
- `python scripts/smoke_forecast.py` checks that Chronos returns finite, ordered quantiles with the expected shape.
- `python scripts/backtest_forecast.py --help` lists backtest arguments. Running a backtest requires access to Yahoo Finance and the Chronos model.
- `python -m py_compile scripts/*.py` checks script syntax without importing dependencies or downloading models.

## Coding Style

Use four spaces for indentation and `snake_case` for modules, functions, and variables. Keep executable script logic in `main()` and call it under an `if __name__ == "__main__":` guard so model downloads and other script actions run only when invoked. No formatter or linter is configured.

## Testing

The repository has no test suite or coverage threshold. Use the syntax check for Python edits. Run the downloader when changing model identifiers, dependencies, or device settings to verify that both models still load on CPU.

## Commits and Pull Requests

Use short, imperative commit subjects such as “Update FinBERT model loading.” In pull requests, explain what changed, list the verification commands you ran, and link any related issue. Call out changes to model IDs, dependencies, or runtime requirements.
