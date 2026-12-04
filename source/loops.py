"""
Loop recognition for the devirtualizer, on the raw CFG (before expression
cleanup), where Luraph's loop protocol is still visible:

numeric for (FORPREP / FORLOOP handlers):
    prep:    Z_d = step + 0 ; P_d = limit + 0 ; a_d = start - Z_d ; goto H
    H:       a_d = a_d + Z_d
             if Z_d <= 0 then (if a_d >= P_d then rX = a_d; goto BODY else goto EXIT)
                         else (if a_d <= P_d then rX = a_d; goto BODY else goto EXIT)
generic for (coroutine-driven iterator):
    prep:    a_d = geniter(vm, f, s, ctl) ; goto H
    H:       T = a_d() ; if T[1] then rA = T[2]; rB = T[3]; goto BODY else goto EXIT

Both become a block of kind "for"/"forin" whose successors are [BODY, EXIT];
the structurer turns it into a `for` statement. Pseudo loop-state
assignments left over (saving/restoring the VM's loop stack) are dropped.
"""
import os
import sys

LOOPFIX = bool(os.environ.get("DEVIRT_LOOPFIX") or os.environ.get("DEVIRT_UNPEEL_NUMERIC"))

from luasym import Const, Reg, Pseudo, Bin, TempVal


def is_pseudo(e, name=None, depth=None):
    return isinstance(e, Pseudo) and (name is None or e.name == name) and (depth is None or e.depth == depth)


def recognize(entry, blocks, D):
    found = {"for": 0, "forin": 0}
    _PREP_DONE.clear()
    if not os.environ.get("DEVIRT_NO_UNPEEL"):
        _unpeel_generic(blocks, D)
    if not os.environ.get("DEVIRT_NO_LOOP_UNIFY"):
        try:
            found["unified"] = unify_headers(entry, blocks, D)
            if not os.environ.get("DEVIRT_NO_LOOP_REFOLD"):
                found["refolded"] = refold_entries(entry, blocks, D)
        except Exception as ex:     # noqa: BLE001 (a readability pass must never lose a function)
            if os.environ.get("DEVIRT_DEBUG"):
                print("[loops] unify_headers: %s: %s" % (type(ex).__name__, ex), file=sys.stderr)
            _recompute(blocks)
    if LOOPFIX:
        _unpeel_numeric(blocks, D, entry)
    for h in list(blocks.values()):
        if h.id not in blocks:
            continue
        if try_numeric(h, blocks, D):
            found["for"] += 1
        elif os.environ.get("DEVIRT_NUMLOOP_DEBUG") and h.id in blocks and h.stmts and _is_step(h.stmts[-1], D):
            print("[numloop] header B%s not a for loop" % h.id, file=sys.stderr)
            _dump(h, blocks, 2)
        if h.id in blocks and blocks[h.id].kind != "for" and try_generic(h, blocks, D):
            found["forin"] += 1
    keep_all = bool(os.environ.get("DEVIRT_KEEP_LOOP_STATE"))
    # drop VM loop bookkeeping (LPH_JIT loop variables stay while a loop
    # that was not recognized still reads them)
    read = set()
    for b in blocks.values():
        todo = [b.cond, getattr(b, "values", None)]
        for s in b.stmts:
            todo += [x for x in s.__dict__.values() if not isinstance(x, Pseudo)]
            if LOOPFIX and isinstance(s, D.CallStmt) and isinstance(s.fn, Pseudo):
                read.add((s.fn.name, s.fn.depth))      # `O_1()`: the iterator step reads the geniter prep
        while todo:
            x = todo.pop()
            if isinstance(x, Pseudo):
                read.add((x.name, x.depth))
            elif isinstance(x, (list, tuple)):
                todo += list(x)
            elif hasattr(x, "__dict__") and not isinstance(x, type):
                todo += list(x.__dict__.values())
    # Round 42: a counting loop that was not recognised keeps its counter step and its prep
    # values (it read them in its tests and nothing set them: `if V_1 <= 0 then ...`). raw_read:
    # the loop slots read by code that stays (conditions, ordinary statements), then the slots
    # those kept assignments read themselves. Only arithmetic and constants are kept: saves /
    # restores of the VM's loop stack (slot-to-slot moves) and iterator slots still go. DEVIRT_NO_RAW_LOOP_VARS=1 = old.
    raw_read = set()
    raw_depths = {s.target.depth for b in blocks.values() for s in b.stmts if _is_step(s, D)}

    def _prep_done(s, raw_depths):
        return id(s) in _PREP_DONE and s.target.depth not in raw_depths \
            and not os.environ.get("DEVIRT_NO_LOOP_UNIFY2")
    if not os.environ.get("DEVIRT_NO_RAW_LOOP_VARS"):
        def _preads(x, out):
            todo = [x]
            while todo:
                y = todo.pop()
                if isinstance(y, Pseudo):
                    out.add((y.name, y.depth))
                elif isinstance(y, (list, tuple)):
                    todo += list(y)
                elif hasattr(y, "__dict__") and not isinstance(y, type):
                    todo += list(y.__dict__.values())
        pas = []
        for b in blocks.values():
            _preads([b.cond, getattr(b, "values", None)], raw_read)
            for s in b.stmts:
                if isinstance(s, D.Assign) and isinstance(s.target, Pseudo):
                    if isinstance(s.value, (Bin, Const)) and not _prep_done(s, raw_depths):
                        pas.append(s)
                else:
                    _preads(list(s.__dict__.values()), raw_read)
        grew = True
        while grew:
            grew = False
            for s in pas:
                if (s.target.name, s.target.depth) in raw_read:
                    n0 = len(raw_read)
                    _preads(s.value, raw_read)
                    grew = grew or len(raw_read) != n0
    for b in blocks.values():
        b.stmts = [s for s in b.stmts if not (isinstance(s, D.Assign) and isinstance(s.target, Pseudo)
                                              and not ((((keep_all or s.target.name.startswith("JIT"))
                                                         or (LOOPFIX and isinstance(s.value, D.GenIter)))
                                                        and (s.target.name, s.target.depth) in read)
                                                       or (isinstance(s.value, (Bin, Const))
                                                           and (s.target.name, s.target.depth) in raw_read
                                                           and not _prep_done(s, raw_depths))))]
    _PREP_DONE.clear()
    return found


def _is_step(s, D):
    """`a_d = a_d + Z_d`: the counter step of the VM's FORLOOP."""
    return (isinstance(s, D.Assign) and is_pseudo(s.target) and isinstance(s.value, Bin) and s.value.op == "Add"
            and is_pseudo(s.value.a, s.target.name, s.target.depth)
            and is_pseudo(s.value.b, None, s.target.depth))


def _side_test(sb):
    """the counter test of a side block -> (comparison, taken id, exit id). Round 50 (14.7): the
    test may be written negated with the exit first, `if not (a >= lim) then <exit>`."""
    cc = sb.cond
    if len(sb.succ) != 2:
        return cc, None, None
    t, e = sb.succ
    if type(cc).__name__ == "Un" and cc.op == "Not" and not os.environ.get("DEVIRT_NO_NEG_LOOP"):
        return cc.a, e, t
    return cc, t, e


def _header_shape(h, blocks, D):
    """h ends in the counter step and tests `Z_d <= 0`; its two sides test the counter against
    the limit and share the exit. -> (a, z, lim, d, [side blocks], [taken blocks], exit id)."""
    if h.kind != "cond" or not h.stmts or len(h.succ) != 2 or not _is_step(h.stmts[-1], D):
        return None
    st = h.stmts[-1]
    a, z = st.target, st.value.b
    d = a.depth
    c = h.cond
    if not (isinstance(c, Bin) and c.op == "CompareLe" and is_pseudo(c.a, z.name, d) and isinstance(c.b, Const)
            and c.b.v == 0):
        return None
    sides, takens, exit_, lim = [], [], None, None
    for side in h.succ:
        sb = blocks.get(side)
        if sb is None or sb is h or sb.kind != "cond" or sb.stmts or len(sb.succ) != 2:
            return None
        cc = sb.cond
        if not (isinstance(cc, Bin) and cc.op in ("CompareGe", "CompareLe") and is_pseudo(cc.a, a.name, d)
                and is_pseudo(cc.b, None, d)):
            return None
        if lim is not None and cc.b.name != lim.name:
            return None
        lim = cc.b
        t, e = sb.succ
        if (exit_ is not None and e != exit_) or t not in blocks or e not in blocks or blocks[t] is h:
            return None
        exit_ = e
        sides.append(sb)
        takens.append(blocks[t])
    if sides[0] is sides[1]:
        return None
    return a, z, lim, d, sides, takens, exit_


