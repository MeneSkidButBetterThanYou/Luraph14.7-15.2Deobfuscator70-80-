"""
Static helper: maps every Luraph interpreter dispatch loop to its opcode
handlers (opcode -> handler source) using luau-ast's JSON output.

Usage: python obfuscators/luraph_v15/vmmap.py <protected.luau> [dispatch_index] [opcode...]
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))     # deobf/ (bin/luau-ast)


def load_ast(path):
    if os.environ.get("LUAU_AST_PY"):
        # Round 22: pure-Python parser (static151_reader/luau_ast.py on
        # sys.path, see luauast._pure_parser)
        import luau_ast
        with open(path, "rb") as f:
            text = f.read().decode("latin-1")
        try:
            return luau_ast.parse(text)["root"]
        except luau_ast.ParseError as exc:
            raise SyntaxError("not valid Luau (%s)" % exc) from exc
    exe = os.path.join(ROOT, "bin", "luau-ast.exe" if os.name == "nt" else "luau-ast")
    try:
        r = subprocess.run([exe, path], capture_output=True, timeout=120)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("Luau syntax analysis exceeded 120 seconds for %s" %
                           os.path.basename(path)) from exc
    errs = r.stderr.decode("latin-1").strip().splitlines()
    if r.returncode != 0 or (errs and errs[0].startswith("Parse errors")):
        raise SyntaxError("not valid Luau (%s)" % (errs[1].strip() if len(errs) > 1 else "luau-ast exit %#x"
                                                   % (r.returncode & 0xFFFFFFFF)))
    out = r.stdout
    return json.loads(out.decode("latin-1"))["root"]


def loc(node):
    a, b = node["location"].split(" - ")
    l1, c1 = map(int, a.split(","))
    l2, c2 = map(int, b.split(","))
    return l1, c1, l2, c2


def text_of(lines, node):
    l1, c1, l2, c2 = loc(node)
    if l1 == l2:
        return lines[l1][c1:c2]
    parts = [lines[l1][c1:]] + lines[l1 + 1:l2] + [lines[l2][:c2]]
    return "\n".join(parts)


def walk(node, fn):
    if isinstance(node, dict):
        fn(node)
        for v in node.values():
            walk(v, fn)
    elif isinstance(node, list):
        for v in node:
            walk(v, fn)


def local_name(expr):
    if expr.get("type") == "AstExprLocal":
        return expr["local"]["name"]
    return None


def ungroup(expr):
    """Parentheses preserve a condition's value but add AST group nodes."""
    while expr.get("type") == "AstExprGroup":
        expr = expr["expr"]
    return expr


def find_dispatchers(root):
    """while true do local op = ARR[PC]; if-tree ... end"""
    found = []

    def visit(n, repeat=False):
        if repeat:
            # v14.x: `repeat local op = (ARR[PC]); if-tree ... until cond`
            if n.get("type") != "AstStatRepeat":
                return
        else:
            if n.get("type") != "AstStatWhile":
                return
            cond = ungroup(n["condition"])
            if cond.get("type") != "AstExprConstantBool" or not cond.get("value"):
                return
        body = n["body"]["body"]
        # `local op = ARR[PC]` or `op = ARR[PC]` (op declared by the VM function);
        # extra targets may follow and are set to nil (`local op,x=ARR[PC]`,
        # `op,x=ARR[PC]`)
        if len(body) < 2 or body[0]["type"] not in ("AstStatLocal", "AstStatAssign"):
            return
        st = body[0]
        if len(st["values"]) != 1:
            # v14.9: `local op, junk = ARR[PC], 63` (the extra local is an
            # opaque-predicate helper). DEVIRT_NO_V149_DISPATCH=1: old.
            if (os.environ.get("DEVIRT_NO_V149_DISPATCH") or st["type"] != "AstStatLocal"
                    or len(st["values"]) != len(st["vars"]) or len(st["values"]) < 2
                    or any(ungroup(x)["type"] not in ("AstExprConstantNumber", "AstExprConstantNil",
                                                      "AstExprConstantBool") for x in st["values"][1:])):
                return
        if st["type"] == "AstStatLocal":
            opname = st["vars"][0]["name"]
        else:
            opname = local_name(st["vars"][0])
            if not opname:
                return
        # v14.9 writes `local op = (ARR[PC])` in its while-true loop too
        v = (ungroup(st["values"][0]) if repeat or not os.environ.get("DEVIRT_NO_WHILE_UNGROUP")
             else st["values"][0])
        if v["type"] != "AstExprIndexExpr":
            return
        arr, pc = local_name(v["expr"]), local_name(v["index"])
        if not arr or not pc:
            return
        ti = 1
        aliases = None
        if body[1]["type"] != "AstStatIf":
            # 15.1 (second layout): the opcode tests are held in locals,
            # `local k = ARR[PC]; local b = k >= 13; if b then ...`, at every
            # level of the tree. The locals are mapped to their comparison by
            # declaration (see _op_aliases). DEVIRT_NO_ALIAS_DISPATCH=1: old.
            if os.environ.get("DEVIRT_NO_ALIAS_DISPATCH"):
                return
            opkey = (st["vars"][0]["location"] if st["type"] == "AstStatLocal"
                     else st["vars"][0]["local"]["location"])
            aliases = _op_aliases(n["body"], opname, opkey)
            while ti < len(body) and body[ti]["type"] == "AstStatLocal" and _alias_decl(body[ti], aliases):
                ti += 1
            if not aliases or ti >= len(body) or body[ti]["type"] != "AstStatIf" \
                    or not _tests(body[ti], opname, aliases):
                if VMMAP_DEBUG:
                    _dbg("dispatcher candidate at %d,%d rejected: op %s, %d alias locals, statement %d is %s"
                         % (loc(n)[0], loc(n)[1], opname, len(aliases), ti,
                            body[ti]["type"] if ti < len(body) else "missing"))
                return
        elif not os.environ.get("DEVIRT_NO_V149_DISPATCH"):
            # v14.9: an integrity guard first (`if h[45]==h[33] then return
            # h[31] end`), then the opcode tree (the first if that tests op)
            while (ti + 1 < len(body) and body[ti]["type"] == "AstStatIf" and not _tests(body[ti], opname)
                   and body[ti + 1]["type"] == "AstStatIf"):
                ti += 1
        if VMMAP_DEBUG:
            _dbg("dispatcher at %d,%d: op %s = %s[%s], %s" % (
                loc(n)[0], loc(n)[1], opname, arr, pc,
                "if-tree" if aliases is None else "%d alias locals" % len(aliases)))
        found.append({"node": n, "op": opname, "arr": arr, "pc": pc, "tree": body[ti],
                      "rest": body[ti + 1:], "repeat": repeat, "aliases": aliases})

    walk(root, visit)
    if not os.environ.get("DEVIRT_NO_REPEAT_DISPATCH"):
        if not found:
            # no v15 `while true` dispatcher: try the v14.x repeat-until shape
            walk(root, lambda n: visit(n, True))
        elif not os.environ.get("DEVIRT_NO_V149_DISPATCH"):
            # v14.9 inner chunks mix both shapes (5 closure templates: 2 while, 3 repeat)
            walk(root, lambda n: visit(n, True))
    return found


