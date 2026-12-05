"""Unit tests for fixpilot.diagnose and fixpilot.llm fallback behavior."""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

_SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from fixpilot.diagnose import diagnose, parse_traceback
from fixpilot.llm import diagnose_with_llm


class TestParseTraceback(unittest.TestCase):
    def test_extracts_last_frame_line_and_exception(self) -> None:
        tb = (
            "Traceback (most recent call last):\n"
            '  File "app.py", line 12, in main\n'
            "    helper()\n"
            '  File "app.py", line 4, in helper\n'
            "    return x / 0\n"
            "ZeroDivisionError: division by zero\n"
        )
        parsed = parse_traceback(tb)
        self.assertEqual(parsed["exception_type"], "ZeroDivisionError")
        self.assertEqual(parsed["message"], "division by zero")
        self.assertEqual(parsed["error_line"], 4)
        self.assertEqual(len(parsed["frames"]), 2)

    def test_parses_syntax_error_traceback(self) -> None:
        tb = (
            '  File "bad.py", line 2\n'
            "    if True\n"
            "           ^\n"
            "SyntaxError: expected ':'\n"
        )
        parsed = parse_traceback(tb)
        self.assertEqual(parsed["exception_type"], "SyntaxError")
        self.assertEqual(parsed["error_line"], 2)


class TestRuleBasedDiagnose(unittest.TestCase):
    def _assert_shape(self, result: dict) -> None:
        for key in ("category", "root_cause", "error_line", "confidence", "suggested_fix"):
            self.assertIn(key, result)
        self.assertIsInstance(result["confidence"], float)
        self.assertGreaterEqual(result["confidence"], 0.0)
        self.assertLessEqual(result["confidence"], 1.0)

    def test_name_error(self) -> None:
        code = "total = 10\nprint(totla)\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 2, in <module>\n'
            "    print(totla)\n"
            "NameError: name 'totla' is not defined\n"
        )
        res = diagnose(code, tb, use_llm=False)
        self._assert_shape(res)
        self.assertEqual(res["category"], "NameError")
        self.assertEqual(res["error_line"], 2)
        self.assertIn("total", res["suggested_fix"])

    def test_type_error(self) -> None:
        code = 'x = "count: " + 5\n'
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 1, in <module>\n'
            '    x = "count: " + 5\n'
            'TypeError: can only concatenate str (not "int") to str\n'
        )
        res = diagnose(code, tb, use_llm=False)
        self._assert_shape(res)
        self.assertEqual(res["category"], "TypeError")
        self.assertEqual(res["error_line"], 1)

    def test_index_error(self) -> None:
        code = "items = [1, 2]\nfor i in range(len(items) + 1):\n    print(items[i])\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 3, in <module>\n'
            "    print(items[i])\n"
            "IndexError: list index out of range\n"
        )
        res = diagnose(code, tb, use_llm=False)
        self._assert_shape(res)
        self.assertEqual(res["category"], "IndexError")
        self.assertEqual(res["error_line"], 3)
        self.assertIn("Off-by-one", res["root_cause"])

    def test_key_error(self) -> None:
        code = 'd = {"a": 1}\nprint(d["b"])\n'
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 2, in <module>\n'
            '    print(d["b"])\n'
            "KeyError: 'b'\n"
        )
        res = diagnose(code, tb, use_llm=False)
        self._assert_shape(res)
        self.assertEqual(res["category"], "KeyError")
        self.assertEqual(res["error_line"], 2)
        self.assertIn(".get", res["suggested_fix"])

    def test_attribute_error(self) -> None:
        code = "x = None\nx.strip()\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 2, in <module>\n'
            "    x.strip()\n"
            "AttributeError: 'NoneType' object has no attribute 'strip'\n"
        )
        res = diagnose(code, tb, use_llm=False)
        self._assert_shape(res)
        self.assertEqual(res["category"], "AttributeError")
        self.assertEqual(res["error_line"], 2)

    def test_zero_division_error(self) -> None:
        code = "x = 10 / 0\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 1, in <module>\n'
            "    x = 10 / 0\n"
            "ZeroDivisionError: division by zero\n"
        )
        res = diagnose(code, tb, use_llm=False)
        self._assert_shape(res)
        self.assertEqual(res["category"], "ZeroDivisionError")
        self.assertEqual(res["error_line"], 1)

    def test_value_error(self) -> None:
        code = 'n = int("abc")\n'
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 1, in <module>\n'
            '    n = int("abc")\n'
            "ValueError: invalid literal for int() with base 10: 'abc'\n"
        )
        res = diagnose(code, tb, use_llm=False)
        self._assert_shape(res)
        self.assertEqual(res["category"], "ValueError")
        self.assertEqual(res["error_line"], 1)

    def test_import_and_module_not_found_error(self) -> None:
        code = "import jsn\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 1, in <module>\n'
            "    import jsn\n"
            "ModuleNotFoundError: No module named 'jsn'\n"
        )
        res = diagnose(code, tb, use_llm=False)
        self._assert_shape(res)
        self.assertEqual(res["category"], "ModuleNotFoundError")
        self.assertEqual(res["error_line"], 1)
        self.assertIn("json", res["suggested_fix"])

        tb2 = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 1, in <module>\n'
            "    from math import sqrtt\n"
            "ImportError: cannot import name 'sqrtt' from 'math'\n"
        )
        res2 = diagnose("from math import sqrtt\n", tb2, use_llm=False)
        self._assert_shape(res2)
        self.assertEqual(res2["category"], "ImportError")

    def test_indentation_and_syntax_error(self) -> None:
        code_indent = "def f():\nreturn 1\n"
        res_indent = diagnose(code_indent, None, use_llm=False)
        self._assert_shape(res_indent)
        self.assertEqual(res_indent["category"], "IndentationError")
        self.assertEqual(res_indent["error_line"], 2)

        code_syn = "if True\n    pass\n"
        res_syn = diagnose(code_syn, None, use_llm=False)
        self._assert_shape(res_syn)
        self.assertEqual(res_syn["category"], "SyntaxError")
        self.assertEqual(res_syn["error_line"], 1)

    def test_file_not_found_error(self) -> None:
        code = 'open("missing.txt")\n'
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 1, in <module>\n'
            '    open("missing.txt")\n'
            "FileNotFoundError: [Errno 2] No such file or directory: 'missing.txt'\n"
        )
        res = diagnose(code, tb, use_llm=False)
        self._assert_shape(res)
        self.assertEqual(res["category"], "FileNotFoundError")
        self.assertEqual(res["error_line"], 1)

    def test_llm_returns_none_without_key_and_falls_back(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(diagnose_with_llm("print(x)", "NameError: name 'x' is not defined"))
            res = diagnose(
                "total = 1\nprint(totla)\n",
                '  File "a.py", line 2, in <module>\nNameError: name \'totla\' is not defined\n',
                use_llm=True,
            )
            self.assertEqual(res["category"], "NameError")
            self.assertEqual(res["error_line"], 2)


if __name__ == "__main__":
    unittest.main()
