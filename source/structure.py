"""
Structuring for the devirtualizer: instruction graph (devirt.Node trees) ->
basic blocks -> structured statements (if / while / for / return), then
Luau source.

Pipeline (see lift_function):
  build_cfg      Node trees become blocks; decided (opaque-predicate) branches
                 become plain jumps; empty blocks are threaded away.
  structure      dominator-based: natural loops become `while true do` with
                 break/continue, two-way branches become if/else joined at the
                 immediate post-dominator; anything irreducible falls back to
                 a `goto`-free state machine.
  loops.py-ish   numeric/generic `for` recognition on the Pseudo loop state.
  codegen        expressions, temps folded into their single use, registers
                 named, locals declared.
"""
import copy
import re
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import luasym as S  # noqa: E402
from luasym import Const, Reg, Pseudo, Global, Upval, Index, Bin, Un, TempVal, Vararg, ClosureExpr, Multi  # noqa: E402,F401


# --------------------------------------------------------------------------
# CFG

class Block:
    __slots__ = ("id", "stmts", "kind", "cond", "succ", "values", "error", "preds", "origin", "path")

    def __init__(self, bid):
        self.id = bid
        self.stmts = []
        self.kind = "goto"      # goto | cond | ret | error | end
        self.cond = None
        self.succ = []          # goto: [t]; cond: [then, else]
        self.values = None      # ret: Multi
        self.error = None
        self.preds = []
        self.origin = None      # (mode, pc) of the first instruction
        self.path = ""          # branch path inside the instruction's IR tree (t/e per level)

    def __repr__(self):
        return "B%s(%s->%s)" % (self.id, self.kind, [b for b in self.succ])


def build_cfg(entry_key, order, D, link):
    """order: [(state key, devirt.Node)]; D: the devirt module (IR classes)."""
    nodes = dict(order)
    blocks = {}
    counter = [0]

    def new_block():
        counter[0] += 1
        b = Block(counter[0])
        blocks[b.id] = b
        return b

    head = {}

    def head_of(key):
        b = head.get(key)
        if b is None:
            b = new_block()
            b.origin = (key[0], key[1])
            head[key] = b
        return b

    for key, node in order:
        b = head_of(key)
        fill(b, node, key, new_block, head_of, nodes, D, link)
    entry = head_of(entry_key)
    for b in blocks.values():
        b.preds = []
    for b in blocks.values():
        for s in b.succ:
            blocks[s].preds.append(b.id)
    return entry.id, blocks


def fill(b, node, key, new_block, head_of, nodes, D, link):
    if getattr(node, "error", None):
        b.stmts += node.stmts
        b.kind = "error"
        b.error = "%s (at %s:%s)" % (node.error, key[0], key[1])
        return
    b.stmts += [s for s in node.stmts if not getattr(s, "jump", False)]
    if node.cond is not None:
        dec = getattr(node, "decided", None)
        if dec is True or dec is False:
            sub = node.then if dec else node.els
            fill(b, sub, key, new_block, head_of, nodes, D, link)
            return
        if dec == "unset":
            # never reached by the propagation (unreachable subtree)
            b.kind = "end"
            return
        t = new_block()
        e = new_block()
        t.origin = e.origin = (key[0], key[1])
        t.path, e.path = b.path + "t", b.path + "e"
        b.kind = "cond"
        b.cond = node.cond
        b.succ = [t.id, e.id]
        fill(t, node.then, key, new_block, head_of, nodes, D, link) if node.then else setattr(t, "kind", "end")
        fill(e, node.els, key, new_block, head_of, nodes, D, link) if node.els else setattr(e, "kind", "end")
        return
    oc = node.outcome
    if isinstance(oc, D.Next):
        nk = oc.state.key(link)
        if nk not in nodes:
            b.kind = "error"
            b.error = "unexplored successor %s:%s" % (nk[0], nk[1])
            if os.environ.get("DEVIRT_UNEXPLORED_DEBUG"):
                near = [k for k in nodes if k[:2] == nk[:2]]
                print("[unexplored] %r\n   from %r\n   visited same pc: %r\n   root decided=%r id=%s" % (
                    nk, key, near[:4], getattr(nodes.get(key), "decided", "?"), id(nodes.get(key))), file=sys.stderr)
            return
        b.kind = "goto"
        b.succ = [head_of(nk).id]
    elif isinstance(oc, D.Ret):
        b.kind = "ret"
        b.values = oc.values
    elif isinstance(oc, D.Crash):
        b.kind = "crash"
    else:
        b.kind = "end"


_TEMP_RE = re.compile(r"\bT([^\s\[\]=(),]+)(?=\[| =)")


def _rename_temps(x, m, seen):
    """Rename call temps (TempVal/TempTail/CallStmt .t) inside IR x via map m."""
    st = [x]
    while st:
        o = st.pop()
        if isinstance(o, (list, tuple)):
            st += o
            continue
        if id(o) in seen:
            continue
        seen.add(id(o))
        t = getattr(o, "t", None)
        if isinstance(t, str) and t in m and type(o).__name__ in ("TempVal", "TempTail", "CallStmt"):
            o.t = m[t]
        d = getattr(o, "__dict__", None)
        if d is not None and type(o).__name__ not in ("LTable", "Scope", "LuaFunc"):
            st += [v for v in d.values() if v is not None and not isinstance(v, (str, int, float, bytes, bool))]


def _refine(blocks, cls, nclasses):
    """Coarsest stable refinement of the partition `cls` (block -> class):
    two blocks stay together only if, for every successor position, their
    successors are in the same class (successors outside `blocks` count as
    one sink class). Hopcroft's algorithm, O(m log n): the per-instruction
    CFG of a big script's main function has hundreds of thousands of
    blocks with long chains of copies, where repeated full passes (one per
    chain link) took tens of minutes."""
    bids = list(blocks)
    idx = {bid: i for i, bid in enumerate(bids)}
    n = len(bids)
    sink = n
    arity = max((len(blocks[b].succ) for b in bids), default=0)
    inv = [dict() for _ in range(arity)]     # letter -> {target index: [source indices]}
    for i, bid in enumerate(bids):
        for a, t in enumerate(blocks[bid].succ):
            inv[a].setdefault(idx.get(t, sink), []).append(i)
    # classes: id -> set of indices (the sink alone in its own class)
    of = [0] * (n + 1)
    members = {}
    remap = {}
    for i, bid in enumerate(bids):
        c = remap.setdefault((cls[bid], len(blocks[bid].succ)), len(remap))
        of[i] = c
        members.setdefault(c, set()).add(i)
    sc = len(remap)
    of[sink] = sc
    members[sc] = {sink}
    nxt = sc + 1
    work = []
    inwork = set()
    for c in members:
        for a in range(arity):
            work.append((c, a))
            inwork.add((c, a))
    while work:
        c, a = work.pop()
        inwork.discard((c, a))
        pre = inv[a]
        touched = {}
        for t in list(members.get(c, ())):
            for s_ in pre.get(t, ()):
                touched.setdefault(of[s_], []).append(s_)
        for y, xs in touched.items():
            ys = members[y]
            if len(xs) == len(ys):
                continue
            z = nxt
            nxt += 1
            zs = set(xs)
            ys -= zs
            members[z] = zs
            for i in xs:
                of[i] = z
            for b_ in range(arity):
                if (y, b_) in inwork:
                    work.append((z, b_))
                    inwork.add((z, b_))
                else:
                    k = z if len(zs) <= len(ys) else y
                    work.append((k, b_))
                    inwork.add((k, b_))
    return {bid: of[i] for i, bid in enumerate(bids)}


def merge_equivalent(entry, blocks, D):
    """Merge blocks that behave identically (same statements up to call-temp
    names, same kind/condition, equivalent successors): the walk keys nodes by
    the in-place decryption overlay, so two paths reaching the same code with
    different overlays produce copies that only converge later. Left alone,
    such copies make loops irreducible (a second entry into the body).
    Runs on the raw per-instruction CFG, where copies line up one to one."""
    def text(b):
        # the same instruction only: identical statements at different pcs are
        # the source's own repetition (merging them makes shared tails)
        parts = [repr(b.origin), b.path, b.kind]
        parts += [D.fmt_stmt(s) for s in b.stmts]
        if b.cond is not None:
            parts.append("? " + D.fmt_expr(b.cond))
        if b.values is not None:
            parts.append("ret " + D.fmt_multi(b.values))
        if b.error:
            parts.append("err " + b.error)
        return "\n".join(parts)

    merged_any = False
    dbg = os.environ.get("DEVIRT_MERGE_DEBUG")
    import time as _time
    # a block's text only changes when its temps are renamed (below): the
    # other blocks keep theirs from one merge round to the next
    tcache = {}
    while True:
        _t0 = _time.monotonic()
        texts, temps, defs = {}, {}, {}
        for bid, b in blocks.items():
            hit = tcache.get(bid)
            if hit is not None and hit[0] is b:
                texts[bid], temps[bid] = hit[1], hit[2]
            else:
                # (reprs of IR objects without a formatter carry their address:
                # equal only for the very same object)
                tx = text(b)
                if "<expr too big #" in tx and os.environ.get("DEVIRT_DEBUG"):
                    print("[fmt] block %r (%s) has an expression over DEOB_FMT_BUDGET: %s"
                          % (b.origin, b.path, tx.replace(chr(10), " | ")[:400]), file=sys.stderr, flush=True)
                order = []
                for mo in _TEMP_RE.finditer(tx):
                    if mo.group(1) not in order:
                        order.append(mo.group(1))
                pos = {t: i for i, t in enumerate(order)}
                texts[bid] = _TEMP_RE.sub(lambda mo: "T#%d" % pos[mo.group(1)], tx)
                temps[bid] = order
                tcache[bid] = (b, texts[bid], order)
            for s in b.stmts:
                if isinstance(s, D.CallStmt):
                    defs[s.t] = bid
        if dbg:
            print("[merge] %d blocks, texts %.1fs" % (len(blocks), _time.monotonic() - _t0), file=sys.stderr)
        forced = set()
        while True:
            if dbg:
                print("[merge]   refine, %d forced (%.1fs)" % (len(forced), _time.monotonic() - _t0), file=sys.stderr)
            ids = {}
            cls = {}
            for bid in blocks:
                sig = ("forced", bid) if bid in forced else texts[bid]
                cls[bid] = ids.setdefault(sig, len(ids))
            cls = _refine(blocks, cls, len(ids))
            groups = {}
            for bid in sorted(blocks):
                groups.setdefault(cls[bid], []).append(bid)
            rep = {}
            for g in groups.values():
                r = entry if entry in g else g[0]
                for bid in g:
                    rep[bid] = r
            # temp renaming implied by merged defining blocks
            rmap = {}
            for bid, r in rep.items():
                if bid != r:
                    for x, y in zip(temps[bid], temps[r]):
                        if x != y and defs.get(x) == bid:
                            rmap[x] = y
            # every merged use must then agree: T_a and T_b the same value
            bad = set()
            for bid, r in rep.items():
                if bid == r:
                    continue
                for x, y in zip(temps[bid], temps[r]):
                    if rmap.get(x, x) != rmap.get(y, y):
                        bad.add(bid)
                        break
            if not bad:
                break
            forced |= bad
        if all(bid == r for bid, r in rep.items()):
            return entry, merged_any
        merged_any = True
        for bid in list(blocks):
            if rep[bid] != bid:
                del blocks[bid]
        seen = set()
        for b in blocks.values():
            b.succ = [rep[s] for s in b.succ]
            if rmap:
                _rename_temps(b.stmts, rmap, seen)
                _rename_temps([b.cond, b.values], rmap, seen)
                if any(t in rmap for t in temps.get(b.id, ())):
                    tcache.pop(b.id, None)
        recompute_preds(blocks)


