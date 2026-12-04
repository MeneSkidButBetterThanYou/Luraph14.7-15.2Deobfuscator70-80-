"""
Dead key arithmetic (Round 36): a text pass on the lifted Luau that removes what is left of
Luraph's running integrity keys.

Luraph 15.x threads numeric "accumulators" through every function (key = key + K, key =
bxor(key, K), band(K, key) as a check ...). Once the lifter has folded the checks that read
them, the arithmetic itself is still in the output and reads as noise:

    local n, setting                      local setting
    if v then                             if v then
        n = 177430870                         setting = v
        setting = v                       else
    else                                      setting = getgenv().Settings or {}
        local n2 = 177430870 + 18059      end
        n = n2 % 4294967296 - n2 % 1
        setting = getgenv().Settings or {}
    end
    bit32.band(3323912283, n)

What is removed:

  1. A statement that is only a call of a pure numeric builtin (bit32.band/bor/bxor/..., a few
     math functions) on constants, locals and arithmetic: its value is thrown away.
  2. A local that is only ever given arithmetic over constants and locals, and that nothing
     reads except statements of kind 1 and the arithmetic of other locals that are removed
     too: all its assignments and its declaration.
  3. What 1 and 2 leave empty: an `else` with nothing in it, a `do ... end` with nothing in it,
     an `if` with a call-free condition and nothing in its branches.

Whether a local is such a value is decided from the code, not from its name: every assignment
of it in the whole program (closures included) must be arithmetic, and a local that anything
else reads (a condition, a call argument, an index, a return) is kept with all its arithmetic.
The one thing this assumes is that arithmetic and bit32 calls have no effect besides their
value: a kind-1 statement on a non-number would have raised an error, and that error goes
with it. Luraph's key values are numbers, and a script does not compute a value to throw it
away.

Positions come from luau-ast, edits are whole lines, the result is parsed again and thrown
away if it does not parse. Disable with DEVIRT_NO_DEADNUM=1.

    python deadnum.py file.luau [-o out.luau]
"""
import os
import sys

import packs

ARITH = {"Add", "Sub", "Mul", "Div", "FloorDiv", "Mod", "Pow"}
# (never an error on numbers, no effect, a number back; bit32.extract / replace can raise on
# their field arguments and btest gives a boolean: not here)
PURE_CALLS = {
    "bit32": {"band", "bor", "bxor", "bnot", "lshift", "rshift", "arshift", "lrotate", "rrotate",
              "countlz", "countrz"},
    "math": {"floor", "ceil", "abs", "max", "min"},
}


def _key(local):
    return local["location"]


def _shape(e, refs):
    """True when `e` is numeric arithmetic over constants, locals and pure builtin calls; the
    locals it reads are appended to refs (declaration keys)."""
    stack = [e]
    while stack:
        n = stack.pop()
        t = n.get("type")
        if t == "AstExprConstantNumber":
            continue
        if t == "AstExprLocal":
            refs.append(_key(n["local"]))
        elif t == "AstExprGroup":
            stack.append(n["expr"])
        elif t == "AstExprUnary":
            if n.get("op") != "Minus":
                return False
            stack.append(n["expr"])
        elif t == "AstExprBinary":
            if n.get("op") not in ARITH:
                return False
            stack.append(n["left"])
            stack.append(n["right"])
        elif t == "AstExprCall":
            f = n["func"]
            if (n.get("self") or f.get("type") != "AstExprIndexName" or f.get("op") != "."
                    or f["expr"].get("type") != "AstExprGlobal" or not n["args"]
                    or f["index"] not in PURE_CALLS.get(f["expr"]["global"], ())):
                return False
            stack.extend(n["args"])
        else:
            return False
    return True


