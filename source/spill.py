"""Luau allows 200 active local registers per function. A lifted function
can need more than the original did (bytecode keeps no trace of the
original's scopes; variables.limit_locals rebuilds some). When the compiler
still reports "Out of local registers", the function's longest-lived plain
locals (bare `local a, b, c` declarations at the top of its body: one
instance per call, so a table field behaves the same) move into one table:
`local spilled = {}` ... `spilled.a = 1` ... `print(spilled.a)`.

    fix_register_limit(text, check) -> (text, check result)
"""
import os
import re

import luauast

LIMIT_RE = re.compile(r":(\d+): Out of (?:local registers|registers when trying to allocate)")


def _span(loc):
    a, b = loc.split(" - ")
    l1, c1 = a.split(",")
    l2, c2 = b.split(",")
    return int(l1), int(c1), int(l2), int(c2)


def _children(n):
    for k, v in n.items():
        if k == "location":
            continue
        if isinstance(v, dict):
            yield v
        elif isinstance(v, list):
            for x in v:
                if isinstance(x, dict):
                    yield x


def _walk(n):
    st = [n]
    while st:
        x = st.pop()
        yield x
        st.extend(_children(x))


def _innermost_function(root, line):
    best = None
    for n in _walk(root):
        if n.get("type") == "AstExprFunction":
            l1, _, l2, _ = _span(n["location"])
            if l1 <= line <= l2 and (best is None or _span(best["location"])[0] <= l1):
                best = n
    return best


def spill(text, line, count=None, with_values=False):
    """text with locals of the function around (0-based) `line` moved into a
    table, or None if there is nothing to move. with_values: also
    `local x = v` (one name, declared once in the function, not used by a
    nested function) -> `spilled.x = v` (lifted code: long runs of temps)."""
    root = luauast.parse(text)
    fn = _innermost_function(root, line)
    body = fn["body"]["body"] if fn is not None else root["body"]
    scope_nodes = fn if fn is not None else root
    decls = [s for s in body if s.get("type") == "AstStatLocal" and not s.get("values")]
    nested = False
    if not decls or not any(_span(s["location"])[0] <= line <= _span(s["location"])[2] for s in decls):
        # (a dispatch loop's hoisted locals sit in a `do` block: the bare
        # declarations anywhere in this function, not in nested functions)
        nested = True
        decls = []
        st = [body]
        while st:
            x = st.pop()
            if isinstance(x, list):
                st += x
                continue
            if not isinstance(x, dict) or x.get("type") == "AstExprFunction":
                continue
            if x.get("type") == "AstStatLocal" and not x.get("values"):
                decls.append(x)
            st += list(_children(x))
        decls.sort(key=lambda d: _span(d["location"])[:2])
    if with_values:
        return _spill_valued(text, fn, body, count)
    cands = [v for s in decls for v in s["vars"]]
    if not cands:
        return None
    refs = {v["location"]: [] for v in cands}
    for n in _walk(scope_nodes):
        if n.get("type") == "AstExprLocal":
            loc = n["local"]["location"]
            if loc in refs:
                refs[loc].append(n["location"])
    # the least used first (fewest rewritten references), as many as asked
    order = sorted(cands, key=lambda v: len(refs[v["location"]]))
    if count is not None:
        order = order[:count]
    chosen = {v["location"] for v in order}
    tname = "spilled"
    k = 1
    while re.search(r"\b%s\b" % tname, text):
        k += 1
        tname = "spilled%d" % k
    lines = text.split("\n")
    offs = [0]
    for ln in lines:
        offs.append(offs[-1] + len(ln) + 1)

    def pos(l, c):
        return offs[l] + c
    edits = []
    first = True
    if nested and body:
        # the table goes before the function's first statement (its scope
        # covers every block the declarations are in)
        l1, c1, _, _ = _span(body[0]["location"])
        edits.append((pos(l1, c1), pos(l1, c1), "local %s = {}; " % tname))
        first = False
    for s in decls:
        keep = [v["name"] for v in s["vars"] if v["location"] not in chosen]
        if len(keep) == len(s["vars"]) and not first:
            continue
        new = ("local %s" % ", ".join(keep)) if keep else ""
        if first:
            new = "local %s = {}" % tname + ("; " + new if new else "")
            first = False
        l1, c1, l2, c2 = _span(s["location"])
        edits.append((pos(l1, c1), pos(l2, c2), new))
    names = {v["location"]: v["name"] for v in cands}
    for loc in chosen:
        for r in refs[loc]:
            l1, c1, l2, c2 = _span(r)
            edits.append((pos(l1, c1), pos(l2, c2), "%s.%s" % (tname, names[loc])))
    edits.sort()
    out, at = [], 0
    for a, b, new in edits:
        if a < at:
            return None
        out += [text[at:a], new]
        at = b
    out.append(text[at:])
    return "".join(out)


def _offsets(text):
    offs = [0]
    for ln in text.split("\n"):
        offs.append(offs[-1] + len(ln) + 1)
    return offs