# Round 43 (Luraph 14.9, also 15.x): junk behind tests of the integrity counters.
#
#     if (r1 CompareLt r2) then -> real code
#     else  up3 = 233233004 ; r4 = (r4 Add 533) ; up1 = r4 ; ... ; <unlifted: the junk patches
#           the function's instructions with garbage>
#
# The test never fails in a real run. Left in the graph, the dead edge sits in the middle of the
# script's own conditions (`a and b and (c or d)`): the structurer could not fold them and wrote
# the body once per path (14.9obfuscated.lua: the chat command chain five times).
# A branch is cut when all of this holds:
#   - the test compares numbers: registers, upvalues, constants, arithmetic of them;
#   - every path of the branch ends in an unlifted block (or LPH_CRASH);
#   - the branch does nothing but number moves and arithmetic on registers / upvalues, with at
#     least one counter step in it (a constant of 65536 or more, or `x +- constant`).
# A branch that does anything else before its unlifted block is the script's own code and stays
# (its hole is reported as before). DEVIRT_NO_JUNK_ARMS=1: off.
_JUNK_ARITH = {"Add", "Sub", "Mul", "Div", "FloorDiv", "Mod", "Pow", "Concat"}
_JUNK_CMP = {"CompareEq", "CompareNe", "CompareLt", "CompareLe", "CompareGt", "CompareGe"}


def _junk_num(e, D, depth=0):
    if depth > 12:
        return False
    if e is None or isinstance(e, (Reg, Upval)) or isinstance(e, getattr(D, "Missing", ())):
        return True
    if isinstance(e, Const):
        return e.v is None or (isinstance(e.v, (int, float)) and not isinstance(e.v, bool))
    if isinstance(e, Bin):
        return e.op in _JUNK_ARITH and _junk_num(e.a, D, depth + 1) and _junk_num(e.b, D, depth + 1)
    if isinstance(e, Un):
        return e.op in ("Minus", "Len") and _junk_num(e.a, D, depth + 1)
    return False


def _junk_test(e, D):
    while isinstance(e, Un) and e.op == "Not":
        e = e.a
    if isinstance(e, Bin) and e.op in _JUNK_CMP:
        return _junk_num(e.a, D) and _junk_num(e.b, D)
    return _junk_num(e, D) and isinstance(e, (Reg, Upval))     # (`if not r155`: a junk register)


def _counter_step(s):
    v = s.value
    if isinstance(v, Const):
        return isinstance(v.v, int) and not isinstance(v.v, bool) and abs(v.v) >= 65536
    return isinstance(v, Bin) and v.op in ("Add", "Sub") and isinstance(v.b, Const) \
        and isinstance(v.b.v, (int, float)) and not isinstance(v.b.v, bool)


def prune_junk_arms(entry, blocks, D):
    """-> (entry, number of branches cut)."""
    if os.environ.get("DEVIRT_NO_JUNK_ARMS"):
        return entry, 0
    if not any(b.kind == "error" for b in blocks.values()):
        return entry, 0

    def quiet(b):
        return all(isinstance(s, D.Assign) and isinstance(s.target, (Reg, Upval)) and _junk_num(s.value, D)
                   for s in b.stmts)
    # junk[b] = True: only number moves in b and everything after it, every path ends in a hole
    junk = {}
    work = []
    for b in blocks.values():
        if b.kind == "error" and quiet(b):
            junk[b.id] = any(_counter_step(s) for s in b.stmts)
            work.append(b.id)
    while work:
        x = work.pop()
        for pid in blocks[x].preds:
            b = blocks.get(pid)
            if b is None or b.id in junk or b.kind not in ("goto", "cond") or not b.succ:
                continue
            if not all(y in junk for y in b.succ) or not quiet(b):
                continue
            if b.kind == "cond" and not _junk_test(b.cond, D):
                continue
            # (has a counter step: here or further down every path)
            junk[b.id] = any(_counter_step(s) for s in b.stmts) or all(junk[y] for y in b.succ)
            work.append(b.id)
    cut = 0
    for b in blocks.values():
        if b.kind != "cond" or b.id in junk or not _junk_test(b.cond, D):
            continue
        t, e = b.succ
        jt, je = junk.get(t), junk.get(e)
        if bool(jt) == bool(je):
            continue
        b.kind, b.cond, b.succ = "goto", None, [e if jt else t]
        cut += 1
    if cut:
        reach = reachable(entry, blocks)
        for bid in list(blocks):
            if bid not in reach:
                del blocks[bid]
        recompute_preds(blocks)
        if os.environ.get("DEVIRT_DEBUG"):
            print("[junk] %d branches behind counter tests cut" % cut, file=sys.stderr)
    return entry, cut


def thread_empty(entry, blocks):
    """Skip empty goto blocks (dispatcher hops, NOPs); merge straight-line chains."""
    def target(bid, seen=None):
        seen = seen or set()
        b = blocks[bid]
        while b.kind == "goto" and not b.stmts and b.succ[0] not in seen and b.id != b.succ[0]:
            seen.add(b.id)
            b = blocks[b.succ[0]]
        return b.id
    entry = target(entry)
    for b in blocks.values():
        b.succ = [target(s) for s in b.succ]
    # a cond whose both edges lead to the same block is a goto
    for b in blocks.values():
        if b.kind == "cond" and b.succ[0] == b.succ[1]:
            b.kind = "goto"
            b.succ = [b.succ[0]]
            b.cond = None
    reach = reachable(entry, blocks)
    for bid in list(blocks):
        if bid not in reach:
            del blocks[bid]
    recompute_preds(blocks)
    # merge a goto into its single-predecessor successor
    changed = True
    while changed:
        changed = False
        for b in list(blocks.values()):
            if b.id not in blocks or b.kind != "goto":
                continue
            s = blocks[b.succ[0]]
            if s.id == b.id or len(s.preds) != 1 or s.id == entry:
                continue
            b.stmts += s.stmts
            b.kind, b.cond, b.succ, b.values, b.error = s.kind, s.cond, s.succ, s.values, s.error
            del blocks[s.id]
            # (incremental: s's successors now come from b; a full
            # recompute per merge was quadratic on big functions)
            for t in set(b.succ):
                if t in blocks:
                    blocks[t].preds = [b.id if p == s.id else p for p in blocks[t].preds]
            changed = True
    recompute_preds(blocks)     # the same pred order as before
    return entry


def reachable(entry, blocks):
    seen = set()
    st = [entry]
    while st:
        x = st.pop()
        if x in seen or x not in blocks:
            continue
        seen.add(x)
        st += blocks[x].succ
    return seen


def recompute_preds(blocks):
    for b in blocks.values():
        b.preds = []
    for b in blocks.values():
        for s in b.succ:
            if s in blocks:
                blocks[s].preds.append(b.id)


# --------------------------------------------------------------------------
# dominators

def rpo(entry, succ):
    order = []
    seen = set()
    stack = [(entry, iter(succ(entry)))]
    seen.add(entry)
    while stack:
        n, it = stack[-1]
        for s in it:
            if s not in seen:
                seen.add(s)
                stack.append((s, iter(succ(s))))
                break
        else:
            stack.pop()
            order.append(n)
    order.reverse()
    return order


def dominators(entry, succ, preds):
    order = rpo(entry, succ)
    index = {n: i for i, n in enumerate(order)}
    idom = {entry: entry}

    def intersect(a, b):
        while a != b:
            while index[a] > index[b]:
                a = idom[a]
            while index[b] > index[a]:
                b = idom[b]
        return a
    changed = True
    while changed:
        changed = False
        for n in order[1:]:
            ps = [p for p in preds(n) if p in idom and p in index]
            if not ps:
                continue
            new = ps[0]
            for p in ps[1:]:
                new = intersect(p, new)
            if idom.get(n) != new:
                idom[n] = new
                changed = True
    return idom, index


def dominates(idom, a, b):
    """a dominates b"""
    while True:
        if b == a:
            return True
        nb = idom.get(b)
        if nb is None or nb == b:
            return False
        b = nb


# --------------------------------------------------------------------------
# structured AST

class SBlock(list):
    pass


class SIf:
    def __init__(self, cond, then, els):
        self.cond, self.then, self.els = cond, then, els


class SLoop:
    """while true do body end (refined later into while/repeat/for)."""

    def __init__(self, body):
        self.body = body
        self.kind = "while"
        self.cond = None
        self.forinfo = None


class SBreak:
    pass


class SContinue:
    pass


class SReturn:
    def __init__(self, values):
        self.values = values


class SError:
    def __init__(self, msg):
        self.msg = msg


class SCrash(SError):
    """LPH_CRASH() (Luraph's inlined crash: scrambles the VM, loops forever)."""

    def __init__(self):
        self.msg = "LPH_CRASH"


class SGotoState:
    """Fallback: jump in the state machine used for unstructurable regions."""

    def __init__(self, target):
        self.target = target


class SStateMachine:
    def __init__(self, entry, cases):
        self.entry, self.cases = entry, cases