VMMAP_DEBUG = bool(os.environ.get("DEVIRT_VMMAP_DEBUG"))


def _dbg(msg):
    sys.stderr.write("[vmmap] %s\n" % msg)


def _op_aliases(block, opname, opkey):
    """{declaration key: comparison expr} of the locals in a dispatch loop that
    hold one test of the opcode (`local b = k >= 13`): one variable, one value,
    the value a comparison of the opcode local (by declaration, so a
    redeclared `k` does not count) with a number. A local assigned again
    anywhere in the loop is left out: its value at the `if` is not known."""
    out = {}
    assigned = set()
    for n in _iter(block):
        t = n.get("type")
        if t == "AstStatLocal" and len(n["vars"]) == 1 and len(n["values"]) == 1:
            v = ungroup(n["values"][0])
            if v.get("type") == "AstExprBinary" and v["op"] in OPS:
                l, r = ungroup(v["left"]), ungroup(v["right"])
                if (l.get("type") == "AstExprLocal" and l["local"]["location"] == opkey
                        and r["type"] == "AstExprConstantNumber") or \
                   (r.get("type") == "AstExprLocal" and r["local"]["location"] == opkey
                        and l["type"] == "AstExprConstantNumber"):
                    out[decl_key(n["vars"][0])] = v
        elif t == "AstStatAssign":
            for x in n["vars"]:
                if x.get("type") == "AstExprLocal":
                    assigned.add(decl_key(x["local"]))
    return {k: v for k, v in out.items() if k not in assigned}


def _alias_decl(stmt, aliases):
    """is `stmt` the declaration of one of the alias locals?"""
    return (stmt["type"] == "AstStatLocal" and len(stmt["vars"]) == 1
            and decl_key(stmt["vars"][0]) in aliases)


def _subtree_tests(n, var, aliases=None):
    """does any if-condition below n compare local `var`?"""
    hit = []

    def f(x):
        if x.get("type") == "AstStatIf" and _tests(x, var, aliases):
            hit.append(1)
    walk(n, f)
    return bool(hit)


def _tests(ifnode, var, aliases=None):
    """does the condition of `ifnode` read local `var` (or an alias of a test on it)?"""
    hit = []

    def f(n):
        if n.get("type") == "AstExprLocal" and (n["local"]["name"] == var
                                                or (aliases and decl_key(n["local"]) in aliases)):
            hit.append(1)
    walk(ifnode["condition"], f)
    return bool(hit)


DISPATCH_LOOPS = ("AstStatWhile", "AstStatRepeat")


OPS = {"CompareLt": lambda a, b: a < b, "CompareLe": lambda a, b: a <= b,
       "CompareGt": lambda a, b: a > b, "CompareGe": lambda a, b: a >= b,
       "CompareEq": lambda a, b: a == b, "CompareNe": lambda a, b: a != b}
FLIP = {"CompareLt": "CompareGt", "CompareLe": "CompareGe", "CompareGt": "CompareLt",
        "CompareGe": "CompareLe", "CompareEq": "CompareEq", "CompareNe": "CompareNe"}


