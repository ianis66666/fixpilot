"""Security and isolation unit tests for fixpilot.sandbox."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

_SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from fixpilot.sandbox import run_code


class TestSandbox(unittest.TestCase):
    def test_runs_valid_code_and_captures_stdout(self) -> None:
        res = run_code('print("hello sandbox")\n')
        self.assertFalse(res["timed_out"])
        self.assertEqual(res["returncode"], 0)
        self.assertEqual(res["stdout"].strip(), "hello sandbox")
        self.assertEqual(res["stderr"], "")

    def test_timeout_kills_sleep_loop(self) -> None:
        code = "import time\nwhile True:\n    time.sleep(0.2)\n"
        res = run_code(code, timeout=1)
        self.assertTrue(res["timed_out"])
        self.assertNotEqual(res["returncode"], 0)

    def test_network_socket_blocked(self) -> None:
        code = "import socket\ns = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
        res = run_code(code, timeout=5)
        self.assertFalse(res["timed_out"])
        self.assertNotEqual(res["returncode"], 0)
        self.assertIn("PermissionError", res["stderr"])

    def test_raw_socket_connect_blocked(self) -> None:
        code = "import _socket\ns = _socket.socket()\n"
        res = run_code(code, timeout=5)
        self.assertFalse(res["timed_out"])
        self.assertNotEqual(res["returncode"], 0)
        self.assertIn("PermissionError", res["stderr"])

    def test_cannot_write_outside_tempdir(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fixpilot_outside_") as outside_dir:
            target = os.path.join(outside_dir, "escape.txt")
            code = f'with open({target!r}, "w") as fh:\n    fh.write("escaped")\n'
            res = run_code(code, timeout=5)
            self.assertFalse(os.path.exists(target))
            self.assertNotEqual(res["returncode"], 0)
            self.assertIn("PermissionError", res["stderr"])

    def test_can_write_inside_own_tempdir(self) -> None:
        code = (
            'with open("local_ok.txt", "w") as fh:\n'
            '    fh.write("contained")\n'
            'with open("local_ok.txt", "r") as fh:\n'
            '    print(fh.read())\n'
        )
        res = run_code(code, timeout=5)
        self.assertEqual(res["returncode"], 0)
        self.assertEqual(res["stdout"].strip(), "contained")

    def test_env_is_scrubbed(self) -> None:
        code = (
            "import os\n"
            'for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "GEMINI_API_KEY"):\n'
            "    assert k not in os.environ, k\n"
            'print("CLEAN")\n'
        )
        res = run_code(code, timeout=5)
        self.assertEqual(res["returncode"], 0)
        self.assertEqual(res["stdout"].strip(), "CLEAN")


if __name__ == "__main__":
    unittest.main()
