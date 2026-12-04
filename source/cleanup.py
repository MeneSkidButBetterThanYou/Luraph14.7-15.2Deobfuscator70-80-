"""
Small source-level simplifications of the lifted Luau (text pass, luau-ast
positions; after packs.py, before names.py). Each rewrite keeps behaviour:

  if a <= 0 then f = a <= 0 else f = b <= 0 end   ->  f = a <= 0 or b <= 0
  if c then x = e else x = c end                  ->  x = c and e
  (c a pure expression: no calls, so evaluating it once instead of twice
  is what the original `or` / `and` did)

  if c then a = 1; y = t else a = 2; y = t end    ->  if c then a = 1 else a = 2 end
                                                      y = t
  (an identical last statement of both branches that reads no branch local)

  local v2, v3                                    ->  local v2 = x
  v2 = x                                              local v3 = v2 + 1
  v3 = v2 + 1
  (a declaration directly followed by its assignments)

  local v2 = uiCorner; f(v2.Size)                 ->  f(uiCorner.Size)
  (a register copy: neither local is ever assigned again and no other
  local of that name is declared in v2's scope; also `local v = pcall`
  for a global the program never assigns)

  local x = e; x = x or d                         ->  local x = e or d

  local v10 = a and b                             ->  return a and b and c
  return v10 and c
  (a generated boolean temp used once, right away, in the same chain)

  local f = next; local a, b = X:GetChildren()   ->  for k, v in next, X:GetChildren() do
  for k, v in f, a, b do

  if c then a = t; x = 1 else a = t; x = 2 end   ->  a = t
                                                      if c then x = 1 else x = 2 end
  (c pure, a a local c does not read)

  local v = "Visible"; obj[v] = f                 ->  obj.Visible = f
  (a generated local holding a constant, never assigned)

  (uiScale).Scale                                 ->  uiScale.Scale

Disable with DEVIRT_NO_CLEANUP=1.
    python cleanup.py file.luau [-o out.luau]
"""
import json
import os
import re
import sys

import packs

GENERATED = re.compile(r"^(?:[a-z]\d+(?:_\d+)*|arg\d+_*|v)$")
PURE = {"AstExprLocal", "AstExprGlobal", "AstExprConstantNumber", "AstExprConstantString",
        "AstExprConstantBool", "AstExprConstantNil", "AstExprBinary", "AstExprUnary", "AstExprGroup",
        "AstExprIndexName", "AstExprIndexExpr"}
ATOMIC = {"AstExprLocal", "AstExprGlobal", "AstExprConstantNumber", "AstExprConstantString",
          "AstExprConstantBool", "AstExprConstantNil", "AstExprGroup", "AstExprIndexName",
          "AstExprIndexExpr", "AstExprCall"}


def _nodes(n):
    stack = [n]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            yield x
            for v in x.values():
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(x, list):
            stack.extend(x)


def _pure(e):
    return all(x.get("type") in PURE or x.get("type") == "AstLocal" for x in _nodes(e))


class _Text:
    def __init__(self, text):
        self.lines = text.split("\n")
        raw = [ln.encode("utf-8") for ln in self.lines]
        self.starts = [0]
        for ln in raw:
            self.starts.append(self.starts[-1] + len(ln) + 1)
        self.blob = b"\n".join(raw)

    def off(self, p):
        return self.starts[p[0]] + p[1]

    def span(self, node):
        a, b = packs._span(node["location"])
        return self.off(a), self.off(b)

    def src(self, node):
        a, b = self.span(node)
        return self.blob[a:b]

    def indent(self, node):
        a, _ = self.span(node)
        ls = self.blob.rfind(b"\n", 0, a) + 1
        pre = self.blob[ls:a]
        return pre if pre.strip() == b"" else None

    def line_span(self, node):
        """(a, b) covering the statement's whole line(s) if it is alone on
        them, else just the statement."""
        a, b = self.span(node)
        ls = self.blob.rfind(b"\n", 0, a) + 1
        le = self.blob.find(b"\n", b)
        if self.blob[ls:a].strip() == b"" and (le == -1 or self.blob[b:le].strip() in (b"", b";")):
            return ls, (le + 1 if le != -1 else len(self.blob))
        return a, b


def _locals_in(e):
    return {x["local"]["location"] for x in _nodes(e) if x.get("type") == "AstExprLocal"}


def _single_assign(st):
    """`x = e` with x a local -> (target node, value node), else None."""
    if st.get("type") != "AstStatAssign" or len(st["vars"]) != 1 or len(st["values"]) != 1:
        return None
    if st["vars"][0].get("type") != "AstExprLocal":
        return None
    return st["vars"][0], st["values"][0]


def _bin_op(e):
    return e.get("op") if e.get("type") == "AstExprBinary" else None


def _wrap_for(e, op, txt):
    """e's text as an operand of `op` (Or / And)."""
    if op == "And" and _bin_op(e) == "Or":
        return b"(" + txt + b")"
    return txt