class _Scan:
    """One walk over the program: declarations, definitions and uses of every local."""

    def __init__(self, root):
        self.decl = {}          # key -> its AstStatLocal
        self.defs = {}          # key -> [(stat, refs or None)]   None = not numeric arithmetic
        self.fixed = set()      # keys with a definition that cannot be removed as a statement
        self.uses = {}          # key -> [ctx]  ctx: None (real) | ("stmt", id) | ("feed", key)
        self.pure = {}          # id(stat) -> (stat, refs): expression statements of kind 1
        self.gassigned = set()  # globals the program assigns
        self.ifs, self.blocks = [], []
        self._walk(root)

    def _use(self, key, ctx):
        self.uses.setdefault(key, []).append(ctx)

    def _define(self, key, stat, value, simple):
        refs = []
        # (Round 43: `local n = nil`, the lifter's form of a bare declaration, is one too)
        ok = value is None or _shape(value, refs) or (
            stat.get("type") == "AstStatLocal" and value.get("type") == "AstExprConstantNil"
            and not os.environ.get("DEVIRT_NO_OPAQUE"))
        self.defs.setdefault(key, []).append((stat, refs if ok else None))
        if not simple:
            self.fixed.add(key)
        return ok, refs

    def _walk(self, root):
        stack = [root]
        while stack:
            n = stack.pop()
            if isinstance(n, list):
                stack.extend(n)
                continue
            if not isinstance(n, dict):
                continue
            t = n.get("type")
            if t == "AstExprLocal":
                self._use(_key(n["local"]), None)
                continue
            if t == "AstLocal":
                continue
            if t == "AstStatLocal":
                vs, vals = n["vars"], n["values"]
                for v in vs:
                    self.decl[_key(v)] = n
                paired = len(vals) == len(vs)
                if not vals:
                    for v in vs:
                        self._define(_key(v), n, None, True)
                    continue
                for i, v in enumerate(vs):
                    k = _key(v)
                    if not paired:
                        self.defs.setdefault(k, []).append((n, None))
                        self.fixed.add(k)
                        continue
                    ok, refs = self._define(k, n, vals[i], True)
                    if ok:
                        for r in refs:
                            self._use(r, ("feed", k))
                    else:
                        stack.append(vals[i])
                if not paired:
                    stack.append(vals)
                continue
            if t == "AstStatAssign":
                vs, vals = n["vars"], n["values"]
                if len(vs) == 1 and len(vals) == 1 and vs[0].get("type") == "AstExprLocal":
                    k = _key(vs[0]["local"])
                    ok, refs = self._define(k, n, vals[0], True)
                    if ok:
                        for r in refs:
                            self._use(r, ("feed", k))
                    else:
                        stack.append(vals[0])
                    continue
                for v in vs:
                    if v.get("type") == "AstExprLocal":
                        k = _key(v["local"])
                        self.defs.setdefault(k, []).append((n, None))
                        self.fixed.add(k)
                    else:
                        if v.get("type") == "AstExprGlobal":
                            self.gassigned.add(v["global"])
                        stack.append(v)
                stack.append(vals)
                continue
            if t == "AstStatCompoundAssign":
                v = n["var"]
                if v.get("type") == "AstExprLocal":
                    k = _key(v["local"])
                    if n.get("op") in ARITH:
                        ok, refs = self._define(k, n, n["value"], True)
                    else:
                        ok, refs = False, []
                        self.defs.setdefault(k, []).append((n, None))
                    if ok:
                        self._use(k, ("feed", k))
                        for r in refs:
                            self._use(r, ("feed", k))
                    else:
                        self._use(k, None)
                        stack.append(n["value"])
                    continue
                stack.append(v)
                stack.append(n["value"])
                continue
            if t == "AstStatExpr":
                e = n["expr"]
                refs = []
                if e.get("type") == "AstExprCall" and _shape(e, refs):
                    self.pure[id(n)] = (n, refs)
                    for r in refs:
                        self._use(r, ("stmt", id(n)))
                    continue
                stack.append(e)
                continue
            if t == "AstStatIf":
                self.ifs.append(n)
            elif t == "AstStatBlock":
                self.blocks.append(n)
            for k, v in n.items():
                if isinstance(v, (dict, list)):
                    stack.append(v)


def _whole_line(T, node):
    """(a, b) of the statement's line(s) when it is alone on them, else None."""
    a, b = T.span(node)
    ls = T.blob.rfind(b"\n", 0, a) + 1
    le = T.blob.find(b"\n", b)
    if T.blob[ls:a].strip() == b"" and (le == -1 or T.blob[b:le].strip() in (b"", b";")):
        return ls, (le + 1 if le != -1 else len(T.blob))
    return None


def _plan(root, T):
    """-> (edits [(a, b, replacement)], counts)"""
    S = _Scan(root)
    shadow = {g for g in PURE_CALLS if g in S.gassigned}
    # candidates: every definition is arithmetic (constants, locals, pure builtin calls)
    num = {k for k in S.decl if all(r is not None for _, r in S.defs.get(k, ()))}
    pure = {}
    for sid, (st, refs) in S.pure.items():
        if shadow:
            continue
        ln = _whole_line(T, st)
        if ln:
            pure[sid] = ln
    # dead: numbers nothing reads but removed statements and the arithmetic of other dead ones
    line_of = {}

    def removable(k):
        for st, _ in S.defs[k]:
            if st["type"] == "AstStatLocal" and not st["values"]:
                continue        # (the declaration list is rewritten, see below)
            if id(st) not in line_of:
                line_of[id(st)] = _whole_line(T, st)
            if line_of[id(st)] is None:
                return False
        return True
    dead = {k for k in num if k not in S.fixed and removable(k)}
    changed = True
    while changed:
        changed = False
        for k in list(dead):
            ok = True
            for ctx in S.uses.get(k, ()):
                if ctx is None or (ctx[0] == "stmt" and ctx[1] not in pure) or \
                        (ctx[0] == "feed" and ctx[1] not in dead):
                    ok = False
                    break
            if ok:
                for st, _ in S.defs[k]:
                    # `local a, b = 1, 2`: all of its locals go, or none
                    if st["type"] == "AstStatLocal" and st["values"] and \
                            any(_key(v) not in dead for v in st["vars"]):
                        ok = False
                        break
            if not ok:
                dead.discard(k)
                changed = True
    # a pure statement that reads a number which stays is still removed (kind 1); the uses of
    # dead locals are all inside removed statements by construction
    edits, seen = [], set()
    for ln in pure.values():
        edits.append((ln[0], ln[1], b""))
    decls = {}
    for k in dead:
        for st, _ in S.defs[k]:
            if id(st) in seen:
                continue
            if st["type"] == "AstStatLocal" and not st["values"]:
                decls[id(st)] = st
                continue
            seen.add(id(st))
            ln = line_of[id(st)]
            edits.append((ln[0], ln[1], b""))
    ndecl = 0
    for st in decls.values():
        keep = [v["name"] for v in st["vars"] if _key(v) not in dead]
        ln = _whole_line(T, st)
        ndecl += len(st["vars"]) - len(keep)
        if not keep and ln:
            edits.append((ln[0], ln[1], b""))
        else:
            a, b = T.span(st)
            edits.append((a, b, ("local " + ", ".join(keep)).encode("utf-8") if keep else b"do end"))
    return edits, {"statements": len(pure), "locals": len(dead), "assignments": len(seen), "declared": ndecl}


