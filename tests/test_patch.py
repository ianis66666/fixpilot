"""Unit tests for fixpilot.patch minimal diff generation."""

from __future__ import annotations

import os
import sys
import unittest

_SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from fixpilot.diagnose import diagnose
from fixpilot.patch import _is_valid_python, generate_patch
from fixpilot.sandbox import run_code

EXAMPLES_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "examples"))


def _load_example(name: str) -> tuple[str, str, str]:
    base = os.path.join(EXAMPLES_DIR, name)
    with open(os.path.join(base, "broken.py"), "r", encoding="utf-8") as fh:
        code = fh.read()
    with open(os.path.join(base, "traceback.txt"), "r", encoding="utf-8") as fh:
        tb = fh.read()
    with open(os.path.join(base, "expected.txt"), "r", encoding="utf-8") as fh:
        expected = fh.read()
    return code, tb, expected


class TestGeneratePatch(unittest.TestCase):
    def test_name_error_typo_uses_difflib(self) -> None:
        code = "message = 'hello'\nprint(mesage)\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 2, in <module>\n'
            "    print(mesage)\n"
            "NameError: name 'mesage' is not defined\n"
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("print(message)", patch["patched_code"])
        self.assertEqual(patch["changed_lines"], [2])
        self.assertIn("-print(mesage)", patch["diff"])
        self.assertIn("+print(message)", patch["diff"])

    def test_name_error_undefined_initializes_variable(self) -> None:
        code = "counter += 1\nprint(counter)\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 1, in <module>\n'
            "    counter += 1\n"
            "NameError: name 'counter' is not defined\n"
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("counter = 0", patch["patched_code"])
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), "1")

    def test_name_error_missing_stdlib_import(self) -> None:
        code = 'print(json.dumps({"ok": True}))\n'
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 1, in <module>\n'
            '    print(json.dumps({"ok": True}))\n'
            "NameError: name 'json' is not defined\n"
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("import json", patch["patched_code"])
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), '{"ok": true}')

    def test_index_error_off_by_one_loop(self) -> None:
        code = "nums = [1, 2, 3]\ntotal = 0\nfor i in range(len(nums) + 1):\n    total += nums[i]\nprint(total)\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 4, in <module>\n'
            "    total += nums[i]\n"
            "IndexError: list index out of range\n"
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("range(len(nums))", patch["patched_code"])
        self.assertEqual(patch["changed_lines"], [3])
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), "6")

    def test_index_error_bounds_guard_direct_access(self) -> None:
        code = "nums = [10, 20]\nidx = 5\nval = nums[idx]\nprint(val)\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 3, in <module>\n'
            "    val = nums[idx]\n"
            "IndexError: list index out of range\n"
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("0 <= idx < len(nums)", patch["patched_code"])
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), "None")

    def test_key_error_uses_dot_get_with_default(self) -> None:
        code = 'counts = {"a": 2}\ntotal = 5 + counts["b"]\nprint(total)\n'
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 2, in <module>\n'
            '    total = 5 + counts["b"]\n'
            "KeyError: 'b'\n"
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("counts.get('b', 0)", patch["patched_code"])
        self.assertEqual(patch["changed_lines"], [2])
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), "5")

    def test_zero_division_guards_divisor(self) -> None:
        code = "a = 10\nb = 0\nres = a / b\nprint(res)\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 3, in <module>\n'
            "    res = a / b\n"
            "ZeroDivisionError: division by zero\n"
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("if b != 0 else 0.0", patch["patched_code"])
        self.assertEqual(patch["changed_lines"], [3])
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), "0.0")

    def test_type_error_none_plus_int(self) -> None:
        code = "bonus = None\ntotal = bonus + 10\nprint(total)\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 2, in <module>\n'
            "    total = bonus + 10\n"
            "TypeError: unsupported operand type(s) for +: 'NoneType' and 'int'\n"
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("(bonus or 0)", patch["patched_code"])
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), "10")

    def test_type_error_str_plus_int(self) -> None:
        code = 'count = 7\nprint("Items: " + count)\n'
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 2, in <module>\n'
            '    print("Items: " + count)\n'
            'TypeError: can only concatenate str (not "int") to str\n'
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("str(count)", patch["patched_code"])
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), "Items: 7")

    def test_import_error_fixes_misspelled_stdlib_module(self) -> None:
        code = "import jsn\nprint(jsn.dumps([1, 2]))\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 1, in <module>\n'
            "    import jsn\n"
            "ModuleNotFoundError: No module named 'jsn'\n"
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("import json", patch["patched_code"])
        self.assertEqual(patch["changed_lines"], [1])

    def test_import_error_fixes_misspelled_symbol(self) -> None:
        code = "from math import sqrtt\nprint(int(sqrtt(9)))\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 1, in <module>\n'
            "    from math import sqrtt\n"
            "ImportError: cannot import name 'sqrtt' from 'math'\n"
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("from math import sqrt", patch["patched_code"])

    def test_attribute_error_example_uses_did_you_mean(self) -> None:
        code, tb, expected = _load_example("attribute_error")
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("text.upper()", patch["patched_code"])
        self.assertTrue(_is_valid_python(patch["patched_code"]))
        self.assertEqual(patch["changed_lines"], [2])
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), expected.strip())

    def test_attribute_error_builtin_difflib_fallback(self) -> None:
        code = "items = [1, 2]\nitems.apend(3)\nprint(items)\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 2, in <module>\n'
            "    items.apend(3)\n"
            "AttributeError: 'list' object has no attribute 'apend'\n"
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("items.append(3)", patch["patched_code"])
        self.assertTrue(_is_valid_python(patch["patched_code"]))
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), "[1, 2, 3]")

    def test_value_error_example_converts_int_to_float(self) -> None:
        code, tb, expected = _load_example("value_error")
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("return float(raw)", patch["patched_code"])
        self.assertTrue(_is_valid_python(patch["patched_code"]))
        self.assertEqual(patch["changed_lines"], [2])
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), expected.strip())

    def test_value_error_non_numeric_literal_returns_no_patch(self) -> None:
        code = 'print(int("abc"))\n'
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 1, in <module>\n'
            '    print(int("abc"))\n'
            "ValueError: invalid literal for int() with base 10: 'abc'\n"
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertEqual(patch["patched_code"], code)
        self.assertEqual(patch["diff"], "")

    def test_file_not_found_example_wraps_with_try_except(self) -> None:
        code, tb, expected = _load_example("file_not_found")
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("try:", patch["patched_code"])
        self.assertIn("except FileNotFoundError:", patch["patched_code"])
        self.assertIn('return "config missing"', patch["patched_code"])
        self.assertNotIn("import os", patch["patched_code"])
        self.assertTrue(_is_valid_python(patch["patched_code"]))
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), expected.strip())

    def test_file_not_found_top_level_prints_and_skips_existing_try(self) -> None:
        top_code = 'with open("notes.txt") as fh:\n    print(fh.read())\n'
        top_tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 1, in <module>\n'
            '    with open("notes.txt") as fh:\n'
            "FileNotFoundError: [Errno 2] No such file or directory: 'notes.txt'\n"
        )
        diag = diagnose(top_code, top_tb, use_llm=False)
        patch = generate_patch(top_code, diag, traceback_text=top_tb)
        self.assertIn('print("notes missing")', patch["patched_code"])
        self.assertTrue(_is_valid_python(patch["patched_code"]))
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), "notes missing")

        already_wrapped = (
            "try:\n"
            '    with open("notes.txt") as fh:\n'
            "        print(fh.read())\n"
            "except OSError:\n"
            "    raise\n"
        )
        tb_wrapped = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 2, in <module>\n'
            '    with open("notes.txt") as fh:\n'
            "FileNotFoundError: [Errno 2] No such file or directory: 'notes.txt'\n"
        )
        diag2 = diagnose(already_wrapped, tb_wrapped, use_llm=False)
        patch2 = generate_patch(already_wrapped, diag2, traceback_text=tb_wrapped)
        self.assertEqual(patch2["patched_code"], already_wrapped)
        self.assertEqual(patch2["diff"], "")

    def test_syntax_error_example_inserts_missing_colon(self) -> None:
        code, tb, expected = _load_example("syntax_error")
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertIn("if n > 0:", patch["patched_code"])
        self.assertTrue(_is_valid_python(patch["patched_code"]))
        self.assertEqual(patch["changed_lines"], [2])
        run = run_code(patch["patched_code"])
        self.assertEqual(run["returncode"], 0)
        self.assertEqual(run["stdout"].strip(), expected.strip())

    def test_syntax_error_other_syntax_error_returns_no_patch(self) -> None:
        code = "x = (1 + 2\n"
        tb = (
            "Traceback (most recent call last):\n"
            '  File "broken.py", line 1\n'
            "    x = (1 + 2\n"
            "        ^\n"
            "SyntaxError: '(' was never closed\n"
        )
        diag = diagnose(code, tb, use_llm=False)
        patch = generate_patch(code, diag, traceback_text=tb)
        self.assertEqual(patch["patched_code"], code)
        self.assertEqual(patch["diff"], "")


if __name__ == "__main__":
    unittest.main()
