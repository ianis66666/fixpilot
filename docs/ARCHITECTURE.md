# FixPilot architecture

> Updated 2026-12-04 (sprint day 4). FixPilot was built for the
> Zyrelyx Global AI Hackathon (Dec 1–7, 2026); all core code was developed
> inside the sprint window.

## Problem

Beginners and busy developers lose time on Python runtime errors: the
traceback names the symptom, not the fix. FixPilot takes a broken program plus
its traceback and returns a *verified* minimal fix — not just an explanation.
Verification matters: an untested suggestion can introduce a new bug, so every
candidate patch is executed in an isolated sandbox before it is reported.

Scope of v1: single-file Python programs, run from the command line or a web
form. No general chatbot, no multi-file projects, no package installation.

## System overview

```
                 ┌─────────────┐
  code + traceback │  CLI / Web UI │  (fixpilot.cli / fixpilot.app)
                 └──────┬──────┘
                        ▼
                 ┌─────────────┐
                 │ agent.fix() │  Intake → Diagnose → Patch → Verify → Report
                 └──────┬──────┘
           ┌───────────┼───────────────┐
           ▼           ▼               ▼
     diagnose.py   patch.py        verify.py
  (LLM + rules)  (AST edits)   (sandbox run)
           │                       │
           ▼                       ▼
     llm.py (Gemini)         sandbox.py
  gemini-3.5-flash-lite   python -I, no network,
  structured JSON         temp dir, 30 s timeout
```

The whole agent core is Python standard library only. The web UI adds FastAPI
+ Uvicorn (see `requirements.txt` and `pyproject.toml`). The package is importable as `fixpilot`
(`src/` layout, `pip install -e .`, console script `fixpilot`).

## Module map

| Module | Responsibility |
|---|---|
| `cli.py` | `fixpilot fix <file> [--traceback …] [--expected …] [--json] [--no-llm]`; exit 0 only when the fix verifies. |
| `app.py` | FastAPI web UI (see below); `GET /`, `GET /health`, `GET /examples[/name]`, `POST /fix` (same JSON contract as the CLI result). |
| `agent.py` | `fix()` — the repair loop, max 3 attempts. |
| `diagnose.py` | Traceback parsing + diagnosis. Gemini LLM first, deterministic rule-based fallback. |
| `llm.py` | Gemini REST client (stdlib `urllib`): structured JSON output, temperature 0.1, 15 s timeout, returns `None` on any failure so the caller falls back cleanly. |
| `patch.py` | Minimal targeted edits via `ast`/`tokenize`/`difflib`; produces a unified diff and rejects patches that do not parse. |
| `verify.py` | Runs candidate code in the sandbox; passes only on exit code 0 (+ expected stdout substring when given). |
| `sandbox.py` | Isolated execution (see below). |
| `report.py` | Renders the Markdown fix report: status, root cause, diff, verification output, next steps when unfixed. |

## Pipeline: Intake → Diagnose → Patch → Verify → Report

1. **Intake.** If the user supplies no traceback, the agent runs the code once
   in the sandbox and uses the captured stderr as the traceback. If the code
   already runs and passes, it short-circuits with status `fixed`, 0 attempts.
2. **Diagnose.** `diagnose()` tries Gemini first (structured JSON:
   `category`, `root_cause`, `error_line`, `suggested_fix`). On missing key or
   any API failure it falls back to rule-based diagnosis, which parses the
   traceback (frames, exception type, message) and matches deterministic rules
   per exception class, with confidence scores (e.g. off-by-one `IndexError`
   0.92, typo `NameError` 0.92, unknown errors 0.2–0.4).
3. **Patch.** `generate_patch()` dispatches on the diagnosed category and
   makes one minimal, targeted edit: typo identifier replacement, missing
   stdlib import insertion, loop-bound correction, bounds guard, `.get()` with
   inferred default, zero-divisor guard, `None` guard / type cast. It works on
   exact token spans (never blind string replacement) and discards any patch
   that fails `ast.parse`.
4. **Verify.** The patched program is executed in the sandbox (exit 0, plus
   expected stdout when provided). On failure, the loop re-diagnoses from the
   *new* stderr and retries, up to 3 attempts. If a patch makes no change and
   produces no new failure output, the loop stops early instead of spinning.
5. **Report.** A Markdown report is rendered from the final result: status and
   attempts, category + confidence, root cause, diff summary and unified diff,
   verification stdout/stderr, and — when unfixed — concrete next steps.

## Sandbox & safety

User-submitted code is **never** executed on the host. It runs only inside
`sandbox.run_code()`:

- Fresh `tempfile.TemporaryDirectory` per run; the script, runner and
  `sitecustomize.py` live inside it and are deleted afterwards.
- `python -I` (isolated mode) with a scrubbed environment: minimal `PATH`, no
  proxy variables, no inherited secrets; `HOME`/`TMPDIR` point inside the
  temp dir.
- A `sitecustomize` audit hook blocks: all socket creation/DNS (`PermissionError`
  on any network access), subprocess/`os.system`/`fork`/`exec`, `ctypes`,
  and any file write, mkdir, rename, chmod or `chdir` outside the sandbox
  root.