def _slot_move(x, D):
    """A move between the VM's loop slots (its loop stack being saved / restored)."""
    return (isinstance(x, D.Assign) and isinstance(x.target, Pseudo) and isinstance(x.value, Pseudo)
            and not x.target.name.startswith("JIT"))


def _pre_sig(h, D):
    """The register moves a header copy does before the counter step."""
    return tuple(D.fmt_stmt(x) for x in h.stmts[:-1] if not _slot_move(x, D))


def _exit_key(e, blocks, D, depth=0):
    """A jump target by what it does: straight-line blocks (their text) up to the first block
    that branches, returns or uses a call's results; an empty test goes on into both sides.
    Two targets with the same key do the same thing."""
    import re
    parts = []
    for _ in range(12):
        b = blocks.get(e)
        if b is None or b.kind != "goto" or len(b.succ) != 1:
            break
        txt = [D.fmt_stmt(x) for x in b.stmts if not _slot_move(x, D)]
        if any(re.search(r"\bT\w*\d", t) for t in txt):
            break           # call temps have a name per copy
        parts += txt
        e = b.succ[0]
    b = blocks.get(e)
    if b is not None and b.kind == "cond" and not b.stmts and len(b.succ) == 2 and depth < 3 and b.cond is not None:
        c = D.fmt_expr(b.cond)
        if not re.search(r"\bT\w*\d", c) and "_" not in c:
            return (tuple(parts), "?", c, _exit_key(b.succ[0], blocks, D, depth + 1),
                    _exit_key(b.succ[1], blocks, D, depth + 1))
    return (tuple(parts), e)


def _same_exits(blocks, D):
    """The two sides of a header leave through two copies of one exit block (the VM's loop
    stack being popped): both use the first copy, so the header has one exit."""
    hit = False
    for h in list(blocks.values()):
        if h.kind != "cond" or not h.stmts or len(h.succ) != 2 or not _is_step(h.stmts[-1], D):
            continue
        s1, s2 = blocks.get(h.succ[0]), blocks.get(h.succ[1])
        if s1 is None or s2 is None or s1 is s2 or s1 is h or s2 is h:
            continue
        if any(x.kind != "cond" or x.stmts or len(x.succ) != 2 for x in (s1, s2)):
            continue
        e1, e2 = s1.succ[1], s2.succ[1]
        if e1 != e2 and e1 in blocks and e2 in blocks and _exit_key(e1, blocks, D) == _exit_key(e2, blocks, D):
            s2.succ = [s2.succ[0], e1]
            if blocks[e2].preds == [s2.id] and s2.succ[0] != e2:
                del blocks[e2]
            hit = True
            _recompute(blocks)
    return hit


def _classes(cands, blocks, D):
    """Round 42b: header copies that do the same thing (see patch_loopunify2.py).
    cands: (h, sides, takens, plain, base key, exit id). -> {class: [(h, sides, takens, plain)]}"""
    info = {}
    for h, sides, takens, plain, base, exit_ in cands:
        t0, t1 = takens
        bb = blocks.get(t0.succ[0]) if plain else None
        if not plain:
            text, succ = _rest_text(t0, D), [list(t0.succ)] + ([list(t1.succ)] if t1.succ != t0.succ else [])
        elif bb is None or bb is h or bb in sides or bb in takens or bb.kind == "cond" and bb.stmts \
                and _is_step(bb.stmts[-1], D):
            text, succ = "=", [[t0.succ[0]]]
        else:
            text, succ = _rest_text(bb, D, 0), [list(bb.succ)]
        info[h.id] = (base + (text,), [exit_], succ)
    cls = {hid: v[0] for hid, v in info.items()}

    def canon(x):
        k = _exit_key(x, blocks, D)
        if len(k) == 2 and k[1] in cls:
            return (k[0] + _pre_sig(blocks[k[1]], D), "C", cls[k[1]])
        return k
    n = len(set(cls.values()))
    for _ in range(len(info) + 2):
        ids = {}
        new = {}
        for hid, (base, ex, succ) in info.items():
            k = (cls[hid], tuple(canon(x) for x in ex), tuple(tuple(canon(x) for x in ss) for ss in succ))
            new[hid] = ids.setdefault(k, len(ids))
        cls = new
        if len(ids) == n:
            break
        n = len(ids)
    groups = {}
    for h, sides, takens, plain, base, exit_ in cands:
        succ = info[h.id][2]
        if len(succ) == 2 and [canon(x) for x in succ[0]] != [canon(x) for x in succ[1]]:
            continue        # its two taken blocks go on differently: left alone
        groups.setdefault(cls[h.id], []).append((h, sides, takens, plain))
    return groups


def _rest_text(t, D, skip=1):
    """What a taken block does after `r = counter`, call temps numbered by first use."""
    import re
    parts = [t.kind] + [D.fmt_stmt(x) for x in t.stmts[skip:]]
    if t.cond is not None:
        parts.append("? " + D.fmt_expr(t.cond))
    if t.values is not None:
        parts.append("ret " + D.fmt_multi(t.values))
    tx = chr(10).join(parts)
    order = []
    rx = re.compile(r"\bT([^\s\[\]=(),]+)(?=\[| =)")
    for mo in rx.finditer(tx):
        if mo.group(1) not in order:
            order.append(mo.group(1))
    return rx.sub(lambda mo: "T#%d" % order.index(mo.group(1)), tx)


def _skip_empty_preds(h, blocks):
    """An empty hop in front of a loop header (left by an earlier recognition in the same
    function) hides the prep block from find_prep: its predecessors jump to the header."""
    hit = False
    for p in list(h.preds):
        e = blocks.get(p)
        if e is None or e is h or e.kind != "goto" or e.stmts or e.succ != [h.id] or not e.preds:
            continue
        for q in e.preds:
            qb = blocks.get(q)
            if qb is not None:
                qb.succ = [h.id if x == e.id else x for x in qb.succ]
        del blocks[e.id]
        hit = True
    if hit:
        _recompute(blocks)


def unify_headers(entry, blocks, D):
    """One header per numeric loop (Round 42, see output/round42/patch_loopunify.py and
    patch_loopunify2.py). Returns the number of header copies replaced by a jump."""
    if os.environ.get("DEVIRT_NO_LOOP_UNIFY2"):
        return _unify_round(entry, blocks, D, False)
    total = 0
    for _ in range(8):
        n, changed = _unify_round(entry, blocks, D, True)
        total += n
        if not changed:
            break
    return total


