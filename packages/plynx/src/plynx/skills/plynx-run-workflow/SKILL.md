---
name: plynx-run-workflow
description: Run, supply inputs or checkpoint answers, review approval gates, and resume existing PLynx workflows in this workspace.
---

1. Read `plynx agent-guide --section run` for answers and approvals. Inspect the workflow and its referenced ops with `plynx ops <op_id> ... --json`.
2. Run with `--non-interactive`. On exit `2`, inspect `plynx runs <run_id> --json` and use `plynx resume <run_id> --non-interactive`.
3. Obtain explicit user confirmation before `--approve-stage`, `--approve-patch`, or `--allow-side-effects`.
