"""Minimal targeted patch generator producing unified diffs and patched source.

Public API:
    generate_patch(code, diagnosis, traceback_text=None) -> dict

Returned dict keys:
    - diff (str): Unified diff between original and patched source.
    - patched_code (str): Full source code with minimal targeted edit applied.
    - changed_lines (list[int]): 1-based line numbers added or modified in patched_code.
    - summary (str): One-line description of the applied edit (empty if no change).
"""

from __future__ import annotations

import ast
import builtins
import difflib
import importlib
import io
import os
import re
import sys
import tokenize
from typing import Any

from fixpilot.diagnose import parse_traceback

_NAME_ERR_RE = re.compile(r"name '([^']+)' is not defined")
_MOD_ERR_RE = re.compile(r"No module named '([^']+)'")
_IMPORT_NAME_RE = re.compile(r"cannot import name '([^']+)' from '([^']+)'")
_UNSUP_OP_RE = re.compile(
    r"unsupported operand type\(s\) for ([^:]+):\s*'([^']+)' and '([^']+)'"
)
_CONCAT_STR_RE = re.compile(r'can only concatenate str \(not "([^"]+)"\) to str')
_HAS_NO_ATTR_RE = re.compile(r"has no attribute '([^']+)'")
_ATTR_OBJ_TYPE_RE = re.compile(r"(?:'([^']+)' object|Object of type '([^']+)') has no attribute '([^']+)'")
_DID_YOU_MEAN_RE = re.compile(r"Did you mean:\s*'([^']+)'")
_INT_LITERAL_ERR_RE = re.compile(r"invalid literal for int\(\) with base 10:\s*(['\"])(.*?)\1")
_FNF_PATH_RE = re.compile(r"No such file or directory:\s*(['\"])(.+?)\1")
_WITH_OPEN_RE = re.compile(r"^(\s*)with\s+open\s*\(.+\)\s+as\s+.+:")
_OPEN_STR_ARG_RE = re.compile(r"\bopen\s*\(\s*(['\"])(.+?)\1")
_TB_LINE_RE = re.compile(r'File\s+"[^"]+",\s+line\s+(\d+)')

_BUILTIN_ATTR_TYPES: dict[str, type] = {
    "str": str,
    "list": list,
    "dict": dict,
    "set": set,
    "tuple": tuple,
    "int": int,
    "float": float,
    "bytes": bytes,
}


def _make_unified_diff(original: str, patched: str) -> str:
    orig_lines = original.splitlines()
    new_lines = patched.splitlines()
    diff_lines = list(
        difflib.unified_diff(
            orig_lines,
            new_lines,
            fromfile="a/code.py",
            tofile="b/code.py",
            lineterm="",
        )
    )
    return "\n".join(diff_lines) + ("\n" if diff_lines else "")


def _compute_changed_lines(original: str, patched: str) -> list[int]:
    orig_lines = original.splitlines()
    new_lines = patched.splitlines()
    matcher = difflib.SequenceMatcher(None, orig_lines, new_lines)
    changed: list[int] = []
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            changed.extend(range(j1 + 1, j2 + 1))
    return changed


def _join_lines(lines: list[str], had_trailing_newline: bool) -> str:
    text = "\n".join(lines)
    if had_trailing_newline and not text.endswith("\n"):
        text += "\n"
    return text


def _is_valid_python(code: str) -> bool:
    try:
        ast.parse(code)
        return True
    except SyntaxError:
        return False


def _replace_identifier_in_line(line: str, target: str, replacement: str) -> str:
    """Replace exact identifier token `target` with `replacement` in a single line."""
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(line).readline))
        spans: list[tuple[int, int]] = []
        for tok in tokens:
            if tok.type == tokenize.NAME and tok.string == target:
                spans.append((tok.start[1], tok.end[1]))
        if spans:
            updated = line
            for start, end in reversed(spans):
                updated = updated[:start] + replacement + updated[end:]
            return updated
    except tokenize.TokenError:
        pass
    return re.sub(rf"\b{re.escape(target)}\b", replacement, line)


def _collect_user_defined_names(code: str) -> set[str]:
    names: set[str] = set()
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


def _infer_init_value(line: str, name: str) -> str:
    if re.search(rf"\b{re.escape(name)}\s*[+\-*/]=", line):
        return "0"
    if re.search(rf"\b{re.escape(name)}\.(append|extend|pop|sort)\b", line):
        return "[]"
    if re.search(rf"\b{re.escape(name)}\.(get|keys|values|items|update)\b", line):
        return "{}"
    if re.search(rf"\b{re.escape(name)}\s*\[", line):
        return "{}"
    if re.search(rf"\b{re.escape(name)}\.(upper|lower|strip|split|replace|startswith|endswith)\b", line):
        return '""'
    if re.search(rf"\b{re.escape(name)}\s*\+\s*['\"]|['\"]\s*\+\s*{re.escape(name)}\b", line):
        return '""'
    if re.search(rf"\b{re.escape(name)}\s*[+\-*/]\s*\d|\d\s*[+\-*/]\s*{re.escape(name)}\b", line):
        return "0"
    return "None"