def _unify_round(entry, blocks, D, rich):
    if rich:
        _same_exits(blocks, D)
    import structure
    if rich:
        import copy
        hoisted = False
        for h in list(blocks.values()):
            if h.kind == "cond" and len(h.stmts) > 1 and h.id != entry and h.preds and _is_step(h.stmts[-1], D) \
                    and _pure_moves(h.stmts[:-1], D) and _header_shape(h, blocks, D) is not None:
                pre = h.stmts[:-1]
                for p in sorted(set(h.preds)):
                    pb = blocks[p]
                    if pb.kind == "goto" and pb.succ == [h.id]:
                        pb.stmts = pb.stmts + [copy.copy(x) for x in pre]
                    else:
                        nb = structure.Block(max(blocks) + 1)
                        nb.stmts = [copy.copy(x) for x in pre]
                        nb.kind, nb.succ = "goto", [h.id]
                        nb.origin, nb.path = h.origin, h.path + "~m"
                        blocks[nb.id] = nb
                        pb.succ = [nb.id if x == h.id else x for x in pb.succ]
                h.stmts = h.stmts[-1:]
                hoisted = True
        if hoisted:
            _recompute(blocks)
    # a latch that ran the FORLOOP in its own step: [body tail ..., counter step] -> split
    split = False
    for lb in list(blocks.values()):
        if lb.kind == "cond" and len(lb.stmts) > 1 and _is_step(lb.stmts[-1], D) \
                and not _pure_moves(lb.stmts[:-1], D) and _header_shape(lb, blocks, D) is not None:
            nb = structure.Block(max(blocks) + 1)
            nb.stmts = [lb.stmts[-1]]
            nb.kind, nb.cond, nb.succ = "cond", lb.cond, list(lb.succ)
            nb.origin, nb.path = lb.origin, lb.path + "~h"
            blocks[nb.id] = nb
            lb.stmts = lb.stmts[:-1]
            lb.kind, lb.cond, lb.succ = "goto", None, [nb.id]
            split = True
    if split:
        _recompute(blocks)
    groups = {}
    cands = []
    for h in list(blocks.values()):
        sh = _header_shape(h, blocks, D)
        if sh is None:
            continue
        a, z, lim, d, sides, takens, exit_ = sh
        var = None
        for t in takens:
            f = t.stmts[0] if t.stmts else None
            if not (isinstance(f, D.Assign) and isinstance(f.target, Reg) and is_pseudo(f.value, a.name, d)) \
                    or (var is not None and f.target.n != var):
                var = None
                break
            var = f.target.n
        if var is None:
            continue
        txt = _rest_text(takens[0], D)
        if _rest_text(takens[1], D) != txt:
            continue
        plain = takens[0].kind == "goto" and len(takens[0].stmts) == 1
        if plain and (takens[1].succ != takens[0].succ):
            continue
        if rich:
            cands.append((h, sides, takens, plain, (a.name, z.name, lim.name, d, var), exit_))
            continue
        key = (a.name, z.name, lim.name, d, exit_, var, txt, takens[0].succ[0] if plain else None)
        groups.setdefault(key, []).append((h, sides, takens, plain))
    if rich:
        groups = _classes(cands, blocks, D)
    merged = 0
    changed = False
    for key, members in groups.items():
        # the copy most paths reach is the most general one (Round 42b: a copy whose taken
        # block is not fused first; nothing has to be split then)
        members.sort(key=lambda m: ((not m[3]) if rich else 0, -len(m[0].preds), m[0].id))
        h, sides, takens, plain = members[0]
        t0 = takens[0]
        if not plain:
            # [r = counter; <the body's first instruction>] -> [r = counter] ; [<...>]
            tm = structure.Block(max(blocks) + 1)
            tm.stmts = [t0.stmts[0]]
            tm.kind, tm.succ = "goto", [t0.id]
            tm.origin, tm.path = t0.origin, t0.path + "~v"
            blocks[tm.id] = tm
            t0.stmts = t0.stmts[1:]
            t0 = tm
            changed = True
        for sb in sides:
            if sb.succ[0] != t0.id:
                sb.succ = [t0.id, sb.succ[1]]
                changed = True
        for h2, _, _, _ in members[1:]:
            if rich:
                ps, ps2 = _pre_sig(h, D), _pre_sig(h2, D)
                if ps2 == ps:
                    h2.stmts = []           # the kept copy does the same moves
                    h2.kind, h2.cond, h2.succ = "goto", None, [h.id]
                    merged += 1
                    changed = True
                    continue
                if ps:
                    continue                # the kept copy would add its moves to this path
            h2.stmts = h2.stmts[:-1]
            h2.kind, h2.cond, h2.succ = "goto", None, [h.id]
            merged += 1
            changed = True
    if changed:
        # blocks only the replaced copies reached
        seen, todo = {entry}, [entry]
        while todo:
            for x in blocks[todo.pop()].succ:
                if x in blocks and x not in seen:
                    seen.add(x)
                    todo.append(x)
        for bid in [b for b in blocks if b not in seen]:
            del blocks[bid]
        _recompute(blocks)
    return (merged, changed) if rich else merged


def refold_entries(entry, blocks, D):
    """Round 42b (see output/round42/patch_looprefold.py): the folded first test of a numeric
    loop goes back to the loop's header. Returns the number of loops changed."""
    done = 0
    for h in list(blocks.values()):
        if h.id not in blocks or len(h.stmts) != 1:
            continue
        sh = _header_shape(h, blocks, D)
        if sh is None:
            continue
        a, z, lim, d, sides, takens, exit_ = sh
        t0 = takens[0]
        if not all(t.kind == "goto" and len(t.stmts) == 1 and t.succ == t0.succ and isinstance(t.stmts[0], D.Assign)
                   and isinstance(t.stmts[0].target, Reg) and t.stmts[0].target.n == t0.stmts[0].target.n
                   and is_pseudo(t.stmts[0].value, a.name, d) for t in takens):
            continue
        var, body = t0.stmts[0].target.n, t0.succ[0]
        inside = {h.id} | {x.id for x in sides} | {x.id for x in takens}
        if find_prep(h, blocks, D, (z.name, lim.name, a.name), d):
            continue        # the header already has a prep block
        for e in list(blocks.values()):
            if e.id in inside or e.kind != "cond" or len(e.succ) != 2 or e.succ[1] != exit_:
                continue
            cz, c1, cl = _sets(e, z, D), _sets(e, a, D), _sets(e, lim, D)
            if cl is None or cz is None or c1 is None:
                continue
            cz = strip_plus0(cz)
            if not (isinstance(cz, Const) and _num(cz.v) and cz.v != 0 and isinstance(c1, Const) and _num(c1.v)):
                continue
            c0 = c1.v - cz.v
            if c0 + cz.v != c1.v:
                continue
            # the entry's test: the header's first test with the known counter and step sign
            c = e.cond
            if not isinstance(c, Bin):
                continue

            def is_c1(x):
                return is_pseudo(x, a.name, d) or (isinstance(x, Const) and _num(x.v) and x.v == c1.v)

            def is_lim(x):
                return is_pseudo(x, lim.name, d)
            up = cz.v > 0
            if not ((c.op == ("CompareLe" if up else "CompareGe") and is_c1(c.a) and is_lim(c.b))
                    or (c.op == ("CompareGe" if up else "CompareLe") and is_lim(c.a) and is_c1(c.b))):
                continue
            # its taken side: the body, with the loop variable = the counter
            t = blocks.get(e.succ[0])
            if t is None:
                continue
            var_ok = False
            if t.id != body:
                if not (t.kind == "goto" and t.succ == [body] and t.stmts and all(
                        isinstance(x, D.Assign) and isinstance(x.target, Reg) and x.target.n == var
                        and (is_c1(x.value)) for x in t.stmts)):
                    continue
                var_ok = True
            if not var_ok:
                last = None
                for x in e.stmts:
                    if isinstance(x, D.Assign) and isinstance(x.target, Reg) and x.target.n == var:
                        last = x.value
                if not (isinstance(last, Const) and _num(last.v) and last.v == c1.v):
                    continue
            # counter one step back; the header steps and tests it
            idx = [i for i, x in enumerate(e.stmts) if isinstance(x, D.Assign) and is_pseudo(x.target, a.name, d)]
            import copy
            new = []
            for i, x in enumerate(e.stmts):
                if i in idx[:-1]:
                    continue
                if i == idx[-1]:
                    x = copy.copy(x)
                    x.value = Const(c0)
                new.append(x)
            e.stmts = new
            e.kind, e.cond, e.succ = "goto", None, [h.id]
            done += 1
            break
    if done:
        seen, todo = {entry}, [entry]
        while todo:
            for x in blocks[todo.pop()].succ:
                if x in blocks and x not in seen:
                    seen.add(x)
                    todo.append(x)
        for bid in [b for b in blocks if b not in seen]:
            del blocks[bid]
        _recompute(blocks)
    return done


def _sets(b, slot, D):
    """The last value block b gives the loop slot, or None."""
    v = None
    for x in b.stmts:
        if isinstance(x, D.Assign) and is_pseudo(x.target, slot.name, slot.depth):
            v = x.value
    return v


def find_prep(h, blocks, D, names, depth):
    """Predecessor blocks of h (outside the loop) that assign the pseudo prep values."""
    preps = []
    for p in h.preds:
        pb = blocks[p]
        vals = {}
        for s in pb.stmts:
            if isinstance(s, D.Assign) and isinstance(s.target, Pseudo) and s.target.depth == depth:
                vals[s.target.name] = s.value
        if all(n in vals for n in names):
            preps.append((pb, vals))
    return preps


def _pure_moves(pre, D):
    return all(isinstance(s, D.Assign) and isinstance(s.target, (Reg, Pseudo))
               and isinstance(s.value, (Const, Reg, Pseudo)) for s in pre)


def _moves_to_latches(h, pb, pre, blocks):
    """Register moves at the loop head (before the iterator call / counter
    step) run before every header evaluation: once after the prep and at the
    end of every iteration that continues (a new block per back edge, so
    conditional latches work too)."""
    import copy
    import structure
    for lb in [blocks[p] for p in h.preds if p != pb.id]:
        nb = structure.Block(max(blocks) + 1)
        nb.stmts = [copy.copy(s) for s in pre]
        nb.kind = "goto"
        nb.succ = [h.id]
        nb.origin = lb.origin
        blocks[nb.id] = nb
        lb.succ = [nb.id if x == h.id else x for x in lb.succ]
    _recompute(blocks)


