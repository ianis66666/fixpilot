"""Command-line interface for FixPilot."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Sequence

from fixpilot.agent import fix


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fixpilot",
        description="FixPilot — diagnose, minimally patch, and verify Python errors in a sandbox.",
    )
    subparsers = parser.add_subparsers(dest="command")

    fix_parser = subparsers.add_parser(
        "fix",
        help="Diagnose, patch, and verify a broken Python script.",
    )
    fix_parser.add_argument(
        "file",
        nargs="?",
        default=None,
        help="Path to the broken Python file (reads from stdin if omitted or '-').",
    )
    fix_parser.add_argument(
        "--traceback",
        "-t",
        dest="traceback_file",
        default=None,
        help="Path to a text file containing the Python traceback.",
    )
    fix_parser.add_argument(
        "--expected",
        "-e",
        dest="expected",
        default=None,
        help="Expected substring in program stdout when verified.",
    )
    fix_parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Emit the full result as JSON instead of Markdown.",
    )
    fix_parser.add_argument(
        "--no-llm",
        dest="no_llm",
        action="store_true",
        help="Disable Gemini LLM and use rule-based diagnosis only.",
    )
    return parser


def _read_code(file_arg: str | None) -> tuple[str | None, str | None]:
    if file_arg is None or file_arg == "-":
        if sys.stdin.isatty():
            return None, "Error: no input file provided and stdin is empty."
        data = sys.stdin.read()
        if not data.strip():
            return None, "Error: no Python source code received on stdin."
        return data, None

    if not os.path.isfile(file_arg):
        return None, f"Error: file not found: {file_arg}"
    try:
        with open(file_arg, "r", encoding="utf-8") as fh:
            return fh.read(), None
    except OSError as exc:
        return None, f"Error reading {file_arg}: {exc}"


def _read_traceback(tb_file: str | None) -> tuple[str | None, str | None]:
    if tb_file is None:
        return None, None
    if not os.path.isfile(tb_file):
        return None, f"Error: traceback file not found: {tb_file}"
    try:
        with open(tb_file, "r", encoding="utf-8") as fh:
            return fh.read(), None
    except OSError as exc:
        return None, f"Error reading {tb_file}: {exc}"


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the `fixpilot` console script."""
    parser = build_parser()
    args_list = list(sys.argv[1:] if argv is None else argv)

    if not args_list:
        parser.print_help()
        return 0

    args = parser.parse_args(args_list)
    if args.command != "fix":
        parser.print_help()
        return 0

    code, err = _read_code(args.file)
    if err is not None or code is None:
        sys.stderr.write(f"{err}\n")
        return 1

    tb_text, tb_err = _read_traceback(args.traceback_file)
    if tb_err is not None:
        sys.stderr.write(f"{tb_err}\n")
        return 1

    result = fix(
        code=code,
        traceback=tb_text,
        expected=args.expected,
        use_llm=not args.no_llm,
    )

    if args.as_json:
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
    else:
        sys.stdout.write(result["report"])

    if result.get("status") == "fixed" and (result.get("verify") or {}).get("passed"):
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
