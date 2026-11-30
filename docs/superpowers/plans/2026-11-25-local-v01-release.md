# ATLAS v0.1 Local Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the validated Harbor Town prototype into a reproducible, supportable Windows v0.1 single-user local release.

**Architecture:** Keep the existing local-only FastAPI/React/SQLite architecture. Add a small operations layer for schema metadata, read-only diagnostics, WAL checkpointing, and safe SQLite backup; expose it through the CLI and PowerShell wrappers. Do not add network services, authentication, LLMs, or multi-user features.

**Tech Stack:** Python 3.12, uv locked environment, SQLite online backup API, argparse, PowerShell, GitHub Actions, React/Vite.

**Spec:** `docs/ARCHITECTURE.md`, `docs/CONTRACT.md`, `README.md`, and the validated report under `experiments/acceptance-final-20261124-182041-892123/`.

## Global Constraints

- Localhost only; no external services, real payments, API keys, or LLM calls.
- Do not delete, overwrite, or reuse existing `data/acceptance*.sqlite3` files.
- Do not commit, push, deploy, or clean unrelated workspace files.
- Research REST batches remain exactly 720 ticks; lower-level development jobs may use 169–720 ticks.
- A release command must fail safely rather than silently overwrite a database or backup.

---

### Task 1: Database Operations Contract

**Files:**
- Create: `backend/src/atlas/operations.py`
- Modify: `backend/src/atlas/runtime.py`
- Modify: `backend/src/atlas/cli.py`
- Test: `backend/tests/test_operations_contract.py`

**Interfaces:**
- `Runtime` creates and verifies `atlas_meta(schema_version, application_version)` without changing existing run data.
- `operations.inspect_database(path) -> dict` returns schema version, SQLite quick-check result, foreign-key violations, run count, batch count, WAL size, and database size.
- `operations.checkpoint_database(path) -> dict` performs a passive checkpoint and reports before/after WAL bytes.
- `operations.backup_database(source, destination) -> dict` uses SQLite backup, refuses an existing destination, checkpoints only the source, and returns SHA-256 plus byte count.

- [ ] Write failing tests for metadata, diagnostics, checkpointing, and no-overwrite backup.
- [ ] Run the focused tests and confirm they fail because the operations API is absent.
- [ ] Implement the metadata table, operations module, and CLI commands `atlas db inspect|checkpoint|backup`.
- [ ] Run focused tests and then the existing backend suite.

### Task 2: Windows Install and Start Wrappers

**Files:**
- Create: `scripts/install.ps1`
- Create: `scripts/start.ps1`
- Create: `scripts/backup.ps1`
- Test: `backend/tests/test_release_scripts_contract.py`

**Interfaces:**
- `install.ps1` checks Python 3.12, uv, Node 22+, npm, runs `uv sync --locked`, `npm ci`, and builds the frontend.
- `start.ps1` starts the API and Vite preview/dev server on loopback, creates a per-session log directory, and refuses a non-loopback host.
- `backup.ps1` invokes the CLI backup command and refuses an existing destination.

- [ ] Write tests for default paths, loopback binding, and refusal to overwrite.
- [ ] Run focused tests and confirm the wrappers are missing.
- [ ] Add strict PowerShell wrappers with clear prerequisite and shutdown messages.
- [ ] Run script smoke tests in PowerShell without starting a long-lived service.

### Task 3: Release Identity and CI

**Files:**
- Modify: `backend/src/atlas/__init__.py`
- Modify: `backend/pyproject.toml`
- Modify: `frontend/package.json`
- Create: `CHANGELOG.md`
- Create: `.github/workflows/ci.yml`

**Interfaces:**
- Backend, frontend, API, and database metadata report the same `0.1.0` release version.
- CI runs locked backend tests/lint/compile, frontend build, and Playwright with one worker on loopback.

- [ ] Write a test asserting the public version and API version match.
- [ ] Run it and confirm the version contract currently lacks a single source of truth.
- [ ] Add the version constant, package wiring, changelog, and CI workflow.
- [ ] Run the version test and inspect the workflow YAML.

### Task 4: Operator Documentation and Final Verification

**Files:**
- Modify: `README.md`
- Create: `docs/OPERATIONS.md`
- Modify: `docs/CONTRACT.md`
- Modify: `docs/ARCHITECTURE.md`

- [ ] Document install, start, stop, inspect, backup, restore, WAL checkpoint, logs, and database retention rules.
- [ ] Document the 1 GB-class acceptance database and the exact validated report/hash.
- [ ] Run the full backend suite, Ruff, compileall, frontend build, and both Playwright projects.
- [ ] Record command outputs in `experiments/acceptance-final-20261124-182041-892123/VERIFICATION.md` without changing the accepted database.