def _insert_import_at_top(lines: list[str], module_name: str) -> list[str]:
    import_stmt = f"import {module_name}"
    if any(line.strip() == import_stmt for line in lines):
        return lines

    insert_idx = 0
    # Skip leading shebang, encoding comments, blank lines, and module docstring
    while insert_idx < len(lines) and (
        not lines[insert_idx].strip() or lines[insert_idx].lstrip().startswith("#")
    ):
        insert_idx += 1

    if insert_idx < len(lines) and lines[insert_idx].lstrip().startswith(('"""', "'''")):
        quote = lines[insert_idx].lstrip()[:3]
        if lines[insert_idx].count(quote) >= 2:
            insert_idx += 1
        else:
            insert_idx += 1
            while insert_idx < len(lines) and quote not in lines[insert_idx]:
                insert_idx += 1
            if insert_idx < len(lines):
                insert_idx += 1

    # Place after existing top-level imports
    scan = insert_idx
    last_import = -1
    while scan < len(lines):
        stripped = lines[scan].strip()
        if stripped.startswith(("import ", "from ")):
            last_import = scan
            scan += 1
        elif not stripped:
            scan += 1
        else:
            break

    pos = last_import + 1 if last_import >= 0 else insert_idx
    new_lines = list(lines)
    new_lines.insert(pos, import_stmt)
    return new_lines


def _patch_name_error(
    lines: list[str],
    code: str,
    error_line: int | None,
    message: str,
    diagnosis: dict[str, Any],
) -> tuple[list[str], str] | None:
    match = _NAME_ERR_RE.search(message) or _NAME_ERR_RE.search(diagnosis.get("root_cause", ""))
    if not match:
        m2 = re.search(r"'([A-Za-z_][A-Za-z0-9_]*)'", diagnosis.get("root_cause", ""))
        missing = m2.group(1) if m2 else ""
    else:
        missing = match.group(1)

    if not missing:
        return None

    idx = (error_line - 1) if (error_line and 1 <= error_line <= len(lines)) else None

    # Check if missing name is an unimported stdlib module used as `mod.attr`
    if missing in sys.stdlib_module_names:
        target_line = lines[idx] if idx is not None else code
        if re.search(rf"\b{re.escape(missing)}\s*\.", target_line):
            return _insert_import_at_top(lines, missing), f"Add missing import for `{missing}`."

    user_names = _collect_user_defined_names(code) - {missing}
    close = difflib.get_close_matches(missing, sorted(user_names), n=1, cutoff=0.6)
    if not close:
        # Case-insensitive check against user names
        lower_map = {n.lower(): n for n in user_names}
        if missing.lower() in lower_map:
            close = [lower_map[missing.lower()]]
    if not close:
        builtin_names = set(dir(builtins)) - {missing}
        close = difflib.get_close_matches(missing, sorted(builtin_names), n=1, cutoff=0.75)

    if close and idx is not None:
        replacement = close[0]
        new_line = _replace_identifier_in_line(lines[idx], missing, replacement)
        if new_line != lines[idx]:
            new_lines = list(lines)
            new_lines[idx] = new_line
            return new_lines, f"Replace undefined name `{missing}` with `{replacement}` on line {error_line}."

    # Fallback: initialize variable before failing line
    if idx is not None:
        indent = lines[idx][: len(lines[idx]) - len(lines[idx].lstrip())]
        default_val = _infer_init_value(lines[idx], missing)
        new_lines = list(lines)
        new_lines.insert(idx, f"{indent}{missing} = {default_val}")
        return new_lines, f"Initialize `{missing} = {default_val}` before line {error_line}."

    return None


def _node_span_on_line(node: ast.AST, line: str) -> tuple[int, int] | None:
    col = getattr(node, "col_offset", None)
    end_col = getattr(node, "end_col_offset", None)
    if col is None or end_col is None:
        return None
    if 0 <= col < end_col <= len(line):
        return col, end_col
    return None


