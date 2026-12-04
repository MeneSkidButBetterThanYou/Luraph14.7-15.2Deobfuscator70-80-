"""Round 62 (readability): reformat minified helper-closure statements.

LPH_NO_VIRTUALIZE makers keep their original (minified) Luau source, which the lifter emits
verbatim -- a single 300..2500-char line holding a whole `function ... end` body, sitting
unindented inside otherwise structured output (sixsense: ~15 such lines). Each offending
statement is re-rendered through luauast (a faithful parse -> pretty-print roundtrip), then
re-indented to the statement's own depth and spliced back. Only statements with an over-long
line AND a `function` are touched; everything else is left exactly as the structurer wrote it.
DEVIRT_NO_REFLOW=1 turns it off; DEVIRT_REFLOW_MIN sets the line-length threshold (default 240).
"""
import os
import sys

import packs
import cleanup
import deadnum

MIN = int(os.environ.get("DEVIRT_REFLOW_MIN", "240"))
# a minified statement spans at most this many physical lines (its body is on one long line);
# a normally-formatted multi-line function spans far more and must be left alone.
MAX_SPAN_LINES = int(os.environ.get("DEVIRT_REFLOW_MAX_SPAN", "4"))


def _leading_tabs(blob, line_start):
    i = line_start
    while i < len(blob) and blob[i:i + 1] == b"\t":
        i += 1
    return blob[line_start:i]


def _targets(root, T):
    """Top-level statements (in any block) whose span has a line >= MIN chars and a `function`."""
    out = []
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
                if not isinstance(st, dict):
                    continue
                t = st.get("type")
                if t in ("AstStatLocal", "AstStatAssign", "AstStatExpr", "AstStatLocalFunction",
                         "AstStatReturn"):
                    a, b = deadnum._whole_line(T, st) or (None, None)
                    if a is None:
                        continue
                    span = T.blob[a:b]
                    if b"function" not in span:
                        continue
                    # only a genuinely MINIFIED statement: a compact span (the whole statement
                    # sits on a few physical lines) one of which is very long. A normal
                    # multi-line function merely CONTAINING a long line must not be reflowed
                    # wholesale -- that would collapse the structurer's own layout.
                    if span.count(b"\n") <= MAX_SPAN_LINES and \
                            max((len(ln) for ln in span.split(b"\n")), default=0) >= MIN:
                        out.append((a, b))
        for v in n.values():
            if isinstance(v, (dict, list)):
                stack.append(v)
    # keep only outermost, non-overlapping spans (re-rendering an outer statement already
    # reformats every statement nested in it; overlapping edits would be dropped by _apply)
    out.sort(key=lambda s: (s[0], -s[1]))
    kept, end = [], -1
    for a, b in out:
        if a >= end:
            kept.append((a, b))
            end = b
    return kept


def rewrite(text):
    """-> (text, number of statements reflowed)."""
    if os.environ.get("DEVIRT_NO_REFLOW"):
        return text, 0
    import luauast
    try:
        import backend
        big = backend.run_big_stack
    except Exception:       # noqa: BLE001
        big = lambda f: f()
    root = packs._ast(text)
    T = cleanup._Text(text)
    targets = _targets(root, T)
    if not targets:
        return text, 0
    edits = []
    for a, b in targets:
        indent = _leading_tabs(T.blob, a)
        stmt = T.blob[a:b].decode("latin-1")
        stripped = "\n".join(ln[len(indent):] if ln.startswith(indent.decode("latin-1")) else ln.lstrip("\t")
                             for ln in stmt.rstrip("\n").split("\n"))
        try:
            rendered = big(lambda s=stripped: luauast.render(luauast.parse(s), indent="\t"))
        except Exception:   # noqa: BLE001 - a statement that will not round-trip is left as is
            continue
        ind = indent.decode("latin-1")
        body = "".join((ind + ln if ln else "") + "\n" for ln in rendered.split("\n"))
        edits.append((a, b, body.encode("latin-1")))
    if not edits:
        return text, 0
    new = deadnum._apply(T, edits)
    if new is None or not cleanup._parses(new):
        return text, 0
    return new, len(edits)


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file")
    ap.add_argument("-o", "--output")
    a = ap.parse_args()
    with open(a.file, encoding="utf-8") as f:
        text = f.read()
    new, n = rewrite(text)
    print("%d closures reflowed" % n, file=sys.stderr)
    with open(a.output or a.file, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)


if __name__ == "__main__":
    main()
