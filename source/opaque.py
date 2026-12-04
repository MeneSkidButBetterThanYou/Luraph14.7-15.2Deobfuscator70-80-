"""
Opaque key branches (Round 43): a text pass on the lifted Luau, run before deadnum.py.

Luraph 14.9 (and 15.x) guards junk code with tests of its integrity counters:

    local n = 633557934                    (a counter: only ever given numbers)
    local n2 = 686791548
    ...
    if not (n < n2) then                   (a test of counters and constants only)
        n3 += 1552
        n2 = 233233004
        error("devirt: index nil ...")     (the junk: it does not decode to code)
    end

The test never succeeds in a real run; the guarded block patches the function's own
instructions with garbage, which is why the lifter cannot lift it. Such a branch is removed,
and the other branch (when there is one) takes the place of the `if`. What is left of the
counters is then removed by deadnum.py.

What is removed, exactly:

  an `if` whose condition is built only from comparisons, `and`, `or`, `not` over numbers
  and KEY locals, with ONE branch that holds an unlifted block (`error("devirt: ...")`) while
  the other branch (or the absent `else`) holds none. A call of nil, `(nil)()`, counts as
  an unlifted block too, and so does Luraph's `LPH_CRASH()`.

  The same `if` when neither branch holds an unlifted block but ONE branch does nothing
  except key arithmetic, optionally followed by a bare `return` / `break` / `continue`.

  `while <such a condition> do ... end` followed by statements with an unlifted block, when
  nothing breaks out of the loop: the script's `while true do`. The condition becomes `true`
  and the statements after the loop (never reached) go.

A KEY local is decided from the code, not from its name: every assignment of it in the whole
program is arithmetic over constants and other key locals, and nothing reads it except such
arithmetic, bit32 statements whose value is thrown away, and conditions of the kind above.
A local that anything else reads (a call argument, an index, a return, a concatenation) is
not a key, and an `if` that reads it is left alone.

Positions come from luau-ast, edits are whole lines, the result is parsed again and thrown
away if it does not parse. Disable with DEVIRT_NO_OPAQUE=1.

    python opaque.py file.luau [-o out.luau]
"""
import os
import sys

import packs
import deadnum

OPAQUE_MAX_LINES = int(os.environ.get("DEVIRT_OPAQUE_MAX_LINES", "120"))

import re

_STATE_NAME = re.compile(r"^state\d*$")
COMPARE = {"CompareEq", "CompareNe", "CompareLt", "CompareLe", "CompareGt", "CompareGe"}


def _cond_shape(e, refs):
    """True when `e` only compares arithmetic over constants and locals (deadnum._shape);
    the locals it reads are appended to refs."""
    t = e.get("type")
    if t == "AstExprGroup":
        return _cond_shape(e["expr"], refs)
    if t == "AstExprUnary" and e.get("op") == "Not":
        return _cond_shape(e["expr"], refs)
    if t == "AstExprBinary":
        if e.get("op") in ("And", "Or"):
            return _cond_shape(e["left"], refs) and _cond_shape(e["right"], refs)
        if e.get("op") in COMPARE:
            return deadnum._shape(e["left"], refs) and deadnum._shape(e["right"], refs)
    return False


class _Scan(deadnum._Scan):
    """deadnum's scan, with the conditions that only compare numbers kept apart:
    uses[key] gets ("cond", id(if)) for them instead of a real use."""

    def __init__(self, root):
        self.conds = {}         # id(if) -> (if, refs)
        self.homes = {}         # id(if) -> (block, index): statements of a block only
        self._pre(root)
        deadnum._Scan.__init__(self, root)

    def _pre(self, root):
        stack = [root]
        while stack:
            n = stack.pop()
            if isinstance(n, list):
                stack.extend(n)
                continue
            if not isinstance(n, dict):
                continue
            if n.get("type") == "AstStatBlock":
                for i, st in enumerate(n["body"]):
                    if st.get("type") in ("AstStatIf", "AstStatWhile"):
                        self.homes[id(st)] = (n, i)
            if n.get("type") in ("AstStatIf", "AstStatWhile"):
                refs = []
                if _cond_shape(n["condition"], refs) and refs:
                    self.conds[id(n)] = (n, refs)
            for v in n.values():
                if isinstance(v, (dict, list)):
                    stack.append(v)

    def _walk(self, root):
        # the conditions of key tests are taken out of the walk: their locals are "cond" uses
        hidden = []
        for nid, (n, refs) in self.conds.items():
            hidden.append((n, n["condition"]))
            n["condition"] = {"type": "AstExprConstantBool", "value": True, "location": n["condition"]["location"]}
            for r in refs:
                self._use(r, ("cond", nid))
        try:
            deadnum._Scan._walk(self, root)
        finally:
            for n, c in hidden:
                n["condition"] = c


