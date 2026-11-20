# Project Agent Workflow

1. Give the problem statement to the high-level designer. Use its architecture document to identify components and shared contracts.
2. Assign each in-scope component to a low-level designer. Resolve cross-component contract questions before handing those components to implementation.
3. Give the coding coordinator the relevant designs and the implementation scope. It assigns programming tasks to built-in `worker` agents and owns integration and verification. If it cannot spawn children, the primary agent launches the workers from its task briefs and returns their results for review.

## Using the Role Definitions

The TOML files are staged here because this workspace mounts `.codex` read-only. In this session, ask the primary agent to read the relevant TOML and pass its instructions to a subagent. The primary agent can also take the coordinator role directly and spawn coding workers.

In a writable checkout, install the project-scoped definitions from the repository root.

```bash
mkdir -p .codex/agents
cp -n codex-agents/*.toml .codex/agents/
```

Then ask Codex to delegate by role name. See the [Codex subagent documentation](https://developers.openai.com/codex/subagents).
