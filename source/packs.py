"""
`local v = table.pack(EXPR)` whose only uses are `v[1]` -> `local v = EXPR`
and every `v[1]` -> `v` (text pass, after the lifter; luau-ast positions).

The lifter keeps every call result in a table.pack so multiple returns stay
exact; when the program only ever reads the first value that is noise:

    local v3 = table.pack(bit32.band(n, 4294967295))      local v3 = bit32.band(n, 4294967295)
    local v4 = table.pack(bit32.band(v3[1], 65535))  ->   local v4 = bit32.band(v3, 65535)

`local v = EXPR` keeps exactly the first value, like `table.pack(EXPR)[1]`.
Also (round 13): only constant slots read (`v[1]`, `v[2]`, ... up to 8) ->
`local p1_1, p1_2 = EXPR` (names.py names them, e.g. `ok, result` for
pcall); never read and EXPR a call -> just the call statement
(DEVIRT_NO_PACK_SPLIT=1 turns both off). Nested candidates that touch the
same text are done over up to five rounds.
Skipped when the local is used any other way (v.n, #v, passed on, written,
v[1] assigned), so the rewrite never changes behaviour.

    python packs.py file.luau [-o out.luau]
"""
import json
import os
import subprocess
import sys
import tempfile

MAX_SPLIT = 8
HERE = os.path.dirname(os.path.abspath(__file__))


def _ast(text, check_only=False):
    """The AST of `text` (luau-ast JSON). check_only (Round 36): only whether it parses;
    the JSON is not kept or decoded (None back, SyntaxError when it does not parse)."""
    if os.environ.get("LUAU_AST_PY"):   # Round 22: pure-Python parser (see luauast._pure_parser)
        import luau_ast
        return luau_ast.parse(text.encode("utf-8").decode("latin-1"))["root"]
    exe = os.path.join(HERE, "bin", "luau-ast.exe" if os.name == "nt" else "luau-ast")
    fd, path = tempfile.mkstemp(suffix=".luau")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
        if check_only:
            r = subprocess.run([exe, path], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=300)
        else:
            r = subprocess.run([exe, path], capture_output=True, timeout=300)
    finally:
        os.remove(path)
    errs = r.stderr.decode("utf-8", "replace").strip()
    if r.returncode != 0 or errs.startswith("Parse errors"):
        raise SyntaxError("luau-ast: " + errs[:200])
    if check_only:
        return None
    return json.loads(r.stdout.decode("latin-1"))["root"]


def _span(loc):
    a, b = loc.split(" - ")
    return tuple(map(int, a.split(","))), tuple(map(int, b.split(",")))


