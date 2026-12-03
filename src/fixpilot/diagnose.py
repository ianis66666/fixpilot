"""Error diagnosis: traceback parsing, Gemini LLM call, and rule-based fallback."""

from __future__ import annotations

import ast
import builtins
import difflib
import re
import sys
from typing import Any

from fixpilot.llm import diagnose_with_llm

_FRAME_RE = re.compile(r'^\s*File\s+"([^"]+)",\s+line\s+(\d+)(?:,\s+in\s+(.+))?$')
_EXC_RE = re.compile(
    r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Warning|Interrupt|Exit))(?::\s*(.*))?$"
)
_NAME_ERR_RE = re.compile(r"name '([^']+)' is not defined")
_MOD_ERR_RE = re.compile(r"No module named '([^']+)'")
_IMPORT_NAME_RE = re.compile(r"cannot import name '([^']+)' from '([^']+)'")
_ATTR_ERR_RE = re.compile(r"'([^']+)' object has no attribute '([^']+)'")


def _is_stdlib_or_internal_frame(filename: str) -> bool:
    lowered = filename.lower()
    if filename.startswith("<frozen") or filename.startswith("<importlib"):
        return True
    if "/usr/lib/python" in lowered or "/lib/python" in lowered or "site-packages" in lowered:
        return True
    if filename.endswith("_runner.py") or filename.endswith("sitecustomize.py"):
        return True
    return False


def parse_traceback(traceback_text: str | None) -> dict[str, Any]:
    """Extract exception_type, message, error_line, and frames from a Python traceback."""
    if not traceback_text or not traceback_text.strip():
        return {
            "exception_type": None,
            "message": "",
            "error_line": None,
            "frames": [],
        }

    frames: list[dict[str, Any]] = []
    lines = traceback_text.splitlines()
    for line in lines:
        match = _FRAME_RE.match(line)
        if match:
            frames.append(
                {
                    "file": match.group(1),
                    "line": int(match.group(2)),
                    "function": (match.group(3) or "").strip() or None,
                }
            )

    exception_type: str | None = None
    message = ""
    for line in reversed(lines):
        stripped = line.strip()
        if not stripped:
            continue
        exc_match = _EXC_RE.match(stripped)
        if exc_match:
            raw_type = exc_match.group(1)
            exception_type = raw_type.rsplit(".", 1)[-1]
            message = (exc_match.group(2) or "").strip()
            break

    error_line: int | None = None
    if frames:
        user_frames = [f for f in frames if not _is_stdlib_or_internal_frame(f["file"])]
        chosen = user_frames[-1] if user_frames else frames[-1]
        error_line = chosen["line"]

    return {
        "exception_type": exception_type,
        "message": message,
        "error_line": error_line,
        "frames": frames,
    }


