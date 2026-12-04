"""
Conditions written out again (Round 49): a text pass on the lifted Luau, after deadnum.py.

The structurer copies a block that ends in `return` / `error` / `continue` to every branch
that reaches it, and it nests `and` conditions as one `if` per operand. A compiler produces
exactly that shape from `a and b`, `a or b`, so the source had the compound condition:

  if a then X elseif b then X else Y end      ->  if a or b then X else Y end
  if a then if b then X end end               ->  if a and b then X end
     (also as the last arm of an elseif chain)
  if a then if b then P else X end else X end ->  if a and b then P else X end
  if a then if b then X end else X end        ->  if not a or b then X end
  if p then if q then X end elseif r then X end
                                              ->  if p and q or not p and r then X end
     (p without calls: it is read twice)

X is compared as text (indentation aside), so the copies must be the same statements with the
same names. Each rewrite keeps what runs and in which order: a condition is evaluated only
where it was evaluated before.

Positions come from luau-ast, edits are whole lines, the result is parsed again and a round
that does not parse is thrown away. Disable with DEVIRT_NO_SAMEBODY=1.

    python samebody.py file.luau [-o out.luau]
"""
import os
import sys

import packs
import deadnum

_ATOMS = ("AstExprLocal", "AstExprGlobal", "AstExprCall", "AstExprIndexName", "AstExprIndexExpr")


def _text(T, node):
    a, b = T.span(node)
    return T.blob[a:b]


def _body_lines(T, blk):
    body = blk.get("body") or []
    if not body:
        return None
    first, last = deadnum._whole_line(T, body[0]), deadnum._whole_line(T, body[-1])
    if first is None or last is None:
        return None
    return T.blob[first[0]:last[1]]


def _norm(text):
    lines = [ln for ln in text.split(b"\n") if ln.strip()]
    if not lines:
        return None
    ind = min(len(ln) - len(ln.lstrip(b"\t")) for ln in lines)
    return b"\n".join(ln[ind:].rstrip() for ln in lines)


def _dedent(text):
    return b"".join(ln[1:] if ln.startswith(b"\t") else ln for ln in text.splitlines(True))


def _operand(T, e, inside):
    """the text of a condition used as an operand of `and` / `or`"""
    t = _text(T, e)
    ty = e.get("type")
    if ty == "AstExprIfElse" or (inside == "and" and ty == "AstExprBinary" and e.get("op") == "Or"):
        return b"(" + t + b")"
    return t


def _neg(T, e):
    """-> (text of the negated condition, "atom" | "and" | "or")"""
    ty = e.get("type")
    if ty == "AstExprGroup":
        return _neg(T, e["expr"])
    if ty == "AstExprUnary" and e.get("op") == "Not":
        inner = e["expr"]
        while inner.get("type") == "AstExprGroup":
            inner = inner["expr"]
        if inner.get("type") == "AstExprIfElse":
            return b"(" + _text(T, inner) + b")", "atom"
        kind = "atom"
        if inner.get("type") == "AstExprBinary" and inner.get("op") in ("And", "Or"):
            kind = inner["op"].lower()
        return _text(T, inner), kind
    if ty == "AstExprBinary" and e.get("op") in ("CompareEq", "CompareNe"):
        op = b" ~= " if e["op"] == "CompareEq" else b" == "
        return _text(T, e["left"]) + op + _text(T, e["right"]), "atom"
    if ty == "AstExprBinary" and e.get("op") == "Or":
        parts = [_neg(T, e["left"]), _neg(T, e["right"])]
        return b" and ".join((b"(" + t + b")") if k == "or" else t for t, k in parts), "and"
    if ty == "AstExprBinary" and e.get("op") == "And":
        parts = [_neg(T, e["left"]), _neg(T, e["right"])]
        return b" or ".join(t for t, _ in parts), "or"
    t = _text(T, e)
    if ty in _ATOMS:
        return b"not " + t, "atom"
    return b"not (" + t + b")", "atom"


def _negate(T, e, inside="or"):
    t, kind = _neg(T, e)
    return (b"(" + t + b")") if inside == "and" and kind == "or" else t


def _pure(e):
    """no call inside (evaluating it twice is the same as once)"""
    stack = [e]
    while stack:
        n = stack.pop()
        if isinstance(n, list):
            stack.extend(n)
        elif isinstance(n, dict):
            if n.get("type") in ("AstExprCall", "AstExprFunction"):
                return False
            stack.extend(v for v in n.values() if isinstance(v, (dict, list)))
    return True


def _is_block(n):
    return isinstance(n, dict) and n.get("type") == "AstStatBlock"


def _sole_if(blk):
    body = blk.get("body") or []
    if len(body) == 1 and body[0].get("type") == "AstStatIf":
        return body[0]
    return None