def _valued_edits(offs, fn, body, count, tname):
    """edits moving `local x = v` temps of one function into table tname"""
    st, decls, inner = [body], [], set()
    while st:
        x = st.pop()
        if isinstance(x, list):
            st += x
            continue
        if not isinstance(x, dict):
            continue
        if x.get("type") == "AstExprFunction":
            for n in _walk(x):     # locals a nested function reads
                if n.get("type") == "AstExprLocal":
                    inner.add(n["local"]["location"])
            continue
        if x.get("type") == "AstStatLocal" and len(x["vars"]) == 1 and len(x.get("values") or []) == 1:
            decls.append(x)
        st += list(_children(x))
    # each declaration gets its own field (`spilled.n5__2` for a second `local n5`):
    # references point at their declaration, so shadowing stays exact
    cands = [(s, s["vars"][0]) for s in decls if s["vars"][0]["location"] not in inner]
    if not cands or not body:
        return []
    refs = {v["location"]: [] for _, v in cands}
    for n in _walk(fn if fn is not None else {"body": body}):
        if n.get("type") == "AstExprLocal":
            loc = n["local"]["location"]
            if loc in refs:
                refs[loc].append(n["location"])
    cands.sort(key=lambda sv: len(refs[sv[1]["location"]]))
    if count is not None:
        cands = cands[:count]

    def pos(l, c):
        return offs[l] + c
    l1, c1, _, _ = _span(body[0]["location"])
    edits = [(pos(l1, c1), pos(l1, c1), "local %s = {}; " % tname)]
    used = {}
    for s, v in cands:
        used[v["name"]] = used.get(v["name"], 0) + 1
        field = v["name"] if used[v["name"]] == 1 else "%s__%d" % (v["name"], used[v["name"]])
        a1, b1, _, _ = _span(s["location"])
        _, _, a2, b2 = _span(v["location"])
        edits.append((pos(a1, b1), pos(a2, b2), "%s.%s" % (tname, field)))
        for r in refs[v["location"]]:
            r1, q1, r2, q2 = _span(r)
            edits.append((pos(r1, q1), pos(r2, q2), "%s.%s" % (tname, field)))
    return edits


def _apply(text, edits):
    edits.sort()
    out, at = [], 0
    for a, b, new in edits:
        if a < at:
            return None
        out += [text[at:a], new]
        at = b
    out.append(text[at:])
    return "".join(out)


def _fresh_name(text):
    tname, k = "spilled", 1
    while re.search(r"\b%s\b" % tname, text):
        k += 1
        tname = "spilled%d" % k
    return tname


def _spill_valued(text, fn, body, count):
    edits = _valued_edits(_offsets(text), fn, body, count, _fresh_name(text))
    return _apply(text, edits) if edits else None


def _own_locals(body):
    n, st = 0, [body]
    while st:
        x = st.pop()
        if isinstance(x, list):
            st += x
            continue
        if not isinstance(x, dict) or x.get("type") == "AstExprFunction":
            continue
        if x.get("type") == "AstStatLocal":
            n += len(x["vars"])
        st += list(_children(x))
    return n


def spill_big_functions(text, threshold=150):
    """one pass over every function declaring more than `threshold` locals
    (the compiler reports only the first function over the limit; lifted
    files can have dozens): their initialised temps go into a table."""
    root = luauast.parse(text)
    offs, tname = _offsets(text), _fresh_name(text)
    edits = []
    for fn in [None] + [n for n in _walk(root) if n.get("type") == "AstExprFunction"]:
        body = fn["body"]["body"] if fn is not None else root["body"]
        if _own_locals(body) > threshold:
            edits += _valued_edits(offs, fn, body, None, tname)
    return _apply(text, edits) if edits else None


def _spill_loop(text, res, check, rounds):
    count = 16
    seen = {}
    for _ in range(rounds):
        m = LIMIT_RE.search(res)
        if not m or seen.get(m.group(0), 0) >= 6:
            break
        seen[m.group(0)] = seen.get(m.group(0), 0) + 1
        try:
            new = spill(text, int(m.group(1)) - 1, count)
        except Exception:  # noqa: BLE001 - keep the text as it is
            new = None
        nres = check(new) if new is not None else res
        if (new is None or seen.get(m.group(0), 0) >= 2 and LIMIT_RE.search(nres)
                and LIMIT_RE.search(nres).group(0) == m.group(0)) \
                and not os.environ.get("DEOB_SPILL_NO_VALUES"):
            # no bare declarations left to move: initialised temps
            try:
                new = spill(text, int(m.group(1)) - 1, max(count, 64), with_values=True)
            except Exception:  # noqa: BLE001
                new = None
            if new is not None:
                nres = check(new)
        if new is None:
            break
        text, res = new, nres
        count *= 2
    return text, res


def fix_register_limit(text, check):
    """Spill locals until `check(text)` no longer reports the register limit
    (or nothing more can move). Returns (text, last check result).
    First function by function (the compiler reports the first one over the
    limit); when many functions are over it, one pass over all of them
    (spill_big_functions) and then function by function again."""
    res = check(text)
    rounds = int(os.environ.get("DEOB_SPILL_ROUNDS", 12))
    text, res = _spill_loop(text, res, check, rounds)
    if LIMIT_RE.search(res) and not os.environ.get("DEOB_SPILL_NO_VALUES"):
        try:
            new = spill_big_functions(text)
        except Exception:  # noqa: BLE001
            new = None
        if new is not None:
            text, res = _spill_loop(new, check(new), check, rounds)
    return text, res
