"""Round 62 (readability): flatten needless `do ... end` wrappers.

The structurer and the opaque/samebody passes wrap VM blocks in `do ... end` to keep a
block's locals from leaking. Anti-tamper-heavy 15.1 functions end up deeply nested in
near-empty wrappers (`do do do fn5(...) do ... end end end`). A bare `do B end` has NO
effect when nothing B declares at its top level is also a name the rest of the enclosing
block declares or reads -- Lua scoping is unchanged by inlining B. Those are flattened here
(131 of bf2's 241 wrappers hold no locals at all: always safe). One flatten per round;
nested wrappers unwind over a few rounds. DEVIRT_NO_FLATTEN_DO=1 turns it off.
"""
import os
import sys

import packs
import cleanup
import deadnum
import opaque


def _names_outside(node, skip_id, out):
    """Every identifier (local decl names, local reads, globals) in `node`'s subtree, except
    inside the subtree whose id() is skip_id."""
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, list):
            stack.extend(n)
            continue
        if not isinstance(n, dict):
            continue
        if id(n) == skip_id:
            continue
        t = n.get("type")
        if t == "AstExprLocal":
            out.add(n["local"]["name"])
        elif t == "AstExprGlobal":
            out.add(n["global"])
        elif t in ("AstStatLocal",):
            for v in n.get("vars", ()):
                out.add(v["name"])
        elif t == "AstStatLocalFunction":
            out.add(n["name"]["name"])
        for v in n.values():
            if isinstance(v, (dict, list)):
                stack.append(v)


def _declared(blk):
    """Top-level local names a `do` block declares (what would gain scope if flattened)."""
    out = set()
    for st in blk.get("body", ()):
        t = st.get("type")
        if t == "AstStatLocal":
            for v in st.get("vars", ()):
                out.add(v["name"])
        elif t == "AstStatLocalFunction":
            out.add(st["name"]["name"])
    return out


def _plan(root, T):
    # parent block -> list of (index, do-block statement)
    edits = []
    spans = []
    stack = [root]
    while stack:
        n = stack.pop()
        if isinstance(n, list):
            stack.extend(n)
            continue
        if not isinstance(n, dict):
            continue
        if n.get("type") == "AstStatBlock":
            body = n.get("body", [])
            for st in body:
                if isinstance(st, dict) and st.get("type") == "AstStatBlock":
                    decl = _declared(st)
                    if decl:
                        others = set()
                        _names_outside(n, id(st), others)
                        if decl & others:
                            continue        # a name would collide: keep the wrapper
                    ln = deadnum._whole_line(T, st)
                    if ln is None:
                        continue
                    body_lines = opaque._body_lines(T, st)
                    if body_lines is None:
                        # an empty `do end`: drop it whole
                        edits.append((ln[0], ln[1], b""))
                        spans.append((ln[0], ln[1]))
                        continue
                    text = T.blob[body_lines[0]:body_lines[1]]
                    edits.append((ln[0], ln[1], opaque._dedent(text)))
                    spans.append((ln[0], ln[1]))
        for v in n.values():
            if isinstance(v, (dict, list)):
                stack.append(v)
    # keep only outermost, non-overlapping edits (nested wrappers unwind next round)
    order = sorted(range(len(edits)), key=lambda i: (spans[i][0], -spans[i][1]))
    out, end = [], -1
    for i in order:
        a, b = spans[i]
        if a >= end:
            out.append(edits[i])
            end = b
    return out


def rewrite(text, rounds=12):
    """-> (text, number of `do` wrappers flattened)."""
    if os.environ.get("DEVIRT_NO_FLATTEN_DO"):
        return text, 0
    total = 0
    for _ in range(rounds):
        root = packs._ast(text)
        T = cleanup._Text(text)
        edits = _plan(root, T)
        if not edits:
            break
        new = deadnum._apply(T, edits)
        if new is None or not cleanup._parses(new):
            break
        text = new
        total += len(edits)
    return text, total


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file")
    ap.add_argument("-o", "--output")
    a = ap.parse_args()
    with open(a.file, encoding="utf-8") as f:
        text = f.read()
    new, n = rewrite(text)
    print("%d do wrappers flattened" % n, file=sys.stderr)
    with open(a.output or a.file, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)


if __name__ == "__main__":
    main()