def _analyse(root):
    info = {"assigned": set(), "gassigned": set(), "refs": {}, "decl_names": [], "parent": {}, "blocks": []}
    stack = [(root, None)]
    while stack:
        n, par = stack.pop()
        if isinstance(n, list):
            for x in n:
                stack.append((x, par))
            continue
        if not isinstance(n, dict):
            continue
        t = n.get("type")
        info["parent"][id(n)] = par
        if t == "AstStatAssign":
            for v in n["vars"]:
                if v.get("type") == "AstExprLocal":
                    info["assigned"].add(v["local"]["location"])
                elif v.get("type") == "AstExprGlobal":
                    info["gassigned"].add(v["global"])
        elif t == "AstStatCompoundAssign":
            if n["var"].get("type") == "AstExprLocal":
                info["assigned"].add(n["var"]["local"]["location"])
        elif t == "AstExprLocal":
            info["refs"].setdefault(n["local"]["location"], []).append(n)
        elif t == "AstStatBlock":
            info["blocks"].append(n)
        if t in ("AstStatLocal", "AstStatForIn"):
            for v in n["vars"]:
                info["decl_names"].append((v["name"], v["location"]))
        elif t == "AstStatFor":
            info["decl_names"].append((n["var"]["name"], n["var"]["location"]))
        elif t == "AstStatLocalFunction":
            info["decl_names"].append((n["name"]["name"], n["name"]["location"]))
        elif t == "AstExprFunction":
            for v in n.get("args") or []:
                info["decl_names"].append((v["name"], v["location"]))
            if n.get("self"):
                info["decl_names"].append(("self", n["self"]["location"]))
        for k, v in n.items():
            if k != "local" and isinstance(v, (dict, list)):
                stack.append((v, n))
    return info


def _pos(loc):
    return packs._span(loc)[0]


def _cands(root, T, info):
    """[[(a, b, replacement bytes), ...] per rewrite]"""
    groups = []
    refs, assigned = info["refs"], info["assigned"]

    # (uiScale).Scale
    for n in _nodes(root):
        if n.get("type") == "AstExprGroup" and n["expr"].get("type") in ("AstExprLocal", "AstExprGlobal"):
            a, b = T.span(n)
            groups.append([(a, b, T.src(n["expr"]))])

    for blk in info["blocks"]:
        body = blk.get("body") or []
        for i, st in enumerate(body):
            t = st.get("type")
            if t == "AstStatIf":
                g = _collapse_if(st, body[i - 1] if i else None, T)
                if g is None:
                    g = _hoist_tail(st, T)
                if g is None:
                    g = _hoist_head(st, T)
                if g:
                    groups.append(g)
            elif t == "AstStatForIn":
                g = _forin_call(st, body[:i], T, info)
                if g:
                    groups.append(g)
            elif t == "AstStatLocal" and not st.get("values") and i + 1 < len(body):
                g = _merge_decl(st, body[i + 1:], T)
                if g:
                    groups.append(g)
            elif t == "AstStatLocal" and len(st["vars"]) == 1 and len(st.get("values") or ()) == 1:
                g = _table_fill(st, body[i + 1:], T, info) if FILL_TABLES else None
                if g is None and FILL_TABLES and i:
                    g = _fold_items(body, i, T, info)
                if g is None:
                    g = _copy(st, T, info)
                if g is None:
                    g = _const_local(st, T, info)
                if g is None and i + 1 < len(body):
                    g = _fold_reassign(st, body[i + 1], T, info)
                if g is None and i + 1 < len(body):
                    g = _inline_bool(st, body[i + 1], T, info)
                if g is None and i + 1 < len(body) and FILL_TABLES:
                    g = _inline_table(st, body[i + 1], T, info)
                if g:
                    groups.append(g)
    return groups


def _collapse_if(st, prev, T):
    th, el = st.get("thenbody"), st.get("elsebody")
    if not el or el.get("type") != "AstStatBlock" or len(th["body"]) != 1 or len(el["body"]) != 1:
        return None
    x, y = _single_assign(th["body"][0]), _single_assign(el["body"][0])
    if not x or not y or x[0]["local"]["location"] != y[0]["local"]["location"]:
        return None
    c = st["condition"]
    if not _pure(c):
        return None
    ct = T.src(c)
    if T.src(x[1]) == ct:
        e = y[1]
        txt = ct + b" or " + T.src(e)
    elif T.src(y[1]) == ct:
        e = x[1]
        txt = _wrap_for(c, "And", ct) + b" and " + _wrap_for(e, "And", T.src(e))
    else:
        return None
    var = x[0]
    a, b = T.span(st)
    if (prev is not None and prev.get("type") == "AstStatLocal" and not prev.get("values")
            and len(prev["vars"]) == 1 and prev["vars"][0]["location"] == var["local"]["location"]
            and var["local"]["location"] not in _locals_in(c) | _locals_in(e)
            and T.indent(prev) is not None):
        # `local f` right before: `local f = c or e`
        pa, _ = T.span(prev)
        return [(pa, b, b"local " + T.src(var) + b" = " + txt)]
    return [(a, b, T.src(var) + b" = " + txt)]


_HOISTABLE = ("AstStatAssign", "AstStatCompoundAssign")


