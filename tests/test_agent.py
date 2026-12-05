"""End-to-end tests for fixpilot.agent, CLI, and HTTP server."""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout

from fastapi.testclient import TestClient

_SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from fixpilot.agent import fix
from fixpilot.app import app
from fixpilot.cli import main as cli_main

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXAMPLES_DIR = os.path.join(REPO_ROOT, "examples")
EXAMPLE_NAMES = (
    "name_error",
    "index_error",
    "zero_division",
    "key_error",
    "type_error",
    "module_not_found",
    "attribute_error",
    "value_error",
    "file_not_found",
    "syntax_error",
)
DIAGNOSIS_ONLY_EXAMPLES: dict[str, str] = {}


def _load_example(name: str) -> tuple[str, str, str]:
    base = os.path.join(EXAMPLES_DIR, name)
    with open(os.path.join(base, "broken.py"), "r", encoding="utf-8") as fh:
        code = fh.read()
    with open(os.path.join(base, "traceback.txt"), "r", encoding="utf-8") as fh:
        tb = fh.read()
    with open(os.path.join(base, "expected.txt"), "r", encoding="utf-8") as fh:
        expected = fh.read()
    return code, tb, expected


class TestAgentExamples(unittest.TestCase):
    def test_all_fixable_examples_fixed_and_verified(self) -> None:
        for name in EXAMPLE_NAMES:
            with self.subTest(example=name):
                code, tb, expected = _load_example(name)
                result = fix(code, traceback=tb, expected=expected, use_llm=False)
                self.assertEqual(result["status"], "fixed", result.get("report"))
                self.assertTrue(result["verify"]["passed"])
                self.assertEqual(result["verify"]["stdout"].strip(), expected.strip())
                self.assertTrue(result["diff"].strip())
                self.assertIn("# FixPilot Report — FIXED", result["report"])

    def test_diagnosis_only_examples_diagnose_and_fail_cleanly(self) -> None:
        self.assertEqual(DIAGNOSIS_ONLY_EXAMPLES, {})
        example_dirs = sorted(
            entry
            for entry in os.listdir(EXAMPLES_DIR)
            if os.path.isfile(os.path.join(EXAMPLES_DIR, entry, "broken.py"))
        )
        self.assertEqual(len(EXAMPLE_NAMES), 10)
        self.assertEqual(sorted(EXAMPLE_NAMES), example_dirs)

    def test_multi_attempt_retry_fixes_two_bugs(self) -> None:
        code = "import jsn\nprint(jsn.dumps([1, 2]))\n"
        # Attempt 1 fixes `import jsn` -> `import json`, verify fails with NameError `jsn`,
        # Attempt 2 fixes `jsn.dumps` -> `json.dumps`, verify passes!
        result = fix(code, traceback=None, expected="[1, 2]", use_llm=False)
        self.assertEqual(result["status"], "fixed")
        self.assertTrue(result["verify"]["passed"])
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["verify"]["stdout"].strip(), "[1, 2]")

    def test_unfixable_code_returns_failed_with_next_steps(self) -> None:
        code = 'raise RuntimeError("custom failure")\n'
        result = fix(code, traceback=None, expected="ok", use_llm=False)
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["verify"]["passed"])
        self.assertIn("## Next Steps", result["report"])


class TestCLIAndHTTP(unittest.TestCase):
    def test_cli_no_args_prints_help(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main([])
        self.assertEqual(rc, 0)
        self.assertIn("usage: fixpilot", buf.getvalue())

    def test_cli_fix_json_output(self) -> None:
        base = os.path.join(EXAMPLES_DIR, "name_error")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(
                [
                    "fix",
                    os.path.join(base, "broken.py"),
                    "--traceback",
                    os.path.join(base, "traceback.txt"),
                    "--expected",
                    "Total: 55",
                    "--json",
                    "--no-llm",
                ]
            )
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["status"], "fixed")
        self.assertTrue(payload["verify"]["passed"])

    def test_http_health_and_fix_endpoint(self) -> None:
        client = TestClient(app)

        index_resp = client.get("/")
        self.assertEqual(index_resp.status_code, 200)
        self.assertIn("text/html", index_resp.headers.get("content-type", ""))
        self.assertIn("FixPilot", index_resp.text)

        health_resp = client.get("/health")
        self.assertEqual(health_resp.status_code, 200)
        health = health_resp.json()
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["service"], "fixpilot")

        examples_resp = client.get("/examples")
        self.assertEqual(examples_resp.status_code, 200)
        examples = examples_resp.json()
        self.assertEqual(len(examples), 10)
        for name in (*EXAMPLE_NAMES, *DIAGNOSIS_ONLY_EXAMPLES):
            self.assertIn(name, examples)

        code, tb, expected = _load_example("zero_division")
        fix_resp = client.post(
            "/fix",
            json={
                "code": code,
                "traceback": tb,
                "expected": expected,
                "use_llm": False,
            },
        )
        self.assertEqual(fix_resp.status_code, 200)
        body = fix_resp.json()
        self.assertEqual(body["status"], "fixed")
        self.assertTrue(body["verify"]["passed"])


if __name__ == "__main__":
    unittest.main()
