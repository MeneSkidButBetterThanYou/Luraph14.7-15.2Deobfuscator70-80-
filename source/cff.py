"""Control-flow deflattening on the lifted CFG (Luraph's "control flow
obfuscation" flattens the script before it is virtualized, so the bytecode
itself holds a state machine):

    local n = 12
    while true do
        if n <= 8 then if n <= 6 then <block>; n = 24 ... else n = x and 19 or 13 end
        ...

A state register is compared with constants in blocks that do nothing else
(the dispatch tree). Where its value is a known constant on an edge into the
dispatch tree, the tree is evaluated and the edge goes straight to the block
it selects (always sound: the register keeps its assignments). When nothing
reachable reads the register any more, its assignments are dropped, and
`n = x and A or B` at the end of a block becomes a branch on x. The
structurer then rebuilds ordinary if / while code from the threaded CFG.

    entry, n = deflatten(entry, blocks, own)   (backend.lower: after renaming
    and closure conversion, on the named CFG; own = this function's locals)
"""
import os
import sys

import codegen as CG
import variables as VR
from luasym import Const, Bin, Un, IfExp, ClosureExpr


def _isv(e, r):
    return isinstance(e, CG.LocalName) and e.name == r

CMP = {"CompareLe": lambda a, b: a <= b, "CompareLt": lambda a, b: a < b,
       "CompareGe": lambda a, b: a >= b, "CompareGt": lambda a, b: a > b,
       "CompareEq": lambda a, b: a == b, "CompareNe": lambda a, b: a != b}
VARY = object()      # dataflow: more than one value / unknown
MAX_FOLLOW = 4096
TRUTH_COPIES = os.environ.get("DEVIRT_CFF_TRUTH", "1") != "0"
CLONE_DEPTH = int(os.environ.get("DEVIRT_CFF_DEPTH", "4"))
CLONE_BUDGET = float(os.environ.get("DEVIRT_CFF_BUDGET", "0.5"))


def _num(e):
    if isinstance(e, Const) and isinstance(e.v, (int, float)) and not isinstance(e.v, bool):
        return e.v
    return None


TRUTHY, FALSY = "<truthy>", "<falsy>"     # known truthiness, unknown value


def _truth(v):
    if v is TRUTHY:
        return True
    if v is FALSY:
        return False
    if isinstance(v, (int, float)):
        return True
    return None


def evalc(e, r, v):
    """Truth of cond e when variable r holds v (a number, TRUTHY or FALSY);
    None if e reads anything else or v does not decide it."""
    if _isv(e, r):
        return _truth(v)
    if isinstance(e, Un) and e.op == "Not":
        x = evalc(e.a, r, v)
        return None if x is None else not x
    if isinstance(e, Bin):
        if e.op in CMP:
            if not (_isv(e.a, r) or _isv(e.b, r)) or not isinstance(v, (int, float)):
                return None
            a = v if _isv(e.a, r) else _num(e.a)
            b = v if _isv(e.b, r) else _num(e.b)
            if a is None or b is None:
                return None
            return CMP[e.op](a, b)
        if e.op in ("And", "Or"):
            x = evalc(e.a, r, v)
            if x is None:
                return None
            if e.op == "And":
                return evalc(e.b, r, v) if x else False
            return True if x else evalc(e.b, r, v)
    return None


def _only_r(e, r):
    """e reads nothing but r and constants (a dispatch condition)."""
    if _isv(e, r):
        return True
    if isinstance(e, Const):
        return True
    if isinstance(e, Un) and e.op == "Not":
        return _only_r(e.a, r)
    if isinstance(e, Bin) and (e.op in CMP or e.op in ("And", "Or")):
        return _only_r(e.a, r) and _only_r(e.b, r)
    return False


def _test_of(e, r):
    """True for `if r`, False for `if not r`, else None."""
    if _isv(e, r):
        return True
    if isinstance(e, Un) and e.op == "Not" and _isv(e.a, r):
        return False
    return None


def _cmp_reg(e):
    """The variable a dispatch condition compares with constants, or None."""
    if isinstance(e, Un) and e.op == "Not":
        return _cmp_reg(e.a)
    if isinstance(e, Bin) and e.op in CMP:
        if isinstance(e.a, CG.LocalName) and _num(e.b) is not None:
            return e.a.name
        if isinstance(e.b, CG.LocalName) and _num(e.a) is not None:
            return e.b.name
    return None