def eval_cond(cond, var, value, aliases=None):
    """Evaluate `var <op> const` for a concrete opcode value; None if not such a test.
    aliases: {declaration key: comparison} for `if b then` where `local b = var <op> const`."""
    cond = ungroup(cond)
    if cond["type"] == "AstExprLocal" and aliases:
        a = aliases.get(decl_key(cond["local"]))
        return None if a is None else eval_cond(a, var, value, aliases)
    if cond["type"] == "AstExprUnary" and cond.get("op") == "Not":
        # v14.x: `if not (op < N) then`
        r = eval_cond(cond["expr"], var, value, aliases)
        return None if r is None else not r
    if cond["type"] != "AstExprBinary" or cond["op"] not in OPS:
        return None
    l, r = cond["left"], cond["right"]
    op = cond["op"]
    if local_name(l) == var and r["type"] == "AstExprConstantNumber":
        return OPS[op](value, r["value"])
    if local_name(r) == var and l["type"] == "AstExprConstantNumber":
        return OPS[FLIP[op]](value, l["value"])
    return None


def resolve(tree, var, value, aliases=None):
    """Follow the if-tree for one opcode value and return the handler block."""
    node = tree
    while True:
        if node["type"] == "AstStatBlock":
            if len(node["body"]) >= 1 and node["body"][0]["type"] == "AstStatIf" \
                    and eval_cond(node["body"][0]["condition"], var, value, aliases) is not None:
                node = node["body"][0]
                continue
            # 15.1 builds open the loop body with scratch locals (`local Z=c;`)
            # before the opcode tree: skip to the first if that tests the opcode
            # (DEVIRT_OLD_RESOLVE=1: old behaviour, the whole block)
            if not os.environ.get("DEVIRT_OLD_RESOLVE"):
                b0 = node["body"]
                i0 = 0
                while i0 < len(b0) and b0[i0]["type"] != "AstStatIf":
                    i0 += 1
                if 0 < i0 < len(b0) and eval_cond(b0[i0]["condition"], var, value, aliases) is not None:
                    node = b0[i0]
                    continue
            # v14.9: `local v = (181); if op >= 61 then ...` (a junk local first)
            b = node["body"]
            if (len(b) == 1 and b[0]["type"] == "AstStatIf" and not os.environ.get("DEVIRT_NO_V149_DISPATCH")
                    and _subtree_tests(b[0], var, aliases)):
                node = b[0]
                continue
            if (len(b) == 2 and b[0]["type"] in ("AstStatLocal", "AstStatIf") and b[1]["type"] == "AstStatIf"
                    and (b[0]["type"] == "AstStatLocal" or not _tests(b[0], var, aliases))
                    and eval_cond(b[1]["condition"], var, value, aliases) is not None
                    and not os.environ.get("DEVIRT_NO_V149_DISPATCH")):
                node = b[1]
                continue
            return node
        if node["type"] == "AstStatIf":
            r = eval_cond(node["condition"], var, value, aliases)
            if r is None and not os.environ.get("DEVIRT_NO_V149_DISPATCH") and not _tests(node, var, aliases):
                # v14.9 opaque predicate: `if h[25]==h[36] then <junk> else <tree>`:
                # follow the one branch that still tests the opcode
                tb, eb = node["thenbody"], node.get("elsebody")
                tt = _subtree_tests(tb, var, aliases)
                te = eb is not None and _subtree_tests(eb, var, aliases)
                if tt != te:
                    node = tb if tt else eb
                    continue
            if r is None:
                return node
            if r:
                node = node["thenbody"]
            else:
                e = node.get("elsebody")
                if e is None:
                    return None
                node = e
            continue
        return node


def handler_map(disp, lines, max_op=256):
    handlers = {}
    for op in range(max_op):
        blk = resolve(disp["tree"], disp["op"], op, disp.get("aliases"))
        if blk is None:
            continue
        key = blk["location"]
        handlers.setdefault(key, {"ops": [], "node": blk})["ops"].append(op)
    return handlers


def main():
    path = sys.argv[1]
    root = load_ast(path)
    with open(path, encoding="latin-1") as f:
        lines = f.read().split("\n")
    disps = find_dispatchers(root)
    if len(sys.argv) == 2:
        for i, d in enumerate(disps, 1):
            h = handler_map(d, lines)
            print("dispatch %d: op=%s arr=%s pc=%s handlers=%d at %s" % (i, d["op"], d["arr"], d["pc"], len(h),
                                                                        d["node"]["location"]))
        return
    d = disps[int(sys.argv[2]) - 1]
    want = set(int(x) for x in sys.argv[3:])
    for op in sorted(want):
        blk = resolve(d["tree"], d["op"], op)
        print("---- op %d" % op)
        print(text_of(lines, blk) if blk else "<none>")


if __name__ == "__main__":
    main()


def instrument(src, disp_index, probes, root=None, tmp_path=None):
    """Insert Lua code at the start of chosen opcode handlers of one dispatch loop.

    probes: {opcode: "lua code"}; returns modified source. Only single-line
    sources (like Luraph output) are supported.
    """
    lines = src.split("\n")
    if root is None:
        root = load_ast(tmp_path)
    d = find_dispatchers(root)[disp_index - 1]
    inserts = []
    for op, code in probes.items():
        blk = resolve(d["tree"], d["op"], op)
        if blk is None:
            continue
        l1, c1, _, _ = loc(blk)
        # block location starts right at the handler's first statement
        inserts.append((l1, c1, code))
    for l1, c1, code in sorted(inserts, reverse=True):
        s = lines[l1]
        lines[l1] = s[:c1] + " " + code + " " + s[c1:]
    return "\n".join(lines)


