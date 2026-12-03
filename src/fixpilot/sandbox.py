"""Isolated subprocess sandbox for executing untrusted Python code safely.

Untrusted code is ONLY ever executed inside a fresh tempfile.TemporaryDirectory
using `python -I` (isolated mode), a scrubbed environment, a strict timeout,
and a sandbox sitecustomize.py that blocks socket creation, subprocess spawning,
and filesystem writes outside the temporary directory.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from typing import Any

DEFAULT_TIMEOUT = 30

_SITECUSTOMIZE_CODE = '''"""FixPilot sandbox sitecustomize: block network, subprocesses, and external writes."""
import os
import socket
import sys

_SANDBOX_ROOT = os.path.realpath(
    os.environ.get("FIXPILOT_SANDBOX_ROOT") or os.getcwd()
)

_WRITE_FLAGS = (
    getattr(os, "O_WRONLY", 1)
    | getattr(os, "O_RDWR", 2)
    | getattr(os, "O_CREAT", 0)
    | getattr(os, "O_TRUNC", 0)
    | getattr(os, "O_APPEND", 0)
)


def _blocked_network(*args, **kwargs):
    raise PermissionError("Network access is disabled in FixPilot sandbox")


socket.socket = _blocked_network
socket.create_connection = _blocked_network
socket.create_server = _blocked_network
socket.getaddrinfo = _blocked_network
socket.gethostbyname = _blocked_network


def _is_within_sandbox(path) -> bool:
    if isinstance(path, int):
        return True
    try:
        path_str = os.fsdecode(path)
    except TypeError:
        return False
    abs_path = os.path.abspath(path_str)
    real_path = os.path.realpath(abs_path)
    try:
        return os.path.commonpath([real_path, _SANDBOX_ROOT]) == _SANDBOX_ROOT
    except ValueError:
        return False


def _audit_hook(event, args):
    if event.startswith("socket."):
        raise PermissionError(f"Network access is disabled in FixPilot sandbox ({event})")

    if event in (
        "subprocess.Popen",
        "os.system",
        "os.posix_spawn",
        "os.fork",
        "os.forkpty",
        "os.exec",
        "ctypes.dlopen",
    ):
        raise PermissionError(f"Operation is disabled in FixPilot sandbox ({event})")

    if event == "open":
        path, mode, flags = args
        is_write = False
        if isinstance(mode, str) and any(ch in mode for ch in ("w", "a", "x", "+")):
            is_write = True
        if isinstance(flags, int) and (flags & _WRITE_FLAGS):
            is_write = True
        if is_write and not _is_within_sandbox(path):
            raise PermissionError(f"Write outside sandbox directory is blocked: {path!r}")

    elif event in (
        "os.mkdir",
        "os.remove",
        "os.rmdir",
        "os.truncate",
        "os.chmod",
        "os.chown",
        "os.utime",
        "os.chflags",
        "os.chdir",
        "shutil.chown",
    ):
        if args and not _is_within_sandbox(args[0]):
            raise PermissionError(f"Filesystem mutation outside sandbox is blocked: {args[0]!r}")

    elif event in ("os.rename", "os.link", "os.symlink"):
        for target in args[:2]:
            if target is not None and not _is_within_sandbox(target):
                raise PermissionError(f"Filesystem mutation outside sandbox is blocked: {target!r}")


sys.addaudithook(_audit_hook)
'''

_RUNNER_CODE = '''"""FixPilot sandbox runner: loads sitecustomize then executes script.py."""
import importlib.util
import os
import sys
import traceback


def _main() -> None:
    sandbox_root = os.path.realpath(os.getcwd())
    sc_path = os.path.join(sandbox_root, "sitecustomize.py")
    spec = importlib.util.spec_from_file_location("sitecustomize", sc_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Failed to load sandbox sitecustomize.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sitecustomize"] = mod
    spec.loader.exec_module(mod)

    script_path = os.path.join(sandbox_root, "script.py")
    with open(script_path, "r", encoding="utf-8") as fh:
        source = fh.read()

    ns = {"__name__": "__main__", "__file__": script_path}
    try:
        compiled = compile(source, "script.py", "exec")
        exec(compiled, ns)
    except SystemExit as exc:
        code = exc.code
        if code is None:
            sys.exit(0)
        if isinstance(code, int):
            sys.exit(code)
        sys.stderr.write(f"{code}\\n")
        sys.exit(1)
    except SyntaxError as exc:
        sys.stderr.write("".join(traceback.format_exception(type(exc), exc, None)))
        sys.exit(1)
    except BaseException as exc:
        tb = exc.__traceback__
        if tb is not None and tb.tb_next is not None:
            tb = tb.tb_next
        sys.stderr.write("".join(traceback.format_exception(type(exc), exc, tb)))
        sys.exit(1)


if __name__ == "__main__":
    _main()
'''


def _scrubbed_env(tempdir: str) -> dict[str, str]:
    """Build a minimal scrubbed environment without proxy vars or secrets."""
    return {
        "PATH": "/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
        "HOME": tempdir,
        "TMPDIR": tempdir,
        "TEMP": tempdir,
        "TMP": tempdir,
        "FIXPILOT_SANDBOX_ROOT": tempdir,
    }


def _decode_output(data: str | bytes | None) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def run_code(code: str, timeout: int | float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Execute Python source code in an isolated temporary directory sandbox.

    Args:
        code: Python source code to execute.
        timeout: Maximum execution time in seconds (default: 30).

    Returns:
        dict with keys: stdout, stderr, returncode, timed_out.
    """
    with tempfile.TemporaryDirectory(prefix="fixpilot_sandbox_") as tmpdir:
        real_tmp = os.path.realpath(tmpdir)
        sitecustomize_path = os.path.join(real_tmp, "sitecustomize.py")
        runner_path = os.path.join(real_tmp, "_runner.py")
        script_path = os.path.join(real_tmp, "script.py")

        with open(sitecustomize_path, "w", encoding="utf-8") as fh:
            fh.write(_SITECUSTOMIZE_CODE)
        with open(runner_path, "w", encoding="utf-8") as fh:
            fh.write(_RUNNER_CODE)
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(code)

        env = _scrubbed_env(real_tmp)
        try:
            proc = subprocess.run(
                [sys.executable, "-I", runner_path],
                cwd=real_tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            return {
                "stdout": proc.stdout,
                "stderr": proc.stderr,
                "returncode": proc.returncode,
                "timed_out": False,
            }
        except subprocess.TimeoutExpired as exc:
            return {
                "stdout": _decode_output(exc.stdout),
                "stderr": _decode_output(exc.stderr),
                "returncode": -1,
                "timed_out": True,
            }
