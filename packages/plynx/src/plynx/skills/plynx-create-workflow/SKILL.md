---
name: plynx-create-workflow
description: Create, edit, validate, and debug PLynx YAML workflows and custom Node Packs in this workspace.
---

1. Discover existing operations progressively before writing code: `plynx ops --packs`, then `plynx ops --pack <pack>` and `plynx ops <op_id> --json`.
2. Read workflow authoring and debugging rules: `plynx agent-guide --section workflow`.
3. Before creating or modifying any Node Pack in `custom_packs/`, run `plynx agent-guide --section pack` first (covers `uv lock`, static AST literal rules, `SideEffect`, >=2-shape `pytest`, and maintaining a concise `[project].description` in `pyproject.toml`).
4. Validate with `plynx validate <workflow.yaml>`. Create a workspace domain skill (`.agents/skills/<topic>/SKILL.md`) only when the user explicitly requests a repeatable slash command for a stabilized workflow.