class Structurer:
    prefer_stop = False     # Round 38: see region(); True in _region_structure
    oneshot = {}            # Round 38: fork -> (its blocks, the block behind them), see region()
    bounded = False         # Round 38: regions know the ends of the regions around them

    def __init__(self, entry, blocks):
        self.entry = entry
        self.blocks = blocks
        succ = lambda n: blocks[n].succ  # noqa: E731
        preds = lambda n: blocks[n].preds  # noqa: E731
        self.idom, self.rpo_index = dominators(entry, succ, preds)
        # loops: back edges u -> h where h dominates u
        self.loops = {}
        for b in blocks.values():
            for s in b.succ:
                if s in self.idom and b.id in self.idom and dominates(self.idom, s, b.id):
                    self.loops.setdefault(s, set()).add(b.id)
        self.loop_body = {}
        for h, latches in self.loops.items():
            body = {h}
            st = list(latches)
            while st:
                x = st.pop()
                if x in body:
                    continue
                body.add(x)
                st += [p for p in blocks[x].preds if p in self.idom]
            self.loop_body[h] = body
        # post-dominators on the reverse graph with a virtual exit (0)
        exits = [b.id for b in blocks.values() if not b.succ]
        rsucc = {n: list(blocks[n].preds) for n in blocks}
        rpred = {n: list(blocks[n].succ) for n in blocks}
        rsucc[0] = exits
        rpred[0] = []
        for e in exits:
            rpred[e] = rpred[e] + [0]
        # nodes that cannot reach an exit (endless loops): hang them off the exit too
        can = reachable_rev(0, rsucc)
        for n in blocks:
            if n not in can:
                rsucc[0].append(n)
                rpred[n] = rpred[n] + [0]
        self.ipdom, _ = dominators(0, lambda n: rsucc.get(n, []), lambda n: rpred.get(n, []))
        self.emitted = set()
        self.stops = {}         # ends of the regions being emitted (block -> how many)
        self.hints = []         # ends of regions that were left sideways (see _region)
        self.fallbacks = 0
        self.stub_follows = set()
        self.gotos = []         # ("exit", loop header, target) | ("shared", target)
        self.loop_exit = {}     # loop header -> the exit its `break`s go to

    def ipdom_of(self, n):
        p = self.ipdom.get(n)
        return None if p in (None, 0) else p

    def run(self):
        return self.region(self.entry, None, None)

    def region(self, cur, stop, loop):
        """Statements from `cur` until `stop` (exclusive). loop = (header, body, exit)."""
        if stop is None or not self.bounded:
            return self._region(cur, stop, loop)
        self.stops[stop] = self.stops.get(stop, 0) + 1
        try:
            return self._region(cur, stop, loop)
        finally:
            if self.stops[stop] > 1:
                self.stops[stop] -= 1
            else:
                del self.stops[stop]

    def _region(self, cur, stop, loop):
        out = SBlock()
        guard = 0
        while cur is not None and cur != stop:
            guard += 1
            if guard > 100000:
                out.append(SError("structuring did not terminate"))
                break
            if loop is not None:
                h, body, ex = loop
                if cur == h:
                    out.append(SContinue())
                    return out
                if cur == ex:
                    out.append(SBreak())
                    return out
                if cur not in body:
                    # leaving the loop to somewhere other than its exit
                    tail = self.terminal_tail(cur, loop)
                    if tail is not None:
                        out += tail
                        return out
                    if self.same_as_exit(cur, ex):
                        # the same statements the loop exit runs, then the same place
                        out.append(SBreak())
                        return out
                    if self.breaking_region(cur, h, body, ex):
                        # a few statements/branches of its own, then the loop exit:
                        # `if c then x = a or b break end`
                        out += self.region(cur, ex, None)
                        out.append(SBreak())
                        return out
                    if self.returning_region(cur, body):
                        # code only this loop leads to, and it always returns:
                        # it can sit right here
                        out += self.region(cur, None, None)
                        return out
                    if os.environ.get("DEVIRT_EXIT_DEBUG"):
                        b_ = self.blocks[cur]
                        ch_, x_ = [], cur
                        for _i in range(6):
                            bb_ = self.blocks.get(x_)
                            if bb_ is None:
                                break
                            ch_.append("B%s:%s/%d stmts/%d preds%s" % (x_, bb_.kind, len(bb_.stmts), len(bb_.preds), "/loop" if x_ in self.loops else ""))
                            if bb_.kind != "goto":
                                break
                            x_ = bb_.succ[0]
                        _EXIT_N[0] += 1
                        if _EXIT_N[0] <= int(os.environ.get("DEVIRT_EXIT_DEBUG") or 0):
                            import codegen
                            r_ = codegen.Renderer()
                            def txt_(bb_):
                                o_ = []
                                for x2_ in bb_.stmts[:5]:
                                    try:
                                        o_.append(" ".join(r_.stmt(x2_, ""))[:90])
                                    except Exception:
                                        o_.append("?" + type(x2_).__name__)
                                if bb_.kind == "cond":
                                    try:
                                        o_.append("if " + r_.expr(bb_.cond)[:90])
                                    except Exception:
                                        o_.append("if ?")
                                return " ; ".join(o_)
                            hb_ = self.blocks[h]
                            print("[exit] loop B%s (%s, body %d, exit B%s) -> %s; emitted %s" % (h, hb_.kind, len(body), ex, " -> ".join(ch_), cur in self.emitted), file=sys.stderr)
                            print("[exit]    target: %s" % txt_(b_), file=sys.stderr)
                            print("[exit]    target preds: %s" % [(p_, p_ in body) for p_ in b_.preds][:14], file=sys.stderr)
                            if ex in self.blocks:
                                print("[exit]    loop exit: %s/%s: %s" % (self.blocks[ex].kind, self.blocks[ex].succ, txt_(self.blocks[ex])), file=sys.stderr)
                    out.append(SGotoState(cur))
                    self.gotos.append(("exit", h, cur))
                    self.debug_goto("leaves loop %s (exit %s: %s %s, %d stmts)" % (
                        h, ex, self.blocks[ex].kind if ex in self.blocks else "?",
                        self.blocks[ex].succ if ex in self.blocks else "?",
                        len(self.blocks[ex].stmts) if ex in self.blocks else -1), cur)
                    self.fallbacks += 1
                    return out
            if self.bounded and cur in self.stops:
                # Round 38: the end of a region further out: a jump over the rest of the
                # regions in between
                tail = self.terminal_tail(cur, loop)
                if tail is not None:
                    out += tail
                    return out
                out.append(SGotoState(cur))
                self.gotos.append(("shared", cur))
                if stop is not None:
                    # the region that was left sideways ends at `stop`: that end is a block some
                    # paths reach and others pass by (a returning block picked as the join);
                    # a flag in front of IT is what untangles this
                    self.hints.append(stop)
                self.debug_goto("end of an outer region (loop %s)" % (loop[0] if loop else None,), cur)
                self.fallbacks += 1
                return out
            if cur in self.emitted and cur not in self.loops:
                # already emitted elsewhere: code sharing we could not structure
                tail = self.terminal_tail(cur, loop)
                if tail is not None:
                    out += tail
                    return out
                out.append(SGotoState(cur))
                self.gotos.append(("shared", cur))
                self.debug_goto("already emitted (loop %s)" % (loop[0] if loop else None,), cur)
                self.fallbacks += 1
                return out
            one = self.oneshot.get(cur)
            if one is not None and (loop is None or loop[0] != ("oneshot", cur)):
                # Round 38: a block that runs once; a jump to what follows it is a `break`
                inner = self.region(cur, None, (("oneshot", cur), one[0], one[1]))
                if not terminal(inner):
                    inner.append(SBreak())
                out.append(SLoop(inner))
                cur = one[1]
                continue
            if cur in self.loops and (loop is None or loop[0] != cur):
                cur = self.emit_loop(cur, out, loop)
                lp = out[-1]
                if lp.kind == "while" and not breaks(lp.body):
                    # never left normally: nothing after it runs
                    return out
                continue
            if self.blocks[cur].kind in ("for", "forin"):
                # a for header that is not a loop (body never loops back): run it once
                if len(self.blocks[cur].succ) == 2 and cur not in self.emitted                         and not os.environ.get("DEVIRT_NO_ONCE_FOR"):
                    # Round 50 (14.7): written as the `for` it is: the body is what its first
                    # block reaches before the loop's exit (it ends in return / LPH_CRASH() /
                    # break on every path)
                    first_, ex_ = self.blocks[cur].succ
                    body_, todo_ = {cur}, [first_]
                    while todo_:
                        x_ = todo_.pop()
                        if x_ in body_ or x_ == ex_ or x_ not in self.blocks:
                            continue
                        body_.add(x_)
                        todo_ += self.blocks[x_].succ
                    # (only a body that never reaches the loop's exit and is small: SixSense has
                    # headers like this in a 2,900-line region, written out it came to 9,700
                    # lines of copies where the state loop had each block once)
                    if os.environ.get("DEVIRT_SM_DEBUG"):
                        print("[structure] for header B%s (%s) without back edge: body %d blocks, %d of them reach its exit" % (
                            cur, self.blocks[cur].kind, len(body_) - 1,
                            sum(1 for x_ in body_ if x_ != cur and ex_ in self.blocks[x_].succ)), file=sys.stderr)
                    # (Round 53: no size limit for this shape; AquaKL's is 900 blocks. What blew
                    # up SixSense were bodies that DO reach the exit, still refused)
                    if not any(ex_ in self.blocks[x_].succ for x_ in body_ if x_ != cur):
                        self.loop_body[cur] = body_
                        cur = self.emit_loop(cur, out, loop)
                        continue
                out.append(SError("for loop without back edge"))
                return out
            self.emitted.add(cur)
            b = self.blocks[cur]
            out += b.stmts
            if b.kind == "ret":
                out.append(SReturn(b.values))
                return out
            if b.kind == "error":
                out.append(SError(b.error))
                return out
            if b.kind == "crash":
                out.append(SCrash())
                return out
            if b.kind == "end":
                return out
            if b.kind == "goto":
                cur = b.succ[0]
                continue
            # conditional
            t, e = b.succ
            m = self.ipdom_of(cur)
            if loop is not None and m is not None and m not in loop[1] and (m != loop[2] or m in self.stub_follows):
                # (a follow behind exit stubs is where every break ends up,
                # not a join: `if c then stub; break end` keeps the rest here)
                m = None
            if loop is not None and m is not None and m == loop[2] and not os.environ.get("DEVIRT_NO_EXIT_JOIN"):
                # the loop exit post-dominates only because the other paths
                # `break`: the sides may still meet inside the body (an `and`
                # chain whose else edges all go to one block); joining at the
                # exit would emit that block on both sides
                # (no join of their own: the enclosing region's end, when that
                # is in the body, is where the paths that stay meet)
                m = self.common_join(t, e, loop) or (stop if stop is not None and stop in loop[1]
                                                     and stop != loop[0] else m)
            if os.environ.get("DEVIRT_TRACE_BLOCKS") and str(cur) in os.environ["DEVIRT_TRACE_BLOCKS"].split(","):
                print("[trace] cur %s t %s e %s m %s stop %s loop %s exit %s ipdom %s cj %s" % (
                    cur, t, e, m, stop, loop[0] if loop else None, loop[2] if loop else None, self.ipdom_of(cur),
                    self.common_join(t, e, loop)), file=sys.stderr)
            if loop is not None and m == loop[0]:
                if (t == loop[0] or e == loop[0]) and stop is not None and stop != loop[0] and stop in loop[1]:
                    # `if c then continue end` inside a region that ends at a join
                    # in the loop body: the rest stays at this level, so it still
                    # stops there (the join is not emitted twice)
                    c = b.cond if t == loop[0] else negate(b.cond)
                    out.append(SIf(c, SBlock([SContinue()]), SBlock()))
                    cur = e if t == loop[0] else t
                    continue
                # one side continues: the other paths may still meet in the body
                m = self.common_join(t, e, loop) or m
            if m is None:
                # paths that return early keep the join from post-dominating:
                # join at the first block both sides can reach
                m = self.common_join(t, e, loop)
            if self.prefer_stop and stop is not None and m != stop and (t == stop or e == stop) \
                    and (loop is None or (stop != loop[0] and stop != loop[2])):
                # Round 38: one side is the end of this region: that is where they meet
                m = stop
            if m is None:
                # no join point: if one side always leaves (return / break /
                # continue / error), keep the other side at this level
                # (the sides still end at this region's stop: an outer join)
                then = self.region(t, stop, loop)
                if terminal(then):
                    out.append(SIf(b.cond, then, SBlock()))
                    cur = e
                    continue
                els = self.region(e, stop, loop)
                if terminal(els):
                    out.append(SIf(negate(b.cond), els, SBlock()))
                    out += then
                    return out
                out.append(SIf(b.cond, then, els))
                return out
            then = self.region(t, m, loop)
            els = self.region(e, m, loop)
            out.append(SIf(b.cond, then, els))
            cur = m
        return out

    def emit_loop(self, h, out, outer):
        body = self.loop_body[h]
        # exits: successors of body blocks outside the body
        exits = []
        for n in body:
            for s in self.blocks[n].succ:
                if s not in body and s not in exits:
                    exits.append(s)
        ex = None
        if len(exits) == 1:
            ex = exits[0]
        elif exits:
            # prefer the exit that post-dominates the header
            p = self.ipdom_of(h)
            while p is not None and p in body:
                p = self.ipdom_of(p)
            ex = p if p in exits else min(exits, key=lambda x: self.rpo_index.get(x, 1 << 30))
            ex = self.stub_follow(ex, exits, body)
        self.emitted.add(h)
        b = self.blocks[h]
        if b.kind in ("for", "forin"):
            ex = b.succ[1]
        self.loop_exit[h] = ex
        if b.kind in ("for", "forin"):
            loop = (h, body, ex)
            lp = SLoop(self.region(b.succ[0], None, loop))
            lp.kind = b.kind
            lp.forinfo = b.values
            out.append(lp)
            return ex
        inner = SBlock(b.stmts)
        loop = (h, body, ex)
        if b.kind == "goto":
            inner += self.region_after(b.succ[0], loop)
        elif b.kind == "cond":
            t, e = b.succ
            m = self.ipdom_of(h)
            if m is not None and m not in body:
                m = None
            if m is None:
                m = self.common_join(t, e, loop)
            then = self.region(t, m, loop)
            els = self.region(e, m, loop)
            inner.append(SIf(b.cond, then, els))
            if m is not None:
                inner += self.region(m, None, loop)
        elif b.kind == "ret":
            inner.append(SReturn(b.values))
        elif b.kind == "error":
            inner.append(SError(b.error))
        elif b.kind == "crash":
            inner.append(SCrash())
        lp = SLoop(inner)
        out.append(lp)
        return ex

    def is_exit_stub(self, x, body, limit=12):
        """A short straight-line block entered only from the loop body."""
        b = self.blocks.get(x)
        return (b is not None and b.kind == "goto" and x not in self.loops and len(b.stmts) <= limit
                and all(p in body for p in b.preds))

    def stub_follow(self, ex, exits, body):
        """Exits that each run a few statements of their own and then meet in
        one block (`if c then done = false break end ... done = true break`):
        that block is the loop's follow, every stub becomes `stmts; break`
        (terminal_tail copies them)."""
        if not self.is_exit_stub(ex, body):
            return ex
        f = self.blocks[ex].succ[0]
        if f in body or f in self.loops:
            return ex
        n = 0
        for x in exits:
            if x == f:
                n += 1
            elif x != ex and self.is_exit_stub(x, body) and self.blocks[x].succ[0] == f:
                n += 1
        if not n:
            return ex
        self.stub_follows.add(f)
        return f

    def reach_from(self, start, loop):
        """Blocks reachable from `start` without passing the loop header/exit
        (or leaving the loop body)."""
        seen = set()
        st = [start]
        while st:
            x = st.pop()
            if x in seen:
                continue
            if loop is not None and (x == loop[0] or x == loop[2] or x not in loop[1]):
                continue
            if self.bounded and x in self.stops:
                continue                # (the end of this region or of one around it)
            seen.add(x)
            st += self.blocks[x].succ
        return seen

    def common_join(self, t, e, loop):
        """The earliest (reverse post-order) block reachable from both branch
        targets, not yet emitted; None if there is none."""
        a = self.reach_from(t, loop)
        if not a:
            return None
        both = [x for x in self.reach_from(e, loop) if x in a and x not in self.emitted]
        if not both:
            return None
        m = min(both, key=lambda x: self.rpo_index.get(x, 1 << 30))
        # a join the branch targets themselves would be (then/else side empty) is fine;
        # a join inside a nested loop is not (the loop header is where it is entered)
        for h, body in self.loop_body.items():
            if m in body and h != m and (loop is None or h != loop[0]) and (t not in body or e not in body):
                return None
        return m

    def same_as_exit(self, cur, ex):
        """Are blocks cur and ex interchangeable: same statements (as text),
        both simple jumps to the same block?"""
        if ex is None or cur == ex or cur not in self.blocks or ex not in self.blocks:
            return False
        a, b = self.blocks[cur], self.blocks[ex]
        if a.kind != "goto" or b.kind != "goto" or a.succ != b.succ or len(a.stmts) != len(b.stmts):
            return False
        import codegen
        r = codegen.Renderer()
        return all(r.stmt(x, "") == r.stmt(y, "") for x, y in zip(a.stmts, b.stmts))

    def breaking_region(self, cur, h, body, ex, limit=40):
        """Is every block reachable from `cur` (up to the loop exit `ex`) new,
        outside any loop, entered only from itself or the loop `body`, and does
        every path end at `ex`?"""
        if ex is None or ex not in self.blocks:
            return False
        seen = set()
        st = [cur]
        while st:
            x = st.pop()
            if x == ex or x in seen:
                continue
            seen.add(x)
            b = self.blocks[x]
            if len(seen) > limit or x in self.emitted or x in body or b.kind not in ("goto", "cond"):
                return False
            if any(x in lb and h not in lb for lb in self.loop_body.values()):
                # inside some other loop than the ones around this one
                return False
            st += b.succ
        return all(p in seen or p in body for x in seen for p in self.blocks[x].preds)

    def returning_region(self, cur, body, limit=400):
        """Is every block reachable from `cur` new (not emitted), outside any
        loop, entered only from itself or from the loop `body`, and does every
        path end in return / error?"""
        seen = set()
        st = [cur]
        while st:
            x = st.pop()
            if x in seen:
                continue
            seen.add(x)
            if len(seen) > limit or x in self.emitted:
                return False
            st += self.blocks[x].succ
        for x in seen:
            if any(p not in seen and p not in body for p in self.blocks[x].preds):
                return False
        # loops inside the region are fine, loops around it are not
        for h, lb in self.loop_body.items():
            if (h in seen) != bool(lb & seen) or (h in seen and not lb <= seen):
                return False
        return True

    def debug_goto(self, why, cur):
        if not os.environ.get("DEVIRT_DEBUG"):
            return
        if os.environ.get("DEVIRT_BLOCKS") and not getattr(self, "_dumped", False):
            self._dumped = True
            import codegen
            r = codegen.Renderer()
            for bid in sorted(self.blocks, key=lambda x: self.rpo_index.get(x, 1 << 30)):
                bb = self.blocks[bid]
                print("  B%s %s succ %s preds %s loops %s ipdom %s" % (bid, bb.kind, bb.succ, bb.preds, [h for h, body in self.loop_body.items() if bid in body], self.ipdom_of(bid)), file=sys.stderr)
                for x in bb.stmts:
                    try:
                        print("      " + " ".join(r.stmt(x, "")), file=sys.stderr)
                    except Exception:
                        print("      ?", type(x).__name__, file=sys.stderr)
                if bb.kind == "cond":
                    try:
                        print("      if " + r.expr(bb.cond), file=sys.stderr)
                    except Exception:
                        pass
        b = self.blocks[cur]
        print("[goto] block %s: %s; kind %s succ %s preds %s, %d stmts, origin %s, ipdom %s, loops containing: %s"
              % (cur, why, b.kind, b.succ, b.preds, len(b.stmts), b.origin, self.ipdom_of(cur),
                 [h for h, body in self.loop_body.items() if cur in body]), file=sys.stderr)

    def terminal_tail(self, cur, loop=None, limit=40):
        """If `cur` runs straight (gotos only) into a return / error, or into
        the current loop's header (continue) or exit (break), a copy of that
        code (tail duplication: shared return blocks and loop latches, `return`
        from inside a loop). None when it branches, loops or is too long."""
        out = []
        seen = set()
        while True:
            if loop is not None and cur == loop[0] and out is not None and seen:
                out.append(SContinue())
                return out
            if loop is not None and cur == loop[2] and seen:
                out.append(SBreak())
                return out
            if cur in seen or cur in self.loops:
                return None
            seen.add(cur)
            b = self.blocks[cur]
            # copies: declare() marks statements (is_local) per position
            out += [copy.deepcopy(s) for s in b.stmts]
            if len(out) > limit:
                return None
            if b.kind == "ret":
                out.append(SReturn(b.values))
                return out
            if b.kind == "error":
                out.append(SError(b.error))
                return out
            if b.kind == "crash":
                out.append(SCrash())
                return out
            if b.kind != "goto":
                return None
            cur = b.succ[0]

    def region_after(self, cur, loop):
        return self.region(cur, None, loop)