def _has_hole(block):
    """An unlifted block inside (not inside a function defined there: that is its own code)."""
    stack = [block]
    while stack:
        n = stack.pop()
        if isinstance(n, list):
            stack.extend(n)
            continue
        if not isinstance(n, dict):
            continue
        if n.get("type") == "AstExprCall":
            f, a = n.get("func") or {}, n.get("args") or []
            if f.get("type") == "AstExprGlobal" and f.get("global") == "error" and a \
                    and a[0].get("type") == "AstExprConstantString" and str(a[0].get("value", "")).startswith("devirt:"):
                return True
            while f.get("type") == "AstExprGroup":
                f = f["expr"]
            if f.get("type") == "AstExprConstantNil":
                return True     # `(nil)()`: a call of a register the junk never set
            if f.get("type") == "AstExprGlobal" and f.get("global") == "LPH_CRASH":
                return True     # Luraph's own crash routine
        for v in n.values():
            if isinstance(v, (dict, list)):
                stack.append(v)
    return False


def _key_only(blk, keys, S):
    """A branch that does nothing but key arithmetic, then (maybe) leaves: `n4 += 959;
    n3 = 446243911; return`. Never empty."""
    body = blk.get("body") if blk.get("type") == "AstStatBlock" else None
    if not body:
        return False
    for j, st in enumerate(body):
        t = st.get("type")
        if t == "AstStatAssign":
            if not (len(st["vars"]) == 1 and st["vars"][0].get("type") == "AstExprLocal"
                    and st["vars"][0]["local"]["location"] in keys):
                return False
        elif t == "AstStatCompoundAssign":
            if not (st["var"].get("type") == "AstExprLocal" and st["var"]["local"]["location"] in keys):
                return False
        elif t == "AstStatLocal":
            if not all(v["location"] in keys for v in st["vars"]):
                return False
        elif t == "AstStatExpr":
            if id(st) not in S.pure:
                return False
        elif t == "AstStatReturn":
            # (`return` / `return nil`: what the lifter prints for the junk's way out)
            if any(x.get("type") != "AstExprConstantNil" for x in st.get("list") or ()) or j != len(body) - 1:
                return False
        elif t in ("AstStatBreak", "AstStatContinue"):
            if j != len(body) - 1:
                return False
        elif t == "AstStatIf":
            if id(st) not in S.conds or any(r not in keys for r in S.conds[id(st)][1]):
                return False
            if not _key_only(st["thenbody"], keys, S):
                return False
            eb = st.get("elsebody")
            if eb is not None and not _key_only(eb, keys, S):
                return False
        else:
            return False
    return True


def _breaks(body):
    """A `break` of this loop inside its body (not one of an inner loop or function)."""
    stack = [body]
    while stack:
        n = stack.pop()
        if isinstance(n, list):
            stack.extend(n)
            continue
        if not isinstance(n, dict):
            continue
        t = n.get("type")
        if t == "AstStatBreak":
            return True
        if t in ("AstStatWhile", "AstStatRepeat", "AstStatFor", "AstStatForIn", "AstExprFunction"):
            continue
        for v in n.values():
            if isinstance(v, (dict, list)):
                stack.append(v)
    return False


def _names(n, out):
    stack = [n]
    while stack:
        x = stack.pop()
        if isinstance(x, list):
            stack.extend(x)
            continue
        if not isinstance(x, dict):
            continue
        if x.get("type") == "AstLocal":
            out.add(x["name"])
        for v in x.values():
            if isinstance(v, (dict, list)):
                stack.append(v)
    return out


def _body_lines(T, blk):
    """(a, b) of the lines the statements of a block take when they are alone on them."""
    body = blk["body"]
    if not body:
        return None
    first, last = deadnum._whole_line(T, body[0]), deadnum._whole_line(T, body[-1])
    if first is None or last is None:
        return None
    return first[0], last[1]


def _dedent(text):
    return b"".join(ln[1:] if ln.startswith(b"\t") else ln for ln in text.splitlines(True))