def instrument_post(src, disp_index, root, make_code, reg="Z", pc="W"):
    """Append logging after simple `REG[..]=...` handlers. make_code(op, dest_expr) -> lua."""
    import re as _re
    lines = src.split("\n")
    d = find_dispatchers(root)[disp_index - 1]
    h = handler_map(d, lines)
    inserts = []
    for key, v in h.items():
        blk = v["node"]
        text = text_of(lines, blk)
        if (pc + "=") in text.replace(pc + "==", "") or "return" in text or "break" in text \
                or (pc + "+=") in text or (pc + "-=") in text:
            continue
        m = _re.match(r"\s*(" + reg + r"\[[A-Za-z_]+\[" + pc + r"\]\])=", text)
        if not m:
            continue
        l1, c1, l2, c2 = loc(blk)
        inserts.append((l2, c2, make_code(v["ops"][0], m.group(1))))
    for l2, c2, code in sorted(inserts, reverse=True):
        s = lines[l2]
        lines[l2] = s[:c2] + " " + code + " " + s[c2:]
    return "\n".join(lines)


def loop_names(disp, lines=None):
    """(register array, pc variable) used by a dispatch loop's handlers.

    The pc variable is the one the loop head indexes with; the register array
    is the name most handlers write as `REG[OPERAND[pc]] = ...` (newer builds
    use other letters than Z/W or l/O). DEVIRT_OLD_LOOP_NAMES=1: old mapping."""
    if os.environ.get("DEVIRT_OLD_LOOP_NAMES"):
        return ("Z", "W") if disp["pc"] == "W" else ("l", "O")
    if "_names" in disp:
        return disp["_names"]
    pc = disp["pc"]
    reg = None
    if lines is not None:
        import collections
        import re as _re
        cnt = collections.Counter()
        pat = _re.compile(r"([A-Za-z_]\w*)\[[A-Za-z_]\w*\[%s\]\]=" % _re.escape(pc))
        for v in handler_map(disp, lines).values():
            for m in pat.finditer(text_of(lines, v["node"])):
                cnt[m.group(1)] += 1
        if cnt:
            reg = cnt.most_common(1)[0][0]
    if reg is None:
        reg = "Z" if pc == "W" else "l"
    disp["_names"] = (reg, pc)
    return disp["_names"]


def post_inserts(src_lines, disp, make_code):
    import re as _re
    reg, pc = loop_names(disp, src_lines)
    out = []
    for v in handler_map(disp, src_lines).values():
        text = text_of(src_lines, v["node"])
        if (pc + "=") in text.replace(pc + "==", "") or "return" in text or "break" in text \
                or (pc + "+=") in text or (pc + "-=") in text:
            continue
        m = _re.match(r"\s*(" + reg + r"\[[A-Za-z_]+\[" + pc + r"\]\])=", text)
        if not m:
            continue
        l1, c1, l2, c2 = loc(v["node"])
        out.append((l2, c2, make_code(v["ops"][0], m.group(1), pc)))
    return out


def instrument_everything(src, root, make_post, make_loop):
    """Post-log simple handlers in every loop and log each dispatched instruction."""
    import re as _re
    lines = src.split("\n")
    inserts = []
    for d in find_dispatchers(root):
        inserts += post_inserts(lines, d, make_post)
    for l2, c2, code in sorted(inserts, reverse=True):
        s = lines[l2]
        lines[l2] = s[:c2] + " " + code + " " + s[c2:]
    out = "\n".join(lines)
    k = [0]

    def rep(m):
        k[0] += 1
        return m.group(0) + make_loop(k[0], m.group(1), m.group(3))
    return _re.sub(r"\bwhile\s*(?:true\b|\(\s*true\s*\))\s*do\b\s*(?:local\s+)?([A-Za-z_]+)(?:,[A-Za-z_]+)*=([A-Za-z_]+)\[([A-Za-z_]+)\];", rep, out)


def closure_entries(root):
    """For each VM interpreter closure: (line, col of its first statement, proto variable name)."""
    disp_nodes = [d["node"] for d in find_dispatchers(root)]
    seen = {}
    # v15.1 makers first: their loops get no v15.0-style entry (the second
    # 15.1 layout runs them inside a pcall'd function of the VM closure, where
    # the v15.0 rule would key the entry by the mid function's parameter)
    v151 = maker_info_v151(root)
    v151_loops = {id(n) for info in v151 for n in _iter(info["vm"]) if n.get("type") in DISPATCH_LOOPS}

    def walk(n, stack):
        if isinstance(n, dict):
            if n.get("type") == "AstExprFunction":
                stack = stack + [n]
            if n.get("type") in DISPATCH_LOOPS and any(n is d for d in disp_nodes) and id(n) not in v151_loops:
                inner = next(f for f in reversed(stack) if f.get("vararg") and not f["args"])
                outer = next(f for f in reversed(stack) if len(f["args"]) >= 2)
                l1, c1, _, _ = loc(inner["body"]["body"][0])
                # keyed by the proto parameter: parameter 1 is not always the
                # proto (function(g, upvals, proto, ...)), and an upvalue list
                # can be shared or false, which would merge protos
                seen[(l1, c1)] = outer["args"][_maker_params(outer)[0]]["name"]
            for v in n.values():
                walk(v, stack)
        elif isinstance(n, list):
            for v in n:
                walk(v, stack)
    walk(root, [])
    # v15.1: the maker's first parameter is the VM object and the closure
    # comes from a middle function; the proto key is the opcode array
    for info in v151:
        l1, c1, _, _ = loc(info["vm"]["body"]["body"][0])
        seen[(l1, c1)] = info["pf_key"]
    return [(l, c, name) for (l, c), name in seen.items()]