# --------------------------------------------------------------------------
# goto elimination: what the structurer cannot express is rewritten in the
# CFG (semantics-preserving) and the function is structured again

_EXIT_N = [0]
SPLIT_LIMIT = int(os.environ.get("DEVIRT_SPLIT_LIMIT", "3000"))     # statements node splitting may copy per function


def structure(entry, blocks, own=None, rounds=int(os.environ.get("DEVIRT_STRUCTURE_ROUNDS", "60"))):
    """Structurer.run, with its goto fallbacks resolved by CFG rewrites:
    - a jump out of a loop to somewhere other than the loop's exit (a
      multi-level break/continue, a second exit): every exit edge sets a
      selector variable and all of them meet in one dispatch after the loop
      (`exitTo = 1 break` ... `if exitTo == 1 then ... end`), see unify_exits;
    - a block reached again after it was emitted (code shared by paths the
      structurer keeps apart): node splitting, a copy per extra predecessor;
    irreducible loops are split first (make_reducible). Repeats until no goto
    is left; if the copy budget runs out, the function becomes a state
    machine. `own` gets the new variables. -> (entry, body, last Structurer)."""
    # the graph before any rewrite, for the last resort
    first = {}
    for bid, b in blocks.items():
        c = first[bid] = copy.copy(b)
        c.stmts, c.succ = list(b.stmts), list(b.succ)
    first = (entry, first)
    import time
    import backend
    t0 = time.monotonic()
    cap = backend.structure_cap(len(blocks))
    _EXIT_N[0] = 0 if len(blocks) > 300 else 10 ** 9      # (DEVIRT_EXIT_DEBUG: big functions only, each from 0)
    if os.environ.get("DEVIRT_SM_DEBUG"):
        print("[structure] %d blocks, cap %.1fs, fast %s" % (len(blocks), cap, backend.fast_mode()), file=sys.stderr)
    if backend.fast_mode() or len(blocks) > STATE_MACHINE_BLOCKS:
        # out of time (or a function too big for the quadratic rewrites):
        # straight to the always-correct dispatch loop
        if own is not None:
            own.add("state")
        sr = _NoStructurer()
        return entry, state_machine(*first, "state", own), sr
    make_reducible(entry, blocks)
    copied = 0
    nflag = 0
    sr = None
    for _ in range(rounds):
        if time.monotonic() - t0 > cap:
            if sr is None:
                sr = _NoStructurer()
            sr.fallbacks = max(sr.fallbacks, 1)
            break
        sr = Structurer(entry, blocks)
        body = sr.run()
        if not sr.gotos:
            break
        exits = [g for g in sr.gotos if g[0] == "exit" and g[1] in sr.loop_exit]
        if exits:
            nflag += 1
            name = "exitTo" if nflag == 1 else "exitTo%d" % nflag
            if own is not None:
                own.add(name)
            entry = unify_exits(entry, blocks, sr, exits[0][1], name)
            continue
        n = 0
        for g in sr.gotos:
            if g[0] == "shared" and g[1] in blocks and copied < SPLIT_LIMIT:
                k = split_node(blocks, g[1], sr)
                if not k:
                    # one way in: a loop around it is entered twice (emitted
                    # from two branches that never join before it)
                    hs = [h for h, body in sr.loop_body.items() if g[1] in body]
                    hs.sort(key=lambda h: len(sr.loop_body[h]))
                    for h in hs:
                        k = split_node(blocks, h, sr, [p for p in blocks[h].preds
                                                       if p not in sr.loop_body[h]])
                        if k:
                            break
                copied += k
                n += k > 0
                if k and not os.environ.get("DEVIRT_NO_SPLIT_REFRESH"):
                    # the next split needs this graph's dominators (stale ones
                    # copy part of a loop without its header: irreducible)
                    gl, fb = sr.gotos, sr.fallbacks
                    sr = Structurer(entry, blocks)
                    sr.gotos, sr.fallbacks = gl, fb
        if not n:
            break
    if sr.fallbacks or _has_error_marker(body):
        if os.environ.get("DEVIRT_SM_DEBUG"):
            kinds = {}
            for g in sr.gotos:
                kinds[g[0]] = kinds.get(g[0], 0) + 1
            print("[structure]   rounds used %d, flags %d, goto kinds %s, blocks %d, marker %s" % (
                _ + 1, nflag, kinds, len(blocks), _has_error_marker(body)), file=sys.stderr)
            print("[structure] state machine: fallbacks %s, gotos %d, %.1fs, copied %d" % (
                sr.fallbacks, len(sr.gotos), time.monotonic() - t0, copied), file=sys.stderr)
        if REGION_SM:
            alt = _region_tries(first, own, cap)
            if alt is not None:
                return alt
        if own is not None:
            own.add("state")
        body = state_machine(*first, "state", own)
        sr.fallbacks = 0
    return entry, body, sr


