# FixPilot 12/04 deploy notes

## Completed (deploy-ready locally)

- `src/fixpilot/app.py` — replaced stdlib HTTP server with the FastAPI web UI (`app_fastapi.py` moved and removed). CLI (`src/fixpilot/cli.py`) untouched; `POST /fix` JSON contract preserved.
- `pyproject.toml` — added `fastapi>=0.115` and `uvicorn>=0.30` dependencies (matching `requirements.txt`).
- `tests/test_agent.py` — updated HTTP tests to `fastapi.testclient.TestClient`, added `module_not_found` to `EXAMPLE_NAMES` (6 fix-and-verify examples), and added a separate diagnosis-only test for `attribute_error`, `value_error`, `file_not_found`, and `syntax_error` (asserting rule-based category + `status == "failed"` + `"## Next Steps"`).
- `examples/module_not_found/expected.txt` — corrected spacing (`{"ok": true}`) to match Python's `json.dumps` output.
- Test suite — **38 passed, 0 failed** (including 10 example subtests) under both `pytest` and `unittest`.
- Live UI verification — started `uvicorn fixpilot.app:app --port 7860`, confirmed `GET /` (HTTP 200 HTML UI), `GET /health` (`{"status":"ok",...}`), and `POST /fix` on `name_error` (`use_llm: false`, `expected: "Total: 55"`) returned `status: "fixed"` with `verify.passed: true`.
- `docs/ARCHITECTURE.md` — replaced outline with the verified full architecture document (`docs/ARCHITECTURE-1204-draft.md` removed).
- `Dockerfile` + `requirements.txt` — ready for Hugging Face Spaces Docker SDK on port `7860`. (Local `docker build` was skipped because `docker` is not installed on this VM.)

## Blocked / User Action Needed: Hugging Face Spaces Deployment

No Hugging Face account exists yet. Once you create a free account at <https://huggingface.co/join> (no credit card required), deploy FixPilot using the steps below.

### 1. Create the Space (Docker SDK)

Option A — Hugging Face Web UI:
1. Go to <https://huggingface.co/new-space>.
2. Choose an owner (`<HF_USERNAME>`) and Space name (e.g. `fixpilot`).
3. Select **Space SDK: Docker** (Blank template) and **Hardware: CPU basic (free)**.
4. Set visibility to **Public** and click **Create Space**.

Option B — CLI (requires `huggingface_hub` and a write token from <https://huggingface.co/settings/tokens>):
```bash
pip install -U huggingface_hub
hf auth login
hf repo create fixpilot --repo-type space --space-sdk docker
```

### 2. Push the deployable files to the Space repo

Clone the empty Space repo into a temporary directory (outside this git repo), copy the runtime files, ensure the Space `README.md` has `app_port: 7860` in its YAML frontmatter, and push:

```bash
HF_USER="<HF_USERNAME>"
SPACE_NAME="fixpilot"
WORK_DIR="/tmp/hf-space-${SPACE_NAME}"

git clone "https://huggingface.co/spaces/${HF_USER}/${SPACE_NAME}" "${WORK_DIR}"

cp Dockerfile requirements.txt "${WORK_DIR}/"
cp -r src examples "${WORK_DIR}/"
find "${WORK_DIR}" -name "__pycache__" -type d -exec rm -rf {} +

# Verify README.md frontmatter includes `sdk: docker` and `app_port: 7860`
# (Hugging Face creates README.md when initializing the Space; add `app_port: 7860` if missing.)
cat "${WORK_DIR}/README.md"

cd "${WORK_DIR}"
git add Dockerfile requirements.txt src examples README.md
git commit -m "Deploy FixPilot FastAPI web UI"
git push
```

### 3. Configure the `GEMINI_API_KEY` secret

1. Open `https://huggingface.co/spaces/<HF_USERNAME>/fixpilot/settings`.
2. Under **Variables and secrets**, click **New secret**.
3. Set Name to `GEMINI_API_KEY` and paste your Gemini API key as the Value.
4. Save (the Space restarts automatically).

> Never paste or commit `GEMINI_API_KEY` into any repository file, `Dockerfile`, `.env`, or log. Without the secret, the Space still runs in deterministic rule-based mode.

### 4. Verify the live Space

1. Wait for the Space build status to turn **Running**.
2. Open `https://huggingface.co/spaces/<HF_USERNAME>/fixpilot` in a clean browser (or curl the direct Space URL `https://<HF_USERNAME>-fixpilot.hf.space/health`).
3. Pick `name_error` from the example dropdown, click **Fix it**, and verify status `FIXED` and sandbox output `Total: 55`.

## Deadline context

Zyrelyx submission deadline: 2026-12-07 13:00 Taipei. Hard submit-or-drop decision: 2026-12-07 10:00. Drop conditions: flow not end-to-end, no live deployment, or no demo video.