def closure_makers(root):
    """For each VM closure template: (line, col just after the statement that
    stores the new closure in a local, that local's name, proto variable name).
    Luraph builds every closure of a proto with `S, h = n, function(...) ... end`
    inside a maker function whose second parameter is the proto."""
    disp_nodes = [d["node"] for d in find_dispatchers(root)]
    seen = {}

    def walk(n, stack, stmts):
        if isinstance(n, dict):
            t = n.get("type")
            if t == "AstExprFunction":
                stack = stack + [n]
            if t and t.startswith("AstStat"):
                stmts = stmts + [(n, len(stack))]
            if t in DISPATCH_LOOPS and any(n is d for d in disp_nodes):
                oi = max(i for i, f in enumerate(stack) if len(f["args"]) >= 2)
                if oi + 1 < len(stack):
                    clo = stack[oi + 1]
                    st = [s for s, d in stmts if d == oi + 1]
                    st = st[-1] if st else None
                    if st and st["type"] == "AstStatAssign":
                        for v, e in zip(st["vars"], st["values"]):
                            if ungroup(e) is clo and local_name(v):
                                _, _, l2, c2 = loc(st)
                                seen[(l2, c2)] = (local_name(v), stack[oi]["args"][1]["name"])
            for v in n.values():
                walk(v, stack, stmts)
        elif isinstance(n, list):
            for v in n:
                walk(v, stack, stmts)
    walk(root, [], [])
    return [(l, c, var, pv) for (l, c), (var, pv) in seen.items()]


def decl_key(local):
    """Identity of a local: its declaration location."""
    return local["location"]


def maker_info(root):
    """closure_makers() plus what the runtime capture needs: for each maker,
    {"at": (line, col), "var": closure local, "proto": proto param name,
     "maker": maker AstExprFunction, "vm": the VM closure AstExprFunction,
     "captures": [maker-level local names the VM closure uses]}.
    Only names that are not shadowed at the insertion point are returned."""
    disp_nodes = [d["node"] for d in find_dispatchers(root)]
    out = {}

    def walk(n, stack, stmts):
        if isinstance(n, dict):
            t = n.get("type")
            if t == "AstExprFunction":
                stack = stack + [n]
            if t and t.startswith("AstStat"):
                stmts = stmts + [(n, len(stack))]
            if t in DISPATCH_LOOPS and any(n is d for d in disp_nodes):
                oi = max(i for i, f in enumerate(stack) if len(f["args"]) >= 2)
                if oi + 1 < len(stack):
                    clo = stack[oi + 1]
                    st = [s for s, d in stmts if d == oi + 1]
                    st = st[-1] if st else None
                    if st and st["type"] == "AstStatAssign":
                        for v, e in zip(st["vars"], st["values"]):
                            if ungroup(e) is clo and local_name(v):
                                _, _, l2, c2 = loc(st)
                                if (l2, c2) not in out:
                                    pi, ui = _maker_params(stack[oi])
                                    out[(l2, c2)] = {"at": (l2, c2), "var": local_name(v),
                                                     "proto": stack[oi]["args"][pi]["name"],
                                                     "proto_index": pi, "upvals_index": ui,
                                                     # key the entry hooks number protos by (__PID);
                                                     # closure -> proto attribution must use the same
                                                     "pf_key": stack[oi]["args"][pi]["name"],
                                                     "maker": stack[oi], "vm": clo, "stmt": st,
                                                     "enclosing": stack[:oi]}
            for v in n.values():
                walk(v, stack, stmts)
        elif isinstance(n, list):
            for v in n:
                walk(v, stack, stmts)
    walk(root, [], [])
    for info in out.values():
        info["captures"] = _captures(info)
        info["outer"] = _outer_captures(info)
        info["captures"] += [nm for _, nm in info["outer"] if nm not in info["captures"]]
        if info["proto_index"] == 0 and info.get("enclosing"):
            # the VM object: self of the method the maker is made in
            nm = info["enclosing"][-1]["args"][0]["name"] if info["enclosing"][-1]["args"] else None
            if nm in {n for _, n in info["outer"]}:
                info["vmobj_name"] = nm
    return list(out.values()) + maker_info_v151(root)


def _outer_captures(info):
    """[(decl key, name)] of locals the maker (and VM closure) read that are
    declared in an enclosing function (a helper table passed to the whole
    VM, e.g. `function(C,K,b,Y,...)` around the maker): the symbolic run of
    the maker needs their runtime values. Only names declared once in the
    enclosing functions and never in the maker are kept (unshadowed)."""
    maker_names = set(_decls_in(info["maker"]).values())
    outer = {}
    counts = {}
    for fn in info.get("enclosing", []):
        for k, nm in _decls_in(fn).items():
            outer[k] = nm
            counts[nm] = counts.get(nm, 0) + 1
    used = {}

    def visit(n):
        if isinstance(n, dict):
            if n.get("type") == "AstExprLocal":
                k = decl_key(n["local"])
                if k in outer:
                    used[k] = outer[k]
            for v in n.values():
                visit(v)
        elif isinstance(n, list):
            for v in n:
                visit(v)
    visit(info["maker"])
    return sorted((k, nm) for k, nm in used.items()
                  if counts[nm] == 1 and nm not in maker_names)