# Round 38: when node splitting cannot untangle a function (its copies multiply: 397 blocks
# became 34,000 on samplefirst's main and 90 jumps were still left), the whole function used to
# become one dispatch loop: 27% of samplefirst's lines and 12% of samplesecond's. Now only the
# region around each jump that cannot be expressed becomes a dispatch loop of its own, and the
# function around it is structured as usual. DEVIRT_REGION_SM=0 = the whole function (old).
REGION_SM = os.environ.get("DEVIRT_REGION_SM", "1") not in ("0", "")
REGION_SM_ROUNDS = int(os.environ.get("DEVIRT_REGION_SM_ROUNDS", "400"))
# Round 38 (2): a flag instead of a loop where that is enough. DEVIRT_FLAG_REGIONS=0 = off.
FLAG_REGIONS = os.environ.get("DEVIRT_FLAG_REGIONS", "1") not in ("0", "")
FLAG_FOLD = os.environ.get("DEVIRT_FLAG_FOLD", "1") not in ("0", "")
PREFER_STOP = False
ONESHOT = os.environ.get("DEVIRT_ONESHOT", "1") not in ("0", "")
FLAG_TIMES = int(os.environ.get("DEVIRT_FLAG_TIMES", "2"))
BOUNDED_JOIN = False
# (after, bounded, stop) per attempt, in this order; the first result without a dispatch state
# is taken, else the one with the fewest
REGION_TRIES = [tuple(c == "1" for c in t.strip()) for t in os.environ.get(
    "DEVIRT_REGION_TRIES", "100;110;010;000;101;111").split(";") if len(t.strip()) == 3]
# The three rules the attempts differ in (set per attempt by _region_tries):
# FLAG_AFTER: the region in front of a shared block leaves out what that block leads to;
# BOUNDED_JOIN: a region knows the ends of the regions around it (Structurer.bounded);
# PREFER_STOP: a test next to the end of its region joins there (Structurer.prefer_stop).
FLAG_AFTER = True
REGION_STATS = {"functions": 0, "regions": 0, "whole": 0, "flags": 0, "folded": 0}


def _reject(why):
    d = REGION_STATS.setdefault("rejects", {})
    d[why] = d.get(why, 0) + 1
    return False


def _front_of(blocks, sr, r, x):
    """The part of the function in front of x that its fork r owns: what r dominates, inside
    r's innermost loop, up to x and to where r's paths meet again. With FLAG_AFTER, without
    what x leads to; short tails that only return are part of it wherever they are (they are
    copied where needed). -> (set, list, tails)"""
    inner = None
    for h, body in sr.loop_body.items():
        if r in body and (inner is None or len(body) < len(sr.loop_body[inner])):
            inner = h
    lb = sr.loop_body[inner] if inner is not None else None
    stop = sr.ipdom_of(r)
    # what x leads to (forward edges only) comes after x: not part of the region in front of it
    after, st = set(), [x]
    while st and FLAG_AFTER:
        n = st.pop()
        if n in after or n not in blocks or n not in sr.idom:
            continue
        after.add(n)
        st += [t for t in blocks[n].succ if t in sr.idom and not dominates(sr.idom, t, n)]
    tail = {}

    def is_tail(n):
        """a few statements and a return: copied wherever they are needed (terminal_tail)"""
        if n not in tail:
            tail[n] = FLAG_AFTER and sr.terminal_tail(n) is not None
        return tail[n]
    seen, nodes, tails, st = set(), [], set(), [r]
    while st:
        n = st.pop()
        if n in seen or n == x or n == stop or n not in blocks or n not in sr.idom:
            continue
        if n != r and is_tail(n):
            tails.add(n)
        elif n != r and (not dominates(sr.idom, r, n) or (lb is not None and n not in lb) or n in after):
            continue
        seen.add(n)
        nodes.append(n)
        st += blocks[n].succ
    return seen, nodes, tails


def _flag_region(blocks, sr, x, own, flags, touched):
    """Block x is jumped to by several branches that do not meet there (an `and` / `or` chain
    with statements between its tests: every failed test goes to the same `else` block).
    The part of the function between the fork that owns x (its immediate dominator r) and x
    gets ONE way out: every edge leaving it sets a flag and goes to a new block, which tests
    the flag and goes where the edge went:

        done = false                          (in front of r)
        if a then ... if b then ... done = true end end
        if not done then <x> end

    The edges to the most common target set nothing (the flag's value in front of r is
    theirs). -> True when the graph was changed."""
    import codegen as CG
    r = sr.idom.get(x)
    if r is None or r == x or r not in blocks or x in flags["made"] or x in touched:
        return _reject('no fork / made by a flag / touched this round')
    if flags["times"].get(x, 0) >= FLAG_TIMES:
        # (a block that stays shared after two flags: the next flag would only wrap the test
        # the last one made, without end; samplesecond s_227 made 403 of them)
        return _reject('flagged before')
    rb = blocks[r]
    if rb.kind in ("for", "forin"):
        return _reject('fork is a for header')            # (a `for` header takes no statement in front of its test)
    seen, nodes, tails = _front_of(blocks, sr, r, x)
    if len(nodes) - len(tails) < 2 or (seen - tails) & touched:
        return _reject('region too small or touched')
    for n in nodes:
        if n != r and n not in tails and any(q not in seen for q in blocks[n].preds):
            return _reject('entered in the middle')        # entered in the middle (from behind x): a flag would make a loop
    # a `for` loop and the statement that evaluates its bounds stay on the same side
    heads = {id(blocks[n].values[1]) for n in nodes if blocks[n].kind in ("for", "forin")}
    preps = {id(q.exprs) for n in nodes for q in blocks[n].stmts if isinstance(q, CG.ForPrepS)}
    if heads != preps:
        return _reject('a for loop and its bounds on different sides')
    nodes.sort(key=lambda n: sr.rpo_index.get(n, 1 << 30))
    edges, count = [], {}
    for n in nodes:
        if n in tails:
            # a tail is also entered from outside the region (it is exempt from that check),
            # where the flag has not been set: its own jump (to the return it runs into) is
            # never one of the region's ways out
            continue
        for i, t in enumerate(blocks[n].succ):
            if t not in seen:
                edges.append((n, i, t))
                count[t] = count.get(t, 0) + 1
    targets = sorted(count, key=lambda t: (-count[t], t != x, sr.rpo_index.get(t, 1 << 30)))
    if len(targets) < 2 or x not in count:
        if ONESHOT and targets == [x] and r not in flags["oneshot"] and (r, x) not in flags["banned"]:
            flags["oneshot"][r] = x
            touched |= seen - tails
            touched.add(x)
            REGION_STATS["oneshots"] = REGION_STATS.get("oneshots", 0) + 1
            return True
        return _reject('one target only')
    default, others = targets[0], targets[1:]
    flags["n"] += 1
    flags["times"][x] = flags["times"].get(x, 0) + 1
    k = flags["n"]
    two = len(others) == 1
    name = ("done" if two else "path") + ("" if k == 1 else str(k))
    if own is not None:
        own.add(name)
    # the test(s) behind the region
    disp = []
    for i, t in enumerate(others, 1):
        d = Block(_new_id(blocks))
        d.origin, d.path = rb.origin, rb.path
        blocks[d.id] = d
        d.kind = "cond"
        d.cond = CG.LocalName(name) if two else Bin("CompareEq", CG.LocalName(name), Const(i))
        disp.append(d)
    for i, d in enumerate(disp):
        d.succ = [others[i], disp[i + 1].id if i + 1 < len(disp) else default]
    head = disp[0].id
    flags["made"].update(d.id for d in disp)
    num = {t: i for i, t in enumerate(others, 1)}
    for n, i, t in edges:
        if t == default:
            blocks[n].succ[i] = head
            continue
        stub = Block(_new_id(blocks))
        stub.origin, stub.path = blocks[n].origin, blocks[n].path
        blocks[stub.id] = stub
        stub.kind = "goto"
        stub.stmts = [_set_stmt(name, True if two else num[t])]
        stub.succ = [head]
        blocks[n].succ[i] = stub.id
        flags["made"].add(stub.id)
    rb.stmts.insert(0, _set_stmt(name, False if two else 0))
    touched |= seen - tails
    touched.add(x)
    touched.update(targets)
    recompute_preds(blocks)
    REGION_STATS["flags"] += 1
    return True