def try_numeric(h, blocks, D):
    if h.kind != "cond" or not h.stmts:
        return False
    # register resets Luraph puts before the counter step (`r2 = nil`)
    pre = h.stmts[:-1]
    s = h.stmts[-1]
    if not (isinstance(s, D.Assign) and is_pseudo(s.target) and isinstance(s.value, Bin) and s.value.op == "Add"
            and is_pseudo(s.value.a, s.target.name, s.target.depth) and is_pseudo(s.value.b)):
        return False
    if not os.environ.get("DEVIRT_NO_LOOP_UNIFY"):
        if not os.environ.get("DEVIRT_NO_LOOP_UNIFY2"):
            _join_move_preds(h, blocks, D)
        _skip_empty_preds(h, blocks)
    if not _pure_moves(pre, D):
        # a loop whose body never comes back (it always returns): no back
        # edge, so the prep and the header are one straight-line block. It
        # runs at most once: plain ifs on the prep values, not a `for` (the
        # structurer copies a latch-less for loop without end)
        return _run_once_for(h, s, blocks, D)
    a, z = s.target, s.value.b
    d = a.depth
    c = h.cond
    if not (isinstance(c, Bin) and c.op == "CompareLe" and is_pseudo(c.a, z.name, d) and isinstance(c.b, Const)
            and c.b.v == 0):
        return False
    body = exit_ = var = None
    for side in h.succ:
        sb = blocks[side]
        if sb.kind != "cond" or sb.stmts:
            return False
        cc, t, e = _side_test(sb)
        if not (isinstance(cc, Bin) and cc.op in ("CompareGe", "CompareLe") and is_pseudo(cc.a, a.name, d)
                and is_pseudo(cc.b)) or t not in blocks or e not in blocks or t == e:
            return False
        lim = cc.b
        t, e = blocks[t], blocks[e]
        if not (t.kind == "goto" and len(t.stmts) == 1 and isinstance(t.stmts[0], D.Assign)
                and isinstance(t.stmts[0].target, Reg) and is_pseudo(t.stmts[0].value, a.name, d)):
            return False
        if var is not None and (var != t.stmts[0].target.n or body != t.succ[0] or exit_ != e.id):
            return False
        var, body, exit_ = t.stmts[0].target.n, t.succ[0], e.id
    preps = find_prep(h, blocks, D, (z.name, lim.name, a.name), d)
    if len(preps) > 1:
        names = (z.name, lim.name, a.name)
        nb = join_preps(h, blocks, [pb for pb, _ in preps],
                        lambda x: isinstance(x, D.Assign) and is_pseudo(x.target, None, d) and x.target.name in names)
        if nb is not None:
            preps = find_prep(h, blocks, D, names, d)
    if len(preps) != 1:
        return False
    pb, vals = preps[0]
    start = vals[a.name]
    step = strip_plus0(vals[z.name])
    limit = strip_plus0(vals[lim.name])
    # start - Z  ->  start (LPH_JIT loops compute start - step before the
    # push: the step's expression, or both folded to constants)
    if isinstance(start, Bin) and start.op == "Sub" and (is_pseudo(start.b, z.name, d) or
                                                        _same(start.b, step)):
        start = start.a
    elif isinstance(start, Const) and isinstance(step, Const) and _num(start.v) and _num(step.v):
        start = Const(start.v + step.v)
    else:
        return False
    if not os.environ.get("DEVIRT_NO_LOOP_UNIFY2") and _raw_latch(h, body, a, d, blocks, D):
        return False
    if os.environ.get("DEVIRT_NUMLOOP_DEBUG"):
        print("[numloop] B%s -> for: body %s exit %s" % (h.id, body, exit_), file=sys.stderr)
        _dump(h, blocks, 2)
    for side in h.succ:
        sb = blocks[side]
        for x in sb.succ:
            blocks.pop(x, None) if blocks.get(x) is not None and blocks[x].kind == "goto" and \
                blocks[x].succ == [body] else None
        blocks.pop(side, None)
    h.stmts = []
    h.kind = "for"
    h.cond = None
    h.succ = [body, exit_]
    lst = LoopExprs([start, limit, step])
    h.values = (var, lst)
    place_prep(pb, lst, D, lambda s: isinstance(s, D.Assign) and isinstance(s.target, Pseudo)
               and s.target.depth == d and s.target.name in (z.name, lim.name, a.name))
    _recompute(blocks)
    if pre:
        import copy
        _moves_to_latches(h, pb, pre, blocks)
        pb.stmts += [copy.copy(x) for x in pre]
    return True


def _join_move_preds(h, blocks, D):
    """[... prep] -> [plain moves] -> header: the moves go to the end of the block before them
    (find_prep looks for the prep values in the header's direct predecessors)."""
    hit = False
    for p in list(h.preds):
        e = blocks.get(p)
        if e is None or e is h or e.kind != "goto" or not e.stmts or e.succ != [h.id] or len(e.preds) != 1:
            continue
        q = blocks.get(e.preds[0])
        if q is None or q is e or q is h or q.kind != "goto" or q.succ != [e.id] or not _pure_moves(e.stmts, D):
            continue
        q.stmts = q.stmts + e.stmts
        q.succ = [h.id]
        del blocks[e.id]
        hit = True
    if hit:
        _recompute(blocks)


def _raw_latch(h, body, a, d, blocks, D):
    """Another block steps the same counter and is reached from the body of header h without
    passing h, a prep or a pop of that counter: a copy of h that was not merged into it."""
    seen, todo = {body}, [body]
    while todo:
        b = blocks[todo.pop()]
        own = [x for x in b.stmts if isinstance(x, D.Assign) and is_pseudo(x.target, a.name, d)]
        if any(not _is_step(x, D) for x in own):
            continue        # the counter is set again: another loop (or this one was left)
        if own:
            return True
        for x in b.succ:
            if x != h.id and x in blocks and x not in seen:
                seen.add(x)
                todo.append(x)
    return False


def _run_once_for(h, s, blocks, D):
    """try_numeric's header with the prep in the same block: substitute the
    prep values (start, limit, step) for the VM's loop slots in the header
    and its two compare blocks. Returns False (not a `for`)."""
    d = s.target.depth
    vals = {x.target.name: x.value for x in h.stmts[:-1]
            if isinstance(x, D.Assign) and is_pseudo(x.target, None, d)}
    a, z = s.target.name, s.value.b.name
    if a not in vals or z not in vals:
        return False
    step, start = strip_plus0(vals[z]), vals[a]
    if not (isinstance(start, Bin) and start.op == "Sub" and is_pseudo(start.b, z, d)):
        return False
    sub = {nm: strip_plus0(v) for nm, v in vals.items()}
    sub[a], sub[z] = start.a, step
    import codegen

    def fn(x):
        return sub.get(x.name) if isinstance(x, Pseudo) and x.depth == d and x.name in sub else None
    h.stmts = [x for x in h.stmts[:-1] if not (isinstance(x, D.Assign) and is_pseudo(x.target, None, d))]
    h.cond = codegen.map_expr(h.cond, fn)
    for side in h.succ:
        sb = blocks[side]
        if sb.cond is not None:
            sb.cond = codegen.map_expr(sb.cond, fn)
        for t in sb.succ:
            for st in blocks[t].stmts:
                if isinstance(st, D.Assign):
                    st.value = codegen.map_expr(st.value, fn)
    def const_of(x):
        # a register the block set to a constant (`r9 = 182`) before the prep
        if isinstance(x, Reg):
            for st in reversed(h.stmts):
                if isinstance(st, D.Assign) and isinstance(st.target, Reg) and st.target.n == x.n:
                    return st.value if isinstance(st.value, Const) else None
        return x
    if os.environ.get("DEVIRT_NUMLOOP_DEBUG"):
        print("[numloop] run-once B%s" % h.id, file=sys.stderr)
        _dump(h, blocks, 2)
    cmp = _side_test(blocks[h.succ[0]])[0]
    lim, step, first = const_of(getattr(cmp, "b", None)), const_of(step), const_of(start.a)
    if all(isinstance(x, Const) and _num(x.v) for x in (first, step, lim)):
        # constant bounds: whether it runs is known (`for i = 1, 182`)
        side = blocks[h.succ[0] if step.v <= 0 else h.succ[1]]
        runs = first.v >= lim.v if step.v <= 0 else first.v <= lim.v
        _, t_, e_ = _side_test(side)
        sides_ = set(h.succ)
        h.kind, h.cond, h.succ = "goto", None, [t_ if runs else e_]
        if not os.environ.get("DEVIRT_NO_NEG_LOOP"):
            # Round 50: the tests are decided; what only they reached goes with them
            todo_ = [x for x in sides_ if x in blocks and x not in h.succ and set(blocks[x].preds) <= {h.id}]
            gone_ = set()
            while todo_:
                x = todo_.pop()
                if x not in blocks or x == h.id:
                    continue
                nxt_ = list(blocks[x].succ)
                blocks.pop(x)
                gone_.add(x)
                for y in nxt_:
                    if y in blocks and y != h.id and y not in h.succ and not (set(blocks[y].preds) - gone_):
                        todo_.append(y)
        _recompute(blocks)
    elif isinstance(step, Const) and _num(step.v) and not os.environ.get("DEVIRT_NO_NEG_LOOP"):
        # Round 50: a constant step: which of the two limit tests applies is known
        keep, dead = (h.succ[0], h.succ[1]) if step.v <= 0 else (h.succ[1], h.succ[0])
        h.kind, h.cond, h.succ = "goto", None, [keep]
        if dead != keep and set(blocks[dead].preds) <= {h.id}:
            blocks.pop(dead)        # (the other test: nothing else reaches it)
        _recompute(blocks)
    return False


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _same(a, b):
    import ir
    return ir.fmt_expr(a) == ir.fmt_expr(b)


