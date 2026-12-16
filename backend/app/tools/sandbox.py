"""Restricted Python execution.

Layers:
  1. Static AST policy: only whitelisted imports; no dunder attributes; no open/exec/eval/compile/
     getattr/globals and similar builtins.
  2. A separate interpreter process (`python -I -S`), empty environment, temporary working
     directory, CPU/memory/file-size/open-file rlimits, wall-clock timeout, and — when the worker
     runs as root in Docker — dropped to the unprivileged `sandbox` user.
  3. Inside the child, builtins are replaced with a safe subset and `__import__` only allows the
     whitelist.
This is a defence-in-depth sandbox for agent-written snippets, not a hardened multi-tenant
isolation boundary; run untrusted production workloads in a dedicated container/VM sandbox.
"""
import ast
import json
import os
import subprocess
import sys
import tempfile

from ..config import get_settings

settings = get_settings()
ALLOWED_MODULES = {"math", "statistics", "json", "re", "datetime", "itertools", "collections", "random", "decimal", "fractions", "string", "functools", "operator", "heapq", "bisect"}
BLOCKED_NAMES = {"open", "exec", "eval", "compile", "__import__", "globals", "locals", "vars", "getattr", "setattr", "delattr", "input", "breakpoint",
                 "help", "memoryview", "exit", "quit", "__builtins__", "__loader__", "__spec__", "classmethod", "staticmethod", "super", "object"}

RUNNER = r'''
import sys, json, builtins, io, contextlib
ALLOWED = set(json.loads(sys.argv[1]))
_real_import = builtins.__import__
def _imp(name, globals=None, locals=None, fromlist=(), level=0):
    if name.split(".")[0] not in ALLOWED:
        raise ImportError(f"import of '{name}' is not allowed in the sandbox")
    return _real_import(name, globals, locals, fromlist, level)
SAFE = {k: getattr(builtins, k) for k in ["abs","all","any","bool","dict","divmod","enumerate","filter","float","format","frozenset","hash","int","isinstance",
        "issubclass","iter","len","list","map","max","min","next","pow","print","range","repr","reversed","round","set","slice","sorted","str","sum","tuple","zip",
        "ValueError","TypeError","KeyError","IndexError","ZeroDivisionError","Exception","ArithmeticError","StopIteration","True","False","None","chr","ord","bin","hex","oct"] if hasattr(builtins, k)}
SAFE["__import__"] = _imp
code = sys.stdin.read()
out = io.StringIO()
try:
    with contextlib.redirect_stdout(out):
        exec(compile(code, "<agent>", "exec"), {"__builtins__": SAFE, "__name__": "__sandbox__"})
    print(json.dumps({"ok": True, "stdout": out.getvalue()[-10000:]}))
except BaseException as e:
    print(json.dumps({"ok": False, "stdout": out.getvalue()[-4000:], "error": f"{type(e).__name__}: {e}"}))
'''


class SandboxViolation(ValueError):
    pass


def check_code(code: str):
    if len(code) > 20000:
        raise SandboxViolation("Code too long (max 20k chars)")
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise SandboxViolation(f"SyntaxError: {e.msg} (line {e.lineno})")
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name.split(".")[0] not in ALLOWED_MODULES:
                    raise SandboxViolation(f"import of '{a.name}' is not allowed (allowed: {', '.join(sorted(ALLOWED_MODULES))})")
        elif isinstance(n, ast.ImportFrom):
            if (n.module or "").split(".")[0] not in ALLOWED_MODULES or n.level:
                raise SandboxViolation(f"import from '{n.module}' is not allowed")
        elif isinstance(n, ast.Attribute) and n.attr.startswith("_"):
            raise SandboxViolation(f"access to private/dunder attribute '{n.attr}' is not allowed")
        elif isinstance(n, ast.Name) and n.id in BLOCKED_NAMES:
            raise SandboxViolation(f"use of '{n.id}' is not allowed")
        elif isinstance(n, (ast.Global, ast.Nonlocal, ast.AsyncFunctionDef, ast.Await)):
            raise SandboxViolation(f"{type(n).__name__} is not allowed")


def _limits():
    import resource

    cpu = settings.sandbox_timeout_s
    mem = settings.sandbox_memory_mb * 1024 * 1024
    for lim, val in ((resource.RLIMIT_CPU, (cpu, cpu + 1)), (resource.RLIMIT_AS, (mem, mem)), (resource.RLIMIT_FSIZE, (1 << 20, 1 << 20)), (resource.RLIMIT_NOFILE, (32, 32))):
        try:
            resource.setrlimit(lim, val)
        except (ValueError, OSError):
            pass  # some limits (e.g. RLIMIT_AS on macOS) are unsupported
    if os.geteuid() == 0:
        try:
            import pwd

            pw = pwd.getpwnam("sandbox")
            os.setgid(pw.pw_gid)
            os.setuid(pw.pw_uid)
        except (KeyError, OSError):
            pass
    os.setsid()


def run_python(code: str) -> dict:
    check_code(code)
    with tempfile.TemporaryDirectory(prefix="agentos-sbx-") as tmp:
        os.chmod(tmp, 0o777)
        try:
            p = subprocess.run([sys.executable, "-I", "-S", "-c", RUNNER, json.dumps(sorted(ALLOWED_MODULES))], input=code, capture_output=True, text=True,
                               timeout=settings.sandbox_timeout_s + 1, cwd=tmp, env={"PYTHONHASHSEED": "0"}, preexec_fn=_limits if os.name == "posix" else None)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"Execution exceeded {settings.sandbox_timeout_s}s timeout"}
    line = (p.stdout or "").strip().splitlines()[-1:] or [""]
    try:
        return json.loads(line[0])
    except json.JSONDecodeError:
        return {"ok": False, "error": (p.stderr or "sandbox crashed")[-500:]}
