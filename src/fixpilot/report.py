"""Markdown fix report renderer for FixPilot results."""

from __future__ import annotations

from typing import Any


def _summarize_diff(diff: str) -> str:
    if not diff.strip():
        return "No code changes were applied."
    added = 0
    removed = 0
    for line in diff.splitlines():
        if line.startswith(("+++", "---", "@@")):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return f"{added} line(s) added, {removed} line(s) removed."


def render_markdown(result: dict[str, Any]) -> str:
    """Render a concise Markdown report from an agent.fix() result dict.

    Includes: status, root cause, what changed (diff summary + unified diff),
    verification results, diagnosis confidence, and next steps when unfixed.
    """
    status = result.get("status", "failed")
    attempts = result.get("attempts", 0)
    diagnosis = result.get("diagnosis") or {}
    diff = result.get("diff") or ""
    verify = result.get("verify") or {}

    category = diagnosis.get("category", "UnknownError")
    root_cause = diagnosis.get("root_cause", "No root cause identified.")
    error_line = diagnosis.get("error_line")
    confidence = diagnosis.get("confidence", 0.0)
    suggested_fix = diagnosis.get("suggested_fix", "")

    line_info = f" (line {error_line})" if error_line is not None else ""
    conf_pct = f"{float(confidence) * 100:.0f}%"

    passed = bool(verify.get("passed"))
    returncode = verify.get("returncode")
    timed_out = bool(verify.get("timed_out"))
    stdout = (verify.get("stdout") or "").strip()
    stderr = (verify.get("stderr") or "").strip()

    lines: list[str] = [
        f"# FixPilot Report — {status.upper()}",
        "",
        f"- **Status:** `{status}` ({attempts} attempt(s))",
        f"- **Category:** `{category}`{line_info}",
        f"- **Confidence:** {conf_pct}",
        "",
        "## Root Cause",
        "",
        root_cause,
        "",
        "## What Changed",
        "",
        _summarize_diff(diff),
    ]

    if diff.strip():
        lines.extend(["", "```diff", diff.rstrip("\n"), "```"])

    lines.extend(["", "## Verification Results", ""])
    if timed_out:
        lines.append("- **Passed:** No (execution timed out in sandbox)")
    else:
        lines.append(f"- **Passed:** {'Yes' if passed else 'No'}")
        lines.append(f"- **Exit Code:** `{returncode}`")

    if stdout:
        lines.extend(["", "**Stdout:**", "```text", stdout, "```"])
    if stderr and not passed:
        lines.extend(["", "**Stderr:**", "```text", stderr, "```"])

    if status != "fixed":
        lines.extend(["", "## Next Steps", ""])
        if suggested_fix:
            lines.append(f"- Review suggested fix: {suggested_fix}")
        lines.append("- Provide a complete traceback and expected output to guide diagnosis.")
        lines.append("- Configure `GEMINI_API_KEY` to enable LLM-assisted diagnosis for complex bugs.")
        lines.append("- Inspect the failing line manually and add a targeted unit test.")

    return "\n".join(lines) + "\n"