def _plan_empty(root, T):
    """Kind 3, in one pass: statements with nothing left in them. A `do ... end` whose
    statements are all void is void; so is an `if` with a call-free condition whose branches
    are all void. The outermost void statement goes as a whole; an `else` branch that is void
    (while the rest of the `if` is not) loses its `else`."""
    import cleanup
    S = _Scan(root)
    memo = {}

    def void(st):
        k = id(st)
        if k not in memo:
            t = st.get("type")
            if t == "AstStatBlock":
                memo[k] = all(void(x) for x in st["body"])
            elif t == "AstStatIf":
                eb = st.get("elsebody")
                memo[k] = (cleanup._pure(st["condition"]) and all(void(x) for x in st["thenbody"]["body"])
                           and (eb is None or void(eb)))
            else:
                memo[k] = False
        return memo[k]
    edits = []
    for blk in S.blocks:
        for st in blk["body"]:
            if st.get("type") in ("AstStatBlock", "AstStatIf") and void(st):
                ln = _whole_line(T, st)
                if ln:
                    edits.append((ln[0], ln[1], b""))
    for st in S.ifs:
        eb = st.get("elsebody")
        if not eb or eb.get("type") != "AstStatBlock" or void(st) or not void(eb):
            continue
        a, b = T.span(eb)               # from just after `else` to the `end`
        ls = T.blob.rfind(b"\n", 0, a) + 1
        le = T.blob.rfind(b"\n", 0, b) + 1
        if T.blob[ls:a].strip() != b"else" or T.blob[le:b].strip() != b"" or le <= ls:
            continue
        # drop "else" and its (void) branch; the `end` line stays
        edits.append((ls, le, b""))
    return edits


def _apply(T, edits):
    edits = sorted(set(edits))
    out, pos = [], 0
    for a, b, rep in edits:
        if a < pos:
            if rep == b"" and b <= pos:
                continue        # (inside a span that is removed already)
            return None
        out.append(T.blob[pos:a])
        out.append(rep)
        pos = b
    out.append(T.blob[pos:])
    return b"".join(out).decode("utf-8")


def rewrite(text):
    """-> (text, counts). The text is returned unchanged when nothing applies or a result does
    not parse. (One round is the fixed point: deadness is solved over the whole program.)"""
    import cleanup
    total = {"statements": 0, "locals": 0, "assignments": 0, "declared": 0, "empty": 0}
    root = packs._ast(text)
    T = cleanup._Text(text)
    edits, counts = _plan(root, T)
    if edits:
        new = _apply(T, edits)
        if new is None or not cleanup._parses(new):
            return text, total
        text = new
        total.update(counts)
        root = packs._ast(text)
        T = cleanup._Text(text)
    edits = _plan_empty(root, T)
    if edits:
        new = _apply(T, edits)
        if new is not None and cleanup._parses(new):
            text = new
            total["empty"] = len(edits)
    return text, total


def main():
    import argparse
    import threading
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file")
    ap.add_argument("-o", "--output")
    a = ap.parse_args()
    with open(a.file, encoding="utf-8") as f:
        text = f.read()
    res = {}

    def work():
        res["v"] = rewrite(text)
    sys.setrecursionlimit(200000)
    threading.stack_size(256 * 1024 * 1024 - 4096)      # (json of a deeply nested program)
    t = threading.Thread(target=work)
    t.start()
    t.join()
    new, n = res["v"]
    print("[*] dead key arithmetic: %(statements)d bare statements, %(locals)d locals "
          "(%(assignments)d assignments, %(declared)d declarations), %(empty)d emptied blocks" % n, file=sys.stderr)
    print("[*] %d -> %d lines" % (text.count("\n"), new.count("\n")), file=sys.stderr)
    with open(a.output or a.file, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)


if __name__ == "__main__":
    main()