def _collect_defined_names(code: str) -> set[str]:
    names: set[str] = set(dir(builtins))
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return names

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = node.args
                for arg in (
                    list(args.posonlyargs)
                    + list(args.args)
                    + list(args.kwonlyargs)
                ):
                    names.add(arg.arg)
                if args.vararg:
                    names.add(args.vararg.arg)
                if args.kwarg:
                    names.add(args.kwarg.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
    return names


def _get_line(code: str, line_no: int | None) -> str:
    if line_no is None or line_no < 1:
        return ""
    lines = code.splitlines()
    if line_no > len(lines):
        return ""
    return lines[line_no - 1].strip()


def _diagnose_name_error(code: str, message: str, error_line: int | None) -> dict[str, Any]:
    match = _NAME_ERR_RE.search(message)
    missing = match.group(1) if match else ""
    defined = _collect_defined_names(code)
    matches = difflib.get_close_matches(missing, sorted(defined), n=1, cutoff=0.6) if missing else []
    stdlib_matches = (
        difflib.get_close_matches(missing, sorted(sys.stdlib_module_names), n=1, cutoff=0.8)
        if missing and not matches
        else []
    )

    if missing and matches:
        suggestion = f"Replace misspelled identifier '{missing}' with '{matches[0]}'."
        cause = f"Identifier '{missing}' is not defined; likely a typo for '{matches[0]}'."
        confidence = 0.92
    elif missing and missing in sys.stdlib_module_names:
        suggestion = f"Add `import {missing}` before using '{missing}'."
        cause = f"Standard library module '{missing}' is used without being imported."
        confidence = 0.9
    elif missing and stdlib_matches:
        suggestion = f"Import '{stdlib_matches[0]}' or define '{missing}' before use."
        cause = f"Identifier '{missing}' is not defined in scope."
        confidence = 0.8
    elif missing:
        suggestion = f"Define or initialize '{missing}' before referencing it."
        cause = f"Variable or symbol '{missing}' is referenced before assignment."
        confidence = 0.82
    else:
        suggestion = "Check for misspelled or uninitialized variable names on the failing line."
        cause = f"NameError: {message or 'undefined name referenced'}."
        confidence = 0.72

    return {
        "category": "NameError",
        "root_cause": cause,
        "error_line": error_line,
        "confidence": confidence,
        "suggested_fix": suggestion,
    }


def _diagnose_type_error(code: str, message: str, error_line: int | None) -> dict[str, Any]:
    lower = message.lower()
    if "nonetype" in lower and ("operand" in lower or "unsupported" in lower):
        cause = f"Operation attempted with a None value ({message})."
        fix = "Guard the None operand with a default value (e.g., `(x or 0)`) or check `is not None`."
        confidence = 0.88
    elif "concatenate str" in lower or ("'str'" in lower and ("'int'" in lower or "'float'" in lower)):
        cause = f"Incompatible string and numeric types combined in an operation ({message})."
        fix = "Convert the numeric value with `str(...)` for string concatenation, or parse the string with `int(...)`/`float(...)`."
        confidence = 0.9
    elif "not subscriptable" in lower:
        cause = f"Attempted indexing on a non-subscriptable value ({message})."
        fix = "Verify the object is a sequence/mapping and not None before indexing."
        confidence = 0.82
    elif "not iterable" in lower:
        cause = f"Attempted iteration over a non-iterable value ({message})."
        fix = "Ensure the target is an iterable (e.g., guard None with `or []`)."
        confidence = 0.82
    elif "argument" in lower:
        cause = f"Function called with an unexpected number or type of arguments ({message})."
        fix = "Match the function call arguments to its signature."
        confidence = 0.8
    else:
        cause = f"Incompatible types used in operation: {message or 'TypeError'}."
        fix = "Validate operand types or add an explicit type conversion / None guard."
        confidence = 0.75

    return {
        "category": "TypeError",
        "root_cause": cause,
        "error_line": error_line,
        "confidence": confidence,
        "suggested_fix": fix,
    }


def _diagnose_index_error(code: str, message: str, error_line: int | None) -> dict[str, Any]:
    line_src = _get_line(code, error_line)
    # Check for off-by-one loop above error_line
    lines = code.splitlines()
    off_by_one = False
    if error_line is not None:
        start = max(0, error_line - 6)
        window = "\n".join(lines[start:error_line])
        if re.search(r"range\([^)]*len\([^)]+\)\s*\+\s*1\)", window) or re.search(
            r"<=\s*len\(", window
        ):
            off_by_one = True

    if off_by_one:
        cause = "Off-by-one loop bound accesses an index past the end of the sequence."
        fix = "Tighten the loop bound (e.g., `range(len(seq))` instead of `range(len(seq) + 1)`, or `< len(seq)`)."
        confidence = 0.92
    else:
        cause = f"Sequence index out of range on `{line_src}` ({message or 'IndexError'})."
        fix = "Add a bounds check (`0 <= idx < len(seq)`) before indexing."
        confidence = 0.86

    return {
        "category": "IndexError",
        "root_cause": cause,
        "error_line": error_line,
        "confidence": confidence,
        "suggested_fix": fix,
    }


def _diagnose_key_error(code: str, message: str, error_line: int | None) -> dict[str, Any]:
    key_repr = message.strip() if message else "unknown key"
    return {
        "category": "KeyError",
        "root_cause": f"Dictionary lookup failed because key {key_repr} is missing.",
        "error_line": error_line,
        "confidence": 0.9,
        "suggested_fix": f"Use `.get({key_repr}, default)` or check key membership before indexing.",
    }


def _diagnose_attribute_error(code: str, message: str, error_line: int | None) -> dict[str, Any]:
    match = _ATTR_ERR_RE.search(message)
    if match:
        obj_type, attr = match.group(1), match.group(2)
        if obj_type == "NoneType":
            cause = f"Tried to access attribute '.{attr}' on a None value."
            fix = f"Guard against None before accessing '.{attr}'."
            confidence = 0.86
        else:
            cause = f"Object of type '{obj_type}' has no attribute '{attr}'."
            fix = f"Verify the object type or fix the misspelled attribute name '{attr}'."
            confidence = 0.82
    else:
        cause = f"Missing attribute accessed: {message or 'AttributeError'}."
        fix = "Check object type and attribute spelling, or guard against None."
        confidence = 0.75

    return {
        "category": "AttributeError",
        "root_cause": cause,
        "error_line": error_line,
        "confidence": confidence,
        "suggested_fix": fix,
    }


def _diagnose_zero_division(code: str, message: str, error_line: int | None) -> dict[str, Any]:
    line_src = _get_line(code, error_line)
    return {
        "category": "ZeroDivisionError",
        "root_cause": f"Division or modulo by zero on `{line_src}` ({message or 'division by zero'}).",
        "error_line": error_line,
        "confidence": 0.93,
        "suggested_fix": "Guard the divisor to ensure it is non-zero before dividing (e.g., `a / b if b != 0 else 0.0`).",
    }


def _diagnose_value_error(code: str, message: str, error_line: int | None) -> dict[str, Any]:
    lower = message.lower()
    if "invalid literal for int()" in lower or "could not convert string to float" in lower:
        cause = f"Numeric conversion received a non-numeric value ({message})."
        fix = "Validate or sanitize the input string before converting, or handle ValueError."
        confidence = 0.86
    elif "unpack" in lower:
        cause = f"Sequence unpacking mismatch ({message})."
        fix = "Match the number of unpacking targets to the sequence length."
        confidence = 0.84
    else:
        cause = f"Function received an argument with an invalid value ({message or 'ValueError'})."
        fix = "Validate input values before passing them to the failing operation."
        confidence = 0.78

    return {
        "category": "ValueError",
        "root_cause": cause,
        "error_line": error_line,
        "confidence": confidence,
        "suggested_fix": fix,
    }


def _diagnose_import_error(
    exc_type: str, code: str, message: str, error_line: int | None
) -> dict[str, Any]:
    mod_match = _MOD_ERR_RE.search(message)
    imp_match = _IMPORT_NAME_RE.search(message)
    if mod_match:
        missing_mod = mod_match.group(1).split(".")[0]
        close = difflib.get_close_matches(
            missing_mod, sorted(sys.stdlib_module_names), n=1, cutoff=0.6
        )
        if close:
            cause = f"Module '{missing_mod}' not found; likely a typo for stdlib module '{close[0]}'."
            fix = f"Replace misspelled module '{missing_mod}' with '{close[0]}'."
            confidence = 0.9
        else:
            cause = f"Module '{missing_mod}' is not installed or misspelled."
            fix = f"Check spelling of '{missing_mod}' or use an available standard library module."
            confidence = 0.8
    elif imp_match:
        sym, mod = imp_match.group(1), imp_match.group(2)
        cause = f"Symbol '{sym}' cannot be imported from module '{mod}'."
        fix = f"Verify '{sym}' exists in '{mod}' and fix any typo in the imported name."
        confidence = 0.82
    else:
        cause = f"Import failed: {message or exc_type}."
        fix = "Fix the misspelled module/symbol name or ensure the module is available."
        confidence = 0.75

    return {
        "category": exc_type,
        "root_cause": cause,
        "error_line": error_line,
        "confidence": confidence,
        "suggested_fix": fix,
    }


def _diagnose_syntax_error(
    exc_type: str, code: str, message: str, error_line: int | None
) -> dict[str, Any]:
    if exc_type in ("IndentationError", "TabError"):
        cause = f"Invalid indentation at line {error_line or '?'}: {message or 'indentation mismatch'}."
        fix = "Align indentation consistently using 4 spaces per block level."
        confidence = 0.88
    else:
        cause = f"Python syntax error at line {error_line or '?'}: {message or 'invalid syntax'}."
        fix = "Fix the syntax error (e.g., missing colon, unclosed bracket/quote, or invalid token)."
        confidence = 0.85

    return {
        "category": exc_type,
        "root_cause": cause,
        "error_line": error_line,
        "confidence": confidence,
        "suggested_fix": fix,
    }


def _diagnose_file_not_found(code: str, message: str, error_line: int | None) -> dict[str, Any]:
    return {
        "category": "FileNotFoundError",
        "root_cause": f"Attempted to open a file path that does not exist ({message or 'No such file or directory'}).",
        "error_line": error_line,
        "confidence": 0.88,
        "suggested_fix": "Verify the file path, create missing parent files, or check `os.path.exists(...)` before opening.",
    }


def rule_based_diagnose(code: str, traceback_text: str | None = None) -> dict[str, Any]:
    """Diagnose Python errors using traceback parsing and deterministic rules."""
    parsed = parse_traceback(traceback_text)
    exc_type = parsed["exception_type"]
    message = parsed["message"]
    error_line = parsed["error_line"]

    # Static fallback for syntax/indentation errors if traceback was omitted
    if not exc_type:
        try:
            ast.parse(code)
        except IndentationError as err:
            exc_type = "IndentationError"
            message = err.msg or str(err)
            error_line = err.lineno
        except SyntaxError as err:
            exc_type = "SyntaxError"
            message = err.msg or str(err)
            error_line = err.lineno

    if exc_type == "NameError":
        return _diagnose_name_error(code, message, error_line)
    if exc_type == "TypeError":
        return _diagnose_type_error(code, message, error_line)
    if exc_type == "IndexError":
        return _diagnose_index_error(code, message, error_line)
    if exc_type == "KeyError":
        return _diagnose_key_error(code, message, error_line)
    if exc_type == "AttributeError":
        return _diagnose_attribute_error(code, message, error_line)
    if exc_type == "ZeroDivisionError":
        return _diagnose_zero_division(code, message, error_line)
    if exc_type == "ValueError":
        return _diagnose_value_error(code, message, error_line)
    if exc_type in ("ImportError", "ModuleNotFoundError"):
        return _diagnose_import_error(exc_type, code, message, error_line)
    if exc_type in ("IndentationError", "TabError", "SyntaxError"):
        return _diagnose_syntax_error(exc_type, code, message, error_line)
    if exc_type == "FileNotFoundError":
        return _diagnose_file_not_found(code, message, error_line)

    return {
        "category": exc_type or "UnknownError",
        "root_cause": message or "Unable to determine root cause from the provided input.",
        "error_line": error_line,
        "confidence": 0.4 if exc_type else 0.2,
        "suggested_fix": "Inspect the failing line and traceback to identify the invalid operation.",
    }


def diagnose(
    code: str,
    traceback_text: str | None = None,
    *,
    use_llm: bool = True,
) -> dict[str, Any]:
    """Diagnose a Python error from source code and optional traceback.

    Tries Gemini LLM first when use_llm=True, falling back cleanly to
    rule-based diagnosis if no API key is configured or the call fails.

    Returns:
        dict with keys: category, root_cause, error_line, confidence, suggested_fix.
    """
    parsed = parse_traceback(traceback_text)
    if use_llm:
        llm_result = diagnose_with_llm(code, traceback_text)
        if llm_result is not None:
            error_line = llm_result.get("error_line") or parsed["error_line"]
            return {
                "category": llm_result["category"],
                "root_cause": llm_result["root_cause"],
                "error_line": error_line,
                "confidence": 0.85 if error_line is not None else 0.7,
                "suggested_fix": llm_result["suggested_fix"],
            }

    return rule_based_diagnose(code, traceback_text)