def strip_plus0(e):
    if isinstance(e, Bin) and e.op == "Add" and isinstance(e.b, Const) and e.b.v == 0:
        return e.a
    return e


def try_generic(h, blocks, D):
    if h.kind != "cond" or not h.stmts or not isinstance(h.stmts[-1], D.CallStmt):
        return False
    call = h.stmts[-1]
    # register moves before the iterator call (Luraph resets registers there)
    # run before every call: equivalently once before the loop and at the end
    # of every iteration that continues (the latches), as long as they are pure
    pre = h.stmts[:-1]
    if not _pure_moves(pre, D):
        if os.environ.get("DEVIRT_LOOP_DEBUG"):
            print("[forin] header %s: statements before the iterator call are not pure moves: %s" % (
                h.id, [type(x).__name__ for x in pre]), file=sys.stderr)
        return False
    if not (is_pseudo(call.fn, "a") or is_pseudo(call.fn)) or call.args.items or call.args.tail is not None:
        return False
    it = call.fn
    from luasym import Un
    if isinstance(h.cond, Un) and h.cond.op == "Not" and isinstance(h.cond.a, TempVal) and \
            h.cond.a.t == call.t and h.cond.a.i == 1 and len(h.succ) == 2 and \
            not os.environ.get("DEVIRT_NO_NOT_FORIN"):
        # v14.x: `R, r, s = B(); if not R then <exit> else <body> end`
        h.cond = h.cond.a
        h.succ = [h.succ[1], h.succ[0]]
    if not (isinstance(h.cond, TempVal) and h.cond.t == call.t and h.cond.i == 1):
        if os.environ.get("DEVIRT_LOOP_DEBUG"):
            import ir
            print("[forin] header %s: condition %s is not the call's first result" % (
                h.id, ir.fmt_expr(h.cond) if h.cond is not None else None), file=sys.stderr)
        return False
    bb = blocks[h.succ[0]]
    vars_ = []
    rest = []
    for s in bb.stmts:
        if not rest and isinstance(s, D.Assign) and isinstance(s.target, Reg) and isinstance(s.value, TempVal) \
                and s.value.t == call.t and s.value.i == len(vars_) + 2:
            vars_.append(s.target.n)
        else:
            rest.append(s)
    if not vars_:
        return False
    # the rest of the body must not use the temp any more
    preps = []
    for p in h.preds:
        pb = blocks[p]
        for s in pb.stmts:
            if isinstance(s, D.Assign) and isinstance(s.target, Pseudo) and s.target.name == it.name and \
                    s.target.depth == it.depth and isinstance(s.value, D.GenIter):
                preps.append((pb, s))
    if not preps:
        if not _pull_prep_forward(h, blocks, D, it) and not os.environ.get("DEVIRT_NO_MERGE_PREP"):
            _pull_prep_through_merge(h, blocks, D, it)
        for p in h.preds:
            pb = blocks[p]
            if pb.stmts and isinstance(pb.stmts[-1], D.Assign) and isinstance(pb.stmts[-1].target, Pseudo) \
                    and pb.stmts[-1].target.name == it.name and pb.stmts[-1].target.depth == it.depth \
                    and isinstance(pb.stmts[-1].value, D.GenIter):
                preps.append((pb, pb.stmts[-1]))
    if len(preps) > 1:
        def is_it(x):
            return isinstance(x, D.Assign) and isinstance(x.target, Pseudo) and x.target.name == it.name \
                and x.target.depth == it.depth and isinstance(x.value, D.GenIter)
        nb = join_preps(h, blocks, [pb for pb, _ in preps], is_it)
        if nb is not None:
            preps = [(nb, nb.stmts[-1])]
    if len(preps) != 1:
        if os.environ.get("DEVIRT_LOOP_DEBUG"):
            print("[forin] header %s (%s): %d preps among preds %s: %s" % (
                h.id, getattr(it, "name", "?"), len(preps), sorted(h.preds),
                [[type(s).__name__ + ":" + getattr(getattr(s, "target", None), "name", "") for s in blocks[p].stmts][-4:]
                 for p in h.preds]), file=sys.stderr)
            if os.environ.get("DEVIRT_LOOP_DUMP"):
                _dump(h, blocks)
        return False
    pb, ps = preps[0]
    args = ps.value.args
    # drop the VM object (when the build passes it: GenIter.has_vm)
    skip = 1 if getattr(ps.value, "has_vm", True) else 0
    items = list(args.items[skip:]) if args is not None else []
    if pre:
        # the iterator expressions are evaluated before the moves (loop prep first)
        written = {s.target.n for s in pre if isinstance(s.target, Reg)}
        if any(isinstance(x, Reg) and x.n in written for e in (args.items if args else []) for x in _walk(e)):
            return False
    bb.stmts = rest
    if pre:
        _moves_to_latches(h, pb, pre, blocks)
    h.stmts = []
    h.kind = "forin"
    h.cond = None
    if args is not None and args.tail is not None:
        import codegen
        items.append(codegen.TailRef(args.tail))      # for k, v in pairs(t): f, s, ctl from a call
    lst = LoopExprs(items)
    h.values = (vars_, lst)
    place_prep(pb, lst, D, lambda s: s is ps)
    if pre:
        import copy
        pb.stmts += [copy.copy(s) for s in pre]
    elif not os.environ.get("DEVIRT_NO_HEADER_COPIES"):
        _merge_header_copies(h, bb, vars_, it, blocks, D)
    return True