def _plan(root, T):
    """-> [(span start, span end, [(a, b, replacement), ...])]"""
    homes = set()
    ifs = []
    stack = [root]
    while stack:
        n = stack.pop()
        if isinstance(n, list):
            stack.extend(n)
            continue
        if not isinstance(n, dict):
            continue
        if n.get("type") == "AstStatBlock":
            for st in n["body"]:
                if st.get("type") == "AstStatIf":
                    homes.add(id(st))
        if n.get("type") == "AstStatIf":
            ifs.append(n)
        for v in n.values():
            if isinstance(v, (dict, list)):
                stack.append(v)
    out = []
    for n in ifs:
        th, eb = n["thenbody"], n.get("elsebody")
        c1 = n["condition"]
        ca, cb = T.span(c1)
        chain = isinstance(eb, dict) and eb.get("type") == "AstStatIf"
        # if a then X elseif b then X ...   (also inside an elseif chain)
        if chain:
            x1, x2 = _body_lines(T, th), _body_lines(T, eb["thenbody"])
            if x1 is not None and x2 is not None and _norm(x1) == _norm(x2):
                ea, _ = T.span(eb)
                _, tb = T.span(eb["thenbody"])
                if T.blob[ea:ea + 6] == b"elseif" and cb <= ea < tb:
                    new = _operand(T, c1, "or") + b" or " + _operand(T, eb["condition"], "or")
                    out.append((ca, tb, [(ca, cb, new), (ea, tb, b"")]))
                    continue
        m = _sole_if(th)
        ml = deadnum._whole_line(T, m) if m is not None else None
        if m is None or ml is None:
            continue
        mth, meb = m["thenbody"], m.get("elsebody")
        cond_and = _operand(T, c1, "and") + b" and " + _operand(T, m["condition"], "and")
        if meb is None:
            x = _body_lines(T, mth)
            if x is None:
                continue
            if eb is None:
                # if a then if b then X end end      (also as the last arm of an elseif chain)
                out.append((ca, ml[1], [(ca, cb, cond_and), (ml[0], ml[1], _dedent(x))]))
                continue
            if chain and eb.get("elsebody") is None and _pure(c1):
                # if p then if q then X end elseif r then X end
                x2 = _body_lines(T, eb["thenbody"])
                ea, _ = T.span(eb)
                _, tb = T.span(eb["thenbody"])
                if x2 is not None and _norm(x) == _norm(x2) and T.blob[ea:ea + 6] == b"elseif" and ml[1] <= ea < tb:
                    new = (cond_and + b" or " + _negate(T, c1, "and") + b" and "
                           + _operand(T, eb["condition"], "and"))
                    out.append((ca, tb, [(ca, cb, new), (ml[0], ml[1], _dedent(x)), (ea, tb, b"")]))
                    continue
        if id(n) not in homes or not _is_block(eb):
            continue
        ln = deadnum._whole_line(T, n)
        x1 = _body_lines(T, eb)
        if ln is None or x1 is None:
            continue
        ind = T.blob[ln[0]:T.span(n)[0]]
        if _is_block(meb):
            # if a then if b then P else X end else X end
            x2, p = _body_lines(T, meb), _body_lines(T, mth)
            if x2 is not None and p is not None and _norm(x1) == _norm(x2):
                out.append((ln[0], ln[1], [(ln[0], ln[1], ind + b"if " + cond_and + b" then\n" + _dedent(p) + ind + b"else\n"
                                            + x1 + ind + b"end\n")]))
        elif meb is None:
            # if a then if b then X end else X end
            x2 = _body_lines(T, mth)
            if x2 is not None and _norm(x1) == _norm(x2):
                new = _negate(T, c1) + b" or " + _operand(T, m["condition"], "or")
                out.append((ln[0], ln[1], [(ln[0], ln[1], ind + b"if " + new + b" then\n" + x1 + ind + b"end\n")]))
    return out


def _apply(T, groups):
    groups = sorted(groups, key=lambda g: (g[1] - g[0], g[0]))      # the innermost first
    taken, edits = [], []
    for a, b, es in groups:
        if any(not (b <= x or a >= y) for x, y in taken):
            continue
        taken.append((a, b))
        edits += es
    edits.sort()
    out, pos = [], 0
    for a, b, rep in edits:
        if a < pos:
            return None, 0
        out.append(T.blob[pos:a])
        out.append(rep)
        pos = b
    out.append(T.blob[pos:])
    return b"".join(out).decode("utf-8"), len(taken)


def rewrite(text, rounds=40):
    """-> (text, number of conditions folded)."""
    import cleanup
    total = 0
    if os.environ.get("DEVIRT_NO_SAMEBODY"):
        return text, 0
    for _ in range(rounds):
        root = packs._ast(text)
        T = cleanup._Text(text)
        groups = _plan(root, T)
        if not groups:
            break
        new, n = _apply(T, groups)
        if new is None or n == 0 or not cleanup._parses(new):
            break
        text = new
        total += n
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
    print("%d conditions folded" % n, file=sys.stderr)
    with open(a.output or a.file, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)


if __name__ == "__main__":
    main()