- 30-second timeout (`subprocess` timeout → `timed_out: True`, returncode −1).
- Request bodies are capped at 1 MiB at the HTTP layer.

Threat model: the sandbox assumes CPython's audit hooks + isolated mode are
sufficient for a hackathon demo service. It is not a container-level jail; the
deployed Space runs one unprivileged container with no host secrets mounted,
and the only secret (the Gemini key) lives in the Space's secret store, never
in the repo or in user-submitted code paths.

## LLM integration

- Provider: Google Gemini API, free tier, no billing attached. Model
  `gemini-3.5-flash-lite` (note: `gemini-2.5-flash` was retired for new API keys
  in Dec 2026 and returns 404; the code was updated and verified live).
- The API key is read only from the `GEMINI_API_KEY` environment variable, set
  as a Hugging Face Space secret at deploy time. It is never written to a file,
  a log, or a URL.
- The prompt sends numbered source lines + the traceback and demands JSON only,
  enforced with `responseMimeType: application/json` and a `responseSchema`
  (category / root_cause / error_line / suggested_fix). Temperature 0.1.
- Every LLM result is validated (`_normalize_response`); anything malformed is
  discarded and the rule-based path runs instead. If the key is absent, the
  agent works entirely rule-based — weaker, but functional.
- The local dev helper `custom.gemini` connector wraps the same prompt and
  schema for manual diagnosis; it is not part of the shipped app.

## Web UI

`app.py` is a FastAPI app with a dependency-free single-page UI (inline
HTML/CSS/JS, no CDN). The user pastes code and an optional traceback, picks
one of the 10 bundled examples from a dropdown, and submits. The page calls
`POST /fix` with `fetch()` and renders: status badge, diagnosis (category,
line, confidence, suggested fix), unified diff, patched code, sandbox stdout /
stderr, and the Markdown report. `POST /fix` accepts the same JSON contract as
the CLI result (`code`, `traceback?`, `expected?`, `use_llm?`) so the UI, the
CLI and scripts all share one agent core. The CLI is unchanged and still works
without any web dependency installed.

## Deployment

- Target: Hugging Face Spaces, **Docker SDK**, free tier, no credit card.
- `Dockerfile` (repo root): `python:3.12-slim`, installs `requirements.txt`
  (`fastapi`, `uvicorn`), copies `src/` and `examples/`, sets
  `PYTHONPATH=/app/src`, serves on port 7860 via
  `uvicorn fixpilot.app:app --host 0.0.0.0 --port 7860`.
- Secrets: set `GEMINI_API_KEY` in the Space settings (Settings → Variables
  and secrets). Without it the Space still works in rule-based mode.
- The Space repo is separate from the GitHub repo; its `Dockerfile` +
  `requirements.txt` are copied from here.

## Failure handling & limits

- Max 3 diagnose→patch→verify attempts; early stop when a patch changes
  nothing and the failure output is unchanged.
- A patch that does not parse is discarded; the agent reports failure with the
  last diagnosis and next steps rather than returning broken code.
- LLM timeouts, HTTP errors and malformed JSON all degrade to rule-based
  diagnosis; the service never crashes on an LLM failure.
- Known limits (v1): single-file programs only; no third-party packages in the
  sandbox (stdlib only); no multi-error programs beyond what 3 retries can
  unwind; patch handlers exist for NameError, IndexError, KeyError,
  ZeroDivisionError, TypeError and ImportError/ModuleNotFoundError only (see
  examples below).

## Examples (10 bundled cases)

Fixable end-to-end today (5 original + 1 new): `name_error` (typo),
`index_error` (off-by-one), `zero_division`, `key_error` (`.get()` default),
`type_error` (str/int concat), `module_not_found` (`import jsom` → `json`,
fixed over 2 attempts).

Diagnosis-only fixtures (rule-based diagnosis + report are correct, but no
patch handler exists yet — 12/05 work): `attribute_error` (`.uppr()` typo),
`value_error` (`int("9.99")`), `file_not_found` (missing `config.txt`),
`syntax_error` (missing `:`). These return `failed` with next steps rather
than a wrong patch.

## Test status

38 unit/end-to-end tests (including 10 example subtests) pass across CLI,
FastAPI web UI (`TestClient`), agent loop, diagnosis, patching, and sandbox
isolation. In `tests/test_agent.py`, all 6 fixable examples (5 original +
`module_not_found`) are verified end-to-end, and the 4 diagnosis-only fixtures
(`attribute_error`, `value_error`, `file_not_found`, `syntax_error`) are
verified to produce the expected rule-based diagnosis category and return
`failed` with `## Next Steps`.

## Third-party components & credits

- Python standard library (agent core, sandbox, stdlib HTTP server it
  replaced) — PSF license.
- FastAPI (MIT) + Uvicorn (BSD-3-Clause) (web UI only).
- Google Gemini API (`gemini-3.5-flash-lite`, free tier) — optional LLM
  diagnosis; no model weights are bundled.
- All FixPilot code, prompts and agent logic were written during the
  Dec 1–7, 2026 sprint. No third-party application code is repackaged.