def fold_flags(body, names):
    """A flag whose setting code is only tests is the value of one and/or expression:

        done = false                      (anywhere before, same statement list)
        if a then if b then done = true end end
        if done then X else Y end     ->  if a and b then X else Y end

    Only when every assignment and the one test of the flag are in that shape (the flags are
    made by _flag_region, nothing else reads them). `names` loses the folded ones.
    -> number of flags folded."""
    import codegen as CG
    from luasym import Un

    def flag_of(e):
        return e.name if isinstance(e, CG.LocalName) and e.name in names else None

    def assign(st):
        """(flag, value) for `flag = <constant>`"""
        if isinstance(st, CG.AssignS) and len(st.targets) == 1 and flag_of(st.targets[0]) \
                and len(st.values.items) == 1 and st.values.tail is None and isinstance(st.values.items[0], Const):
            return st.targets[0].name, st.values.items[0].v
        return None

    def test(st):
        """(flag, negated) for `if flag then` / `if not flag then`"""
        if not isinstance(st, SIf):
            return None
        c = st.cond
        if flag_of(c):
            return c.name, False
        if isinstance(c, Un) and c.op == "Not" and flag_of(c.a):
            return c.a.name, True
        return None

    # how often each flag is initialised / set / tested, anywhere
    inits, sets, tests, other = {}, {}, {}, set()

    def count(stmts):
        for st in stmts:
            a = assign(st)
            if a is not None:
                d = sets if a[1] is True else inits if a[1] is False else None
                if d is None:
                    other.add(a[0])
                else:
                    d[a[0]] = d.get(a[0], 0) + 1
                continue
            if isinstance(st, SIf):
                t = test(st)
                if t is not None:
                    tests[t[0]] = tests.get(t[0], 0) + 1
                count(st.then)
                count(st.els)
            elif isinstance(st, SLoop):
                count(st.body)
    count(body)

    def expr_of(stmts, f):
        """The condition under which this statement list sets flag f, or True / False when it
        always / never does; None when it does anything else. -> (expr, number of sets)"""
        if not stmts:
            return False, 0
        if len(stmts) != 1:
            return None, 0
        st = stmts[0]
        if assign(st) == (f, True):
            return True, 1
        if not isinstance(st, SIf) or test(st) is not None:
            return None, 0
        a, na = expr_of(st.then, f)
        b, nb = expr_of(st.els, f)
        if a is None or b is None:
            return None, 0
        c, n = st.cond, na + nb
        if a is True and b is False:
            return c, n
        if a is False and b is True:
            return negate(c), n
        if a is False and b is False:
            return None, 0              # (sets nothing: not a shape _flag_region makes)
        if b is False:
            return Bin("And", c, a), n
        if a is False:
            return Bin("And", negate(c), b), n
        if a is True and b is not True:
            return Bin("Or", c, b), n
        if b is True and a is not True:
            return Bin("Or", negate(c), a), n
        return None, 0                  # (both sides have tests of their own: c would run twice)

    folded = [0]

    def walk(stmts):
        i = 0
        while i < len(stmts):
            st = stmts[i]
            if isinstance(st, SLoop):
                walk(st.body)
            elif isinstance(st, SIf):
                t = test(st)
                f = t[0] if t else None
                if f and i > 0 and tests.get(f) == 1 and inits.get(f) == 1 and f not in other:
                    e, n = expr_of(stmts[i - 1:i], f)
                    init = [k for k in range(i - 1) if assign(stmts[k]) == (f, False)]
                    if e is not None and e is not True and e is not False and n == sets.get(f, 0) and len(init) == 1:
                        st.cond = negate(e) if t[1] else e
                        del stmts[i - 1]
                        del stmts[init[0]]
                        names.discard(f)
                        folded[0] += 1
                        i -= 2
                        st = stmts[i]
                walk(st.then)
                walk(st.els)
            i += 1
    walk(body)
    return folded[0]


def _region_of(blocks, sr, r):
    """The single-entry region headed by r: what r dominates, up to (not including) r's
    immediate post-dominator. -> (nodes, exit targets in first-use order), or None when
    something outside the region jumps into its middle."""
    stop = sr.ipdom_of(r)
    seen, nodes, st = set(), [], [r]
    while st:
        n = st.pop()
        if n in seen or n == stop or n not in blocks:
            continue
        if n != r and not dominates(sr.idom, r, n):
            continue                    # (also reached from outside: an exit target)
        seen.add(n)
        nodes.append(n)
        st += blocks[n].succ
    for n in nodes:
        if n != r and any(q not in seen for q in blocks[n].preds):
            return None
    # a `for` loop and the statement that evaluates its bounds / iterator (ForPrepS) go
    # together: the dispatch loop turns both into states, the structurer into one `for`
    import codegen as CG
    heads = {id(blocks[n].values[1]) for n in nodes if blocks[n].kind in ("for", "forin")}
    preps = {id(st.exprs) for n in nodes for st in blocks[n].stmts if isinstance(st, CG.ForPrepS)}
    if heads != preps:
        return None
    exits = []
    for n in nodes:
        for t in blocks[n].succ:
            if t not in seen and t not in exits:
                exits.append(t)
    return nodes, exits


def _make_region_block(blocks, r, nodes, exits, own, k):
    """Replace the region by ONE block (id r) whose statements are the region's dispatch loop;
    its successors are the region's exits (a selector variable picks among several)."""
    import codegen as CG
    name = "state" if k == 1 else "state%d" % k
    sel = None
    if len(exits) > 1:
        sel = "leave" if k == 1 else "leave%d" % k
        if own is not None:
            own.add(sel)
    sub = {n: blocks[n] for n in nodes}
    body = state_machine(r, sub, name, own, exits={t: i for i, t in enumerate(exits, 1)}, exit_name=sel,
                         var_base=100 * k)
    old = blocks[r]
    for n in nodes:
        del blocks[n]
    nb = Block(r)
    nb.origin, nb.path = old.origin, old.path
    nb.stmts = list(body)
    blocks[r] = nb
    if not exits:
        nb.kind = "ret"         # (never reached: every path of the region returns inside the loop)
        nb.values = None
    elif len(exits) == 1:
        nb.kind = "goto"
        nb.succ = [exits[0]]
    else:
        cur = nb
        for i, t in enumerate(exits[:-1], 1):
            cur.kind = "cond"
            cur.cond = Bin("CompareEq", CG.LocalName(sel), Const(i))
            if i == len(exits) - 1:
                cur.succ = [t, exits[-1]]
            else:
                nxt = Block(_new_id(blocks))
                nxt.origin, nxt.path = old.origin, old.path
                blocks[nxt.id] = nxt
                cur.succ = [t, nxt.id]
                cur = nxt
    recompute_preds(blocks)


def _collapse_regions(entry, blocks, sr, own, counter):
    """One round: the region around every jump the Structurer run `sr` could not express
    becomes a state-machine block. -> regions made (0: no progress possible)."""
    roots = []
    for g in sr.gotos:
        r = sr.idom.get(g[1]) if g[0] == "shared" else g[1]
        if r is not None and r in blocks and r not in roots:
            roots.append(r)
    roots.sort(key=lambda n: sr.rpo_index.get(n, 1 << 30))     # outer regions first
    done, made = set(), 0
    for r in roots:
        reg = None
        for _ in range(12):
            if r in done or r not in blocks:
                break
            reg = _region_of(blocks, sr, r)
            if reg is not None and len(reg[0]) >= 2:
                break
            # not single-entry, or nothing but the fork itself: widen to the enclosing fork
            reg = None
            up = sr.idom.get(r)
            if up is None or up == r:
                break
            r = up
        if reg is None:
            continue
        nodes, exits = reg
        if any(n in done for n in nodes):
            continue                    # (inside a region made this round)
        if len(nodes) == len(blocks):
            continue                    # the whole function: the old fallback does that
        counter[0] += 1
        _make_region_block(blocks, r, nodes, exits, own, counter[0])
        done.update(nodes)
        made += 1
    return made


def _dispatch_states(body):
    """Number of `if stateN == K` tests in a structured body (what is still a dispatch loop)."""
    import codegen as CG
    n = 0
    st = [body]
    while st:
        x = st.pop()
        if isinstance(x, list):
            st += x
        elif isinstance(x, SIf):
            c = x.cond
            if getattr(c, "op", None) == "CompareEq" and isinstance(getattr(c, "a", None), CG.LocalName) \
                    and str(c.a.name).startswith("state"):
                n += 1
            st += [x.then, x.els]
        elif isinstance(x, SLoop):
            st.append(x.body)
    return n


def _region_tries(first, own, cap):
    """_region_structure under each rule set of REGION_TRIES; the result with the fewest
    dispatch states (then the fewest helper variables) wins. -> (entry, body, sr) or None"""
    global FLAG_AFTER, BOUNDED_JOIN, PREFER_STOP
    import time
    saved = (FLAG_AFTER, BOUNDED_JOIN, PREFER_STOP)
    best = None
    t_all = time.monotonic()
    try:
        for cfg in REGION_TRIES:
            if best is not None and time.monotonic() - t_all > cap * 3:
                break
            FLAG_AFTER, BOUNDED_JOIN, PREFER_STOP = cfg
            names = set()
            stats = dict(REGION_STATS)
            res = _region_structure(first, names, time.monotonic(), cap / 2.0)
            # (the counters keep only what the winner did)
            delta = {k: v - stats.get(k, 0) for k, v in REGION_STATS.items() if isinstance(v, int)}
            for k in delta:
                REGION_STATS[k] = stats.get(k, 0)
            if res is None:
                continue
            score = (_dispatch_states(res[1]), len(names))
            if best is None or score < best[0]:
                best = (score, res, names, cfg, delta)
            if score[0] == 0:
                break
    finally:
        FLAG_AFTER, BOUNDED_JOIN, PREFER_STOP = saved
    if best is None:
        return None
    for k, v in best[4].items():
        REGION_STATS[k] = REGION_STATS.get(k, 0) + v
    wins = REGION_STATS.setdefault("tries_won", {})
    key = "".join("1" if c else "0" for c in best[3])
    wins[key] = wins.get(key, 0) + 1
    if own is not None:
        own.update(best[2])
    if os.environ.get("DEVIRT_SM_DEBUG"):
        print("[structure] region structurer: rule set %s wins with %d dispatch states, %d helper variables"
              % (key, best[0][0], best[0][1]), file=sys.stderr)
    return best[1]