def _rewrite_once(text):
    root = _ast(text)
    cands = {}      # decl location -> info
    decl_stmt = {}  # decl location -> span of its `local` statement
    refs = {}       # decl location -> [(kind, span)]

    def is_pack(e):
        if e.get("type") != "AstExprCall" or len(e.get("args", ())) != 1 or e.get("self"):
            return False
        f = e["func"]
        return (f.get("type") == "AstExprIndexName" and f.get("index") == "pack"
                and f["expr"].get("type") == "AstExprGlobal" and f["expr"].get("global") == "table")

    forin = {}      # decl location -> span of `table.unpack(v, 1, v.n)` in the next for-in header
    unpack_refs = {}  # decl location -> number of references inside those unpacks

    def is_unpack_of(e):
        """`table.unpack(v, 1, v.n)` -> v's declaration, else None."""
        if e.get("type") != "AstExprCall" or len(e.get("args", ())) != 3 or e.get("self"):
            return None
        f = e["func"]
        if not (f.get("type") == "AstExprIndexName" and f.get("index") == "unpack"
                and f["expr"].get("type") == "AstExprGlobal" and f["expr"].get("global") == "table"):
            return None
        a, b, c = e["args"]
        if a.get("type") != "AstExprLocal" or b.get("type") != "AstExprConstantNumber" or b.get("value") != 1:
            return None
        if not (c.get("type") == "AstExprIndexName" and c.get("index") == "n"
                and c["expr"].get("type") == "AstExprLocal"
                and c["expr"]["local"]["location"] == a["local"]["location"]):
            return None
        return a["local"]["location"]

    def note_blocks(body):
        # `local v = table.pack(CALL)` directly followed by `for ... in table.unpack(v, 1, v.n) do`
        for i in range(len(body) - 1):
            a, b = body[i], body[i + 1]
            if not (a.get("type") == "AstStatLocal" and len(a["vars"]) == 1 and len(a.get("values", ())) == 1
                    and is_pack(a["values"][0]) and a["values"][0]["args"][0].get("type") == "AstExprCall"):
                continue
            if b.get("type") != "AstStatForIn" or len(b.get("values", ())) != 1:
                continue
            key = is_unpack_of(b["values"][0])
            if key == a["vars"][0]["location"]:
                forin[key] = _span(b["values"][0]["location"])

    def walk(n, parent=None, role=None):
        if isinstance(n, list):
            for x in n:
                walk(x, parent, role)
            return
        if isinstance(n, dict) and n.get("type") == "AstStatBlock":
            note_blocks(n.get("body") or [])
        if not isinstance(n, dict):
            return
        t = n.get("type")
        if t == "AstStatLocal" and len(n["vars"]) == 1 and len(n.get("values", ())) == 1 and is_pack(n["values"][0]):
            call = n["values"][0]
            decl_stmt[n["vars"][0]["location"]] = _span(n["location"])
            arg0 = call["args"][0]
            cands[n["vars"][0]["location"]] = {"call": _span(call["location"]),
                                              "arg": _span(arg0["location"]),
                                              "name": n["vars"][0]["name"],
                                              "multi": arg0.get("type") in ("AstExprCall", "AstExprVarargs"),
                                              "is_call": arg0.get("type") == "AstExprCall"}
        if t == "AstExprCall" and is_unpack_of(n) is not None:
            k = is_unpack_of(n)
            unpack_refs[k] = unpack_refs.get(k, 0) + 2      # (v and v.n)
        if t == "AstExprLocal":
            key = n["local"]["location"]
            k = None
            if (parent is not None and parent.get("type") == "AstExprIndexExpr" and role == "expr"
                    and parent["index"].get("type") == "AstExprConstantNumber"):
                k = parent["index"].get("value")
                if not (isinstance(k, (int, float)) and k == int(k) and 1 <= k <= MAX_SPLIT):
                    k = None
            if k == 1:
                refs.setdefault(key, []).append(("idx1", _span(parent["location"])))
            elif k is not None:
                refs.setdefault(key, []).append(("idx%d" % int(k), _span(parent["location"])))
            else:
                refs.setdefault(key, []).append(("other", None))
        if t in ("AstStatAssign", "AstStatCompoundAssign"):
            targets = n["vars"] if t == "AstStatAssign" else [n["var"]]
            for tg in targets:
                # `v = ...` or `v[1] = ...`: not a read-only first value
                base = tg
                while base.get("type") in ("AstExprIndexExpr", "AstExprIndexName"):
                    base = base["expr"]
                if base.get("type") == "AstExprLocal":
                    refs.setdefault(base["local"]["location"], []).append(("other", None))
        for k, v in n.items():
            if isinstance(v, (dict, list)):
                walk(v, n, k)
    walk(root)

    lines = text.split("\n")
    raw = [ln.encode("utf-8") for ln in lines]
    starts = [0]
    for ln in raw:
        starts.append(starts[-1] + len(ln) + 1)
    blob = b"\n".join(raw)

    def off(p):
        return starts[p[0]] + p[1]
    edits = []
    fresh = [0]
    done = 0
    pending_drop = []
    for key, c in cands.items():
        rs = refs.get(key, [])
        if key in forin and len(rs) == 2 and unpack_refs.get(key) == 2:
            # the pack only feeds the next loop's header: `for k, v in CALL do`
            # (a for-in takes the call's first three values, as the unpack did)
            (c0, c1), (a0, a1) = c["call"], c["arg"]
            u0, u1 = forin[key]
            arg = blob[off(a0):off(a1)]
            edits.append((off(u0), off(u1), arg, key))
            done += 1
            c["drop"] = True
            pending_drop.append(key)
            continue
        if not rs and c.get("is_call") and not os.environ.get("DEVIRT_NO_PACK_SPLIT"):
            # never read: `local v = table.pack(f(x))` -> `f(x)`
            st = decl_stmt.get(key)
            (a0, a1) = c["arg"]
            if st is not None and not blob[off(st[1]):].lstrip()[:1] == b"(":
                edits.append((off(st[0]), off(st[1]), blob[off(a0):off(a1)], key))
                done += 1
            continue
        if rs and c.get("multi") and not os.environ.get("DEVIRT_NO_PACK_SPLIT") and \
                all(k.startswith("idx") for k, _ in rs) and any(k != "idx1" for k, _ in rs):
            # only constant slots read: `local v = table.pack(pcall(f))` with
            # v[1], v[2] -> `local p1_1, p1_2 = pcall(f)` (the same values)
            st = decl_stmt.get(key)
            if st is None:
                continue
            top = max(int(k[3:]) for k, _ in rs)
            fresh[0] += 1
            while ("p%d_" % fresh[0]).encode() in blob:
                fresh[0] += 1
            names = ["p%d_%d" % (fresh[0], i) for i in range(1, top + 1)]
            (a0, a1) = c["arg"]
            edits.append((off(st[0]), off(a0), ("local %s = " % ", ".join(names)).encode(), key))
            edits.append((off(a1), off(st[1]), b"", key))
            for k, (s0, s1) in rs:
                edits.append((off(s0), off(s1), names[int(k[3:]) - 1].encode(), key))
            done += 1
            continue
        if not rs or any(k != "idx1" for k, _ in rs):
            continue
        (c0, c1), (a0, a1) = c["call"], c["arg"]
        edits.append((off(c0), off(a0), b"", key))       # "table.pack("
        edits.append((off(a1), off(c1), b"", key))       # ")"
        for _, (s0, s1) in rs:
            edits.append((off(s0), off(s1), c["name"].encode("utf-8"), key))
        done += 1
    for key in pending_drop:
        # remove the whole `local v = table.pack(...)` statement (and its line)
        st = decl_stmt.get(key)
        if st is None:
            return text, 0
        (s0, s1) = st
        a = off(s0)
        b = off(s1)
        ls = blob.rfind(b"\n", 0, a) + 1
        le = blob.find(b"\n", b)
        if blob[ls:a].strip() == b"" and (le == -1 or blob[b:le].strip() in (b"", b";")):
            a, b = ls, (le + 1 if le != -1 else len(blob))
            # and a blank line after it
            if blob[b:b + 1] == b"\n":
                b += 1
        edits.append((a, b, b"", key))
    if not edits:
        return text, 0
    # nested candidates (`local v6 = table.pack(warn(v5[2]))` inside v5's
    # scope) can touch the same text: keep the first of each overlapping
    # pair, the next round does the other
    edits.sort(key=lambda e: (e[0], e[1]))
    dropped = set()
    changed = True
    while changed:
        changed = False
        live = [e for e in edits if e[3] not in dropped]
        for i in range(1, len(live)):
            if live[i][0] < live[i - 1][1] and live[i][3] != live[i - 1][3]:
                dropped.add(live[i][3])
                changed = True
                break
    edits = [e for e in edits if e[3] not in dropped]
    done -= len(dropped)
    for i in range(1, len(edits)):
        if edits[i][0] < edits[i - 1][1]:
            return text, 0      # overlapping within one rewrite (should not happen)
    out = []
    pos = 0
    for a, b, rep, _ in edits:
        out.append(blob[pos:a])
        out.append(rep)
        pos = b
    out.append(blob[pos:])
    return b"".join(out).decode("utf-8"), done


def rewrite(text, rounds=5):
    """-> (text, number of table.pack locals simplified)."""
    total = 0
    for _ in range(rounds):
        text, n = _rewrite_once(text)
        total += n
        if not n:
            break
    return text, total


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("-o", "--output")
    a = ap.parse_args()
    with open(a.file, encoding="utf-8") as f:
        text = f.read()
    new, n = rewrite(text)
    print("[*] %d table.pack locals simplified" % n, file=sys.stderr)
    with open(a.output or a.file, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)


if __name__ == "__main__":
    main()