def _const_def(st, r):
    """('c', v) for `r = <number>`, ('ao', x, a, b) for `r = x and a or b`
    (a, b numbers), else None."""
    if not (isinstance(st, CG.AssignS) and len(st.targets) == 1 and _isv(st.targets[0], r)
            and len(st.values.items) == 1 and st.values.tail is None):
        return None
    v = st.values.items[0]
    n = _num(v)
    if n is not None:
        return ("c", n)
    if isinstance(v, Bin) and v.op == "Or" and isinstance(v.a, Bin) and v.a.op == "And":
        a, b = _num(v.a.b), _num(v.b)
        if a is not None and b is not None:
            return ("ao", v.a.a, a, b)
    if isinstance(v, IfExp):
        a, b = _num(v.a), _num(v.b)
        if a is not None and b is not None:
            return ("ao", v.c, a, b)
    return None


def _names(e):
    out = VR.names_in_expr(e)
    for x in CG.walk(e):
        if isinstance(x, ClosureExpr):
            out += list(getattr(x, "capnames", {}).values())
    return out


def _uses_defs(st):
    """(names read, names written) of a statement; None if unknown."""
    if isinstance(st, (CG.CommentS, CG.CloseS)):
        return set(), set()
    if not isinstance(st, (CG.AssignS, CG.CallS, CG.TempDef, CG.SetListS, CG.ForPrepS)):
        return None
    u, d = VR.stmt_names(st)
    u = set(u)
    for e in VR.stmt_exprs(st) if hasattr(VR, "stmt_exprs") else ():
        for x in CG.walk(e):
            if isinstance(x, ClosureExpr):
                u |= set(getattr(x, "capnames", {}).values())
    return u, set(d)


def _term_names(b):
    out = set()
    if b.kind == "cond":
        out |= set(_names(b.cond))
    elif b.kind == "ret" and b.values is not None:
        for v in b.values.items:
            out |= set(_names(v))
        if b.values.tail is not None:
            out |= set(_names(CG.TailRef(b.values.tail)))
    elif b.kind in ("for", "forin"):
        vals = b.values if isinstance(b.values, (list, tuple)) else [b.values]
        for v in vals:
            for x in (v if isinstance(v, (list, tuple)) else [v]):
                if hasattr(x, "__dict__") or isinstance(x, CG.LocalName):
                    try:
                        out |= set(_names(x))
                    except Exception:  # noqa: BLE001
                        pass
    return out


def deflatten(entry, blocks, own=None):
    if os.environ.get("DEVIRT_NO_DEFLATTEN"):
        return entry, 0
    total = 0
    tried = set()
    for _ in range(16):
        cnt = {}
        for b in blocks.values():
            if b.kind == "cond" and not b.stmts:
                r = _cmp_reg(b.cond)
                if r is not None and r not in tried and (own is None or r in own):
                    cnt[r] = cnt.get(r, 0) + 1
        cands = sorted((r for r, c in cnt.items() if c >= 2), key=lambda r: -cnt[r])
        if os.environ.get("DEVIRT_CFF_DEBUG") == "3":
            rd = CG.Renderer({})
            ex = [rd.expr(b.cond, 0) for b in blocks.values() if b.kind == "cond" and not b.stmts][:6]
            print("[cff] %d blocks, cands %s, sample %s, own %s" % (len(blocks), cnt, ex, [x for x in (own or ()) if x.startswith("r12")]), file=sys.stderr)
        if not cands:
            break
        r = cands[0]
        tried.add(r)
        n = _thread(entry, blocks, r)
        total += n
        if n:
            import structure as ST
            entry = ST.thread_empty(entry, blocks)
    return entry, total


def _cval(e):
    """Tracked value of a constant expression (number, or the truthiness of
    nil / booleans), else None."""
    n = _num(e)
    if n is not None:
        return n
    if isinstance(e, Const) and (e.v is None or isinstance(e.v, bool)):
        return TRUTHY if e.v else FALSY
    return None


def _copy_src(st):
    """(target, source name) for `x = y` between locals, else None."""
    if isinstance(st, CG.AssignS) and len(st.targets) == 1 and isinstance(st.targets[0], CG.LocalName) \
            and len(st.values.items) == 1 and st.values.tail is None \
            and isinstance(st.values.items[0], CG.LocalName):
        return st.targets[0].name, st.values.items[0].name
    return None