def _merge_header_copies(h, bb, vars_, it, blocks, D):
    """Copies of a generic for's header at the end of `continue` paths
    (`T' = f() if T'[1] then rA = T'[2] ... <body block> else goto EXIT`): the
    same as jumping back to the header. Redirect them to h.

    The copied body block cb must do what the header's body block bb does:
    the loop-variable stores (all, or a subset when the copy's dead stores
    were dropped: `for _, v in ...`), then the same statements, condition
    and successors (Luraph duplicates the start of the body too, e.g. the
    `if v == skip then continue end` test). DEVIRT_NO_PARTIAL_HEADER_COPIES=1
    keeps the old rule (bb must be a plain `goto`, cb exactly the stores)."""
    import ir
    dbg = os.environ.get("DEVIRT_LOOP_DEBUG")
    strict = os.environ.get("DEVIRT_NO_PARTIAL_HEADER_COPIES")
    if strict and (bb.stmts or len(bb.succ) != 1):
        return 0
    exit_ = h.succ[1]
    rest_h = [ir.fmt_stmt(x) for x in bb.stmts]
    cond_h = ir.fmt_expr(bb.cond) if bb.cond is not None else None
    n = 0
    for c in list(blocks.values()):
        if c is h or c.kind != "cond" or not c.stmts or not isinstance(c.stmts[-1], D.CallStmt):
            if dbg and c.stmts and isinstance(c.stmts[-1], D.CallStmt) and isinstance(c.stmts[-1].fn, Pseudo):
                print("[forin]   block %s kind %s calls %s (header %s)" % (c.id, c.kind, ir.fmt_expr(c.stmts[-1].fn), h.id),
                      file=sys.stderr)
            continue
        call = c.stmts[-1]
        if not is_pseudo(call.fn, it.name, it.depth) or call.args.items or call.args.tail is not None:
            if dbg and isinstance(call.fn, Pseudo):
                print("[forin]   call %s in %s vs header %s %s%s" % (ir.fmt_expr(call.fn), c.id, h.id, it.name, it.depth),
                      file=sys.stderr)
            continue
        lead = c.stmts[:-1]
        if lead and not strict and not os.environ.get("DEVIRT_NO_LOOP_POPS") and all(
                isinstance(st, D.Assign) and isinstance(st.target, Pseudo) and st.target.depth > it.depth
                and isinstance(st.value, (Pseudo, Const)) for st in lead):
            # (an inner loop just ended: Luraph pops its loop-stack slot,
            # `d_2 = d_1 __2 = __1 y_2 = y_1`; dead once this loop goes on)
            lead = []
        if lead and (strict or any(isinstance(x, Pseudo) and x.name == it.name
                                   for st in lead for x in _walk(st))):
            # (strict: the old rule) / the prep of the loop itself (first call peeled)
            if dbg:
                print("[forin]   copy %s of header %s: lead %s" % (c.id, h.id, [ir.fmt_stmt(x) for x in lead]),
                      file=sys.stderr)
            continue
        if not (isinstance(c.cond, TempVal) and c.cond.t == call.t and c.cond.i == 1) or c.succ[1] != exit_:
            if dbg:
                print("[forin]   copy %s of header %s: exit %s/%s" % (c.id, h.id, c.succ, exit_), file=sys.stderr)
            continue
        cb = blocks.get(c.succ[0])
        if cb is None or len(cb.preds) != 1 or cb.id == bb.id:
            if dbg:
                print("[forin]   copy %s of header %s: body %s preds %s" % (
                    c.id, h.id, c.succ[0], cb.preds if cb else None), file=sys.stderr)
            continue
        nv = 0
        while nv < len(cb.stmts) and isinstance(cb.stmts[nv], D.Assign) and isinstance(cb.stmts[nv].target, Reg) \
                and isinstance(cb.stmts[nv].value, TempVal) and cb.stmts[nv].value.t == call.t:
            nv += 1
        stores, rest = cb.stmts[:nv], cb.stmts[nv:]
        if strict:
            ok = cb.kind == "goto" and cb.succ == list(bb.succ) and not rest \
                and _header_copy_vars(stores, call, vars_, D, strict=True)
        else:
            ok = (cb.kind == bb.kind and list(cb.succ) == list(bb.succ)
                  and (ir.fmt_expr(cb.cond) if cb.cond is not None else None) == cond_h
                  and [ir.fmt_stmt(x) for x in rest] == rest_h
                  and _header_copy_vars(stores, call, vars_, D))
            if ok and any(isinstance(x, TempVal) and x.t == call.t
                          for st in rest for x in _walk(st)):
                ok = False      # the rest still reads the copy's call results
        if not ok:
            if dbg:
                print("[forin]   copy %s of header %s differs: kind %s/%s succ %s/%s rest %d/%d stores %d/%d" % (
                    c.id, h.id, cb.kind, bb.kind, list(cb.succ), list(bb.succ), len(rest), len(rest_h),
                    len(stores), len(vars_)), file=sys.stderr)
            continue
        if lead:
            # the end of the loop body runs first (Luraph appended the
            # header copy to the body's last block): keep it as a latch
            c.stmts = lead
            c.kind, c.cond, c.succ = "goto", None, [h.id]
        else:
            for p in c.preds:
                pb = blocks[p]
                pb.succ = [h.id if x == c.id else x for x in pb.succ]
            blocks.pop(c.id, None)
        blocks.pop(cb.id, None)
        _recompute(blocks)
        n += 1
    if n and dbg:
        print("[forin]   merged %d header copies into %s" % (n, h.id), file=sys.stderr)
    return n


def _header_copy_vars(stores, call, vars_, D, strict=False):
    """`stores` assign the loop variables from the copied iterator call: all
    of them in order, or (not strict) a non-empty subset in increasing order
    (the copy's dead loop-variable stores were dropped). Jumping to the real
    header writes every loop variable, which is the same: they are fresh on
    each iteration."""
    def ok(s, i):
        return (isinstance(s, D.Assign) and isinstance(s.target, Reg) and 0 <= i < len(vars_)
                and s.target.n == vars_[i] and isinstance(s.value, TempVal) and s.value.t == call.t
                and s.value.i == i + 2)
    if len(stores) == len(vars_) and all(ok(s, i) for i, s in enumerate(stores)):
        return True
    if strict or not stores or len(stores) > len(vars_):
        return False
    last = -1
    for s in stores:
        i = s.value.i - 2
        if i <= last or not ok(s, i):
            return False
        last = i
    return True


def _pull_prep_forward(h, blocks, D, it):
    """The prep of a generic for some blocks before its header: Luraph's
    shuffled code layout leaves straight-line blocks (register resets) in
    between. Move `it = geniter(...)` to the end of the header's predecessor
    when every block on the way has that one path and does not write the
    iterator's registers or read the loop state."""
    def is_it(x):
        return isinstance(x, D.Assign) and isinstance(x.target, Pseudo) and x.target.name == it.name \
            and x.target.depth == it.depth and isinstance(x.value, D.GenIter)
    for p in h.preds:
        chain = []
        cur = blocks.get(p)
        found = None
        for _ in range(32):
            if cur is None:
                break
            hit = [s for s in cur.stmts if is_it(s)]
            if hit:
                found = hit[-1]
                break
            if len(cur.preds) != 1 or len(cur.succ) != 1 or cur.id == h.id:
                if os.environ.get("DEVIRT_LOOP_DEBUG"):
                    print("[forin]   chain stop at %s: preds %s succ %s kind %s stmts %d" % (
                        cur.id, sorted(cur.preds), list(cur.succ), cur.kind, len(cur.stmts)), file=sys.stderr)
                break
            chain.append(cur)
            cur = blocks.get(next(iter(cur.preds)))
        if found is None or not chain:
            continue
        src = cur
        # the prep must be the last thing its block does that matters
        after = src.stmts[src.stmts.index(found) + 1:]
        regs = {x.n for a in (found.value.args.items if found.value.args else []) for x in _walk(a)
                if isinstance(x, Reg)}
        ok = len(src.succ) == 1
        for b in [None] + chain:
            stmts = after if b is None else b.stmts
            for s in stmts:
                if not isinstance(s, D.Assign) or isinstance(s.target, Pseudo):
                    ok = False
                    break
                if isinstance(s.target, Reg) and s.target.n in regs:
                    ok = False
                    break
                if any(isinstance(x, Pseudo) and x.name == it.name for x in _walk(s.value)):
                    ok = False
                    break
            if not ok:
                break
        if not ok:
            continue
        src.stmts.remove(found)
        chain[0].stmts.append(found)
        return True
    return False


