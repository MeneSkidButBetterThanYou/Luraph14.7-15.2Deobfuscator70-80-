"""Round 62 (readability): unwrap Luraph's LPH_UP upvalue IIFE wrappers.

Luraph gives a closure its upvalues with an immediately-called wrapper:

    tbl.done = (function(LPH_UP1) return function(Q, _) ... _ = LPH_UP1 ... end end)(tbl.Library)

The wrapper binds each arg to a param (LPH_UP1..) the inner closure then reads (or writes, as a
mutable box). The semantics-preserving readable form hoists each upvalue to its own local, with
the same capture timing, and drops the wrapper:

    local _upv1 = tbl.Library
    tbl.done = function(Q, _) ... _ = _upv1 ... end

Only statements `<lhs> = (wrapper)(args)` (or `local x = (wrapper)(args)`) whose args are each a
single line are rewritten; the hoisted locals get fresh names, so read-only and mutable upvalues
are both correct. A nested wrapper passed as an arg is left for a later round (it becomes its own
`local _upvN = (wrapper)(...)` statement first). DEVIRT_NO_UNWRAP_UP=1 turns it off.
"""
import os
import re
import sys

import packs
import cleanup
import deadnum


def _unwrap_group(f):
    while isinstance(f, dict) and f.get("type") == "AstExprGroup":
        f = f["expr"]
    return f


def _wrapper(call):
    """(params, args, inner_expr) if `call` is a LPH_UP wrapper call, else None."""
    if not isinstance(call, dict) or call.get("type") != "AstExprCall":
        return None
    f = _unwrap_group(call.get("func"))
    if not isinstance(f, dict) or f.get("type") != "AstExprFunction":
        return None
    params = f.get("args") or []
    if not params or not all((p.get("name") or "").startswith("LPH_UP") for p in params):
        return None
    body = (f.get("body") or {}).get("body") or []
    if len(body) != 1 or body[0].get("type") != "AstStatReturn":
        return None
    rl = body[0].get("list") or []
    args = call.get("args") or []
    if len(rl) != 1 or len(args) != len(params):
        return None
    return params, args, rl[0]


def _stmt_value(st):
    """The single assigned value of `local x = V` / `lhs = V`, else None."""
    t = st.get("type")
    if t == "AstStatLocal" and len(st.get("vars") or ()) == 1 and len(st.get("values") or ()) == 1:
        return st["values"][0]
    if t == "AstStatAssign" and len(st.get("vars") or ()) == 1 and len(st.get("values") or ()) == 1:
        return st["values"][0]
    return None


def _plan(root, T, counter):
    edits, spans = [], []
    stack = [root]
    while stack:
        n = stack.pop()
        if isinstance(n, list):
            stack.extend(n)
            continue
        if not isinstance(n, dict):
            continue
        if n.get("type") == "AstStatBlock":
            for st in n.get("body", ()):
                v = _stmt_value(st)
                w = _wrapper(v) if v is not None else None
                if not w:
                    continue
                params, args, inner = w
                # each arg must be a single physical line (clean hoist); a multi-line / nested
                # wrapper arg waits for a later round
                arg_src = []
                ok = True
                for a in args:
                    s = T.src(a)
                    if isinstance(s, bytes):
                        s = s.decode("latin-1")
                    if "\n" in s:
                        ok = False
                        break
                    arg_src.append(s)
                if not ok:
                    continue
                whole = deadnum._whole_line(T, st)
                if whole is None:
                    continue
                s0, s1 = whole
                indent = T.blob[s0:T.span(st)[0]].decode("latin-1")
                ws, we = T.span(_unwrap_group(v) if False else v)   # the call span
                lhs = T.blob[s0:ws].decode("latin-1")               # indent + "lhs = "
                inner_src = T.src(inner)
                if isinstance(inner_src, bytes):
                    inner_src = inner_src.decode("latin-1")
                names = []
                for p in params:
                    counter[0] += 1
                    nm = "_upv%d" % counter[0]
                    names.append(nm)
                    inner_src = re.sub(r"\b" + re.escape(p["name"]) + r"\b", nm, inner_src)
                hoist = "".join("%slocal %s = %s\n" % (indent, nm, src) for nm, src in zip(names, arg_src))
                trailing = T.blob[we:s1].decode("latin-1")          # usually "\n"
                new = hoist + lhs + inner_src + trailing
                edits.append((s0, s1, new.encode("latin-1")))
                spans.append((s0, s1))
        for v in n.values():
            if isinstance(v, (dict, list)):
                stack.append(v)
    # outermost non-overlapping
    order = sorted(range(len(edits)), key=lambda i: (spans[i][0], -spans[i][1]))
    out, end = [], -1
    for i in order:
        a, b = spans[i]
        if a >= end:
            out.append(edits[i])
            end = b
    return out


def rewrite(text, rounds=8):
    """-> (text, number of wrappers unwrapped)."""
    if os.environ.get("DEVIRT_NO_UNWRAP_UP"):
        return text, 0
    total = 0
    counter = [0]
    for _ in range(rounds):
        root = packs._ast(text)
        T = cleanup._Text(text)
        edits = _plan(root, T, counter)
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
    print("%d LPH_UP wrappers unwrapped" % n, file=sys.stderr)
    with open(a.output or a.file, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)


if __name__ == "__main__":
    main()