def _single_def(st):
    """(target name, value expr) for a one-target local assignment."""
    if isinstance(st, CG.AssignS) and len(st.targets) == 1 and isinstance(st.targets[0], CG.LocalName) \
            and len(st.values.items) == 1 and st.values.tail is None:
        return st.targets[0].name, st.values.items[0]
    return None


def ev(e, env):
    """Value of a condition over the state variables (env: name -> number /
    TRUTHY / FALSY): True / False, or None if undecided."""
    if isinstance(e, CG.LocalName):
        return _truth(env.get(e.name, VARY))
    if isinstance(e, Const):
        return e.v is not None and e.v is not False
    if isinstance(e, Un) and e.op == "Not":
        x = ev(e.a, env)
        return None if x is None else not x
    if isinstance(e, Bin):
        if e.op in CMP:
            def val(x):
                if isinstance(x, CG.LocalName):
                    v = env.get(x.name, VARY)
                    return v if isinstance(v, (int, float)) and v is not TRUTHY else None
                return _num(x)
            a, b = val(e.a), val(e.b)
            if a is None or b is None:
                return None
            return CMP[e.op](a, b)
        if e.op in ("And", "Or"):
            x = ev(e.a, env)
            if x is None:
                return None
            if e.op == "And":
                return ev(e.b, env) if x else False
            return True if x else ev(e.b, env)
    return None


def _state_only(e, S):
    if isinstance(e, CG.LocalName):
        return e.name in S
    if isinstance(e, Const):
        return True
    if isinstance(e, Un) and e.op == "Not":
        return _state_only(e.a, S)
    if isinstance(e, Bin) and (e.op in CMP or e.op in ("And", "Or")):
        return _state_only(e.a, S) and _state_only(e.b, S)
    return False


def _same_test(cond, v):
    """True if cond is `v`, False if `not v` (v an expression), else None."""
    try:
        k = CG.expr_key(v)
        if CG.expr_key(cond) == k:
            return True
        if isinstance(cond, Un) and cond.op == "Not" and CG.expr_key(cond.a) == k:
            return False
    except Exception:  # noqa: BLE001
        pass
    return None