def _hoist_tail(st, T):
    th, el = st.get("thenbody"), st.get("elsebody")
    if not el or el.get("type") != "AstStatBlock" or not th["body"] or not el["body"]:
        return None
    ind = T.indent(st)
    if ind is None:
        return None
    a0, a1 = T.span(st)
    tail = []
    i, j = len(th["body"]) - 1, len(el["body"]) - 1
    while i >= 0 and j >= 0:
        p, q = th["body"][i], el["body"][j]
        if p.get("type") not in _HOISTABLE or T.src(p) != T.src(q) or b"\n" in T.src(p):
            break
        # reads / writes only locals declared outside the if
        if any(a0 <= T.off(_pos(loc)) < a1 for loc in _locals_in(p) | _locals_in(q)):
            break
        if any(x.get("type") == "AstExprFunction" for x in _nodes(p)):
            break
        tail.append((p, q))
        i, j = i - 1, j - 1
    if not tail:
        return None
    tail.reverse()
    then_empty, else_empty = i < 0, j < 0
    c = st["condition"]
    if then_empty and else_empty and not _pure(c):
        return None
    edits = []
    for p, q in tail:
        if not then_empty:
            edits.append(T.line_span(p))
        if not else_empty:
            edits.append(T.line_span(q))
    edits = [(a, b, b"") for a, b in edits]
    moved = b"".join(b"\n" + ind + T.src(p) for p, _ in tail)
    if then_empty and else_empty:
        a, b = T.line_span(st)
        return [(a, b, b"".join(ind + T.src(p) + b"\n" for p, _ in tail))]
    eb0, eb1 = T.span(el)
    if else_empty:
        # drop `else` (and the blank space before it)
        k = T.blob.rfind(b"else", a0, eb0)
        if k < 0:
            return None
        ws = k
        while ws > a0 and T.blob[ws - 1:ws] in (b" ", b"\t", b"\n"):
            ws -= 1
        edits = [e for e in edits if not (eb0 <= e[0] < eb1)]
        # Round 36: the then-branch's moved lines are removed up to the start of the `else`
        # line; a span starting at the newline before `else` overlapped that removal by one
        # character, and one overlap made _apply drop the whole round (samplesecond: 183
        # such ifs, so the program got no cleanup at all). Start where the removal ends.
        prev_end = max([e[1] for e in edits if e[1] <= eb0] or [ws])
        if prev_end > ws:
            edits.append((prev_end, eb1, ind))
        else:
            edits.append((ws, eb1, b"\n" + ind))
    elif then_empty:
        k = T.blob.rfind(b"else", a0, eb0)
        if k < 0:
            return None
        ct = T.src(c)
        neg = b"not " + ct if c.get("type") in ATOMIC else b"not (" + ct + b")"
        edits = [e for e in edits if not (a0 <= e[0] < k)]
        edits.append((a0, k + 4, b"if " + neg + b" then"))
    edits.append((a1, a1, moved))
    return edits


def _hoist_head(st, T):
    """`if c then a = t; x = 1 else a = t; x = 2 end` -> `a = t` before the if
    (c pure; the statement only writes locals c does not read, from pure values)."""
    th, el = st.get("thenbody"), st.get("elsebody")
    if not el or el.get("type") != "AstStatBlock" or len(th["body"]) < 2 or len(el["body"]) < 2:
        return None
    c = st["condition"]
    if not _pure(c):
        return None
    ind = T.indent(st)
    if ind is None:
        return None
    a0, a1 = T.span(st)
    cl = _locals_in(c)
    head = []
    i = 0
    while i < len(th["body"]) - 1 and i < len(el["body"]) - 1:
        p, q = th["body"][i], el["body"][i]
        if p.get("type") != "AstStatAssign" or T.src(p) != T.src(q) or b"\n" in T.src(p):
            break
        if not all(v.get("type") == "AstExprLocal" for v in p["vars"]):
            break
        if not all(_pure(v) for v in p["values"]):
            break
        if {v["local"]["location"] for v in p["vars"]} & cl:
            break
        if any(a0 <= T.off(_pos(loc)) < a1 for loc in _locals_in(p)):
            break
        head.append((p, q))
        i += 1
    if not head:
        return None
    edits = []
    for p, q in head:
        edits.append(T.line_span(p) + (b"",))
        edits.append(T.line_span(q) + (b"",))
    edits.append((a0, a0, b"".join(T.src(p) + b"\n" + ind for p, _ in head)))
    return edits


_IDENT = re.compile(rb"^[A-Za-z_][A-Za-z0-9_]*$")
_KEYWORDS = {b"and", b"break", b"do", b"else", b"elseif", b"end", b"false", b"for", b"function", b"if",
             b"in", b"local", b"nil", b"not", b"or", b"repeat", b"return", b"then", b"true", b"until",
             b"while", b"continue"}


def _const_local(st, T, info):
    """`local v = "Visible"` (a generated name, never assigned) -> the constant
    at every use; `t[v]` -> `t.Visible`."""
    v, e = st["vars"][0], st["values"][0]
    if v.get("luauType") or not GENERATED.match(v["name"]) or v["location"] in info["assigned"]:
        return None
    t = e.get("type")
    if t not in ("AstExprConstantString", "AstExprConstantNumber", "AstExprConstantBool"):
        return None
    txt = T.src(e)
    if len(txt) > 42:
        return None
    rs = info["refs"].get(v["location"], [])
    edits = [T.line_span(st) + (b"",)]
    for r in rs:
        par = info["parent"].get(id(r))
        if (t == "AstExprConstantString" and par is not None and par.get("type") == "AstExprIndexExpr"
                and par.get("index") is r):
            name = txt[1:-1]
            if _IDENT.match(name) and name not in _KEYWORDS and txt[:1] in (b'"', b"'") and b"\\" not in name:
                pa, pb = T.span(par)
                ea, eb = T.span(par["expr"])
                edits.append((eb, pb, b"." + name))
                continue
        ra, rb = T.span(r)
        edits.append((ra, rb, txt))
    return edits