def _patch_index_error(
    lines: list[str],
    code: str,
    error_line: int | None,
) -> tuple[list[str], str] | None:
    if error_line is None or not (1 <= error_line <= len(lines)):
        return None

    idx = error_line - 1
    failing_line = lines[idx]
    failing_indent = len(failing_line) - len(failing_line.lstrip())

    # Strategy 1: fix off-by-one loop header above the failing line
    for lookback in range(idx - 1, max(-1, idx - 8), -1):
        cand = lines[lookback]
        stripped = cand.strip()
        if not stripped or stripped.startswith("#"):
            continue
        cand_indent = len(cand) - len(cand.lstrip())
        if cand_indent >= failing_indent:
            continue

        # Pattern: range(len(x) + 1) or range(0, len(x) + 1)
        m_range_plus = re.search(
            r"range\(\s*(?:0\s*,\s*)?(len\([^)]+\))\s*\+\s*1\s*\)", cand
        )
        if m_range_plus:
            new_cand = (
                cand[: m_range_plus.start()]
                + f"range({m_range_plus.group(1)})"
                + cand[m_range_plus.end() :]
            )
            new_lines = list(lines)
            new_lines[lookback] = new_cand
            return new_lines, f"Fix off-by-one range bound on line {lookback + 1}."

        # Pattern: range(1, len(x) + 1) when body indexes x[i] (not x[i - 1])
        m_range_one = re.search(
            r"for\s+([A-Za-z_]\w*)\s+in\s+range\(\s*1\s*,\s*(len\([^)]+\))\s*\+\s*1\s*\)",
            cand,
        )
        if m_range_one:
            loop_var = m_range_one.group(1)
            if re.search(rf"\[\s*{re.escape(loop_var)}\s*\]", failing_line):
                new_cand = re.sub(
                    r"range\(\s*1\s*,\s*(len\([^)]+\))\s*\+\s*1\s*\)",
                    r"range(\1)",
                    cand,
                    count=1,
                )
                new_lines = list(lines)
                new_lines[lookback] = new_cand
                return new_lines, f"Fix 1-based off-by-one loop bound on line {lookback + 1}."

        # Pattern: while i <= len(x):
        m_while = re.search(r"(<=\s*len\([^)]+\))", cand)
        if m_while and stripped.startswith("while "):
            new_cand = cand.replace("<=", "<", 1)
            new_lines = list(lines)
            new_lines[lookback] = new_cand
            return new_lines, f"Change `<=` to `<` in loop bound on line {lookback + 1}."

        if stripped.startswith(("def ", "class ")):
            break

    # Strategy 2: bounds guard on the failing line's subscript
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None

    subscripts: list[ast.Subscript] = []
    stmt_on_line: ast.stmt | None = None
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt) and getattr(node, "lineno", None) == error_line:
            stmt_on_line = node
        if (
            isinstance(node, ast.Subscript)
            and getattr(node, "lineno", None) == error_line
            and isinstance(node.ctx, ast.Load)
            and not isinstance(node.slice, ast.Slice)
        ):
            subscripts.append(node)

    if not subscripts:
        return None

    sub = subscripts[0]
    span = _node_span_on_line(sub, failing_line)
    if span is None:
        return None

    seq_src = ast.unparse(sub.value)
    idx_src = ast.unparse(sub.slice)

    # Check if indexing directly at len(seq)
    if idx_src == f"len({seq_src})":
        replacement = f"({seq_src}[-1] if {seq_src} else None)"
        new_lines = list(lines)
        new_lines[idx] = failing_line[: span[0]] + replacement + failing_line[span[1] :]
        return new_lines, f"Guard out-of-bounds index `len({seq_src})` on line {error_line}."

    # For AugAssign or Expr statements (e.g., total += items[i], print(items[i])), wrap with if guard
    if isinstance(stmt_on_line, (ast.AugAssign, ast.Expr)):
        indent = failing_line[:failing_indent]
        new_lines = list(lines)
        new_lines[idx] = f"{indent}if 0 <= {idx_src} < len({seq_src}):"
        new_lines.insert(idx + 1, f"{indent}    {failing_line.lstrip()}")
        return new_lines, f"Add bounds guard `0 <= {idx_src} < len({seq_src})` for line {error_line}."

    # For Assign / Return: inline conditional guard
    default_val = "0" if _is_numeric_context(tree, sub) else "None"
    replacement = f"{seq_src}[{idx_src}] if 0 <= {idx_src} < len({seq_src}) else {default_val}"
    if not (
        isinstance(stmt_on_line, (ast.Assign, ast.Return))
        and getattr(stmt_on_line, "value", None) is sub
    ):
        replacement = f"({replacement})"

    new_lines = list(lines)
    new_lines[idx] = failing_line[: span[0]] + replacement + failing_line[span[1] :]
    return new_lines, f"Guard sequence indexing `{seq_src}[{idx_src}]` with bounds check on line {error_line}."


def _build_parent_map(tree: ast.AST) -> dict[int, ast.AST]:
    parents: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent
    return parents


def _is_numeric_context(tree: ast.AST, target: ast.AST) -> bool:
    parents = _build_parent_map(tree)
    parent = parents.get(id(target))
    if isinstance(parent, ast.AugAssign) and isinstance(
        parent.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod)
    ):
        return True
    if isinstance(parent, ast.BinOp):
        if isinstance(parent.op, (ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod)):
            return True
        if isinstance(parent.op, ast.Add):
            other = parent.right if parent.left is target else parent.left
            if isinstance(other, ast.Constant) and isinstance(other.value, (int, float)):
                return True
            if isinstance(other, ast.Constant) and isinstance(other.value, str):
                return False
            # Numeric variable/expression heuristic
            if isinstance(other, (ast.BinOp, ast.UnaryOp)):
                return True
    if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name):
        if parent.func.id in ("int", "float", "abs", "round"):
            return True
    return False


def _infer_key_default(tree: ast.AST, sub: ast.Subscript, line: str) -> str:
    parents = _build_parent_map(tree)
    parent = parents.get(id(sub))

    if _is_numeric_context(tree, sub):
        return "0"

    if isinstance(parent, ast.BinOp) and isinstance(parent.op, ast.Add):
        other = parent.right if parent.left is sub else parent.left
        if isinstance(other, ast.Constant) and isinstance(other.value, str):
            return '""'

    if isinstance(parent, ast.Attribute):
        if parent.attr in ("upper", "lower", "strip", "split", "replace", "title", "startswith", "endswith"):
            return '""'
        if parent.attr in ("append", "extend", "pop", "sort"):
            return "[]"
        if parent.attr in ("get", "keys", "values", "items"):
            return "{}"

    if isinstance(parent, ast.For) and parent.iter is sub:
        return "[]"

    # Check if other values in a dict literal with the same variable name are ints/strs
    if isinstance(sub.value, ast.Name):
        dict_name = sub.value.id
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id == dict_name and isinstance(node.value, ast.Dict):
                        vals = [v for v in node.value.values if isinstance(v, ast.Constant)]
                        if vals:
                            if all(isinstance(v.value, (int, float)) and not isinstance(v.value, bool) for v in vals):
                                return "0"
                            if all(isinstance(v.value, str) for v in vals):
                                return '""'
    return "None"