def _thread(entry, blocks, r):
    debug = os.environ.get("DEVIRT_CFF_DEBUG")
    sinfo = {}
    for b in blocks.values():
        lst = []
        for st in b.stmts:
            ud = _uses_defs(st)
            if ud is None:
                if debug:
                    print("[cff] %s: unknown statement %s" % (r, type(st).__name__), file=sys.stderr)
                return 0
            lst.append(ud)
        sinfo[b.id] = lst
    # V: variables whose values are tracked: r and what is copied into one
    # (Luau's `ANDK t, a, 11; ORK r, t, 5` is `t = a; if t then t = 11 end;
    # r = t; if not r then r = 5 end`). R: those only used for dispatching
    # (copied into R, read by conditions): their assignments can go.
    V = {r}
    while True:
        added = False
        for b in blocks.values():
            for st in b.stmts:
                cp = _copy_src(st)
                if cp and cp[0] in V and cp[1] not in V:
                    V.add(cp[1])
                    added = True
        if not added:
            break
    # (a local a closure captures can change in any call: not tracked)
    caught = set()
    for b in blocks.values():
        es = [b.cond] if b.kind == "cond" else list(b.values.items) if b.kind == "ret" and b.values is not None else []
        for st in b.stmts:
            es += VR.stmt_exprs(st) if isinstance(st, (CG.AssignS, CG.CallS, CG.TempDef, CG.SetListS)) else []
        for e in es:
            for x in CG.walk(e):
                if isinstance(x, CG.FuncE):
                    caught |= set(getattr(x, "captures", ()))
                elif isinstance(x, ClosureExpr):
                    caught |= set(getattr(x, "capnames", {}).values())
    if r in caught:
        if debug:
            print("[cff] %s: captured by a closure" % r, file=sys.stderr)
        return 0
    V -= caught
    R = set(V)
    why_bad = {}
    while True:
        bad = set()
        for b in blocks.values():
            for st, (u, d) in zip(b.stmts, sinfo[b.id]):
                cp = _copy_src(st)
                for n in u & R:
                    if not (cp and cp[1] == n and cp[0] in R):
                        bad.add(n)
                        why_bad.setdefault(n, (b.id, "stmt"))
            for n in _term_names(b) & R:
                if not (b.kind == "cond" and _state_only(b.cond, V)):
                    bad.add(n)
                    why_bad.setdefault(n, (b.id, "term"))
        if r in bad:
            if debug:
                print("[cff] %s: used as a value %s" % (r, why_bad.get(r)), file=sys.stderr)
            return 0
        # an assignment that is neither a constant / copy nor the value a
        # block ends testing (or `x and A or B`) keeps the variable
        for b in blocks.values():
            for i, (st, (u, d)) in enumerate(zip(b.stmts, sinfo[b.id])):
                for n in d & R:
                    sd = _single_def(st)
                    if not sd:
                        bad.add(n)
                        why_bad.setdefault(n, (b.id, "multi-def"))
                        continue
                    v = sd[1]
                    if _cval(v) is not None or isinstance(v, CG.LocalName):
                        continue
                    last = i == len(b.stmts) - 1
                    if last and b.kind == "cond" and (_test_of(b.cond, n) is not None or
                                                      _same_test(b.cond, v) is not None):
                        continue
                    if last and b.kind == "goto" and isinstance(v, Bin) and v.op == "Or" and \
                            isinstance(v.a, Bin) and v.a.op == "And" and _num(v.a.b) is not None \
                            and _num(v.b) is not None:
                        continue
                    bad.add(n)
                    why_bad.setdefault(n, (b.id, "def"))
        if r in bad:
            if debug:
                print("[cff] %s: assigned a value %s" % (r, why_bad.get(r)), file=sys.stderr)
            return 0
        if not bad:
            break
        R -= bad

    def is_rdef(st):
        """`x = <number>` / `x = y` with x in R: dropped when threading."""
        sd = _single_def(st)
        return bool(sd and sd[0] in R and (_cval(sd[1]) is not None or isinstance(sd[1], CG.LocalName)))

    def transfer(b, env):
        out = None
        for st, (u, d) in zip(b.stmts, sinfo[b.id]):
            hit = d & (V | set(out if out is not None else env)) if TRUTH_COPIES else d & V
            if not hit:
                continue
            cur = env if out is None else out
            new = dict(cur)
            sd = _single_def(st)
            if sd and sd[0] in V:
                v = sd[1]
                n = _cval(v)
                if n is not None:
                    new[sd[0]] = n
                elif isinstance(v, CG.LocalName) and v.name in V:
                    new[sd[0]] = cur.get(v.name, VARY)
                elif TRUTH_COPIES and isinstance(v, CG.LocalName) and v.name in cur:
                    # a copy of a value whose truthiness this path tested
                    # (`r = x and 103 or 115`: `if x then r = 103 else r = x end`)
                    new[sd[0]] = cur[v.name]
                else:
                    new.pop(sd[0], None)
            else:
                for n in hit:
                    new.pop(n, None)
            out = new
        return env if out is None else out

    def edge_envs(b, env):
        if b.kind == "cond":
            for n in _names(b.cond):
                t = _test_of(b.cond, n)
                if (n in V or TRUTH_COPIES and n not in caught) and t is not None and _truth(env.get(n, VARY)) is None:
                    e1, e2 = dict(env), dict(env)
                    e1[n], e2[n] = (TRUTHY, FALSY) if t else (FALSY, TRUTHY)
                    return [e1, e2]
        return [env] * len(b.succ)

    def pure_block(b):
        return all(is_rdef(st) for st in b.stmts)

    clones = {}         # (block, successors) -> clone id
    budget = [max(64, int(len(blocks) * CLONE_BUDGET))]

    def touches_r(b):
        return bool(_term_names(b) & R) or any((u & R or d & R) for u, d in sinfo[b.id])

    def clone_for(b, env, depth):
        """A copy of b whose exits go where the dispatch sends them with the
        values known on this path (path duplication), or None."""
        if depth > CLONE_DEPTH or budget[0] <= 0 or b.kind not in ("goto", "cond"):
            return None
        if any((u & R or d & R) and not is_rdef(st) for st, (u, d) in zip(b.stmts, sinfo[b.id])):
            return None
        env2 = transfer(b, env)
        kind, cond = b.kind, b.cond
        if b.kind == "cond" and _names(b.cond) and set(_names(b.cond)) & R:
            x = ev(b.cond, env2) if _state_only(b.cond, V) else None
            if x is None:
                return None
            kind, cond = "goto", None
            tg = [follow(b.succ[0] if x else b.succ[1], env2, depth + 1)]
        else:
            tg = [follow(s_, e, depth + 1) for s_, e in zip(b.succ, edge_envs(b, env2))]
            if tg == b.succ:
                return None
        key = (b.id, kind, tuple(tg))
        if key in clones:
            return clones[key]
        import copy
        import structure as ST
        c = ST.Block(ST._new_id(blocks))
        c.stmts = []
        for st in b.stmts:
            st2 = copy.copy(st)
            for k, v in list(vars(st2).items()):
                if isinstance(v, list):
                    setattr(st2, k, list(v))
            c.stmts.append(st2)
        c.kind, c.cond, c.succ, c.values, c.error = kind, cond, tg, b.values, b.error
        c.origin, c.path = b.origin, b.path
        blocks[c.id] = c
        sinfo[c.id] = sinfo[b.id]
        clones[key] = c.id
        budget[0] -= 1
        return c.id

    def follow(bid, env, depth=0):
        start = bid
        for _ in range(MAX_FOLLOW):
            b = blocks.get(bid)
            if b is None:
                return bid
            if not pure_block(b):
                if bid == start and depth == 0 and not touches_r(b):
                    return bid      # (the edge's own target: its exits are threaded on their own)
                c = clone_for(b, env, depth)
                return bid if c is None else c
            env2 = transfer(b, env)
            if b.kind == "goto" and b.succ and b.succ[0] != bid:
                env, bid = env2, b.succ[0]
                continue
            if b.kind == "cond" and _state_only(b.cond, V):
                x = ev(b.cond, env2)
                if x is None:
                    return bid
                env, bid = env2, (b.succ[0] if x else b.succ[1])
                continue
            return bid
        return start

    # dataflow: known values at block entry (missing = unknown)
    preds = {bid: [] for bid in blocks}
    for b in blocks.values():
        for i, s_ in enumerate(b.succ):
            if s_ in preds:
                preds[s_].append((b.id, i))
    edge_out, env_in = {}, {}

    def join(a, b):
        out = {}
        for k in a:
            if k in b:
                x, y = a[k], b[k]
                if x is y or (x == y and type(x) is type(y)):
                    out[k] = x
        return out
    work, inq = [entry], {entry}
    steps = 0
    while work and steps < 400000:
        steps += 1
        bid = work.pop()
        inq.discard(bid)
        b = blocks[bid]
        env = None
        if bid != entry:
            for p, i in preds[bid]:
                eo = edge_out.get(p)
                if eo is None:
                    continue
                env = dict(eo[i]) if env is None else join(env, eo[i])
        if bid == entry or env is None:
            env = {} if bid == entry else None
        if env is None:
            continue
        if b.kind in ("for", "forin"):
            env = {k: v for k, v in env.items() if k not in _term_names(b)}
        env_in[bid] = env
        eo = edge_envs(b, transfer(b, env))
        if edge_out.get(bid) != eo:
            edge_out[bid] = eo
            for s_ in b.succ:
                if s_ in blocks and s_ not in inq:
                    inq.add(s_)
                    work.append(s_)

    saved = {bid: (b.kind, b.cond, list(b.succ)) for bid, b in blocks.items()}
    changed = 0
    plan = {}       # bid -> ("ao", x, ta, tc) | ("test", cond)
    for b in list(blocks.values()):
        if b.id not in edge_out:
            continue
        envx = transfer(b, env_in[b.id])
        if b.kind == "cond" and _state_only(b.cond, V):
            x = ev(b.cond, envx)
            if x is not None:
                b.kind, b.succ, b.cond = "goto", [b.succ[0] if x else b.succ[1]], None
                changed += 1
        tvar = None
        if b.stmts and b.kind in ("goto", "cond"):
            sd = _single_def(b.stmts[-1])
            if sd and sd[0] in R and not (set(_names(sd[1])) & R) and _cval(sd[1]) is None:
                v = sd[1]
                if b.kind == "cond" and _test_of(b.cond, sd[0]) is not None:
                    # `t = E; if t then`: the test is of E
                    plan[b.id] = ("test", v if _test_of(b.cond, sd[0]) else Un("Not", v))
                    tvar = (sd[0], _test_of(b.cond, sd[0]))
                elif b.kind == "cond" and _same_test(b.cond, v) is not None:
                    # `t = x; if x then`
                    plan[b.id] = ("test", b.cond)
                    tvar = (sd[0], _same_test(b.cond, v))
                elif b.kind == "goto" and isinstance(v, Bin) and v.op == "Or" and isinstance(v.a, Bin) \
                        and v.a.op == "And" and _num(v.a.b) is not None and _num(v.b) is not None:
                    e1, e2 = dict(envx), dict(envx)
                    e1[sd[0]], e2[sd[0]] = _num(v.a.b), _num(v.b)
                    plan[b.id] = ("ao", v.a.a, follow(b.succ[0], e1), follow(b.succ[0], e2))
        if b.kind not in ("goto", "cond"):
            continue
        envs = edge_envs(b, envx)
        if tvar is not None:
            e1, e2 = dict(envx), dict(envx)
            e1[tvar[0]], e2[tvar[0]] = (TRUTHY, FALSY) if tvar[1] else (FALSY, TRUTHY)
            envs = [e1, e2]
        new = [follow(s_, e) for s_, e in zip(b.succ, envs)]
        if new != b.succ:
            b.succ = new
            changed += 1

    def succ_of(bid):
        p = plan.get(bid)
        if p is not None and p[0] == "ao":
            return [p[2], p[3]]
        return blocks[bid].succ
    seen, stk = set(), [entry]
    while stk:
        x = stk.pop()
        if x in seen or x not in blocks:
            continue
        seen.add(x)
        stk += succ_of(x)
    pure, why = True, None
    for bid in seen:
        b = blocks[bid]
        p = plan.get(bid)
        if _term_names(b) & R and not (p is not None and p[0] == "test"):
            pure, why = False, ("term", bid)
            break
        for i, (st, (u, d)) in enumerate(zip(b.stmts, sinfo[bid])):
            if i == len(b.stmts) - 1 and p is not None:
                continue
            if (u & R or d & R) and not is_rdef(st):
                pure, why = False, ("stmt", bid)
                break
        if not pure:
            break
    if debug:
        print("[cff] %s (R+%d V+%d): %d changes, %d plans, pure=%s %s" % (
            r, len(R) - 1, len(V) - 1, changed, len(plan), pure, why), file=sys.stderr)
    if why and debug == "2":
        rd = CG.Renderer({})

        def dump(bid, depth=0):
            b = blocks.get(bid)
            sv = saved.get(bid)
            if b is None or sv is None:
                print("   %sB%s (clone)" % ("  " * depth, bid), file=sys.stderr)
                return
            print("   %sB%s %s env=%s cond=%s succ=%s (was %s) plan=%s preds=%s" % (
                "  " * depth, bid, sv[0], env_in.get(bid), rd.expr(sv[1], 0) if sv[1] is not None else "",
                b.succ, sv[2], plan.get(bid, ("",))[0], [p_ for p_, _ in preds[bid]][:6]), file=sys.stderr)
            for s_ in b.stmts[-4:]:
                print("   %s   | %s" % ("  " * depth, " ; ".join(rd.stmt(s_, ""))[:150].replace("\n", " ")),
                      file=sys.stderr)
        print("   R=%s V=%s bad=%s" % (sorted(R), sorted(V), why_bad), file=sys.stderr)
        live = [x for x in seen if why[1] in succ_of(x)]
        print("   reached from %s" % live[:8], file=sys.stderr)
        for x in live[:3]:
            dump(x)
            for p_, _ in preds.get(x, [])[:4]:
                dump(p_, 1)
                for q_, _ in preds.get(p_, [])[:4]:
                    dump(q_, 2)
        dump(why[1])
        for s_ in saved.get(why[1], (0, 0, []))[2]:
            dump(s_, 1)
            for s2 in saved.get(s_, (0, 0, []))[2]:
                dump(s2, 2)
    if not pure and changed and os.environ.get("DEVIRT_CFF_PARTIAL"):
        # some path still reaches the dispatch with an unknown state: keep
        # the threaded edges (sound: every assignment of the state stays)
        return changed
    if not pure or not (changed or plan):
        for bid, (k, c, sc) in saved.items():
            b = blocks[bid]
            b.kind, b.cond, b.succ = k, c, sc
        for cid in clones.values():
            blocks.pop(cid, None)
        return 0
    for bid, p in plan.items():
        if bid not in seen:
            continue
        b = blocks[bid]
        b.stmts.pop()
        if p[0] == "ao":
            b.kind, b.cond, b.succ = "cond", p[1], [p[2], p[3]]
        else:
            b.cond = p[1]
        changed += 1
    for b in blocks.values():
        keep = [st for st in b.stmts if not is_rdef(st)]
        if len(keep) != len(b.stmts):
            b.stmts[:] = keep
            changed += 1
    return changed