def _merge_decl(st, rest, T):
    vars_ = st["vars"]
    if any(v.get("luauType") for v in vars_) or T.indent(st) is None:
        return None
    pos = {v["location"]: k for k, v in enumerate(vars_)}
    seq = []
    keep = []           # `local y = e` in between that does not touch these locals
    for nx in rest:
        sa = _single_assign(nx)
        if not sa and nx.get("type") == "AstStatLocal" and nx.get("values") and T.indent(nx) is not None \
                and not (_locals_in(nx) & set(pos)) \
                and not ({x["name"] for x in nx["vars"]} & {x["name"] for x in vars_}) \
                and b"\n" not in T.src(nx):
            keep.append(nx)
            seq.append((None, None, nx))
            continue
        if not sa or T.indent(nx) is None:
            break
        loc = sa[0]["local"]["location"]
        if loc not in pos or loc in [s[0] for s in seq]:
            break
        if any(x.get("type") == "AstExprFunction" for x in _nodes(sa[1])):
            break
        seq.append((loc, sa[1], nx))
    while seq and seq[-1][0] is None:
        seq.pop()       # (end on an assignment)
    if not seq:
        return None
    # a value may not read a local of this declaration that is assigned
    # later in the sequence (or by itself): it would resolve to an outer one
    ok = []
    for k, (loc, val, nx) in enumerate(seq):
        if loc is not None:
            later = {s[0] for s in seq[k:] if s[0] is not None}
            if _locals_in(val) & later:
                break
        ok.append((loc, val, nx))
    while ok and ok[-1][0] is None:
        ok.pop()
    if not ok:
        return None
    ind = T.indent(st)
    taken = {loc for loc, _, _ in ok if loc is not None}
    left = [v for v in vars_ if v["location"] not in taken]
    out = []
    if left:
        out.append(b"local " + b", ".join(v["name"].encode() for v in left))
    for loc, val, nx in ok:
        if loc is None:
            out.append(T.src(nx))
            continue
        out.append(b"local " + vars_[pos[loc]]["name"].encode() + b" = " + T.src(val))
    a, _ = T.span(st)
    _, b = T.span(ok[-1][2])
    return [(a, b, (b"\n" + ind).join(out))]


def _copy(st, T, info):
    v, e = st["vars"][0], st["values"][0]
    if v.get("luauType") or not GENERATED.match(v["name"]):
        return None
    if e.get("type") == "AstExprGlobal":
        # `local v = pcall` (a register load of a global the program never
        # assigns): the global itself
        if e["global"] in info["gassigned"] or e["global"] in ("_ENV", "getfenv", "setfenv"):
            return None
        src = {"name": e["global"], "location": None}
    elif e.get("type") == "AstExprLocal":
        src = e["local"]
    else:
        return None
    if v["location"] in info["assigned"] or src["location"] in info["assigned"]:
        return None
    rs = info["refs"].get(v["location"], [])
    a, b = T.line_span(st)
    s0, _ = T.span(st)
    last = max([T.span(r)[1] for r in rs] or [s0])
    for name, loc in info["decl_names"]:
        if name == src["name"] and loc != src["location"] and s0 <= T.off(_pos(loc)) <= last:
            return None     # shadowed somewhere in v's scope
    edits = [(a, b, b"")]
    for r in rs:
        ra, rb = T.span(r)
        edits.append((ra, rb, src["name"].encode()))
    return edits


def _quiet(st):
    """A declaration that cannot affect (or see) a call moved past it."""
    def fixed(v):       # constants, globals, `math.huge`
        t = v.get("type")
        if t == "AstExprIndexName":
            return v["expr"].get("type") == "AstExprGlobal"
        return t in ("AstExprGlobal", "AstExprConstantNumber", "AstExprConstantString",
                     "AstExprConstantBool", "AstExprConstantNil")
    return st.get("type") == "AstStatLocal" and all(fixed(v) for v in st.get("values") or ())


def _forin_call(st, before, T, info):
    """`local f = next; local a, b = X:GetChildren(); ...; for k, v in f, a, b do`
    (Luraph's `for k, v in next, X:GetChildren()` register prep)
    -> `for k, v in next, X:GetChildren() do`."""
    vals = st.get("values") or []
    if len(vals) != 3 or not all(v.get("type") == "AstExprLocal" for v in vals[1:]):
        return None
    la, lb = vals[1]["local"]["location"], vals[2]["local"]["location"]
    refs, assigned = info["refs"], info["assigned"]
    if any(len(refs.get(x, ())) != 1 or x in assigned for x in (la, lb)):
        return None
    edits = []
    decl = None
    for k in range(len(before) - 1, -1, -1):
        b = before[k]
        if (b.get("type") == "AstStatLocal" and [v["location"] for v in b["vars"]] == [la, lb]
                and len(b.get("values") or ()) == 1 and b["values"][0].get("type") == "AstExprCall"):
            decl = b
            break
        if not _quiet(b):
            return None
    if decl is None:
        return None
    ftext = T.src(vals[0])
    f = vals[0]
    if f.get("type") == "AstExprLocal":
        fl = f["local"]["location"]
        alias = None
        for b in before:
            if (b.get("type") == "AstStatLocal" and len(b["vars"]) == 1 and b["vars"][0]["location"] == fl
                    and len(b.get("values") or ()) == 1 and b["values"][0].get("type") == "AstExprGlobal"):
                alias = b
        if alias is not None and len(refs.get(fl, ())) == 1 and fl not in assigned:
            g = alias["values"][0]["global"]
            a0, _ = T.span(alias)
            _, s1 = T.span(st)
            if not any(name == g and a0 <= T.off(_pos(loc)) <= s1 for name, loc in info["decl_names"]):
                ftext = g.encode()
                edits.append(T.line_span(alias))
    edits.append(T.line_span(decl))
    edits = [(a, b, b"") for a, b in edits]
    va, _ = T.span(vals[0])
    _, vb = T.span(vals[2])
    edits.append((va, vb, ftext + b", " + T.src(decl["values"][0])))
    return edits