def _unpeel_generic(blocks, D):
    """A generic for whose first iterator call was copied into the prep
    block (the walk reached the header with a different front end state the
    first time):
        P:  ... ; f = geniter(...) ; T = f()   if T[1] -> B else E
        B:  rA = T[2] ; rB = T[3] ; goto X
        H:  pure moves ; T' = f()              if T'[1] -> B' else E
        B': rA = T'[2] ; rB = T'[3] ; goto X
    P's call is H's call: drop it and jump from P to H (B goes away)."""
    def call_of(b):
        if b.kind != "cond" or not b.stmts or not isinstance(b.stmts[-1], D.CallStmt):
            return None
        c = b.stmts[-1]
        if not is_pseudo(c.fn) or c.args.items or c.args.tail is not None:
            return None
        if not (isinstance(b.cond, TempVal) and b.cond.t == c.t and b.cond.i == 1):
            return None
        return c

    def vars_of(b, t):
        if b.kind != "goto" or len(b.succ) != 1:
            return None
        out = []
        for s in b.stmts:
            if not (isinstance(s, D.Assign) and isinstance(s.target, Reg) and isinstance(s.value, TempVal)
                    and s.value.t == t):
                return None
            out.append((s.target.n, s.value.i))
        return (tuple(out), b.succ[0]) if out else None

    heads = {}
    for b in blocks.values():
        c = call_of(b)
        if c is not None and len(b.stmts) >= 1 and _pure_moves(b.stmts[:-1], D):
            heads.setdefault((c.fn.name, c.fn.depth), []).append(b)
    n = 0
    for p in list(blocks.values()):
        c = call_of(p)
        if c is None or len(p.stmts) < 2:
            continue
        gi = len(p.stmts) - 2
        if LOOPFIX or not os.environ.get("DEVIRT_NO_UNPEEL_SKIP"):
            # other VM loop slots set between the geniter and the call (`J_1 = 2`)
            # (Round 43, Luraph 15.2: on by default for constant stores; LOOPFIX: any store)
            while gi > 0 and isinstance(p.stmts[gi], D.Assign) and isinstance(p.stmts[gi].target, Pseudo)                     and not (p.stmts[gi].target.name == c.fn.name and p.stmts[gi].target.depth == c.fn.depth)                     and (LOOPFIX or isinstance(p.stmts[gi].value, Const)):
                gi -= 1
        g = p.stmts[gi]
        if not (isinstance(g, D.Assign) and is_pseudo(g.target, c.fn.name, c.fn.depth)
                and isinstance(g.value, D.GenIter)):
            continue
        b = blocks.get(p.succ[0])
        if b is None or len(b.preds) != 1:
            continue
        vb = vars_of(b, c.t)
        if vb is None:
            continue
        cands = []
        for h in heads.get((c.fn.name, c.fn.depth), []):
            if h is p or h.stmts[:-1]:
                continue        # (moves before the call would also have to run before the first one)
            bh = blocks.get(h.succ[0])
            if bh is None or h.succ[1] != p.succ[1]:
                continue
            if vars_of(bh, h.stmts[-1].t) == vb:
                cands.append(h)
        if not cands and not os.environ.get("DEVIRT_NO_SPLIT_PEELED"):
            # no clean header block exists: every iterator call is a copy
            # (the peeled first one here, the others at the end of the body).
            # Split the first call off into its own header block; the body-end
            # copies are merged into it later (_merge_header_copies)
            import structure
            nh = structure.Block(max(blocks) + 1)
            nh.stmts = [p.stmts.pop()]
            nh.kind, nh.cond, nh.succ = "cond", p.cond, list(p.succ)
            nh.origin, nh.path = p.origin, getattr(p, "path", None)
            p.kind, p.cond, p.succ = "goto", None, [nh.id]
            blocks[nh.id] = nh
            _recompute(blocks)
            n += 1
            continue
        if len(cands) != 1:
            continue
        h = cands[0]
        p.stmts.pop()
        p.kind, p.cond, p.succ = "goto", None, [h.id]
        blocks.pop(b.id, None)
        _recompute(blocks)
        n += 1
    if n and os.environ.get("DEVIRT_LOOP_DEBUG"):
        print("[forin] unpeeled %d first iterator calls" % n, file=sys.stderr)
    return n


def _pull_prep_through_merge(h, blocks, D, it):
    """The prep of a generic for before a block where the loop's `continue`
    edges join (the latch shares the register resets on the way to the
    header): walking back from the header, exactly one path reaches
    `it = geniter(...)` and every other path comes back to the header
    (a latch). Copy the blocks between the prep and the header for the prep
    path (tail duplication), then move the prep to the end of that copy, so
    the header has one prep predecessor and the old blocks stay latches."""
    import copy
    import structure

    def is_it(x):
        return isinstance(x, D.Assign) and isinstance(x.target, Pseudo) and x.target.name == it.name \
            and x.target.depth == it.depth and isinstance(x.value, D.GenIter)
    FAIL, LOOP = "fail", "loop"
    budget = [400]
    memo = {}

    def back(bid, onstack):
        # -> FAIL | LOOP | [src, b1, ..., bk] (bk: a predecessor of h)
        if bid == h.id:
            return LOOP
        if bid in memo:
            return memo[bid]
        if bid in onstack or budget[0] <= 0:
            return FAIL if budget[0] <= 0 else LOOP     # a cycle not through h: nothing new on it
        budget[0] -= 1
        b = blocks.get(bid)
        if b is None:
            return FAIL
        if any(is_it(s) for s in b.stmts):
            memo[bid] = [b]
            return memo[bid]
        if not b.preds:
            memo[bid] = FAIL
            return FAIL
        onstack.add(bid)
        res = [back(p, onstack) for p in b.preds]
        onstack.discard(bid)
        paths = [r for r in res if isinstance(r, list)]
        if FAIL in res or len(paths) > 1:
            out = FAIL
        elif paths:
            out = paths[0] + [b]
        else:
            out = LOOP
        memo[bid] = out
        return out

    res = [back(p, set()) for p in h.preds]
    paths = [r for r in res if isinstance(r, list)]
    if FAIL in res or len(paths) != 1 or len(paths[0]) < 2:
        if os.environ.get("DEVIRT_LOOP_DEBUG"):
            print("[forin]   merge pull failed at %s: %s" % (h.id, [r if isinstance(r, str) else [x.id for x in r]
                                                              for r in res]), file=sys.stderr)
        return False
    path = paths[0]
    src, chain = path[0], path[1:]
    found = [s for s in src.stmts if is_it(s)][-1]
    after = src.stmts[src.stmts.index(found) + 1:]
    regs = {x.n for a in (found.value.args.items if found.value.args else []) for x in _walk(a)
            if isinstance(x, Reg)}
    if len(src.succ) != 1 or src.succ[0] != chain[0].id:
        return False
    for i, b in enumerate(chain):
        if b.id == h.id or len(b.succ) != 1 or b.succ[0] != (chain[i + 1].id if i + 1 < len(chain) else h.id):
            return False
    for stmts in [after] + [b.stmts for b in chain]:
        for s in stmts:
            if not isinstance(s, D.Assign) or isinstance(s.target, Pseudo):
                return False
            if isinstance(s.target, Reg) and s.target.n in regs:
                return False
            if any(isinstance(x, Pseudo) and x.name == it.name for x in _walk(s.value)):
                return False
    # copy every chain block from the first one that something else jumps to
    first_shared = next((i for i, b in enumerate(chain) if len(b.preds) > 1), None)
    if first_shared is None:
        return False
    copies = []
    nid = max(blocks) + 1
    for b in chain[first_shared:]:
        nb = structure.Block(nid)
        nid += 1
        nb.stmts = [copy.copy(s) for s in b.stmts]
        nb.kind = "goto"
        nb.succ = [h.id]
        nb.origin = b.origin
        nb.path = getattr(b, "path", "")
        blocks[nb.id] = nb
        copies.append(nb)
    for a, b in zip(copies, copies[1:]):
        a.succ = [b.id]
    before = chain[first_shared - 1] if first_shared > 0 else src
    before.succ = [copies[0].id if x == chain[first_shared].id else x for x in before.succ]
    src.stmts.remove(found)
    copies[-1].stmts.append(found)
    _recompute(blocks)
    if os.environ.get("DEVIRT_LOOP_DEBUG"):
        print("[forin]   merge pull at %s: prep %s, copied %s" % (h.id, src.id, [b.id for b in chain[first_shared:]]),
              file=sys.stderr)
    return True


def _dump(h, blocks, radius=3):
    import ir
    seen = {h.id}
    fr = [h.id]
    for _ in range(radius):
        nf = []
        for b in fr:
            for x in list(blocks[b].preds) + list(blocks[b].succ):
                if x in blocks and x not in seen:
                    seen.add(x)
                    nf.append(x)
        fr = nf
    for b in sorted(seen):
        bb = blocks[b]
        print("   B%s %s preds=%s succ=%s cond=%s" % (b, bb.kind, sorted(bb.preds), bb.succ,
                                                    ir.fmt_expr(bb.cond) if bb.cond is not None else ""), file=sys.stderr)
        for st in bb.stmts:
            print("      " + ir.fmt_stmt(st)[:160], file=sys.stderr)


def _walk(e):
    st = [e]
    while st:
        x = st.pop()
        yield x
        if hasattr(x, "__dict__"):
            st += [v for v in x.__dict__.values() if hasattr(v, "__dict__") and not isinstance(v, type)]


class LoopExprs(list):
    """The expressions of a for header (start, limit, step / the iterator
    triple). They are evaluated once, before the loop: the prep block holds a
    ForPrep statement that owns them (uses, renaming, inlining), the header
    keeps this same list for rendering."""


_PREP_DONE = {}


def place_prep(pb, lst, D, is_prep):
    """Put ForPrep(lst) in the prep block after its last loop-prep statement."""
    at = None
    for i, s in enumerate(pb.stmts):
        if is_prep(s):
            at = i
            _PREP_DONE[id(s)] = s
    pb.stmts.insert(len(pb.stmts) if at is None else at + 1, D.ForPrep(lst))