def _patch_key_error(
    lines: list[str],
    code: str,
    error_line: int | None,
    message: str,
) -> tuple[list[str], str] | None:
    if error_line is None or not (1 <= error_line <= len(lines)):
        return None

    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None

    idx = error_line - 1
    failing_line = lines[idx]

    subscripts: list[ast.Subscript] = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Subscript)
        and getattr(node, "lineno", None) == error_line
        and isinstance(node.ctx, ast.Load)
        and not isinstance(node.slice, ast.Slice)
    ]
    if not subscripts:
        return None

    # Prefer subscript whose slice literal matches the KeyError message
    chosen = subscripts[0]
    if message:
        for sub in subscripts:
            if ast.unparse(sub.slice) == message or repr(ast.unparse(sub.slice)) == message:
                chosen = sub
                break
            if isinstance(sub.slice, ast.Constant) and repr(sub.slice.value) == message:
                chosen = sub
                break

    span = _node_span_on_line(chosen, failing_line)
    if span is None:
        return None

    dict_src = ast.unparse(chosen.value)
    key_src = ast.unparse(chosen.slice)
    default_val = _infer_key_default(tree, chosen, failing_line)

    replacement = f"{dict_src}.get({key_src}, {default_val})"
    new_lines = list(lines)
    new_lines[idx] = failing_line[: span[0]] + replacement + failing_line[span[1] :]
    return new_lines, f"Replace `{dict_src}[{key_src}]` with `{replacement}` on line {error_line}."


def _patch_zero_division(
    lines: list[str],
    code: str,
    error_line: int | None,
) -> tuple[list[str], str] | None:
    if error_line is None or not (1 <= error_line <= len(lines)):
        return None

    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None

    idx = error_line - 1
    failing_line = lines[idx]
    failing_indent = len(failing_line) - len(failing_line.lstrip())

    stmt_on_line: ast.stmt | None = None
    div_nodes: list[ast.BinOp] = []
    aug_div: ast.AugAssign | None = None

    for node in ast.walk(tree):
        if isinstance(node, ast.stmt) and getattr(node, "lineno", None) == error_line:
            stmt_on_line = node
        if (
            isinstance(node, ast.BinOp)
            and getattr(node, "lineno", None) == error_line
            and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod))
        ):
            div_nodes.append(node)
        if (
            isinstance(node, ast.AugAssign)
            and getattr(node, "lineno", None) == error_line
            and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod))
        ):
            aug_div = node

    if aug_div is not None:
        divisor_src = ast.unparse(aug_div.value)
        indent = failing_line[:failing_indent]
        new_lines = list(lines)
        new_lines[idx] = f"{indent}if {divisor_src} != 0:"
        new_lines.insert(idx + 1, f"{indent}    {failing_line.lstrip()}")
        return new_lines, f"Guard division assignment against zero divisor `{divisor_src}` on line {error_line}."

    if not div_nodes:
        return None

    node = div_nodes[0]
    span = _node_span_on_line(node, failing_line)
    if span is None:
        return None

    expr_src = failing_line[span[0] : span[1]]
    divisor_src = ast.unparse(node.right)
    fallback = "0.0" if isinstance(node.op, ast.Div) else "0"
    guarded = f"{expr_src} if {divisor_src} != 0 else {fallback}"

    if not (
        isinstance(stmt_on_line, (ast.Assign, ast.Return, ast.AnnAssign))
        and getattr(stmt_on_line, "value", None) is node
    ):
        guarded = f"({guarded})"

    new_lines = list(lines)
    new_lines[idx] = failing_line[: span[0]] + guarded + failing_line[span[1] :]
    return new_lines, f"Guard division by `{divisor_src}` against zero on line {error_line}."


def _is_numeric_string_var(tree: ast.AST, var_name: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id == var_name
                    and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)
                ):
                    s = node.value.value.strip()
                    if re.fullmatch(r"[+-]?\d+", s):
                        return True
    return False


