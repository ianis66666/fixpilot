"""FastAPI web UI for FixPilot.

Serves a single-page UI: paste Python code + traceback, get the diagnosis,
the minimal fix, the sandbox verification result, and the fix report.

Endpoints (same /fix JSON contract as the stdlib server it replaces):
    GET  /                 HTML UI
    GET  /health           {"status": "ok", "service": "fixpilot", "version": ...}
    GET  /examples         ["name_error", ...] (10 bundled examples)
    GET  /examples/{name}  {"code": ..., "traceback": ..., "expected": ...}
    POST /fix              JSON {code, traceback?, expected?, use_llm?}
                           -> fix() result dict (status, diagnosis, diff,
                              patched_code, verify, report)

Run locally:  uvicorn fixpilot.app:app --host 127.0.0.1 --port 8000
Run on HF Spaces (Docker SDK): uvicorn fixpilot.app:app --host 0.0.0.0 --port 7860
Requires GEMINI_API_KEY for LLM diagnosis; without it the agent falls back
to deterministic rule-based diagnosis.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

from fixpilot import __version__
from fixpilot.agent import fix

MAX_BODY_BYTES = 1_048_576  # 1 MiB

_REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = _REPO_ROOT / "examples"

app = FastAPI(title="FixPilot", version=__version__)

_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>FixPilot — Python Error-Fix Agent</title>
<style>
  body { font-family: system-ui, -apple-system, sans-serif; max-width: 900px; margin: 2rem auto; padding: 0 1rem; color: #1a1a1a; }
  h1 { font-size: 1.6rem; } h2 { font-size: 1.15rem; margin-top: 1.5rem; }
  textarea, input[type=text] { width: 100%; box-sizing: border-box; font-family: ui-monospace, monospace; font-size: 0.9rem; padding: 0.5rem; }
  textarea { min-height: 12rem; }
  pre { background: #f4f4f4; padding: 0.75rem; overflow-x: auto; white-space: pre-wrap; word-break: break-word; }
  button { font-size: 1rem; padding: 0.6rem 1.4rem; cursor: pointer; }
  .badge { display: inline-block; padding: 0.2rem 0.6rem; border-radius: 4px; font-weight: bold; }
  .fixed { background: #d4edda; } .failed { background: #f8d7da; }
  label { font-weight: 600; display: block; margin: 1rem 0 0.3rem; }
  .row { display: flex; gap: 1rem; align-items: center; margin-top: 1rem; flex-wrap: wrap; }
  .muted { color: #666; font-size: 0.9rem; }
</style>
</head>
<body>
<h1>FixPilot — Python Error-Fix Agent</h1>
<p class="muted">Paste broken Python code and its traceback. The agent diagnoses the cause,
applies a minimal fix, verifies it in an isolated sandbox, and reports back.</p>
<div class="row">
  <label for="example" style="margin:0">Try an example:</label>
  <select id="example"><option value="">— pick one —</option></select>
</div>
<label for="code">Python code</label>
<textarea id="code" placeholder="def compute_total(prices): ..."></textarea>
<label for="traceback">Traceback (optional — leave empty and FixPilot will run the code to capture it)</label>
<textarea id="traceback" style="min-height:6rem" placeholder="Traceback (most recent call last): ..."></textarea>
<label for="expected">Expected stdout (optional)</label>
<input type="text" id="expected" placeholder="e.g. Total: 55">
<div class="row">
  <label style="margin:0"><input type="checkbox" id="use_llm" checked> Use Gemini LLM diagnosis (uncheck for rule-based only)</label>
  <button id="fixBtn" type="button">Fix it</button>
</div>
<p id="status" class="muted"></p>
<div id="result" hidden>
  <h2>Result <span id="badge" class="badge"></span></h2>
  <p id="attempts" class="muted"></p>
  <h2>Diagnosis</h2>
  <p id="diagnosis"></p>
  <h2>What changed</h2>
  <pre id="diff"></pre>
  <h2>Patched code</h2>
  <pre id="patched"></pre>
  <h2>Verification</h2>
  <pre id="verify"></pre>
  <h2>Report</h2>
  <pre id="report"></pre>
</div>
<script>
const $ = (id) => document.getElementById(id);
async function loadExamples() {
  try {
    const names = await (await fetch('/examples')).json();
    for (const n of names) {
      const o = document.createElement('option');
      o.value = n; o.textContent = n; $('example').appendChild(o);
    }
  } catch (e) { /* examples optional */ }
}
$('example').addEventListener('change', async (ev) => {
  const name = ev.target.value;
  if (!name) return;
  const ex = await (await fetch('/examples/' + encodeURIComponent(name))).json();
  $('code').value = ex.code || '';
  $('traceback').value = ex.traceback || '';
  $('expected').value = ex.expected || '';
});
$('fixBtn').addEventListener('click', async () => {
  const btn = $('fixBtn');
  btn.disabled = true;
  $('status').textContent = 'Diagnosing, patching, verifying…';
  $('result').hidden = true;
  try {
    const resp = await fetch('/fix', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        code: $('code').value,
        traceback: $('traceback').value || null,
        expected: $('expected').value || null,
        use_llm: $('use_llm').checked
      })
    });
    const data = await resp.json();
    if (!resp.ok) { $('status').textContent = 'Error: ' + (data.error || resp.status); return; }
    const badge = $('badge');
    badge.textContent = data.status.toUpperCase();
    badge.className = 'badge ' + (data.status === 'fixed' ? 'fixed' : 'failed');
    $('attempts').textContent = data.attempts + ' attempt(s)';
    const d = data.diagnosis || {};
    $('diagnosis').textContent =
      (d.category || '?') + (d.error_line ? ' (line ' + d.error_line + ')' : '') + ' — ' +
      (d.root_cause || '') + ' Confidence: ' + Math.round((d.confidence || 0) * 100) + '%.' +
      (d.suggested_fix ? ' Suggested fix: ' + d.suggested_fix : '');
    $('diff').textContent = data.diff || 'No code changes were applied.';
    $('patched').textContent = data.patched_code || '';
    const v = data.verify || {};
    $('verify').textContent = 'Passed: ' + (v.passed ? 'Yes' : 'No') +
      ' | Exit code: ' + v.returncode + (v.timed_out ? ' | TIMED OUT' : '') +
      (v.stdout ? '\n\nStdout:\n' + v.stdout : '') +
      (v.stderr ? '\n\nStderr:\n' + v.stderr : '');
    $('report').textContent = data.report || '';
    $('result').hidden = false;
    $('status').textContent = '';
  } catch (e) {
    $('status').textContent = 'Request failed: ' + e;
  } finally {
    btn.disabled = false;
  }
});
loadExamples();
</script>
</body>
</html>
"""


