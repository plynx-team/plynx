---
name: plynx-run-workflow
description: Run, supply inputs or checkpoint answers, review approval gates, and resume existing PLynx workflows in this workspace.
---

1. Read operator execution rules: `plynx agent-guide --section run`.
2. Read the target `workflows/<name>.yaml` and inspect only its referenced ops (`plynx ops <op_id>... --json`) for unbound inputs and `side_effects`—do not dump all workspace packs.
3. Execute with `plynx run --non-interactive ...` and handle exit code `2` (`WAITING_FOR_USER`) via `plynx runs <run_id> --json` and `plynx resume <run_id> --non-interactive ...`.
4. Never pass `--approve-stage` or `--approve-patch` (or `--allow-side-effects`) without explicit human user confirmation first.