def _patch_type_error(
    lines: list[str],
    code: str,
    error_line: int | None,
    message: str,
    diagnosis: dict[str, Any],
) -> tuple[list[str], str] | None:
    if error_line is None or not (1 <= error_line <= len(lines)):
        return None

    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None

    idx = error_line - 1
    failing_line = lines[idx]
    msg = message or diagnosis.get("root_cause", "")

    # Case 1: unsupported operand type(s) for OP: 'T1' and 'T2'
    m_unsup = _UNSUP_OP_RE.search(msg)
    if m_unsup:
        op_str, left_type, right_type = m_unsup.group(1).strip(), m_unsup.group(2), m_unsup.group(3)
        # Handle NoneType + numeric/str
        if "NoneType" in (left_type, right_type):
            other_type = right_type if left_type == "NoneType" else left_type
            default_val = '""' if other_type == "str" else "0"

            # Check AugAssign first (e.g., total += value)
            for node in ast.walk(tree):
                if isinstance(node, ast.AugAssign) and getattr(node, "lineno", None) == error_line:
                    target_src = ast.unparse(node.target)
                    val_src = ast.unparse(node.value)
                    op_clean = op_str.rstrip("=")
                    if left_type == "NoneType":
                        indent = failing_line[: len(failing_line) - len(failing_line.lstrip())]
                        new_lines = list(lines)
                        new_lines[idx] = f"{indent}{target_src} = ({target_src} or {default_val}) {op_clean} {val_src}"
                        return new_lines, f"Guard None left operand `{target_src}` on line {error_line}."
                    span = _node_span_on_line(node.value, failing_line)
                    if span is not None:
                        new_lines = list(lines)
                        new_lines[idx] = failing_line[: span[0]] + f"({val_src} or {default_val})" + failing_line[span[1] :]
                        return new_lines, f"Guard None right operand `{val_src}` on line {error_line}."

            # Check BinOp
            for node in ast.walk(tree):
                if isinstance(node, ast.BinOp) and getattr(node, "lineno", None) == error_line:
                    side = node.left if left_type == "NoneType" else node.right
                    span = _node_span_on_line(side, failing_line)
                    if span is not None:
                        side_src = failing_line[span[0] : span[1]]
                        new_lines = list(lines)
                        new_lines[idx] = failing_line[: span[0]] + f"({side_src} or {default_val})" + failing_line[span[1] :]
                        return new_lines, f"Guard None operand `{side_src}` with `{default_val}` on line {error_line}."

        # Handle int/float + str
        if op_str in ("+", "+=") and {left_type, right_type} & {"int", "float"} and "str" in (left_type, right_type):
            for node in ast.walk(tree):
                if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and getattr(node, "lineno", None) == error_line:
                    str_node = node.right if right_type == "str" else node.left
                    num_node = node.left if right_type == "str" else node.right
                    # Decide int() vs str()
                    use_int = False
                    if isinstance(str_node, ast.Constant) and isinstance(str_node.value, str):
                        if re.fullmatch(r"[+-]?\d+", str_node.value.strip()):
                            use_int = True
                    elif isinstance(str_node, ast.Name) and _is_numeric_string_var(tree, str_node.id):
                        use_int = True

                    target_node = str_node if use_int else num_node
                    cast_fn = "int" if use_int else "str"
                    span = _node_span_on_line(target_node, failing_line)
                    if span is not None:
                        src = failing_line[span[0] : span[1]]
                        new_lines = list(lines)
                        new_lines[idx] = failing_line[: span[0]] + f"{cast_fn}({src})" + failing_line[span[1] :]
                        return new_lines, f"Cast `{src}` with `{cast_fn}(...)` on line {error_line}."

    # Case 2: can only concatenate str (not "int") to str
    m_concat = _CONCAT_STR_RE.search(msg)
    if m_concat:
        # Check AugAssign first: msg += count
        for node in ast.walk(tree):
            if isinstance(node, ast.AugAssign) and isinstance(node.op, ast.Add) and getattr(node, "lineno", None) == error_line:
                span = _node_span_on_line(node.value, failing_line)
                if span is not None:
                    src = failing_line[span[0] : span[1]]
                    new_lines = list(lines)
                    new_lines[idx] = failing_line[: span[0]] + f"str({src})" + failing_line[span[1] :]
                    return new_lines, f"Convert `{src}` to `str({src})` on line {error_line}."

        # Find innermost BinOp(Add) on the failing line whose right operand is not a str constant
        add_nodes = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.BinOp)
            and isinstance(node.op, ast.Add)
            and getattr(node, "lineno", None) == error_line
        ]
        # Sort by span length ascending so innermost failing Add comes first
        add_nodes.sort(key=lambda n: (getattr(n, "end_col_offset", 0) or 0) - (getattr(n, "col_offset", 0) or 0))
        for node in add_nodes:
            if isinstance(node.right, ast.Constant) and isinstance(node.right.value, str):
                continue
            # If left is a purely numeric string literal (e.g. "10" + 5), convert left to int
            if (
                isinstance(node.left, ast.Constant)
                and isinstance(node.left.value, str)
                and re.fullmatch(r"[+-]?\d+", node.left.value.strip())
            ):
                span = _node_span_on_line(node.left, failing_line)
                if span is not None:
                    src = failing_line[span[0] : span[1]]
                    new_lines = list(lines)
                    new_lines[idx] = failing_line[: span[0]] + f"int({src})" + failing_line[span[1] :]
                    return new_lines, f"Convert numeric string `{src}` to `int({src})` on line {error_line}."

            span = _node_span_on_line(node.right, failing_line)
            if span is not None:
                src = failing_line[span[0] : span[1]]
                new_lines = list(lines)
                new_lines[idx] = failing_line[: span[0]] + f"str({src})" + failing_line[span[1] :]
                return new_lines, f"Convert `{src}` to `str({src})` for string concatenation on line {error_line}."

    # Case 3: 'NoneType' object is not iterable
    if "'NoneType' object is not iterable" in msg:
        for node in ast.walk(tree):
            if isinstance(node, ast.For) and getattr(node, "lineno", None) == error_line:
                span = _node_span_on_line(node.iter, failing_line)
                if span is not None:
                    src = failing_line[span[0] : span[1]]
                    new_lines = list(lines)
                    new_lines[idx] = failing_line[: span[0]] + f"({src} or [])" + failing_line[span[1] :]
                    return new_lines, f"Guard None iterable `{src}` on line {error_line}."

    # Case 4: 'NoneType' object is not subscriptable
    if "'NoneType' object is not subscriptable" in msg:
        for node in ast.walk(tree):
            if isinstance(node, ast.Subscript) and getattr(node, "lineno", None) == error_line:
                span = _node_span_on_line(node, failing_line)
                if span is not None:
                    val_src = ast.unparse(node.value)
                    full_src = failing_line[span[0] : span[1]]
                    new_lines = list(lines)
                    new_lines[idx] = failing_line[: span[0]] + f"({full_src} if {val_src} is not None else None)" + failing_line[span[1] :]
                    return new_lines, f"Guard subscript on potentially None `{val_src}` on line {error_line}."

    return None


