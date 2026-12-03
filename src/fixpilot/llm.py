"""Gemini REST client for structured Python error diagnosis (stdlib only)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

DEFAULT_MODEL = "gemini-3.5-flash-lite"  # 2026-12-03: gemini-2.5-flash retired for new API keys (404 "no longer available to new users"); API recommends gemini-3.5-flash-lite, verified live.
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "category": {"type": "STRING"},
        "root_cause": {"type": "STRING"},
        "error_line": {"type": "INTEGER", "nullable": True},
        "suggested_fix": {"type": "STRING"},
    },
    "required": ["category", "root_cause", "error_line", "suggested_fix"],
}


def _build_prompt(code: str, traceback_text: str | None) -> str:
    numbered_lines = "\n".join(
        f"{idx}: {line}" for idx, line in enumerate(code.splitlines(), start=1)
    )
    tb_section = traceback_text.strip() if traceback_text else "(no traceback provided)"
    return (
        "You are FixPilot, a Python error diagnosis assistant. "
        "Analyze the numbered Python source code and traceback, then return ONLY a JSON "
        "object with keys: category (the Python exception class name, e.g. NameError), "
        "root_cause (concise explanation), error_line (1-based line number in the source "
        "code or null if unknown), and suggested_fix (concrete minimal fix description).\n\n"
        f"Source code:\n```python\n{numbered_lines}\n```\n\n"
        f"Traceback:\n```\n{tb_section}\n```"
    )


def _normalize_response(payload: Any) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    category = payload.get("category")
    root_cause = payload.get("root_cause")
    suggested_fix = payload.get("suggested_fix")
    error_line = payload.get("error_line")

    if not isinstance(category, str) or not category.strip():
        return None
    if not isinstance(root_cause, str) or not root_cause.strip():
        return None
    if not isinstance(suggested_fix, str) or not suggested_fix.strip():
        return None

    parsed_line: int | None
    if error_line is None:
        parsed_line = None
    elif isinstance(error_line, bool):
        parsed_line = None
    elif isinstance(error_line, int):
        parsed_line = error_line if error_line > 0 else None
    elif isinstance(error_line, str) and error_line.strip().isdigit():
        parsed_line = int(error_line.strip())
    else:
        parsed_line = None

    return {
        "category": category.strip(),
        "root_cause": root_cause.strip(),
        "error_line": parsed_line,
        "suggested_fix": suggested_fix.strip(),
    }


def diagnose_with_llm(
    code: str,
    traceback_text: str | None = None,
    *,
    model: str = DEFAULT_MODEL,
    timeout: float = 15.0,
) -> dict[str, Any] | None:
    """Call Gemini REST API for structured diagnosis.

    Returns a dict with keys {category, root_cause, error_line, suggested_fix},
    or None if GEMINI_API_KEY is missing or the API call fails.
    """
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": _build_prompt(code, traceback_text)}],
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
            "responseSchema": _RESPONSE_SCHEMA,
        },
    }

    req = urllib.request.Request(
        url=url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
        envelope = json.loads(raw)
        candidates = envelope.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            return None
        parts = candidates[0].get("content", {}).get("parts")
        if not isinstance(parts, list) or not parts:
            return None
        text = parts[0].get("text")
        if not isinstance(text, str) or not text.strip():
            return None
        parsed = json.loads(text)
        return _normalize_response(parsed)
    except (
        urllib.error.URLError,
        urllib.error.HTTPError,
        TimeoutError,
        OSError,
        json.JSONDecodeError,
        KeyError,
        IndexError,
        TypeError,
        ValueError,
    ):
        return None