FILL_TABLES = not os.environ.get("DEVIRT_NO_TABLE_FILL")
_IDENT = re.compile(rb"^[A-Za-z_]\w*$")
_KEYWORDS = {b"and", b"break", b"do", b"else", b"elseif", b"end", b"false", b"for", b"function", b"if",
             b"in", b"local", b"nil", b"not", b"or", b"repeat", b"return", b"then", b"true", b"until",
             b"while", b"continue"}


def _table_fill(st, rest, T, info):
    """`local t = {}` ... `t.A = x; t.B = y` -> `local t = { A = x, B = y }`
    where the field stores follow each other and the statements between
    don't touch t (creating an empty table has no effects: it moves down)."""
    v, e = st["vars"][0], st["values"][0]
    if e.get("type") != "AstExprTable" or e.get("items") or v.get("luauType"):
        return None
    loc = v["location"]
    if loc in info["assigned"] or T.indent(st) is None:
        return None
    j = 0
    while j < len(rest) and loc not in _locals_in(rest[j]):
        j += 1
    fills = []
    keys = set()
    while j < len(rest):
        x = rest[j]
        if x.get("type") != "AstStatAssign" or len(x["vars"]) != 1 or len(x["values"]) != 1:
            break
        tg, val = x["vars"][0], x["values"][0]
        if tg.get("type") not in ("AstExprIndexName", "AstExprIndexExpr"):
            break
        obj = tg["expr"]
        if obj.get("type") != "AstExprLocal" or obj["local"]["location"] != loc:
            break
        if loc in _locals_in(val) or T.indent(x) is None:
            break
        if tg["type"] == "AstExprIndexName":
            k = tg["index"].encode("utf-8")
            if not _IDENT.match(k) or k in _KEYWORDS:
                break
            key = k
        else:
            ix = tg["index"]
            if loc in _locals_in(ix) or ix.get("type") not in ("AstExprConstantString", "AstExprConstantNumber"):
                break
            sv = ix.get("value")
            if isinstance(sv, str) and _IDENT.match(sv.encode("utf-8")) and sv.encode("utf-8") not in _KEYWORDS:
                key = sv.encode("utf-8")
            else:
                key = b"[" + T.src(ix) + b"]"
        if key in keys:
            break
        keys.add(key)
        fills.append((key, val, x))
        j += 1
    if not fills:
        return None
    ind = T.indent(fills[0][2])
    if ind != T.indent(st):
        return None
    # [1] = a, [2] = b ... in order: a list ({ a, b })
    npos = 0
    while npos < len(fills) and fills[npos][0] == b"[%d]" % (npos + 1):
        npos += 1
    if npos != len(fills) and any(re.match(rb"^\[\d+\]$", k) for k, _, _ in fills[npos:]):
        npos = 0
    parts = [(T.src(val) if i < npos else k + b" = " + T.src(val)) for i, (k, val, _) in enumerate(fills)]
    last = fills[-1][2]
    if npos == len(fills) and j < len(rest):
        # `do local values = table.pack(f()); table.move(values, 1, values.n, n + 1, t) end`
        # (a multret last item): `{ a, b, f() }`
        tail = _setlist_tail(rest[j], loc, npos + 1, T)
        if tail is not None:
            parts.append(tail)
            last = rest[j]
    name = v["name"].encode("utf-8")
    one = b"local " + name + b" = { " + b", ".join(parts) + b" }"
    if len(one) + len(ind) <= 100 and not any(b"\n" in p_ for p_ in parts):
        txt = one
    else:
        txt = b"local " + name + b" = {\n" + b"".join(ind + b"\t" + p_.replace(b"\n", b"\n\t") + b",\n"
                                                    for p_ in parts) + ind + b"}"
    a0, b0 = T.line_span(st)
    fa, _ = T.span(fills[0][2])
    _, fb = T.span(last)
    return [(a0, b0, b""), (fa, fb, txt)]


def _setlist_tail(blk, loc, start, T):
    """The call of a `do local p = table.pack(CALL); table.move(p, 1, p.n, start, t) end`
    block (t = the local at `loc`), else None."""
    if blk.get("type") != "AstStatBlock" or len(blk.get("body") or ()) != 2:
        return None
    pk, mv = blk["body"]
    if pk.get("type") != "AstStatLocal" or len(pk["vars"]) != 1 or len(pk.get("values") or ()) != 1:
        return None
    pv = pk["values"][0]
    if pv.get("type") != "AstExprCall" or T.src(pv["func"]) != b"table.pack" or len(pv["args"]) != 1 \
            or pv["args"][0].get("type") not in ("AstExprCall", "AstExprVarargs"):
        return None
    if loc in _locals_in(pv):
        return None
    p = pk["vars"][0]["name"].encode("utf-8")
    if mv.get("type") != "AstStatExpr" or mv["expr"].get("type") != "AstExprCall":
        return None
    c = mv["expr"]
    if T.src(c["func"]) != b"table.move" or len(c["args"]) != 5:
        return None
    a = [T.src(x) for x in c["args"]]
    t = c["args"][4]
    if a[0] != p or a[1] != b"1" or a[2] != p + b".n" or a[3] != b"%d" % start \
            or t.get("type") != "AstExprLocal" or t["local"]["location"] != loc:
        return None
    return T.src(pv["args"][0])