def _patch_import_error(
    lines: list[str],
    error_line: int | None,
    message: str,
    diagnosis: dict[str, Any],
) -> tuple[list[str], str] | None:
    msg = message or diagnosis.get("root_cause", "")
    idx = (error_line - 1) if (error_line and 1 <= error_line <= len(lines)) else None

    m_mod = _MOD_ERR_RE.search(msg)
    if m_mod:
        missing_mod = m_mod.group(1).split(".")[0]
        close = difflib.get_close_matches(
            missing_mod, sorted(sys.stdlib_module_names), n=1, cutoff=0.6
        )
        if close:
            replacement = close[0]
            if idx is not None and missing_mod in lines[idx]:
                new_line = _replace_identifier_in_line(lines[idx], missing_mod, replacement)
                if new_line != lines[idx]:
                    new_lines = list(lines)
                    new_lines[idx] = new_line
                    return new_lines, f"Fix misspelled module `{missing_mod}` -> `{replacement}` on line {error_line}."
            # Search for matching import line if error_line was missing
            for line_i, line in enumerate(lines):
                if re.search(rf"\b(import|from)\s+{re.escape(missing_mod)}\b", line):
                    new_lines = list(lines)
                    new_lines[line_i] = _replace_identifier_in_line(line, missing_mod, replacement)
                    return new_lines, f"Fix misspelled module `{missing_mod}` -> `{replacement}` on line {line_i + 1}."

    m_imp = _IMPORT_NAME_RE.search(msg)
    if m_imp and idx is not None:
        sym, mod = m_imp.group(1), m_imp.group(2)
        top_mod = mod.split(".")[0]
        if top_mod in sys.stdlib_module_names:
            try:
                loaded = importlib.import_module(mod)
                candidates = [name for name in dir(loaded) if not name.startswith("_")]
                close = difflib.get_close_matches(sym, candidates, n=1, cutoff=0.6)
                if close:
                    new_line = _replace_identifier_in_line(lines[idx], sym, close[0])
                    if new_line != lines[idx]:
                        new_lines = list(lines)
                        new_lines[idx] = new_line
                        return new_lines, f"Fix misspelled imported symbol `{sym}` -> `{close[0]}` on line {error_line}."
            except Exception:
                pass

    return None


def _patch_attribute_error(
    lines: list[str],
    error_line: int | None,
    message: str,
    diagnosis: dict[str, Any],
) -> tuple[list[str], str] | None:
    msg = message or diagnosis.get("root_cause", "")
    m_attr = _HAS_NO_ATTR_RE.search(msg)
    if not m_attr:
        return None
    missing_attr = m_attr.group(1)

    replacement: str | None = None
    m_dym = _DID_YOU_MEAN_RE.search(msg)
    if m_dym:
        replacement = m_dym.group(1)
    else:
        m_obj = _ATTR_OBJ_TYPE_RE.search(msg)
        obj_type = (m_obj.group(1) or m_obj.group(2)) if m_obj else ""
        if obj_type in _BUILTIN_ATTR_TYPES:
            obj_cls = _BUILTIN_ATTR_TYPES[obj_type]
            if missing_attr.startswith("_"):
                candidates = [name for name in dir(obj_cls) if name != missing_attr]
            else:
                candidates = [
                    name
                    for name in dir(obj_cls)
                    if not name.startswith("_") and name != missing_attr
                ]
            close = difflib.get_close_matches(missing_attr, candidates, n=1, cutoff=0.6)
            if close:
                replacement = close[0]

    if not replacement or replacement == missing_attr:
        return None

    pattern = re.compile(rf"\.{re.escape(missing_attr)}\b")
    idx = (error_line - 1) if (error_line and 1 <= error_line <= len(lines)) else None
    if idx is not None and pattern.search(lines[idx]):
        new_line = pattern.sub(lambda _m: f".{replacement}", lines[idx], count=1)
        if new_line != lines[idx]:
            new_lines = list(lines)
            new_lines[idx] = new_line
            return (
                new_lines,
                f"Replace misspelled attribute `.{missing_attr}` with `.{replacement}` on line {error_line}.",
            )

    for line_i, line in enumerate(lines):
        if pattern.search(line):
            new_line = pattern.sub(lambda _m: f".{replacement}", line, count=1)
            if new_line != line:
                new_lines = list(lines)
                new_lines[line_i] = new_line
                return (
                    new_lines,
                    f"Replace misspelled attribute `.{missing_attr}` with `.{replacement}` on line {line_i + 1}.",
                )

    return None


