# Project Agent Workflow

1. Give the [product brief](product/brief.md) to the product manager. Use the role to decide who the release serves, which user questions it answers, and how to tell whether it works. Bring the role back in when a design choice changes what users can do or see.
2. Give the problem statement and agreed scope to the high-level designer. Use its architecture document to identify components and shared contracts.
3. Assign each in-scope component to a low-level designer. Resolve cross-component contract questions before handing those components to implementation.
4. Give the coding coordinator the relevant designs and implementation scope. It acts as the engineering orchestrator, assigns changes to `coding_agent`, and gives `testing_agent` the acceptance criteria for independent verification. It owns integration and routes defects back to the coding agent. If it cannot spawn children, the primary agent launches the agents from its task briefs and returns their results.

## Project Setup

Codex discovers project skills in `.agents/skills/` and custom agent roles in `.codex/agents/`. The skill folders hold reusable workflows and their supporting files. The TOML files define five engineering roles plus the product manager. [Codex skills](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills) · [Codex custom agents](https://learn.chatgpt.com/docs/agent-configuration/subagents#custom-agents)

Keep the source TOML files in your local `codex-agents/` directory. The repository's ignore rules cover this directory, so have your local copies in place before running the installer. Edit role behavior in these files and sync them into `.codex/agents/` with the installer. If you edit an installed role manually, copy that change back into its source definition before syncing again.

Run the installer from the repository root in a shell that can write to both directories. For a first installation or PM skill cleanup, unpack `pm-skills-codex` at the root. Updates to roles can use the PM skills already installed.

```sh
python scripts/install_codex_assets.py --curate
```

This keeps the PM skills listed below and the installed engineering skills. It updates the installed roles, moves the retired skills out of discovery, and saves their files and the previous role definitions under `.codex-assets-archive/`. Run without `--curate` to install missing entries from the curated PM list and role files.

## Skills by role

For Yahoo Finance work, use the [yfinance-data skill](../.agents/skills/yfinance-data/SKILL.md). Include its path in briefs for roles working on the provider.

| Role | Skills |
|---|---|
| Product manager | `problem-statement`, `jobs-to-be-done`, `proto-persona`, `discovery-interview-prep`, `prioritization-advisor`, `user-story`, and `workshop-facilitation`. |
| High-level designer | `architecture-designer` for system structure, deployment, and tradeoffs. |
| Low-level designer | `architecture-designer` for shared boundaries, `python-design-patterns` for Python components, `frontend-design` for screens and interactions, and `yfinance-data` for Yahoo Finance provider design. |
| Coding coordinator | Uses the agreed designs and acceptance criteria to assign work and review the integrated result. |
| Coding agent | `frontend-design` for UI implementation, `python-design-patterns` for Python implementation and refactoring, `python-anti-patterns` for Python review, and `yfinance-data` for code that fetches or normalizes Yahoo Finance data. |
| Testing agent | `python-testing-patterns` for writing Python tests, `python-anti-patterns` for review, `user-story` for turning acceptance criteria into test cases, and `yfinance-data` for verifying Yahoo Finance integration behavior. |