def _maker_params(maker):
    """(proto parameter index, upvalue-list parameter index) of a closure maker.
    Layouts differ: function(e, proto, upvals) or, with repeated names,
    function(g, d, d, d, d, j) where the proto is the last one. The proto is
    the parameter indexed through itself (P[P[k]]: its fields are keyed by
    its own entries); the upvalue list is the first other parameter the body
    uses (only the last of repeated names is visible)."""
    args = maker["args"]
    visible = {}
    for i, a in enumerate(args):
        visible[a["name"]] = i
    counts = {}
    kcounts = {}    # P[<number>]: the proto of makers that index it directly
    used = set()

    def visit(n):
        if isinstance(n, dict):
            if n.get("type") == "AstExprLocal":
                used.add(n["local"]["location"])
            if n.get("type") == "AstExprIndexExpr" and n["expr"].get("type") == "AstExprLocal" \
                    and n["index"].get("type") == "AstExprIndexExpr" \
                    and n["index"]["expr"].get("type") == "AstExprLocal" \
                    and n["index"]["expr"]["local"]["location"] == n["expr"]["local"]["location"]:
                k = n["expr"]["local"]["location"]
                counts[k] = counts.get(k, 0) + 1
            if n.get("type") == "AstExprIndexExpr" and n["expr"].get("type") == "AstExprLocal" \
                    and n["index"].get("type") == "AstExprConstantNumber":
                k = n["expr"]["local"]["location"]
                kcounts[k] = kcounts.get(k, 0) + 1
            for v in n.values():
                visit(v)
        elif isinstance(n, list):
            for v in n:
                visit(v)
    visit(maker["body"])
    cands = [i for i in visible.values() if i > 0]
    pi = max(cands, key=lambda i: (counts.get(args[i]["location"], 0), i == 1)) if cands else 1
    if not counts.get(args[pi]["location"]):
        pi = 1
        # function(v, R, R, R, g, g) with `B = R[11]`: the visible R
        kc = [i for i in cands if kcounts.get(args[i]["location"])]
        if kc:
            pi = max(kc, key=lambda i: kcounts[args[i]["location"]])
        elif args and kcounts.get(args[0]["location"]) and visible.get(args[0]["name"]) == 0:
            # function(K, z, V) with `local v,a,Z=K[7],K[5],K[2]`: no VM
            # object parameter (it is an enclosing method's self), the
            # proto comes first and the upvalue list next
            pi = 0
    others = sorted(i for i in visible.values() if i not in (0, pi) and args[i]["location"] in used)
    ui = others[0] if others else pi + 1
    return pi, ui


def _decls_in(fn):
    """Declaration keys of locals declared directly in fn (params and body,
    not inside nested functions)."""
    keys = {}

    def visit(n):
        if isinstance(n, dict):
            t = n.get("type")
            if t == "AstExprFunction" and n is not fn:
                return
            if t == "AstStatLocal":
                for v in n["vars"]:
                    keys[decl_key(v)] = v["name"]
            elif t == "AstStatLocalFunction":
                keys[decl_key(n["name"])] = n["name"]["name"]
            elif t in ("AstStatFor",):
                keys[decl_key(n["var"])] = n["var"]["name"]
            elif t == "AstStatForIn":
                for v in n["vars"]:
                    keys[decl_key(v)] = v["name"]
            for v in n.values():
                visit(v)
        elif isinstance(n, list):
            for v in n:
                visit(v)
    for a in fn["args"]:
        keys[decl_key(a)] = a["name"]
    visit(fn["body"])
    return keys


def _captures(info):
    maker_decls = _decls_in(info["maker"])
    used = {}

    def visit(n):
        if isinstance(n, dict):
            if n.get("type") == "AstExprLocal":
                k = decl_key(n["local"])
                if k in maker_decls:
                    used[k] = maker_decls[k]
            for v in n.values():
                visit(v)
        elif isinstance(n, list):
            for v in n:
                visit(v)
    visit(info["vm"])
    names = {}
    for k, name in used.items():
        names.setdefault(name, []).append(k)
    # a name declared twice at maker level would be ambiguous at the insertion point
    dup = {nm for nm, ks in names.items() if len(ks) > 1}
    by_name = {}
    for k, nm in maker_decls.items():
        by_name.setdefault(nm, []).append(k)
    return sorted(nm for nm in names if nm not in dup and len(by_name[nm]) == 1)


# --------------------------------------------------------------------------
# Luraph v15.1 layout: the proto's fields are the maker's parameters and the
# closure is returned in two steps (one call per proto while loading, one per
# CLOSURE instruction):
#   [38]=function(U, c,c, s, h, m, f,f, X, A, G, N, v,v, k, O)   -- maker
#       local y,w,...=U[85],U[68],...
#       return function(H,H,H,z,z)                              -- mid (CLOSURE: mid(nil,nil,upvals))
#           local z,K,...=y,w,...
#           return function(...) <prologue> if f==49 then ... while true do local op=h[c] ...
# The opcode array of the first dispatch loop identifies the proto.

def _visible_args(fn):
    """{name: arg node} of a function's parameters (the last of repeated names)."""
    vis = {}
    for a in fn["args"]:
        vis[a["name"]] = a
    return vis