def _example_names() -> list[str]:
    if not EXAMPLES_DIR.is_dir():
        return []
    return sorted(p.name for p in EXAMPLES_DIR.iterdir() if p.is_dir())


def _load_example(name: str) -> dict[str, str] | None:
    base = EXAMPLES_DIR / name
    if not base.is_dir():
        return None
    out: dict[str, str] = {}
    for field in ("code", "traceback", "expected"):
        fname = "broken.py" if field == "code" else f"{field}.txt"
        path = base / fname
        if not path.is_file():
            return None
        out[field] = path.read_text(encoding="utf-8")
    return out


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return _HTML


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "fixpilot", "version": __version__}


@app.get("/examples")
def list_examples() -> list[str]:
    return _example_names()


@app.get("/examples/{name}")
def get_example(name: str) -> JSONResponse:
    example = _load_example(name)
    if example is None:
        return JSONResponse({"error": "example not found"}, status_code=404)
    return JSONResponse(example)


@app.post("/fix")
async def fix_endpoint(request: Request) -> JSONResponse:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > MAX_BODY_BYTES:
                return JSONResponse(
                    {"error": f"request body must be at most {MAX_BODY_BYTES} bytes"},
                    status_code=413,
                )
        except ValueError:
            return JSONResponse({"error": "invalid Content-Length"}, status_code=400)

    try:
        payload = await request.json()
    except (json.JSONDecodeError, ValueError):
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)

    if not isinstance(payload, dict) or not isinstance(payload.get("code"), str):
        return JSONResponse(
            {"error": "JSON object with string field 'code' is required"},
            status_code=400,
        )
    traceback_text = payload.get("traceback")
    expected = payload.get("expected")
    if traceback_text is not None and not isinstance(traceback_text, str):
        return JSONResponse({"error": "'traceback' must be a string or null"}, status_code=400)
    if expected is not None and not isinstance(expected, str):
        return JSONResponse({"error": "'expected' must be a string or null"}, status_code=400)

    result = fix(
        code=payload["code"],
        traceback=traceback_text,
        expected=expected,
        use_llm=bool(payload.get("use_llm", True)),
    )
    return JSONResponse(result)


def main() -> None:
    """Run the FastAPI app with uvicorn (host/port from env for HF Spaces)."""
    import uvicorn

    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "7860"))
    uvicorn.run("fixpilot.app:app", host=host, port=port)


if __name__ == "__main__":
    main()