def _plan(root, T):
    S = _Scan(root)
    keys = {k for k in S.decl if all(r is not None for _, r in S.defs.get(k, ()))}
    # Round 48: the structurer's own state variable (`local state = 1 while true do if state ==
    # 1 then ...`) is given numbers and compared with numbers too, and it is no key: with it
    # taken for one, every state that held an unlifted block was removed (AquaKL: 9,036 lines
    # became 1,244)
    names = {}
    for k, st in S.decl.items():
        for v in st["vars"]:
            names[v["location"]] = v["name"]
    keys = {k for k in keys if not _STATE_NAME.match(names.get(k, ""))}
    changed = True
    while changed:
        changed = False
        for k in list(keys):
            for ctx in S.uses.get(k, ()):
                if ctx is None or (ctx[0] == "feed" and ctx[1] not in keys) or \
                        (ctx[0] == "cond" and any(r not in keys for r in S.conds[ctx[1]][1])):
                    keys.discard(k)
                    changed = True
                    break
    edits = []
    for nid, (n, refs) in S.conds.items():
        if nid not in S.homes or any(r not in keys for r in refs):
            continue
        ln = deadnum._whole_line(T, n)
        if ln is None:
            continue
        if n.get("type") == "AstStatWhile":
            # `while <key test> do ... end <junk>`: the script's `while true do`; the test
            # never fails, and what follows the loop (an unlifted block in it) is never reached
            blk, i = S.homes[nid]
            after = blk["body"][i + 1:]
            if not after or not any(_has_hole(st) for st in after) or _breaks(n["body"]):
                continue
            first, last = deadnum._whole_line(T, after[0]), deadnum._whole_line(T, after[-1])
            if first is None or last is None:
                continue
            ca, cb = T.span(n["condition"])
            edits.append((ca, cb, b"true"))
            edits.append((first[0], last[1], b""))
            continue
        th, eb = n["thenbody"], n.get("elsebody")
        th_hole = _has_hole(th)
        eb_hole = eb is not None and _has_hole(eb)
        if not th_hole and not eb_hole and not os.environ.get("DEVIRT_NO_OPAQUE_KEYONLY"):
            # no unlifted block: a branch that only does key arithmetic (and leaves) is the junk
            th_hole = _key_only(th, keys, S)
            eb_hole = eb is not None and eb.get("type") == "AstStatBlock" and _key_only(eb, keys, S)
        if not os.environ.get("DEVIRT_NO_OPAQUE_SIZE"):
            # Round 57 (AquaKL): a junk arm is a few lines. A branch of hundreds of lines that
            # ends in an unlifted block is real code the lifter could not finish (AquaKL: the
            # whole continuation of the main function, 4,600 lines, behind a key comparison)
            def _lines(b_):
                a_, z_ = T.span(b_)
                return T.blob.count(b"\n", a_, z_)
            if th_hole and _lines(th) > OPAQUE_MAX_LINES:
                th_hole = False
            if eb_hole and _lines(eb) > OPAQUE_MAX_LINES:
                eb_hole = False
        if th_hole == eb_hole:
            continue        # (no junk branch, or one on both sides: not decided here)
        if th_hole and eb is None:
            edits.append((ln[0], ln[1], b""))
            continue
        if th_hole and eb.get("type") == "AstStatIf":
            # `if <key test> then <junk> elseif c then ...`: the chain starts at the elseif
            a, _ = T.span(n)
            ea, _ = T.span(eb)
            if T.blob[ea:ea + 6] == b"elseif":
                edits.append((a, ea + 4, b""))
            continue
        keep = eb if th_hole else th
        if keep.get("type") != "AstStatBlock":
            continue
        if not keep["body"]:
            edits.append((ln[0], ln[1], b""))
            continue
        bl = _body_lines(T, keep)
        if bl is None:
            continue
        text = T.blob[bl[0]:bl[1]]
        blk, i = S.homes[nid]
        after = blk["body"][i + 1:]
        own = set()
        for st in keep["body"]:
            if st.get("type") == "AstStatLocal":
                own |= {v["name"] for v in st["vars"]}
            elif st.get("type") == "AstStatLocalFunction":
                own.add(st["name"]["name"])
        wrap = keep["body"][-1].get("type") in ("AstStatReturn", "AstStatBreak", "AstStatContinue") and bool(after)
        if own and after and (own & _names(after, set())):
            wrap = True     # a local of the kept branch would hide one the code below reads
        if wrap:
            ind = T.blob[ln[0]:T.span(n)[0]]
            edits.append((ln[0], ln[1], ind + b"do\n" + text + ind + b"end\n"))
        else:
            edits.append((ln[0], ln[1], _dedent(text)))
    return edits


def rewrite(text, rounds=6):
    """-> (text, number of branches removed). Unchanged when nothing applies or a result does
    not parse. Nested key tests take one round each."""
    import cleanup
    total = 0
    if os.environ.get("DEVIRT_NO_OPAQUE") or 'error("devirt:' not in text:
        return text, 0
    for _ in range(rounds):
        root = packs._ast(text)
        T = cleanup._Text(text)
        edits = _plan(root, T)
        if not edits:
            break
        # outermost first: an edit inside a removed span is dropped by deadnum._apply
        new = deadnum._apply(T, edits)
        if new is None:
            # overlapping replacements (a key test inside a kept branch): the outer ones only
            edits.sort(key=lambda e: (e[0], -e[1]))
            outer, end = [], -1
            for e in edits:
                if e[0] >= end:
                    outer.append(e)
                    end = e[1]
            edits = outer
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
    print("%d opaque key branches removed" % n, file=sys.stderr)
    out = a.output or a.file
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)


if __name__ == "__main__":
    main()
