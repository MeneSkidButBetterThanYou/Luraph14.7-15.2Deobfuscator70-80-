"""Check the Studio (--studio) harness against Luau's 200-local limit.

Roblox Studio's compiler rejects a function with more than 200 active locals
("Out of local registers ... exceeded limit 200"); the offline luau build in
bin/ does not, so a harness that runs offline can still fail in Studio.
This builds the native harness for a trivial script and reports the peak
number of active locals in its top-level chunk.

    python tools/check_studio_locals.py      (exit 1 when over the limit)
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import harness  # noqa: E402

LIMIT = 200


def stmts(b):
    return b["body"] if isinstance(b, dict) and "body" in b else b


def peak(block, base):
    cur = mx = base
    for s in stmts(block):
        t = s["type"]
        if t == "AstStatLocal":
            cur += len(s["vars"])
            mx = max(mx, cur)
        elif t == "AstStatLocalFunction":
            cur += 1
            mx = max(mx, cur)
        elif t == "AstStatFor":
            mx = max(mx, peak(s["body"], cur + 1))
        elif t == "AstStatForIn":
            mx = max(mx, peak(s["body"], cur + len(s["vars"])))
        elif t == "AstStatBlock":
            mx = max(mx, peak(s, cur))
        elif t == "AstStatIf":
            mx = max(mx, peak(s["thenbody"], cur))
            if s.get("elsebody"):
                mx = max(mx, peak(s["elsebody"], cur))
        elif t in ("AstStatWhile", "AstStatRepeat"):
            mx = max(mx, peak(s["body"], cur))
    return mx


def main():
    src = harness.build_harness("print(1)", {"native": True})
    exe = os.path.join(HERE, "bin", "luau-ast.exe" if os.name == "nt" else "luau-ast")
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "h.luau")
        with open(path, "w", encoding="latin-1", newline="\n") as f:
            f.write(src)
        out = subprocess.run([exe, path], capture_output=True).stdout.decode("latin-1")
        luau = harness.find_luau()
        comp = subprocess.run([luau, path], capture_output=True, timeout=120)
        text = (comp.stdout + comp.stderr).decode("latin-1")
        if "ENVLOG-BEGIN" not in text:
            print("harness does not run offline:\n" + text[-2000:])
            return 1
    root = json.loads(out)
    root = root.get("root", root)
    n = peak(root["body"] if "body" in root else root, 0)
    print("top-level chunk: peak %d active locals (limit %d)" % (n, LIMIT))
    return 0 if n <= LIMIT else 1


if __name__ == "__main__":
    sys.exit(main())