def _last_return_fn(fn):
    """The function a function body returns as its last statement (`return function ... end`)."""
    body = fn["body"]["body"]
    if not body or body[-1]["type"] != "AstStatReturn" or len(body[-1]["list"]) != 1:
        return None, None
    e = ungroup(body[-1]["list"][0])
    if e.get("type") == "AstExprLocal" and not os.environ.get("DEVIRT_NO_LOCALFN_RETURN"):
        # 15.1 (second layout): `local function J(...) ... end return J`
        k = decl_key(e["local"])
        for st in body:
            if st["type"] == "AstStatLocalFunction" and decl_key(st["name"]) == k:
                return st["func"], body[-1]
        return None, None
    return (e, body[-1]) if e.get("type") == "AstExprFunction" else (None, None)


def maker_info_v151(root):
    """maker_info() for the v15.1 layout ([] when the file does not use it)."""
    disps = find_dispatchers(root)
    disp_ids = {id(d["node"]): d for d in disps}
    out = {}

    def walk(n, stack):
        if isinstance(n, dict):
            if n.get("type") == "AstExprFunction":
                stack = stack + [n]
            if n.get("type") == "AstStatWhile" and id(n) in disp_ids and len(stack) >= 3:
                # the VM closure: a vararg function without parameters whose
                # two enclosing functions return it in chain (maker -> mid ->
                # VM). The first layout has it innermost; the second layout
                # runs the dispatch loops inside a pcall'd function of the VM
                # closure, so the candidates are tried from the inside out
                # (DEVIRT_NO_LOCALFN_RETURN=1: innermost only, old).
                for i in range(len(stack) - 1, 1, -1):
                    vm = stack[i]
                    if not (vm.get("vararg") and not vm["args"]):
                        continue
                    mid, mk = stack[i - 1], stack[i - 2]
                    r1, st1 = _last_return_fn(mid)
                    r2, st2 = _last_return_fn(mk)
                    if r1 is vm and r2 is mid:
                        if id(mk) not in out:
                            out[id(mk)] = _info_v151(mk, mid, vm, st1, st2, disp_ids[id(n)], stack[:i - 2])
                            if VMMAP_DEBUG:
                                info = out[id(mk)]
                                _dbg("15.1 maker at %d,%d (%d params) -> mid %d,%d -> VM %d,%d: %s; loop %d function(s) inside the VM; %s"
                                     % (loc(mk)[0], loc(mk)[1], len(mk["args"]),
                                        loc(mid)[0], loc(mid)[1], loc(vm)[0], loc(vm)[1],
                                        "returns by local function name" if ungroup(st2["list"][0]).get("type") == "AstExprLocal"
                                        else "returns function literals", len(stack) - 1 - i,
                                        "proto key %s, %d captures" % (info["pf_key"], len(info["captures"]))
                                        if info else "REJECTED (opcode array not a maker parameter, or a capture shadowed)"))
                        break
                    if VMMAP_DEBUG and i == len(stack) - 1:
                        _dbg("VM candidate at %d,%d: enclosing functions do not return it in chain" % tuple(loc(vm)[:2]))
                    if os.environ.get("DEVIRT_NO_LOCALFN_RETURN"):
                        break
            for v in n.values():
                walk(v, stack)
        elif isinstance(n, list):
            for v in n:
                walk(v, stack)
    walk(root, [])
    return [x for x in out.values() if x]


def _info_v151(mk, mid, vm, ret_vm, ret_mid, disp, enclosing):
    """The VM closure's environment is the maker's (per proto) plus mid's
    copies and its upvalue parameter (per closure). The capture runs once per
    proto in the maker, just before `return function(H,...)`: every
    maker-level local that mid or the VM reads, by declaration key (the
    lifter binds them as outer values and runs mid symbolically)."""
    pv = disp["arr"]            # opcode array of the first dispatch loop: one table per proto
    mk_decls = _decls_in(mk)
    mk_vis = _visible_args(mk)
    if pv not in mk_vis:
        return None
    # names visible at the end of the maker: the last declaration of each name
    visible = {}
    for a in mk["args"]:
        visible[a["name"]] = a["location"]
    for st in mk["body"]["body"]:
        if st["type"] == "AstStatLocal":
            for v in st["vars"]:
                visible[v["name"]] = v["location"]
        elif st["type"] == "AstStatLocalFunction":
            visible[st["name"]["name"]] = st["name"]["location"]
    used = {}

    def visit(n):
        if isinstance(n, dict):
            if n.get("type") == "AstExprLocal":
                k = decl_key(n["local"])
                if k in mk_decls:
                    used[k] = n["local"]["name"]
            for v in n.values():
                visit(v)
        elif isinstance(n, list):
            for v in n:
                visit(v)
    visit(mid)
    outer = []
    for k, nm in sorted(used.items(), key=lambda kv: kv[1]):
        if visible.get(nm) != k:
            return None         # shadowed at the capture point
        outer.append((k, nm))
    ups_name = mid["args"][-1]["name"] if mid["args"] else None
    vis_mid = _visible_args(mid)
    mid_used = set()
    for n in _iter(vm):
        if n.get("type") == "AstExprLocal":
            mid_used.add(decl_key(n["local"]))
    # the upvalue list: the (visible) mid parameter the VM reads
    ups_index = 2
    used_mid = []
    for nm, a in vis_mid.items():
        if a["location"] in mid_used:
            ups_index = max(i for i, x in enumerate(mid["args"]) if x["name"] == nm)
            used_mid.append((ups_index, a["location"]))
    mid_keys = False
    if len(used_mid) >= 2 and not os.environ.get("DEVIRT_NO_MID_KEYS"):
        # Round 43 (Luraph 15.2): the mid function takes the upvalue list AND per-closure keys
        # (`local function z(c,l,q,q,j) ... local B,G,_=q,c,j`). The upvalue list is the
        # parameter the VM indexes (`M[S[k]]=l[w[k]]`); the others are values.
        indexed = set()
        for n in _iter(vm):
            if n.get("type") == "AstExprIndexExpr" and ungroup(n["expr"]).get("type") == "AstExprLocal":
                indexed.add(decl_key(ungroup(n["expr"])["local"]))
        cands = [i for i, k in used_mid if k in indexed]
        if len(cands) == 1:
            ups_index = cands[0]
        mid_keys = True
    l_mid, c_mid, l_mid_end, c_mid_end = loc(ret_mid)
    l_vm, c_vm, l_vm_end, c_vm_end = loc(ret_vm)
    return {"layout": "v151", "at": (l_mid, c_mid), "var": "__PFC", "proto": pv, "pf_key": pv,
            "proto_index": None, "upvals_index": ups_index, "maker": mid, "vm": vm, "outer_maker": mk,
            "enclosing": enclosing + [mk], "stmt": ret_vm, "captures": [nm for _, nm in outer],
            "outer": outer, "vmobj_name": mk["args"][0]["name"],
            "ret_mid": (l_mid, c_mid, l_mid_end, c_mid_end), "ret_vm": (l_vm, c_vm, l_vm_end, c_vm_end),
            "mid_keys": mid_keys}