def join_preps(h, blocks, pbs, is_prep):
    """Several predecessors of loop header h end with the same prep
    statements (the header was reached with two front end states, merged
    later): move the prep into one new block that they all go to. Returns
    that block, or None if the preps differ or are not the blocks' last
    statements before a plain jump to h."""
    import ir
    import structure
    tails = []
    for pb in pbs:
        if pb.kind != "goto" or pb.succ != [h.id]:
            return None
        k = len(pb.stmts)
        while k > 0 and is_prep(pb.stmts[k - 1]):
            k -= 1
        if k == len(pb.stmts) or any(is_prep(x) for x in pb.stmts[:k]):
            return None
        tails.append(k)
    texts = {tuple(ir.fmt_stmt(x) for x in pb.stmts[k:]) for pb, k in zip(pbs, tails)}
    if len(texts) != 1:
        return None
    nb = structure.Block(max(blocks) + 1)
    nb.stmts = list(pbs[0].stmts[tails[0]:])
    nb.kind = "goto"
    nb.succ = [h.id]
    nb.origin = pbs[0].origin
    blocks[nb.id] = nb
    for pb, k in zip(pbs, tails):
        del pb.stmts[k:]
        pb.succ = [nb.id]
    _recompute(blocks)
    return nb


def _num_sig(x, blocks, D, cls=None):
    """Key of a block that ends in a numeric for's counter step and test
    (`a = a + z; if z <= 0 then (a >= lim) else (a <= lim)`, both sides
    leading to `var = a; BODY` or EXIT), or None. Returns
    (key, sides, tblocks)."""
    if x.kind != "cond" or not x.stmts or len(x.succ) != 2:
        return None
    s = x.stmts[-1]
    if not (isinstance(s, D.Assign) and is_pseudo(s.target) and isinstance(s.value, Bin) and s.value.op == "Add"
            and is_pseudo(s.value.a, s.target.name, s.target.depth) and is_pseudo(s.value.b)):
        return None
    a, z = s.target, s.value.b
    c = x.cond
    if not (isinstance(c, Bin) and c.op == "CompareLe" and is_pseudo(c.a, z.name, a.depth) and isinstance(c.b, Const)
            and c.b.v == 0):
        return None
    import ir
    body = exit_ = var = lim = None
    extra = ()
    tbl = []
    for side in x.succ:
        sb = blocks.get(side)
        if sb is None or sb.kind != "cond" or sb.stmts or len(sb.succ) != 2:
            return None
        cc = sb.cond
        if not (isinstance(cc, Bin) and cc.op in ("CompareGe", "CompareLe") and is_pseudo(cc.a, a.name, a.depth)
                and is_pseudo(cc.b)):
            return None
        if lim is not None and lim != cc.b.name:
            return None
        lim = cc.b.name
        t, e = blocks.get(sb.succ[0]), blocks.get(sb.succ[1])
        if t is None or e is None:
            return None
        if not (t.kind == "goto" and t.stmts and isinstance(t.stmts[0], D.Assign)
                and isinstance(t.stmts[0].target, Reg) and is_pseudo(t.stmts[0].value, a.name, a.depth)):
            return None
        # the first statements of the body can sit after the variable store
        ex = tuple(ir.fmt_stmt(q) for q in t.stmts[1:])
        tgt = t.succ[0]
        seen_ = set()
        while tgt in blocks and tgt not in seen_ and blocks[tgt].kind == "goto" and not blocks[tgt].stmts                 and len(blocks[tgt].succ) == 1:
            seen_.add(tgt)
            tgt = blocks[tgt].succ[0]
        ec = cls[e.id] if cls is not None else e.id
        if var is not None and (var != t.stmts[0].target.n or body != tgt or ex != extra or exit_ != ec):
            return None
        var, body, exit_, extra = t.stmts[0].target.n, tgt, ec, ex
        tbl += [sb.id, t.id]
    return (a.name, a.depth, z.name, lim, var, body, exit_, extra), list(x.succ), tbl


def _behaviour_classes(blocks, D):
    """Blocks that behave the same (same statements and condition, bisimilar
    successors), whatever instruction they came from. Blocks that mention a
    call temp only match themselves (the temp's definition is elsewhere)."""
    import structure
    ids, cls = {}, {}
    for bid, b in blocks.items():
        parts = [b.kind] + [D.fmt_stmt(x) for x in b.stmts]
        if b.cond is not None:
            parts.append("? " + D.fmt_expr(b.cond))
        if b.values is not None:
            parts.append("ret " + D.fmt_multi(b.values))
        if b.error:
            parts.append("err " + b.error)
        sig = chr(10).join(parts)
        if structure._TEMP_RE.search(sig):
            sig = ("own", bid)
        cls[bid] = ids.setdefault(sig, len(ids))
    return structure._refine(blocks, cls, len(ids))


def _unpeel_numeric(blocks, D, entry=None):
    """A numeric for whose header was copied onto the body's tail (and onto
    the prep, with the first test folded in): every copy ends in the same
    `a = a + z` + test. Cut the copies off their blocks and send all of them
    to one header block, which is the canonical `prep -> header -> body ->
    header` shape try_numeric knows."""
    cands = [b for b in blocks.values() if _num_sig(b, blocks, D, None) is not None or
             (b.kind == "cond" and b.stmts and isinstance(b.stmts[-1], D.Assign)
              and is_pseudo(b.stmts[-1].target) and isinstance(b.stmts[-1].value, Bin))]
    if len(cands) < 2:
        return 0
    cls = _behaviour_classes(blocks, D)
    groups = {}
    for b in list(blocks.values()):
        sg = _num_sig(b, blocks, D, cls)
        if sg is not None:
            groups.setdefault(sg[0], []).append((b, sg))
    done = 0
    for key, mem in groups.items():
        if len(mem) < 2:
            continue
        # template: a member that is the body's own latch (not the prep)
        mem.sort(key=lambda m: len(m[0].stmts))
        tmpl, tsg = mem[-1]
        h = structure_block(blocks)
        h.stmts = [tmpl.stmts[-1]]
        h.kind, h.cond, h.succ = "cond", tmpl.cond, list(tmpl.succ)
        h.origin = tmpl.origin
        blocks[h.id] = h
        dead = []
        # both sides leave through equivalent exit blocks: use one of them
        sides = [blocks[q] for q in h.succ]
        canon = sides[0].succ[1]
        for sb in sides:
            if sb.succ[1] != canon:
                dead.append(sb.succ[1])
                sb.succ[1] = canon
        for b, sg in mem:
            b.stmts = b.stmts[:-1]
            if b is not tmpl:
                dead += sg[2] + sg[1]
            b.kind, b.cond, b.succ = "goto", None, [h.id]
        _recompute(blocks)
        # copies that are only the step and test are empty hops now
        for b, sg in mem:
            if not b.stmts and b.id != entry and b.id in blocks and b is not tmpl:
                for p in list(b.preds):
                    pb = blocks[p]
                    pb.succ = [h.id if x == b.id else x for x in pb.succ]
                del blocks[b.id]
        _recompute(blocks)
        # the other copies' test blocks are unreachable now
        changed = True
        while changed:
            changed = False
            for d in list(dead):
                bd = blocks.get(d)
                if bd is not None and not bd.preds and d != h.id:
                    for sx in bd.succ:
                        if sx in blocks and d in blocks[sx].preds:
                            blocks[sx].preds.remove(d)
                    del blocks[d]
                    changed = True
        _recompute(blocks)
        if key[7]:
            # body statements that were in the variable-store blocks go to the body
            bd = blocks.get(key[5])
            tb = [blocks[x] for x in h.succ for x in blocks[x].succ[:1]]
            if bd is not None and all(set(bd.preds) <= {q.id for q in tb} for _ in (0,)):
                bd.stmts = list(tb[0].stmts[1:]) + bd.stmts
                for q in tb:
                    del q.stmts[1:]
        done += 1
        if os.environ.get("DEVIRT_LOOP_DEBUG"):
            print("[for] unpeeled numeric header %s (%d copies, key %s)" % (h.id, len(mem), key[:7]), file=sys.stderr)
    return done


def structure_block(blocks):
    import structure
    return structure.Block(max(blocks) + 1)


def _recompute(blocks):
    for b in blocks.values():
        b.preds = []
    for b in blocks.values():
        for s in b.succ:
            if s in blocks:
                blocks[s].preds.append(b.id)
