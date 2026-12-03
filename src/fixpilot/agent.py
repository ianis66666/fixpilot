"""FixPilot agent orchestrator: Intake -> Diagnose -> Patch -> Verify -> Report."""

from __future__ import annotations

import difflib
from typing import Any

from fixpilot.diagnose import diagnose
from fixpilot.patch import generate_patch
from fixpilot.report import render_markdown
from fixpilot.sandbox import DEFAULT_TIMEOUT
from fixpilot.verify import verify_code

MAX_RETRIES = 3


def _unified_diff(original: str, patched: str) -> str:
    if original == patched:
        return ""
    diff_lines = list(
        difflib.unified_diff(
            original.splitlines(),
            patched.splitlines(),
            fromfile="a/code.py",
            tofile="b/code.py",
            lineterm="",
        )
    )
    return "\n".join(diff_lines) + ("\n" if diff_lines else "")


def fix(
    code: str,
    traceback: str | None = None,
    expected: str | None = None,
    use_llm: bool = True,
    *,
    max_retries: int = MAX_RETRIES,
    timeout: int | float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Run the FixPilot repair loop on broken Python code.

    Steps:
        1. Intake: if no traceback is provided, run the code in the sandbox to capture one.
        2. Diagnose -> Patch -> Verify loop (up to `max_retries` attempts, default 3).
           On verification failure, re-diagnose using the new sandbox stderr.
        3. Report: render concise Markdown summary.

    Returns:
        dict with keys: status ('fixed' | 'failed'), attempts, diagnosis,
        diff, patched_code, verify, report.
    """
    current_code = code
    current_tb = traceback

    # Intake: capture traceback from sandbox if none was supplied
    if not current_tb or not current_tb.strip():
        initial_verify = verify_code(current_code, expected=expected, timeout=timeout)
        if initial_verify["passed"]:
            diagnosis = {
                "category": "None",
                "root_cause": "Code already runs and passes verification without errors.",
                "error_line": None,
                "confidence": 1.0,
                "suggested_fix": "No changes needed.",
            }
            result: dict[str, Any] = {
                "status": "fixed",
                "attempts": 0,
                "diagnosis": diagnosis,
                "diff": "",
                "patched_code": current_code,
                "verify": initial_verify,
                "report": "",
            }
            result["report"] = render_markdown(result)
            return result
        if initial_verify["stderr"]:
            current_tb = initial_verify["stderr"]

    attempts = 0
    last_diagnosis: dict[str, Any] = {
        "category": "UnknownError",
        "root_cause": "Diagnosis did not run.",
        "error_line": None,
        "confidence": 0.0,
        "suggested_fix": "",
    }
    last_verify: dict[str, Any] = {
        "passed": False,
        "stdout": "",
        "stderr": current_tb or "",
        "returncode": 1,
        "timed_out": False,
    }

    for attempt in range(1, max(1, max_retries) + 1):
        attempts = attempt
        diagnosis = diagnose(current_code, current_tb, use_llm=use_llm)
        last_diagnosis = diagnosis

        patch_result = generate_patch(current_code, diagnosis, traceback_text=current_tb)
        candidate_code = patch_result["patched_code"]
        changed = candidate_code != current_code

        verify_result = verify_code(candidate_code, expected=expected, timeout=timeout)
        last_verify = verify_result

        if changed:
            current_code = candidate_code

        if verify_result["passed"]:
            break

        new_tb = verify_result.get("stderr") or ""
        if new_tb and new_tb != current_tb:
            current_tb = new_tb
        elif not changed:
            # No patch produced and no new failure output to act on
            break

    passed = bool(last_verify.get("passed"))
    status = "fixed" if passed else "failed"
    final_diff = _unified_diff(code, current_code)

    result = {
        "status": status,
        "attempts": attempts,
        "diagnosis": last_diagnosis,
        "diff": final_diff,
        "patched_code": current_code,
        "verify": last_verify,
        "report": "",
    }
    result["report"] = render_markdown(result)
    return result
