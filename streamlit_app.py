"""Streamlit web UI for FixPilot — Python Error-Fix Agent.

Reuses the existing FixPilot agent (`fixpilot.agent.fix`) and bundled
examples (`examples/`) without duplicating diagnosis, patching, or sandbox
logic. Designed to run from the repository root on Streamlit Community Cloud.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import streamlit as st

_REPO_ROOT = Path(__file__).resolve().parent
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from fixpilot.agent import fix  # noqa: E402

EXAMPLES_DIR = _REPO_ROOT / "examples"
_NO_EXAMPLE = "— select an example —"


def _example_names() -> list[str]:
    """Return sorted bundled example directory names under EXAMPLES_DIR."""
    if not EXAMPLES_DIR.is_dir():
        return []
    return sorted(p.name for p in EXAMPLES_DIR.iterdir() if p.is_dir())


def _load_example(name: str) -> dict[str, str] | None:
    """Load broken.py, traceback.txt, and expected.txt for a named example."""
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


def _resolve_gemini_api_key() -> str:
    """Resolve GEMINI_API_KEY from st.secrets first, falling back to os.environ.

    When found, writes os.environ["GEMINI_API_KEY"] so
    fixpilot.llm.diagnose_with_llm() can read it.
    """
    secret_key = ""
    try:
        raw = st.secrets.get("GEMINI_API_KEY", "")
        if isinstance(raw, str):
            secret_key = raw.strip()
    except Exception:
        secret_key = ""

    if secret_key:
        os.environ["GEMINI_API_KEY"] = secret_key
        return secret_key

    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key:
        os.environ["GEMINI_API_KEY"] = env_key
        return env_key

    return ""


def _on_example_change() -> None:
    """Populate input fields when a bundled example is selected."""
    selected = st.session_state.get("selected_example", _NO_EXAMPLE)
    if selected == _NO_EXAMPLE:
        return
    example = _load_example(selected)
    if example is not None:
        st.session_state["code_input"] = example["code"]
        st.session_state["traceback_input"] = example["traceback"]
        st.session_state["expected_input"] = example["expected"].strip()
        st.session_state["last_result"] = None


def _render_result(result: dict[str, Any]) -> None:
    """Render diagnosis, proposed patch, sandbox verification, and fix report."""
    status = str(result.get("status", "failed")).lower()
    attempts = int(result.get("attempts", 0))

    if status == "fixed":
        st.success(f"FIXED in {attempts} attempt(s)")
    else:
        st.error(f"FAILED after {attempts} attempt(s)")

    diagnosis = result.get("diagnosis") or {}
    category = diagnosis.get("category") or "UnknownError"
    error_line = diagnosis.get("error_line")
    confidence = float(diagnosis.get("confidence") or 0.0)
    root_cause = diagnosis.get("root_cause") or "No root cause identified."
    suggested_fix = diagnosis.get("suggested_fix") or ""

    st.subheader("Diagnosis")
    line_suffix = f" (line {error_line})" if error_line is not None else ""
    st.markdown(
        f"- **Category:** `{category}`{line_suffix}\n"
        f"- **Confidence:** {confidence * 100:.0f}%\n"
        f"- **Root Cause:** {root_cause}"
        + (f"\n- **Suggested Fix:** {suggested_fix}" if suggested_fix else "")
    )

    st.subheader("Proposed Patch")
    diff = result.get("diff") or ""
    if diff.strip():
        st.markdown("**Diff**")
        st.code(diff, language="diff")
    else:
        st.info("No code changes were applied.")

    st.markdown("**Patched Code**")
    st.code(result.get("patched_code") or "", language="python")

    st.subheader("Sandbox Verification")
    verify = result.get("verify") or {}
    passed = bool(verify.get("passed"))
    returncode = verify.get("returncode")
    timed_out = bool(verify.get("timed_out"))
    outcome_label = "fixed / passed" if passed else "failed"
    timeout_note = " | TIMED OUT" if timed_out else ""
    st.markdown(
        f"- **Outcome:** `{outcome_label}`\n"
        f"- **Exit Code:** `{returncode}`{timeout_note}"
    )

    stdout = verify.get("stdout") or ""
    stderr = verify.get("stderr") or ""
    if stdout:
        st.markdown("**Stdout**")
        st.code(stdout, language="text")
    if stderr:
        st.markdown("**Stderr**")
        st.code(stderr, language="text")

    st.subheader("Fix Report")
    report = result.get("report") or ""
    if report:
        st.markdown(report)


def main() -> None:
    """Render the FixPilot Streamlit application."""
    st.set_page_config(page_title="FixPilot — Python Error-Fix Agent", layout="centered")
    st.title("FixPilot — Python Error-Fix Agent")
    st.write(
        "Select a bundled example or paste broken Python code and its traceback; "
        "FixPilot diagnoses the cause, applies a minimal patch, verifies it in an "
        "isolated sandbox, and produces a fix report."
    )

    api_key = _resolve_gemini_api_key()
    use_llm = bool(api_key)
    if not use_llm:
        st.info(
            "LLM diagnosis is disabled (`GEMINI_API_KEY` not set). "
            "Running in deterministic rule-based mode (LLM 診斷已關閉、目前為規則式模式)."
        )

    st.session_state.setdefault("code_input", "")
    st.session_state.setdefault("traceback_input", "")
    st.session_state.setdefault("expected_input", "")
    st.session_state.setdefault("last_result", None)

    example_options = [_NO_EXAMPLE] + _example_names()
    st.selectbox(
        "Load an example (optional)",
        options=example_options,
        key="selected_example",
        on_change=_on_example_change,
    )

    code_input = st.text_area(
        "Python code",
        key="code_input",
        height=220,
        placeholder="def compute_total(prices):\n    ...",
    )
    traceback_input = st.text_area(
        "Traceback (optional — leave empty and FixPilot will run the code to capture it)",
        key="traceback_input",
        height=140,
        placeholder="Traceback (most recent call last): ...",
    )
    expected_input = st.text_input(
        "Expected stdout (optional)",
        key="expected_input",
        placeholder="e.g. Total: 55",
    )

    if st.button("Run", type="primary"):
        if not code_input.strip():
            st.warning("Please select an example or paste Python code before running.")
        else:
            with st.spinner("Diagnosing, patching, and verifying in sandbox..."):
                st.session_state["last_result"] = fix(
                    code=code_input,
                    traceback=traceback_input if traceback_input.strip() else None,
                    expected=expected_input if expected_input.strip() else None,
                    use_llm=use_llm,
                )

    last_result = st.session_state.get("last_result")
    if isinstance(last_result, dict):
        st.divider()
        _render_result(last_result)


if __name__ == "__main__":
    main()