def jit151_info(root):
    """Round 41: LPH_JIT functions in the 15.1 layout: a function stored in a table
    constructor whose body is `return function(<mid params>) <locals> return function(<params>)
    <plain Lua with a state loop> end end`. One info per maker, in the form the 15.1 VM makers
    use ("maker" = the mid function, "vm" = the function itself, "outer" = the maker's visible
    parameters the inner functions read). DEVIRT_NO_JIT151=1: none."""
    if os.environ.get("DEVIRT_NO_JIT151") or os.environ.get("DEOB_NO_JIT151"):
        return []
    disp_ids = {id(d["node"]) for d in find_dispatchers(root)}
    out = []
    for n in _iter(root):
        if n.get("type") != "AstExprTable":
            continue
        for it in n["items"]:
            mk = it.get("value")
            if isinstance(mk, dict) and mk.get("type") == "AstExprFunction":
                info = _jit151_parts(mk, disp_ids)
                if info:
                    out.append(info)
    out.sort(key=lambda i: i["at"])
    return out


def _jit151_parts(mk, disp_ids):
    body = mk["body"]["body"]
    if len(body) != 1 or body[0]["type"] != "AstStatReturn" or len(body[0]["list"]) != 1:
        return None
    mid = ungroup(body[0]["list"][0])
    if mid.get("type") != "AstExprFunction" or mid.get("vararg"):
        return None
    mbody = mid["body"]["body"]
    if not mbody or mbody[-1]["type"] != "AstStatReturn" or len(mbody[-1]["list"]) != 1:
        return None
    if any(st["type"] != "AstStatLocal" for st in mbody[:-1]):
        return None
    inner = ungroup(mbody[-1]["list"][0])
    if inner.get("type") != "AstExprFunction":
        return None
    if not any(st["type"] == "AstStatWhile" for st in inner["body"]["body"])             and os.environ.get("DEVIRT_JIT_NEEDS_LOOP"):
        # (Round 45, SixSense: LPH_NO_VIRTUALIZE functions are the same maker -> mid -> body
        # chain with a plain body and no state loop; DEVIRT_JIT_NEEDS_LOOP=1 = old)
        return None
    if any(id(x) in disp_ids for x in _iter(inner)):
        return None         # a VM closure
    used = set()
    numidx = set()          # locals indexed with a number constant
    for x in _iter(mid):
        if x.get("type") == "AstExprLocal":
            used.add(decl_key(x["local"]))
        elif x.get("type") == "AstExprIndexExpr" and x["expr"].get("type") == "AstExprLocal" \
                and x["index"].get("type") == "AstExprConstantNumber":
            numidx.add(decl_key(x["expr"]["local"]))
    vis = _visible_args(mk)
    outer = sorted(((a["location"], nm) for nm, a in vis.items() if a["location"] in used), key=lambda kv: kv[1])
    vis_mid = _visible_args(mid)
    cands = sorted(i for i, a in enumerate(mid["args"])
                   if vis_mid.get(a["name"]) is a and a["location"] in numidx)
    ups_index = cands[0] if cands else 3
    l1, c1, l2, c2 = loc(body[0])
    a0 = mk["args"][0] if mk["args"] else None
    return {"layout": "v151jit", "at": (l1, c1), "var": "__PMC", "proto": None, "pf_key": "__PMK",
            "proto_index": None, "upvals_index": ups_index, "maker": mid, "vm": inner, "outer_maker": mk,
            "enclosing": [], "stmt": mbody[-1], "captures": [nm for _, nm in outer], "outer": outer,
            "vmobj_name": a0["name"] if a0 is not None and vis.get(a0["name"]) is a0 else "__novm",
            "ret_mid": (l1, c1, l2, c2)}


def _iter(n):
    stack = [n]
    while stack:
        n = stack.pop()
        if type(n) is dict:
            yield n
            stack.extend(v for v in n.values() if type(v) in (dict, list))
        elif type(n) is list:
            stack.extend(n)
