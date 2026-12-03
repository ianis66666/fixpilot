# FixPilot — Python Error-Fix Agent

An AI agent that takes a Python program error (code + traceback), analyses the
cause, proposes a minimal fix, runs tests in an isolated sandbox, and produces
a fix report.

Built for the **Zyrelyx Global AI Hackathon** (Dec 1–7, 2026). All core code is
developed during the sprint window.

## Status

Core Intake → Diagnose → Patch → Verify → Report loop works locally with stdlib-only isolation, deterministic rule-based diagnosis and patching as the primary fallback, and optional Gemini LLM diagnosis (`gemini-2.5-flash`) when `GEMINI_API_KEY` is set. See [PLAN.md](PLAN.md) for the plan and milestones.

## Quick start (once built)

```bash
pip install -e .
fixpilot --help
```

## Layout

- `src/fixpilot/` — agent source (CLI, web app, diagnose/patch/verify/sandbox/report)
- `tests/` — unit tests + 10 sample error cases
- `examples/` — sample broken programs + tracebacks
- `docs/ARCHITECTURE.md` — architecture write-up (submission)
- `demo/` — demo script

## License

MIT. Third-party components are credited in the repository and submission.