def _fold_items(body, i, T, info):
    """`local a = f(); local b = g(); local t = { a, b, ... }` -> `local t = { f(), g(), ... }`
    (a and b used once each, the constructor's first items, same order)."""
    st = body[i]
    e = st["values"][0]
    if e.get("type") != "AstExprTable":
        return None
    items = e.get("items") or []
    k = 0
    while k < len(items) and items[k].get("kind") == "item" and items[k]["value"].get("type") == "AstExprLocal":
        k += 1
    n = 0
    while n < k and i - 1 - n >= 0:
        d = body[i - 1 - n]
        if d.get("type") != "AstStatLocal" or len(d["vars"]) != 1 or len(d.get("values") or ()) != 1:
            break
        dv = d["vars"][0]
        it = items[k - 1 - n]["value"]
        if it["local"]["location"] != dv["location"] or not GENERATED.match(dv["name"]) \
                or dv.get("luauType") or dv["location"] in info["assigned"] \
                or len(info["refs"].get(dv["location"], [])) != 1 or T.indent(d) is None:
            break
        if d["values"][0].get("type") == "AstExprVarargs" or (
                d["values"][0].get("type") == "AstExprCall" and k - 1 - n == len(items) - 1):
            break       # (a call as the last item would keep all of its values)
        n += 1
    if n == 0 or n != k:
        return None
    edits = []
    for m in range(n):
        d = body[i - 1 - m]
        a, b = T.line_span(d)
        edits.append((a, b, b""))
        it = items[k - 1 - m]["value"]
        ra, rb = T.span(it)
        v = d["values"][0]
        src = T.src(v)
        if v.get("type") == "AstExprCall" or v.get("type") == "AstExprVarargs":
            pass
        edits.append((ra, rb, src))
    return edits


_CONSTS = ("AstExprConstantNumber", "AstExprConstantString", "AstExprConstantBool", "AstExprConstantNil")


def _only_fixed_before(nxt, ra, T, info):
    """Is everything of `nxt` that is evaluated before offset `ra` a local
    that is never reassigned or a constant (so calls moved to `ra` can't
    change what it reads)?"""
    targets = {id(v) for v in nxt.get("vars") or ()} if nxt.get("type") == "AstStatAssign" else set()
    for x in _nodes(nxt):
        t = x.get("type")
        if t is None or not t.startswith("AstExpr") or "location" not in x or id(x) in targets:
            continue
        if T.span(x)[1] > ra:
            continue
        if t == "AstExprLocal":
            if x["local"]["location"] in info["assigned"]:
                return False
        elif t not in _CONSTS:
            return False
    return True


def _inline_table(st, nxt, T, info):
    """`local v = { A = x }` + `f(a, v, b)` (v's only use, a call argument)
    -> `f(a, { A = x }, b)`: pure field values, no call before the use."""
    v, e = st["vars"][0], st["values"][0]
    if e.get("type") != "AstExprTable" or not GENERATED.match(v["name"]) or v.get("luauType") \
            or v["location"] in info["assigned"]:
        return None
    impure = any(it.get(k) is not None and not _pure(it[k]) for it in e.get("items") or [] for k in ("key", "value"))
    rs = info["refs"].get(v["location"], [])
    if len(rs) != 1:
        return None
    r = rs[0]
    ra, rb = T.span(r)
    na, nb = T.span(nxt)
    if not (na <= ra < nb):
        return None
    par = info["parent"].get(id(r))
    if par is not None and par is nxt and nxt.get("type") == "AstStatAssign" and len(nxt["vars"]) == 1 \
            and len(nxt["values"]) == 1 and nxt["values"][0] is r and _pure(nxt["vars"][0]):
        # `o.k = v` -> `o.k = { ... }` (calls in the constructor: o a local never reassigned)
        tg = nxt["vars"][0]
        if impure and not (tg.get("type") == "AstExprIndexName" and tg["expr"].get("type") == "AstExprLocal"
                           and tg["expr"]["local"]["location"] not in info["assigned"]):
            return None
    elif impure and not _only_fixed_before(nxt, ra, T, info):
        return None
    elif par is None or par.get("type") != "AstExprCall" or not any(x is r for x in par.get("args") or ()):
        return None
    for x in _nodes(nxt):
        t = x.get("type")
        if t in ("AstExprFunction", "AstStatWhile", "AstStatRepeat", "AstStatFor", "AstStatForIn") \
                and T.span(x)[0] <= ra < T.span(x)[1]:
            return None
        if t == "AstExprCall" and x is not par and T.span(x)[1] <= ra:
            return None
    if T.indent(st) is None:
        return None
    a, b = T.line_span(st)
    src = T.src(e)
    ind = T.indent(st)
    if ind:
        # (the constructor's own lines keep their place relative to the call)
        src = src.replace(b"\n" + ind, b"\n" + (T.indent(nxt) or ind))
    return [(a, b, b""), (ra, rb, src)]


