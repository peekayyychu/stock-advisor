# Repository Guidelines

## Agent Workflow

Read the [project agent workflow](docs/agent-workflow.md) before starting product, design, implementation, or verification work. It defines the handoffs and skills by role.

The lead agent delegates substantial tasks to the named roles in `.codex/agents/`. Use `product_manager` for beta scope and acceptance criteria, `high_level_designer` for system architecture, and `low_level_designer` for component designs. Use `coding_coordinator` for implementation that needs coordination. It assigns coding to `coding_agent` and independent verification to `testing_agent`. For a self-contained implementation or verification task, delegate directly to the relevant role. Handle quick explanations and small documentation edits directly.

Give each agent a focused brief with the relevant docs, agreed decisions, and expected result. For design, explain consequential choices in plain language and discuss them with the requester before recording a decision. Include Mermaid diagrams for interactions and data flows. The lead agent integrates and verifies the work before reporting back.

## Project Structure

- `scripts/download_models.py` is the project’s Python entry point. It downloads and loads Amazon Chronos Bolt Small for forecasting and FinBERT for sentiment analysis, both on CPU.
- `requirements.txt` lists Python dependencies and configures the PyTorch CPU wheel index.
- Model weights are downloaded into the local Hugging Face cache. Keep downloaded weights and virtual environments out of commits.

## Development Commands

Run these commands from the repository root with your Python environment activated.

- `python -m pip install -r requirements.txt` installs the dependencies.
- `python scripts/download_models.py` loads both models and warms the cache. The first run requires network access and enough disk space for the model weights. Successful execution can be quiet because the script does not print model output.
- `python -m py_compile scripts/download_models.py` checks Python syntax without importing dependencies or downloading models. The project has no separate build step.

## Coding Style

Use four spaces for indentation and `snake_case` for modules, functions, and variables. Keep executable script logic in `main()` and call it under an `if __name__ == "__main__":` guard so importing the module does not trigger model downloads. No formatter or linter is configured.

## Testing

The repository has no test suite or coverage threshold. Use the syntax check for Python edits. Run the downloader when changing model identifiers, dependencies, or device settings to verify that both models still load on CPU.

## Commits and Pull Requests

Git history is unavailable in this checkout. Use short, imperative commit subjects such as “Update FinBERT model loading.” In pull requests, explain what changed, list the verification commands you ran, and link any related issue. Call out changes to model IDs, dependencies, or runtime requirements.
