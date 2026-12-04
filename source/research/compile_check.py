"""Compile-check a Luau file with the real compiler (loadstring), without running it.
Usage: python research/compile_check.py file.luau"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def check(path, timeout=120):
    # `with`: PyPy (used for big inputs) has no refcounting, so a bare
    # open().read() keeps the handle until GC and Windows then refuses to
    # rename/delete the file (WinError 32 "in use by another process").
    with open(path, encoding="utf-8", errors="replace") as fh:
        src = fh.read()
    eq = "=" * 8
    while ("]" + eq + "]") in src:
        eq += "="
    prog = "local f, e = loadstring([%s[%s]%s])\nprint(f and 'COMPILE OK' or ('COMPILE ERROR: ' .. tostring(e)))\n" % (
        eq, src, eq)
    with tempfile.TemporaryDirectory(prefix="devirt-compile-") as tmpdir:
        tmp = os.path.join(tmpdir, "check.luau")
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(prog)
        out = subprocess.run([os.path.join(HERE, "bin", "luau.exe" if os.name == "nt" else "luau"), tmp], capture_output=True,
                             timeout=timeout)
    return (out.stdout + out.stderr).decode("utf-8", "replace").strip()


if __name__ == "__main__":
    print(check(sys.argv[1]))