def _fold_reassign(st, nxt, T, info):
    """`local x = e` + `x = x or d` -> `local x = e or d` (and `and`)."""
    v, e = st["vars"][0], st["values"][0]
    sa = _single_assign(nxt)
    if not sa or sa[0]["local"]["location"] != v["location"] or v.get("luauType"):
        return None
    val = sa[1]
    op = _bin_op(val)
    if op not in ("And", "Or"):
        return None
    left = val["left"]
    if left.get("type") != "AstExprLocal" or left["local"]["location"] != v["location"]:
        return None
    if v["location"] in _locals_in(val["right"]):
        return None
    if any(x.get("type") == "AstExprFunction" for x in _nodes(val["right"])):
        return None
    ind = T.indent(nxt)
    if ind is None:
        return None
    a, _ = T.span(st)
    _, b = T.span(nxt)
    rt = T.src(val["right"])
    if op == "And" and _bin_op(val["right"]) == "Or":
        rt = b"(" + rt + b")"
    word = b" or " if op == "Or" else b" and "
    return [(a, b, b"local " + v["name"].encode() + b" = " + _wrap_for(e, op, T.src(e)) + word + rt)]


def _inline_bool(st, nxt, T, info):
    v, e = st["vars"][0], st["values"][0]
    if not GENERATED.match(v["name"]) or v.get("luauType") or v["location"] in info["assigned"]:
        return None
    op = _bin_op(e)
    if op not in ("And", "Or") or not _pure(e):
        return None
    rs = info["refs"].get(v["location"], [])
    if len(rs) != 1:
        return None
    r = rs[0]
    ra, rb = T.span(r)
    na, nb = T.span(nxt)
    if not (na <= ra < nb):
        return None
    par = info["parent"].get(id(r))
    if not (par is not None and _bin_op(par) == op and par.get("left") is r):
        return None
    for x in _nodes(nxt):
        t = x.get("type")
        if t == "AstExprFunction" and T.span(x)[0] <= ra < T.span(x)[1]:
            return None
        if t == "AstExprCall" and T.span(x)[1] <= ra:
            return None
    a, b = T.line_span(st)
    return [(a, b, b""), (ra, rb, T.src(e))]


SKIPPED = [0]       # rewrites left out of the last _apply because their own edits overlap


def _apply(T, groups):
    edits, used = [], []
    SKIPPED[0] = 0
    for g in groups:
        g = sorted(((a, b, r) for a, b, r in g), key=lambda x: (x[0], x[1]))
        if any(g[i][0] < g[i - 1][1] for i in range(1, len(g))):
            # Round 36: a rule whose own edits overlap. Leave out that one rewrite; it used
            # to make the whole round (every rewrite of the program) come back as None.
            SKIPPED[0] += 1
            continue
        lo = min(a for a, _, _ in g)
        hi = max(b for _, b, _ in g)
        if any(not (hi < ulo or lo > uhi) for ulo, uhi in used):
            continue        # touches another rewrite: next round
        used.append((lo, hi))
        edits.extend(g)
    edits.sort(key=lambda x: (x[0], x[1]))
    out, pos = [], 0
    for a, b, rep in edits:
        if a < pos:
            return None
        out.append(T.blob[pos:a])
        out.append(rep)
        pos = b
    out.append(T.blob[pos:])
    return b"".join(out).decode("utf-8"), len(used)


_PREPEND = re.compile(
    r"^([ \t]*)local (\w+) = table\.pack\(\.\.\.\)\n"
    r"\1\2\.n = 2 \+ \2\.n - 1\n"
    r"\1table\.move\(\2, 1, \2\.n, 2, \2\)\n"
    r"\1\2\[1\] = ([A-Za-z_]\w*|\d+|\"[^\"\n]*\")\n"
    r"(\1[^\n]*?)table\.unpack\(\2, 1, \2\.n\)([^\n]*)$", re.M)


def _prepend_args(text):
    """`local v = table.pack(...); v.n = 2 + v.n - 1; table.move(v, 1, v.n, 2, v);
    v[1] = x; f(table.unpack(v, 1, v.n))` -> `f(x, ...)` (Luraph's way of
    calling with one more argument before a vararg)."""
    out, pos, n = [], 0, 0
    for m in _PREPEND.finditer(text):
        ind, v, x, head, tail = m.groups()
        rest = text[m.end():]
        later = []
        for ln in rest.split("\n"):
            if ln.strip() and not ln.startswith(ind) or (ln.startswith(ind) and ln[len(ind):len(ind) + 1] not in ("\t", " ")
                                                       and re.match(r"(end|else|elseif|until)\b", ln[len(ind):])):
                break
            later.append(ln)
        if re.search(r"\b%s\b" % re.escape(v), head + tail + "\n".join(later)) or m.start() < pos:
            continue
        out.append(text[pos:m.start()])
        out.append("%s%s%s, ...%s" % (ind, head[len(ind):] if head.startswith(ind) else head, x, tail))
        pos = m.end()
        n += 1
    out.append(text[pos:])
    return "".join(out), n


def _parses(text):
    """Does `text` parse? (luau-ast's exit status only: no AST is read back)"""
    try:
        packs._ast(text, check_only=True)
        return True
    except SyntaxError:
        return False


