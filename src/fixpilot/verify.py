"""Verification of patched Python code inside the isolated sandbox."""

from __future__ import annotations

from typing import Any

from fixpilot.sandbox import DEFAULT_TIMEOUT, run_code


def verify_code(
    code: str,
    expected: str | None = None,
    *,
    timeout: int | float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Run candidate code in the sandbox and check exit status and optional expected stdout.

    Args:
        code: Patched Python source code to execute in the sandbox.
        expected: Optional expected substring in stdout (stripped comparison fallback
            for trailing newlines). If omitted or empty, only exit code 0 is checked.
        timeout: Sandbox execution timeout in seconds.

    Returns:
        dict with keys: passed, stdout, stderr, returncode, timed_out.
    """
    run_res = run_code(code, timeout=timeout)
    passed = (not run_res["timed_out"]) and (run_res["returncode"] == 0)

    if passed and expected is not None and expected != "":
        stdout = run_res["stdout"]
        if expected not in stdout and expected.strip() not in stdout.strip():
            passed = False

    return {
        "passed": passed,
        "stdout": run_res["stdout"],
        "stderr": run_res["stderr"],
        "returncode": run_res["returncode"],
        "timed_out": run_res["timed_out"],
    }