def _patch_value_error(
    lines: list[str],
    error_line: int | None,
    message: str,
    diagnosis: dict[str, Any],
) -> tuple[list[str], str] | None:
    if error_line is None or not (1 <= error_line <= len(lines)):
        return None

    msg = message or diagnosis.get("root_cause", "")
    match = _INT_LITERAL_ERR_RE.search(msg)
    if not match:
        return None

    literal = match.group(2)
    try:
        int(literal)
        return None
    except ValueError:
        pass
    try:
        float(literal)
    except ValueError:
        return None

    idx = error_line - 1
    failing_line = lines[idx]
    new_line = re.sub(r"(?<!\.)\bint\(", "float(", failing_line, count=1)
    if new_line == failing_line:
        return None

    new_lines = list(lines)
    new_lines[idx] = new_line
    return (
        new_lines,
        f"Replace `int(` with `float(` for decimal literal {literal!r} on line {error_line}.",
    )


def _inspect_with_context(lines: list[str], with_idx: int) -> tuple[bool, bool]:
    """Return (in_try, in_function) for the `with` statement at 0-based `with_idx`."""
    target_lineno = with_idx + 1
    source = "\n".join(lines)
    try:
        tree = ast.parse(source)
    except SyntaxError:
        tree = None

    if tree is not None:
        result: list[tuple[bool, bool]] = []
        try_types: tuple[type[ast.AST], ...] = (
            (ast.Try, ast.TryStar) if hasattr(ast, "TryStar") else (ast.Try,)
        )

        def _visit(node: ast.AST, in_try: bool, in_func: bool) -> None:
            if result:
                return
            if (
                isinstance(node, (ast.With, ast.AsyncWith))
                and getattr(node, "lineno", None) == target_lineno
            ):
                result.append((in_try, in_func))
                return
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for child in node.body:
                    _visit(child, False, True)
                return
            if isinstance(node, ast.ClassDef):
                for child in node.body:
                    _visit(child, False, False)
                return
            if isinstance(node, try_types):
                for child in node.body:
                    _visit(child, True, in_func)
                for handler in node.handlers:
                    for child in handler.body:
                        _visit(child, in_try, in_func)
                for child in node.orelse:
                    _visit(child, in_try, in_func)
                for child in node.finalbody:
                    _visit(child, in_try, in_func)
                return
            for child in ast.iter_child_nodes(node):
                _visit(child, in_try, in_func)

        _visit(tree, False, False)
        if result:
            return result[0]

    with_line = lines[with_idx]
    cur_indent = len(with_line) - len(with_line.lstrip())
    in_try = False
    in_func = False
    for k in range(with_idx - 1, -1, -1):
        stripped = lines[k].strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(lines[k]) - len(lines[k].lstrip())
        if indent < cur_indent:
            cur_indent = indent
            if stripped.startswith("try:"):
                in_try = True
            elif stripped.startswith(("def ", "async def ")):
                in_func = True
                break
            elif stripped.startswith("class "):
                break
    return in_try, in_func


def _patch_file_not_found(
    lines: list[str],
    error_line: int | None,
    message: str,
    diagnosis: dict[str, Any],
) -> tuple[list[str], str] | None:
    if error_line is None or not (1 <= error_line <= len(lines)):
        return None

    idx = error_line - 1
    with_idx: int | None = None
    if _WITH_OPEN_RE.match(lines[idx]):
        with_idx = idx
    else:
        err_indent = len(lines[idx]) - len(lines[idx].lstrip())
        min_indent = err_indent
        for cand in range(idx - 1, max(-1, idx - 5), -1):
            stripped = lines[cand].strip()
            if not stripped or stripped.startswith("#"):
                continue
            cand_indent = len(lines[cand]) - len(lines[cand].lstrip())
            if cand_indent < min_indent:
                min_indent = cand_indent
                if _WITH_OPEN_RE.match(lines[cand]):
                    with_idx = cand
                    break

    if with_idx is None:
        return None

    in_try, in_function = _inspect_with_context(lines, with_idx)
    if in_try:
        return None

    with_line = lines[with_idx]
    base_indent_len = len(with_line) - len(with_line.lstrip())
    base_indent = with_line[:base_indent_len]
    indent_step = "\t" if base_indent.startswith("\t") else "    "

    suite_end = with_idx
    for j in range(with_idx + 1, len(lines)):
        if not lines[j].strip():
            continue
        line_indent_len = len(lines[j]) - len(lines[j].lstrip())
        if line_indent_len > base_indent_len:
            suite_end = j
        else:
            break

    msg = message or diagnosis.get("root_cause", "")
    raw_path: str | None = None
    m_fnf = _FNF_PATH_RE.search(msg)
    if m_fnf:
        raw_path = m_fnf.group(2)
    else:
        m_open = _OPEN_STR_ARG_RE.search(with_line)
        if m_open:
            raw_path = m_open.group(2)

    stem = "file"
    if raw_path:
        basename = os.path.basename(raw_path.replace("\\", "/").rstrip("/"))
        root, _ext = os.path.splitext(basename)
        if root:
            stem = root

    missing_text = f"{stem} missing"
    escaped_text = missing_text.replace("\\", "\\\\").replace('"', '\\"')
    handler_stmt = (
        f'{base_indent}{indent_step}return "{escaped_text}"'
        if in_function
        else f'{base_indent}{indent_step}print("{escaped_text}")'
    )

    indented_block = [
        (f"{indent_step}{line}" if line.strip() else "")
        for line in lines[with_idx : suite_end + 1]
    ]
    wrapped = [
        f"{base_indent}try:",
        *indented_block,
        f"{base_indent}except FileNotFoundError:",
        handler_stmt,
    ]
    new_lines = list(lines[:with_idx]) + wrapped + list(lines[suite_end + 1 :])
    return (
        new_lines,
        f"Wrap `with open(...)` on line {with_idx + 1} in `try/except FileNotFoundError`.",
    )