def _region_structure(first, own, t0, cap):
    """Structure the function with region state machines. -> (entry, body, Structurer) or None
    (no progress, or out of time: the caller makes the whole function a state machine)."""
    import time
    entry, src = first
    blocks = {}
    for bid, b in src.items():
        c = blocks[bid] = copy.copy(b)
        c.stmts, c.succ, c.preds = list(b.stmts), list(b.succ), list(b.preds)
    recompute_preds(blocks)
    names = set()
    make_reducible(entry, blocks)
    counter, nflag = [0], 0
    flags = {"n": 0, "made": set(), "oneshot": {}, "banned": set(), "times": {}}

    def gave_up(why, sr=None):
        REGION_STATS.setdefault("gave_up", {})
        REGION_STATS["gave_up"][why] = REGION_STATS["gave_up"].get(why, 0) + 1
        if os.environ.get("DEVIRT_SM_DEBUG"):
            print("[structure] region structurer gave up: %s (%d blocks at the start, %d now, %d flags, %d regions, "
                  "%.1fs, jumps left: %s)" % (why, len(src), len(blocks), flags["n"], counter[0],
                                               time.monotonic() - t0,
                                               [g[:2] for g in sr.gotos[:6]] if sr is not None else "?"),
                  file=sys.stderr)
        return None

    sr = None
    for _ in range(REGION_SM_ROUNDS):
        if time.monotonic() - t0 > cap * 2:
            return gave_up("out of time", sr)
        if flags["n"] > 2 * len(src) + 20:
            return gave_up("flags without end", sr)
        sr = Structurer(entry, blocks)
        sr.prefer_stop = PREFER_STOP
        sr.bounded = BOUNDED_JOIN
        sr.oneshot = {}
        for r, x in list(flags["oneshot"].items()):
            front = _front_of(blocks, sr, r, x) if r in sr.idom and x in sr.idom else None
            if front is not None and all(t in front[0] or t == x for n in front[1] if n not in front[2]
                                         for t in blocks[n].succ):
                sr.oneshot[r] = (front[0], x)
            else:
                del flags["oneshot"][r]         # (the graph changed under it: no longer one way out)
        body = sr.run()
        bad = {g[1][1] for g in sr.gotos if g[0] == "exit" and isinstance(g[1], tuple)}
        if bad:
            # a one-shot block the structurer could not keep closed: not that one again
            for r in bad:
                flags["banned"].add((r, flags["oneshot"].pop(r, None)))
            continue
        if not sr.gotos:
            if _has_error_marker(body):
                return gave_up("error marker in the result", sr)
            if FLAG_FOLD and flags["n"]:
                REGION_STATS["folded"] += fold_flags(body, names)
            if own is not None:
                own.update(names)
            REGION_STATS["functions"] += 1
            REGION_STATS["regions"] += counter[0]
            if os.environ.get("DEVIRT_SM_DEBUG"):
                print("[structure] region state machines: %d region(s), %d blocks left around them"
                      % (counter[0], len(blocks)), file=sys.stderr)
            sr.fallbacks = 0
            return entry, body, sr
        exits = [g for g in sr.gotos if g[0] == "exit" and g[1] in sr.loop_exit]
        if exits and nflag < 12:
            nflag += 1
            name = "exitTo" if nflag == 1 else "exitTo%d" % nflag
            names.add(name)
            entry = unify_exits(entry, blocks, sr, exits[0][1], name)
            continue
        # a flag first (no loop at all), a dispatch loop for what a flag cannot do
        done = False
        if FLAG_REGIONS:
            shared = []
            for g in sr.gotos:
                if g[0] == "shared" and g[1] in blocks and g[1] not in shared:
                    shared.append(g[1])
            for x in sr.hints:
                if x in blocks and x not in shared:
                    shared.append(x)
            shared.sort(key=lambda n: -sr.rpo_index.get(n, 1 << 30))    # the last one first
            touched = set()
            for x in shared:
                if _flag_region(blocks, sr, x, names, flags, touched):
                    done = True
        if done:
            continue
        if _collapse_regions(entry, blocks, sr, names, counter) <= 0:
            return gave_up("no region can be made", sr)
    return gave_up("too many rounds", sr)


class _NoStructurer:
    fallbacks = 0
    gotos = ()


ONCE_FOR_BLOCKS = int(os.environ.get("DEVIRT_ONCE_FOR_BLOCKS", "40"))      # Round 50
STATE_MACHINE_BLOCKS = int(os.environ.get("DEVIRT_STATE_MACHINE_BLOCKS", "6000"))


def _has_error_marker(body):
    """Structuring left a jump it could not express (SGotoState) or gave up
    (`structuring did not terminate`, a for header without back edge)."""
    st = [body]
    while st:
        x = st.pop()
        if isinstance(x, list):
            st += x
        elif isinstance(x, SGotoState):
            return True
        elif type(x) is SError and x.msg in ("structuring did not terminate", "for loop without back edge"):
            return True
        elif isinstance(x, SIf):
            st += [x.then, x.els]
        elif isinstance(x, SLoop):
            st.append(x.body)
    return False


def state_machine(entry, blocks, name, own=None, exits=None, exit_name=None, var_base=0):
    """Last resort, always correct: the whole function as a dispatch loop
    over its blocks (`local state = 1 while true do if state == 1 then ...`).
    Round 38: also for a region of a function (`blocks` = the region's blocks): `exits` maps
    each target outside the region to its number; a jump there sets `exit_name` to that number
    (when there is more than one exit) and breaks out of the dispatch loop. `var_base` keeps
    the helper variables of several regions apart.
    A numeric/generic `for` header becomes explicit states: numeric loops
    keep their index/limit/step in hidden locals (evaluated where the loop's
    ForPrep was, then tested and stepped with Lua's rules); generic loops
    run the original `for ... in` inside a coroutine that yields each step's
    values, so the iterator protocol (pairs, __iter, generalized table
    iteration) is still Luau's own. `own` gets the new variable names."""
    import codegen as CG
    exits = exits or {}
    order = rpo(entry, lambda n: [t for t in blocks[n].succ if t in blocks])
    num = {bid: i for i, bid in enumerate(order, 1)}
    names = [name]
    fors = [bid for bid in order if blocks[bid].kind in ("for", "forin")]
    loopinfo = {}       # header -> dict
    latch_of = {}
    if fors:
        preds = {n: [] for n in order}
        for n in order:
            for t in blocks[n].succ:
                if t in preds:
                    preds[t].append(n)
        idom, _ = dominators(entry, lambda n: [t for t in blocks[n].succ if t in num], lambda n: preds.get(n, []))
        nxt = len(order) + 1
        for k, h in enumerate(fors, 1 + var_base):
            b = blocks[h]
            info = {"k": k, "kind": b.kind, "test": num[h], "init": nxt, "step": nxt + 1, "prep_done": False}
            nxt += 2
            if b.kind == "for":
                info["vars"] = ["forIndex%d" % k, "forLimit%d" % k, "forStep%d" % k]
            else:
                info["vars"] = ["forIter%d" % k, "forF%d" % k, "forS%d" % k, "forC%d" % k, "forOk%d" % k]
            names += info["vars"]
            loopinfo[h] = info
            latch_of[h] = {p for p in preds.get(h, []) if p in idom and dominates(idom, h, p)}
    exprs_owner = {}
    for h, info in loopinfo.items():
        exprs_owner[id(blocks[h].values[1])] = h

    def L(nm):
        return CG.LocalName(nm)

    def init_stmts(h):
        info = loopinfo[h]
        lst = list(blocks[h].values[1])
        tail = None
        if lst and isinstance(lst[-1], CG.TailRef):
            tail = lst.pop().tail
        if info["kind"] == "for":
            return [CG.AssignS([L(v) for v in info["vars"]], S.Multi(lst[:3]))]
        it, f, s_, c = info["vars"][:4]
        # a new loop: no iterator coroutine left over from a `break`
        return [CG.AssignS([L(f), L(s_), L(c)], S.Multi(lst, tail)),
                CG.AssignS([L(it)], S.Multi([Const(None)]))]

    def jump(src, t):
        """The statements of a jump to block t (a list: leaving the region takes two)."""
        if t in exits:
            return ([_set_stmt(exit_name, exits[t])] if exit_name else []) + [SBreak()]
        return [goto_from(src, t)]

    def goto_from(src, t):
        if t in loopinfo:
            info = loopinfo[t]
            if src in latch_of[t]:
                return _set_stmt(name, info["step"])
            # entered from where its ForPrep ran: straight to the test;
            # from anywhere else (a copy made by node splitting): init first
            return _set_stmt(name, info["test"] if src == info.get("prep_block") else info["init"])
        return _set_stmt(name, num[t])

    # ForPrep statements: the loop's expressions are evaluated right there
    stmts_of = {}
    for bid in order:
        out = []
        for st in blocks[bid].stmts:
            if isinstance(st, CG.ForPrepS) and id(st.exprs) in exprs_owner:
                h = exprs_owner[id(st.exprs)]
                out += init_stmts(h)
                loopinfo[h]["prep_done"] = True
                loopinfo[h]["prep_block"] = bid
                continue
            out.append(st)
        stmts_of[bid] = out
    cases = []
    for bid in order:
        b = blocks[bid]
        out = SBlock(stmts_of[bid])
        if b.kind == "goto":
            out += jump(bid, b.succ[0])
        elif b.kind == "cond":
            out.append(SIf(b.cond, SBlock(jump(bid, b.succ[0])), SBlock(jump(bid, b.succ[1]))))
        elif b.kind == "ret":
            out.append(SReturn(b.values))
        elif b.kind == "error":
            out.append(SError(b.error))
        elif b.kind == "crash":
            out.append(SCrash())
        elif b.kind == "for":
            info = loopinfo[bid]
            i, lim, stp = (L(v) for v in info["vars"])
            zero = Const(0)
            test = Bin("Or", Bin("And", Bin("CompareLt", zero, stp), Bin("CompareLe", i, lim)),
                       Bin("And", Bin("CompareLe", stp, zero), Bin("CompareLe", lim, i)))
            var = b.values[0]
            then = SBlock([CG.AssignS([var], S.Multi([L(info["vars"][0])]))] + jump(bid, b.succ[0]))
            out.append(SIf(test, then, SBlock(jump(bid, b.succ[1]))))
        elif b.kind == "forin":
            info = loopinfo[bid]
            it, f, s_, c, ok = info["vars"]
            vs = list(b.values[0])
            inner = ", ".join("v%d" % j for j in range(1, len(vs) + 1)) or "_"
            # the coroutine is made on the first test after the init state
            mk = CG.FuncE(["coroutine.wrap(function(f, s, c)",
                           "\tfor %s in f, s, c do" % inner,
                           "\t\tcoroutine.yield(true, %s)" % inner,
                           "\tend",
                           "end)"])
            out.append(SIf(Bin("CompareEq", L(it), Const(None)), SBlock([CG.AssignS([L(it)], S.Multi([mk]))]), SBlock()))
            call = CG.CallE(L(it), S.Multi([L(f), L(s_), L(c)]))
            out.append(CG.AssignS([L(ok)] + vs, S.Multi([], CG.InlineTail(call))))
            done = SBlock([CG.AssignS([L(it)], S.Multi([Const(None)]))] + jump(bid, b.succ[1]))
            out.append(SIf(L(ok), SBlock(jump(bid, b.succ[0])), done))
        else:
            out.append(SReturn(None))
        cases.append((num[bid], out))
    for h, info in loopinfo.items():
        init = SBlock(init_stmts(h))
        init.append(_set_stmt(name, info["test"]))
        cases.append((info["init"], init))
        b = blocks[h]
        if info["kind"] == "for":
            i, lim, stp = (L(v) for v in info["vars"])
            step = SBlock([CG.AssignS([i], S.Multi([Bin("Add", L(info["vars"][0]), stp)])),
                           _set_stmt(name, info["test"])])
        else:
            step = SBlock([_set_stmt(name, info["test"])])
        cases.append((info["step"], step))
    if own is not None:
        own.update(names)
    cases.sort(key=lambda kv: kv[0])

    def dispatch(lo, hi):
        # an `elseif` chain is nested ifs to Luau's parser (its recursion
        # limit is ~200 levels): long chains are split on `state < k`
        if hi - lo <= STATE_CHAIN:
            chain = SBlock()
            for k, out in reversed(cases[lo:hi]):
                test = Bin("CompareEq", CG.LocalName(name), Const(k))
                chain = SBlock([SIf(test, out, chain)])
            return chain
        mid = (lo + hi) // 2
        test = Bin("CompareLt", CG.LocalName(name), Const(cases[mid][0]))
        return SBlock([SIf(test, dispatch(lo, mid), dispatch(mid, hi))])

    return SBlock([_set_stmt(name, 1), SLoop(dispatch(0, len(cases)))])