def _apply_checked(T, groups, depth=0):
    """_apply, and a result that parses. When the result of all groups does not parse, the
    groups are halved until the rewrite that breaks the text is alone and left out (Round 36:
    one bad rewrite used to cost the program every rewrite of the round).
    -> (text, rewrites applied, rewrites left out) or None"""
    got = _apply(T, groups)
    if got is None:
        return None
    new, n = got
    skipped = SKIPPED[0]
    if _parses(new):
        return new, n, skipped
    if len(groups) <= 1 or depth > 20:
        return None
    mid = len(groups) // 2
    good = []
    for half in (groups[:mid], groups[mid:]):
        sub = _good_groups(T, half, depth + 1)
        good.extend(sub)
    if not good:
        return None
    got = _apply(T, good)
    if got is None:
        return None
    new, n = got
    if not _parses(new):
        return None         # (two rewrites that only break the text together: keep the old text)
    return new, n, len(groups) - len(good)


def _good_groups(T, groups, depth):
    """The groups of `groups` that can be applied together with a result that parses."""
    if not groups:
        return []
    got = _apply(T, groups)
    if got is not None and _parses(got[0]):
        return list(groups)
    if len(groups) == 1 or depth > 20:
        return []
    mid = len(groups) // 2
    return _good_groups(T, groups[:mid], depth + 1) + _good_groups(T, groups[mid:], depth + 1)


def rewrite(text, rounds=8):
    total = left_out = 0
    if not os.environ.get("DEVIRT_NO_PREPEND_ARGS"):
        text, total = _prepend_args(text)
    for _ in range(rounds):
        root = packs._ast(text)
        T = _Text(text)
        info = _analyse(root)
        groups = _cands(root, T, info)
        if not groups:
            break
        got = _apply_checked(T, groups)
        if got is None:
            print("[!] cleanup pass: a round of %d rewrites gave no valid text; stopped there" % len(groups),
                  file=sys.stderr)
            break
        new, n, out = got
        left_out += out
        if n == 0:
            break
        text = new
        total += n
    if left_out and os.environ.get("DEVIRT_DEBUG"):
        print("[cleanup] %d rewrites left out (overlapping or invalid)" % left_out, file=sys.stderr)
    if not os.environ.get("DEVIRT_NO_OPAQUE"):
        # Round 43: junk branches behind tests of Luraph's integrity counters (opaque.py)
        import opaque
        try:
            text, n_op = opaque.rewrite(text)
            if n_op:
                print("[*]   %d junk branches behind key tests removed" % n_op, file=sys.stderr)
        except Exception as ex:  # noqa: BLE001 - keep the text as it is
            print("[!] opaque key branch pass failed: %s" % ex, file=sys.stderr)
    if not os.environ.get("DEVIRT_NO_DEADNUM"):
        # Round 36: what is left of Luraph's key arithmetic (deadnum.py)
        import deadnum
        try:
            text, _ = deadnum.rewrite(text)
        except Exception as ex:  # noqa: BLE001 - keep the text as it is
            print("[!] dead key arithmetic pass failed: %s" % ex, file=sys.stderr)
    if not os.environ.get("DEVIRT_NO_SAMEBODY"):
        # Round 49: compound conditions written out again (samebody.py)
        import samebody
        try:
            text, n_sb = samebody.rewrite(text)
            if n_sb:
                print("[*]   %d conditions folded back (a and b / a or b)" % n_sb, file=sys.stderr)
        except Exception as ex:  # noqa: BLE001 - keep the text as it is
            print("[!] condition folding pass failed: %s" % ex, file=sys.stderr)
    if not os.environ.get("DEVIRT_NO_FLATTEN_DO"):
        # Round 62: flatten needless `do ... end` wrappers (flattendo.py). Runs last: opaque /
        # samebody can leave nested near-empty wrappers (anti-tamper-heavy 15.1 functions).
        import flattendo
        try:
            text, n_fd = flattendo.rewrite(text)
            if n_fd:
                print("[*]   %d do wrappers flattened" % n_fd, file=sys.stderr)
        except Exception as ex:  # noqa: BLE001 - keep the text as it is
            print("[!] do-wrapper flatten pass failed: %s" % ex, file=sys.stderr)
    if not os.environ.get("DEVIRT_NO_REFLOW"):
        # Round 62: pretty-print minified helper-closure statements (reflow.py). LPH_NO_VIRTUALIZE
        # makers keep their original one-line source; re-render those statements with indentation.
        import reflow
        try:
            text, n_rf = reflow.rewrite(text)
            if n_rf:
                print("[*]   %d minified closures reflowed" % n_rf, file=sys.stderr)
        except Exception as ex:  # noqa: BLE001 - keep the text as it is
            print("[!] closure reflow pass failed: %s" % ex, file=sys.stderr)
    if not os.environ.get("DEVIRT_NO_UNWRAP_UP"):
        # Round 62: unwrap LPH_UP upvalue IIFE wrappers into hoisted locals (unwrapup.py).
        import unwrapup
        try:
            text, n_up = unwrapup.rewrite(text)
            if n_up:
                print("[*]   %d LPH_UP upvalue wrappers unwrapped" % n_up, file=sys.stderr)
        except Exception as ex:  # noqa: BLE001 - keep the text as it is
            print("[!] LPH_UP unwrap pass failed: %s" % ex, file=sys.stderr)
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
    print("[*] %d cleanups" % n, file=sys.stderr)
    with open(a.output or a.file, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)


if __name__ == "__main__":
    main()