def _patch_syntax_error(
    lines: list[str],
    code: str,
    error_line: int | None,
    message: str,
    diagnosis: dict[str, Any],
    traceback_text: str | None = None,
) -> tuple[list[str], str] | None:
    msg = message or diagnosis.get("root_cause", "")
    target_line: int | None = None
    insert_col: int | None = None

    try:
        ast.parse(code)
    except SyntaxError as exc:
        ast_msg = exc.msg or str(exc)
        if "expected ':'" not in ast_msg:
            return None
        target_line = exc.lineno
        if target_line is not None and 1 <= target_line <= len(lines):
            line_len = len(lines[target_line - 1])
            if exc.offset is not None and exc.offset >= 1:
                insert_col = min(exc.offset - 1, line_len)
            else:
                insert_col = line_len
    else:
        if "expected ':'" not in msg:
            return None
        if traceback_text:
            tb_line: int | None = None
            caret_idx: int | None = None
            for tb_l in traceback_text.splitlines():
                m_line = _TB_LINE_RE.search(tb_l)
                if m_line:
                    tb_line = int(m_line.group(1))
                    continue
                stripped = tb_l.strip()
                if stripped and "^" in stripped and all(ch in "^~" for ch in stripped):
                    caret_idx = tb_l.find("^")
            if caret_idx is not None:
                target_line = tb_line or error_line
                if target_line is not None and 1 <= target_line <= len(lines):
                    line_len = len(lines[target_line - 1])
                    insert_col = max(0, min(caret_idx + 1, line_len))

    if target_line is None or insert_col is None or not (1 <= target_line <= len(lines)):
        return None

    idx = target_line - 1
    line = lines[idx]
    if line.rstrip().endswith(":"):
        return None

    new_line = line[:insert_col] + ":" + line[insert_col:]
    new_lines = list(lines)
    new_lines[idx] = new_line
    return new_lines, f"Insert missing `:` on line {target_line}."


def generate_patch(
    code: str,
    diagnosis: dict[str, Any],
    traceback_text: str | None = None,
) -> dict[str, Any]:
    """Generate a minimal targeted patch for the diagnosed Python error.

    Args:
        code: Original Python source code.
        diagnosis: Dict from diagnose.diagnose() containing at least
            category, root_cause, error_line, suggested_fix.
        traceback_text: Optional raw traceback string for exact message parsing.

    Returns:
        dict with keys: diff, patched_code, changed_lines, summary.
    """
    parsed = parse_traceback(traceback_text)
    category = (diagnosis.get("category") or parsed.get("exception_type") or "").strip()
    error_line = diagnosis.get("error_line") or parsed.get("error_line")
    message = parsed.get("message") or ""

    had_trailing_newline = code.endswith("\n")
    lines = code.splitlines()

    result: tuple[list[str], str] | None = None
    if category == "NameError":
        result = _patch_name_error(lines, code, error_line, message, diagnosis)
    elif category == "IndexError":
        result = _patch_index_error(lines, code, error_line)
    elif category == "KeyError":
        result = _patch_key_error(lines, code, error_line, message)
    elif category == "ZeroDivisionError":
        result = _patch_zero_division(lines, code, error_line)
    elif category == "TypeError":
        result = _patch_type_error(lines, code, error_line, message, diagnosis)
    elif category in ("ImportError", "ModuleNotFoundError"):
        result = _patch_import_error(lines, error_line, message, diagnosis)
    elif category == "AttributeError":
        result = _patch_attribute_error(lines, error_line, message, diagnosis)
    elif category == "ValueError":
        result = _patch_value_error(lines, error_line, message, diagnosis)
    elif category == "FileNotFoundError":
        result = _patch_file_not_found(lines, error_line, message, diagnosis)
    elif category == "SyntaxError":
        result = _patch_syntax_error(
            lines,
            code,
            error_line,
            message,
            diagnosis,
            traceback_text=traceback_text,
        )

    if result is None:
        return {
            "diff": "",
            "patched_code": code,
            "changed_lines": [],
            "summary": "",
        }

    new_lines, summary = result
    patched_code = _join_lines(new_lines, had_trailing_newline)

    # Reject syntactically broken patches
    if patched_code != code and not _is_valid_python(patched_code):
        return {
            "diff": "",
            "patched_code": code,
            "changed_lines": [],
            "summary": "",
        }

    return {
        "diff": _make_unified_diff(code, patched_code),
        "patched_code": patched_code,
        "changed_lines": _compute_changed_lines(code, patched_code),
        "summary": summary,
    }