STATE_CHAIN = 64


def sccs(nodes, succ):
    """Strongly connected components of the subgraph on `nodes` (iterative Tarjan)."""
    index, low, on, stack, out = {}, {}, set(), [], []
    n = 0
    for root in nodes:
        if root in index:
            continue
        work = [(root, iter([s for s in succ(root) if s in nodes]))]
        index[root] = low[root] = n
        n += 1
        stack.append(root)
        on.add(root)
        while work:
            v, it = work[-1]
            for w in it:
                if w not in index:
                    index[w] = low[w] = n
                    n += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter([s for s in succ(w) if s in nodes])))
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    comp = set()
                    while True:
                        w = stack.pop()
                        on.discard(w)
                        comp.add(w)
                        if w == v:
                            break
                    out.append(comp)
    return out


def make_reducible(entry, blocks):
    """Irreducible loops (a cycle entered at more than one block: the
    structurer finds no natural loop there) become reducible by node
    splitting: the entry first in reverse post-order is the header; the
    blocks another entry reaches before the header are copied for the
    edges from outside, and those copies run into the header. Nested cycles
    (the component minus its header) are handled the same way.
    -> number of splits."""
    copied = 0
    for _ in range(200):
        order = rpo(entry, lambda n: blocks[n].succ)
        rank = {n: i for i, n in enumerate(order)}
        if not _split_irreducible(entry, blocks, set(order), rank):
            break
        copied += 1
        if sum(len(b.stmts) + 1 for b in blocks.values()) > 50 * SPLIT_LIMIT:
            break
    return copied


def _split_irreducible(entry, blocks, nodes, rank):
    succ = lambda n: blocks[n].succ  # noqa: E731
    for comp in sccs(sorted(nodes, key=lambda n: rank.get(n, 1 << 30)), succ):
        if len(comp) == 1:
            continue
        entries = sorted({n for n in comp if n == entry or any(p not in comp for p in blocks[n].preds)},
                         key=lambda n: rank.get(n, 1 << 30))
        if not entries:
            continue
        h = entries[0]
        if len(entries) > 1:
            e = entries[1]
            # blocks e reaches inside the component without passing h
            region = []
            st = [e]
            while st:
                x = st.pop()
                if x in region or x == h or x not in comp:
                    continue
                region.append(x)
                st += blocks[x].succ
            m = copy_region(blocks, region)
            for p in set(blocks[e].preds):
                if p not in comp:
                    blocks[p].succ = [m[e] if s == e else s for s in blocks[p].succ]
            recompute_preds(blocks)
            return True
        if _split_irreducible(entry, blocks, comp - {h}, rank):
            return True
    return False


def copy_region(blocks, region):
    """New blocks copying `region`; edges inside it go to the copies, edges
    out of it where the originals' go. One deepcopy memo for the region:
    objects shared between its blocks (a ForPrepS and its `for` header's
    LoopExprs) stay shared in the copy. -> {original id: copy id}."""
    m = {}
    for r in region:
        m[r] = _new_id(blocks)
        blocks[m[r]] = Block(m[r])
    memo = {}
    for r in region:
        o, c = blocks[r], blocks[m[r]]
        c.stmts = copy.deepcopy(o.stmts, memo)
        c.cond = copy.deepcopy(o.cond, memo)
        c.values = copy.deepcopy(o.values, memo)
        c.kind, c.error, c.origin, c.path = o.kind, o.error, o.origin, o.path
        c.succ = [m.get(s, s) for s in o.succ]
    return m


def _new_id(blocks):
    return max(blocks) + 1


def _set_stmt(name, v):
    import codegen as CG
    return CG.AssignS([CG.LocalName(name)], S.Multi([Const(v)]))


def unify_exits(entry, blocks, sr, h, name):
    """Loop `h` gets a single exit: each other exit x_k is entered through a
    stub `name = k` and a dispatch block after the loop picks the target
    (`if name == k then goto x_k ... else goto <main exit>`). `name` is reset
    on the way into the loop, so a stale value of an earlier run of the loop
    never selects an exit."""
    import codegen as CG
    body = sr.loop_body[h]
    main = sr.loop_exit[h]
    exits = []
    for n in sorted(body, key=lambda x: sr.rpo_index.get(x, 1 << 30)):
        for s in blocks[n].succ:
            if s not in body and s not in exits:
                exits.append(s)
    others = [x for x in exits if x != main]
    if main is None:
        main, others = others[-1], others[:-1]
    # dispatch chain: D_1 .. D_n, the last one falls through to the main exit
    disp = []
    for k, x in enumerate(others, 1):
        d = Block(_new_id(blocks))
        blocks[d.id] = d
        d.kind = "cond"
        d.cond = Bin("CompareEq", CG.LocalName(name), Const(k))
        disp.append(d)
    for i, d in enumerate(disp):
        d.succ = [others[i], disp[i + 1].id if i + 1 < len(disp) else main]
    head = disp[0].id if disp else main
    stub = {}
    for k, x in enumerate(others, 1):
        st = Block(_new_id(blocks))
        blocks[st.id] = st
        st.stmts = [_set_stmt(name, k)]
        st.succ = [head]
        stub[x] = st.id
    stub[main] = head
    for n in body:
        b = blocks[n]
        b.succ = [stub.get(s, s) if s not in body else s for s in b.succ]
    # reset on entry to the loop: a block of its own in front of the header
    # (a `for` header predecessor would drop statements put into it)
    pre = Block(_new_id(blocks))
    blocks[pre.id] = pre
    pre.stmts = [_set_stmt(name, None)]
    pre.succ = [h]
    for p in set(blocks[h].preds):
        if p not in body:
            blocks[p].succ = [pre.id if s == h else s for s in blocks[p].succ]
    if h == entry:
        entry = pre.id
    recompute_preds(blocks)
    return entry


def split_node(blocks, x, sr, preds=None):
    """Node splitting: one copy of the region x heads per predecessor but the
    first (reverse post-order). The region is what x dominates up to where the
    paths sharing x meet again, so each copy keeps its inner joins.
    -> number of statements copied."""
    b = blocks[x]
    cand, preds = b.preds if preds is None else preds, []
    for p in cand:
        if p not in preds and p != x:
            preds.append(p)
    if len(preds) < 2:
        return 0
    preds.sort(key=lambda p: sr.rpo_index.get(p, 1 << 30))

    def region_to(stop):
        out = []
        st = [x]
        while st:
            n = st.pop()
            if n in out or n == stop or n not in blocks or not dominates(sr.idom, x, n):
                continue
            out.append(n)
            st += blocks[n].succ
        return out, sum(len(blocks[n].stmts) + 1 for n in out)
    # up to where the paths that share x meet again (the join of the branch
    # that forks them), else up to x's own join, else x alone
    fork = sr.idom.get(x)
    for stop in ([sr.ipdom_of(fork)] if fork is not None and fork != x else []) + [sr.ipdom_of(x)]:
        region, size = region_to(stop)
        if x in region and size <= SPLIT_LIMIT // 4:
            break
    else:
        region, size = [x], len(b.stmts) + 1
    n = 0
    for p in preds[1:]:
        m = copy_region(blocks, region)
        pb = blocks[p]
        pb.succ = [m[x] if s == x else s for s in pb.succ]
        n += size
    recompute_preds(blocks)
    return n


def reachable_rev(start, succ):
    seen = set()
    st = [start]
    while st:
        x = st.pop()
        if x in seen:
            continue
        seen.add(x)
        st += succ.get(x, [])
    return seen


# --------------------------------------------------------------------------
# cleanup of the structured AST

def negate(c):
    from luasym import Un, Bin
    if isinstance(c, Un) and c.op == "Not":
        return c.a
    flip = {"CompareEq": "CompareNe", "CompareNe": "CompareEq"}
    if isinstance(c, Bin) and c.op in flip:
        return Bin(flip[c.op], c.a, c.b)
    return Un("Not", c)


def cleanup(stmts, in_loop_tail=False):
    """Trailing `continue` in loops, empty then-branches, nested cleanups."""
    out = SBlock()
    for i, st in enumerate(stmts):
        # nothing after a statement that always leaves can run
        dead_after = isinstance(st, SIf) and terminal(st.then) and terminal(st.els)
        last = i == len(stmts) - 1 or dead_after
        if isinstance(st, SIf):
            st.then = cleanup(st.then, in_loop_tail and last)
            st.els = cleanup(st.els, in_loop_tail and last)
            if in_loop_tail and last:
                # else: if c then continue end; R  ->  elseif not c then R
                st.els = _tail_guard_to_if(st.els)
            if not st.then and st.els:
                st.cond, st.then, st.els = negate(st.cond), st.els, SBlock()
            if not st.then and not st.els and not _has_call(st.cond):
                st = None
        elif isinstance(st, SLoop):
            st.body = cleanup(st.body, True)
        elif isinstance(st, SContinue) and last and in_loop_tail:
            st = None
        if st is not None:
            out.append(st)
        if dead_after:
            break
    return out


def _tail_guard_to_if(stmts):
    """At a loop body's tail, `if c then continue end; R` == `if not c then R end`."""
    if (len(stmts) >= 2 and isinstance(stmts[0], SIf) and not stmts[0].els
            and len(stmts[0].then) == 1 and isinstance(stmts[0].then[0], SContinue)):
        return SBlock([SIf(negate(stmts[0].cond), SBlock(stmts[1:]), SBlock())])
    return stmts


def _has_call(e):
    import codegen as CG
    return any(isinstance(x, CG.CallE) for x in CG.walk(e))


def breaks(stmts):
    """Does this loop body contain a `break` of its own loop?"""
    for st in stmts:
        if isinstance(st, SBreak):
            return True
        if isinstance(st, SIf) and (breaks(st.then) or breaks(st.els)):
            return True
    return False


def terminal(stmts):
    """Does this statement list always leave (return, break, continue, error)?"""
    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, (SReturn, SBreak, SContinue, SError, SGotoState)):
        return True
    if isinstance(last, SIf):
        return terminal(last.then) and terminal(last.els)
    return False
