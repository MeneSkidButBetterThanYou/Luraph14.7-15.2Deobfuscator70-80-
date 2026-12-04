"""
Luraph v15 devirtualizer (front end + driver): lifts the VM protos
captured by the harness (*.protos.json) back into Luau with real control
flow. The IR and the back end are shared (ir.py, backend.py).

    python obfuscators/luraph_v15/devirt.py <src> <protos.json> [--all OUT | --raw KEY | --lift KEY | --op ...]

How it works (no hardcoded opcode table; handlers are randomized per build):
  * vmmap.maker_info finds each closure maker and its VM closure. The static
    VM model (VMModel) knows the closure prologue, the dispatch loops by mode
    value (`if k==93 then while true do ...`) and the return code after the
    handler function.
  * For every instruction, luasym.Interp runs one iteration of the real
    dispatch loop: operand arrays and helpers are concrete (from the dump),
    registers are symbolic. Instruction decoders (self-modifying handlers)
    simply run and the instruction is dispatched again. Branches on symbolic
    conditions fork the run; the paths become an IR tree per instruction.
  * The instruction graph is then structured into Luau (structure.py).
"""
import json
import os
import re
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))     # deobf/: the shared modules
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from obfuscators.luraph_v15 import vmmap  # noqa: E402
import backend  # noqa: E402
import luasym as S  # noqa: E402
from luasym import (LTable, Builtin, LuaFunc, Buf, Unsupported, Expr, Const, Reg, Pseudo, Global,  # noqa: E402
                    Upval, Index, Bin, Un, IfExp, TempVal, Vararg, ClosureExpr, Multi, TempTail,
                    VarargTail, SymList, TailCount, RegFile, EnvTable, UpContainer, Scope,
                    BreakSig, ReturnSig, YieldSig, is_sym)
from luasym import ContinueSig  # noqa: E402
from ir import (IRStmt, Assign, CallStmt, SetList, GenIter, Outcome, Next, Ret, Crash, Node,  # noqa: E402,F401
                ForPrep, Close, Opaque, Vec, Missing, fmt_expr, fmt_any, fmt_tail, fmt_multi, fmt_const,
                fmt_stmt, fmt_node)


# --------------------------------------------------------------------------
# captured data

_NOVAL = object()


class PatchLog(dict):
    """A patch dict that remembers the keys written since the last `take()`
    (live requests send only what changed)."""

    def __init__(self, *a):
        super().__init__(*a)
        self.dirty = set(self)

    def __setitem__(self, k, v):
        super().__setitem__(k, v)
        self.dirty.add(k)

    def update(self, other=(), **kw):
        for k, v in dict(other, **kw).items():
            self[k] = v

    def take(self):
        d, self.dirty = self.dirty, set()
        return d


# Round 34: which of the lifter's in-place writes are sent to the live harness with a constant
# request: "all" (buffer bytes and table entries), "bytes" (buffer bytes only), "0" (none)
LIVE_PATCHES = os.environ.get("DEVIRT_LIVE_PATCHES", "all")
# Round 34: with the 15.1 layout the live harness gets only the in-place writes of the function
# being walked (a full set that replaces the previous function's), not every write of every
# function walked so far. A junk decryptor of one function writes into other protos' arrays;
# sent along, those writes stayed applied in the harness session and the constants of every
# function walked later decoded to nothing (samplesecond: 749 of 1,467 live requests of the
# last lift; _runFlagpole lifts clean in a fresh session and had 15 holes in the full run).
# DEVIRT_PATCH_SCOPE=0 = old.
PENDING_PATCHES = os.environ.get("DEVIRT_PENDING_PATCHES", "1") not in ("0", "")
PATCH_SCOPE = os.environ.get("DEVIRT_PATCH_SCOPE", "1") not in ("0", "")
WIDE_WRITES = os.environ.get("DEVIRT_WIDE_WRITES", "1") not in ("0", "")


class Dump:
    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        # The decoded capture is materialized into these structures below.
        # Keep only the one top-level field used after construction instead of
        # retaining the full JSON object graph alongside the lifted model.
        self.root_callee = d.get("root_callee")
        # Round 69 (real-executor dump only): the root VM proto's entry varargs
        # (make_dumper "entry" field) and the pre-decoded lazy constants
        # (make_dumper "oracle" field, built with --cfg oracle=true). Both are
        # additive and only consumed when root_callee is None AND an execution
        # trace is present (see entry_varargs() / _add_oracle_operands), so
        # normal offline / from-dump lifts are untouched.
        self.entry = d.get("entry") if isinstance(d.get("entry"), dict) else None
        self._oracle_rows = d.get("oracle") or []
        self.tables = {}
        self.lfs = {}
        self.shared = {}        # lfid -> number: Luraph runtime closures the lifted code uses (SharedFn)
        self.buf_loc = {}       # id(Buf) -> (Buf, table id, key): where the buffer is stored
        self._load_tables(d["tables"])
        # bytes the lifted string decryptors wrote into VM buffers (id(Buf), offset) -> byte;
        # the runtime needs them to decode constants of code that never ran
        self.buf_patch = PatchLog()
        self.misses = {}
        self.vm_names = {"e"}     # capture names of the VM object (set by Program)
        # the same for shared tables (e.g. the string pool's offset table): (tid, key) -> value
        self.tab_patch = PatchLog()
        self.tid_of = {id(t): tid for tid, t in self.tables.items()}
        self.lazy = {int(tid) for tid, t in d["tables"].items() if t.get("mt")}
        # lazy table -> its decoder (the shared __index metamethod): see same_operand
        self.decoder = {int(tid): json.dumps(t["mtf"]) for tid, t in d["tables"].items() if t.get("mtf")}
        # constants decoded for a decrypted operand value: "seq,name,slot@value" -> value
        self.overrides = {path: self.val(v) for path, v in d.get("overrides", [])}
        self.pid_of_table = {int(k): v for k, v in d["pid_of_table"].items()}
        # Round 21: instruction-array slots the run itself rewrote (15.1's
        # in-place XOR decryptors): the dumped words are final, the walker
        # must not apply the decryptor again (DEVIRT_NO_RUNTIME_DECODED=1 = old)
        self.runtime_decoded = {}
        if not os.environ.get("DEVIRT_NO_RUNTIME_DECODED"):
            self.runtime_decoded = {int(tid): set(lst) for tid, lst in d.get("runtime_decoded", {}).items()}
        self.runtime_decoded_skips = 0
        # Round 21: pcs the run executed, per opcode array; every array of a
        # proto gets the union of its arrays' executed pcs (the decryptors
        # rewrite the operand arrays of a pc, the opcode array shows it ran).
        # A walker write to an executed slot is dropped: the dumped word is
        # the post-run one (DEVIRT_NO_EXEC_PCS=1 = old)
        self.executed = {}
        if not os.environ.get("DEVIRT_NO_EXEC_PCS"):
            by_tid = {int(tid): set(lst) for tid, lst in d.get("executed", {}).items()}
            if by_tid:
                for key, cap in d["protos"].items():
                    tids = [v["t"] for v in cap.values() if isinstance(v, dict) and "t" in v]
                    union = set()
                    for t in tids:
                        union |= by_tid.get(int(t), set())
                    if union:
                        for t in tids:
                            self.executed.setdefault(int(t), set()).update(union)
        self.executed_skips = 0
        if os.environ.get("DEVIRT_REAL_DUMP"):
            self._merge_real_dump(d, os.environ["DEVIRT_REAL_DUMP"])
        # Round 41: array id -> {pc: the pc the run executed right after it} (0: several)
        self.run_succ = {}
        for tid_, lst_ in (d.get("run_succ") or {}).items():
            self.run_succ[int(tid_)] = dict(zip(lst_[0::2], lst_[1::2]))
        self.protos = {}
        for key, cap in d["protos"].items():
            self.protos[key] = {k: self.val(v) for k, v in cap.items()}
        self._paths = None
        self.late = self._lazy_late(d)
        # built now: the lifter writes into dump tables later
        self._by_operand = self._operand_facts()
        # live requests (deob.py HarnessServer.fetch): fetcher(paths, patches)
        # -> JSON, answered in the harness session that produced this dump
        self.fetcher = None
        self.fetched = set()
        self.refetch = set()        # (asked before, answered nothing, may be asked again: UPVAL_ALTS)
        self._fetched_any = False
        self.fetch_time = [0.0, 0.0, 0.0, 0]    # patches, round trip, in the harness, patch bytes sent
        self.extra_patches = (PatchLog(), PatchLog())   # stable patches of protos walked earlier this round
        self.patch_scope = None     # (PATCH_SCOPE) the function whose writes the live harness has applied
        self.scope_on = False       # set by Program for the 15.1 layout
        self._scope_bw, self._scope_tw = {}, {}
        self._scope_changed = False
        self._scope_applied = False
        self._sent = {}         # stable patch key -> value the harness session has applied

    def run_successor(self, proto, pc):
        """The pc the run went to right after `pc` of this proto, when it was always the same
        one (Round 41: a computed jump the walk has no value for); else None."""
        if not self.run_succ:
            return None
        cap = self.cap_of_proto(proto)
        tabs = [v for v in (cap or {}).values() if isinstance(v, LTable)] or [proto]
        found = set()
        for t in tabs:
            nx = self.run_succ.get(t.tid, {}).get(pc)
            if nx is not None:
                found.add(nx)
        if len(found) == 1:
            nx = found.pop()
            return nx if nx > 0 else None
        return None

    def _merge_real_dump(self, d, path):
        """Round 46: instruction words of a real run (see output/round46/patch_realdump.py)."""
        try:
            with open(path, encoding="utf-8") as f:
                real = json.load(f)
        except (OSError, ValueError) as ex:
            print("[!] DEVIRT_REAL_DUMP: %s" % ex, file=sys.stderr)
            return
        nprot = nslot = 0
        # tables both runs have: the fields of the captures (real table id -> this run's)
        tmap = {}
        for pid, cap in d["protos"].items():
            rcap = real.get("protos", {}).get(pid)
            if rcap and rcap.get("__maker") == cap.get("__maker"):
                for k, v in cap.items():
                    rv = rcap.get(k)
                    if isinstance(v, dict) and set(v) == {"t"} and isinstance(rv, dict) and set(rv) == {"t"}                             and int(v["t"]) in self.tables:
                        tmap.setdefault(rv["t"], int(v["t"]))
        done = set()
        for pid, cap in d["protos"].items():
            rcap = real.get("protos", {}).get(pid)
            if not rcap or rcap.get("__maker") != cap.get("__maker"):
                continue
            pairs = []
            ok = True
            for k, v in cap.items():
                rv = rcap.get(k)
                if isinstance(v, dict) and "t" in v:
                    if not (isinstance(rv, dict) and "t" in rv):
                        continue
                    ta, tb = d["tables"].get(str(v["t"])), real["tables"].get(str(rv["t"]))
                    if ta is None or tb is None or len(ta.get("arr") or ()) != len(tb.get("arr") or ()):
                        continue    # (a cache that grew differently: not an instruction array)
                    if len(ta.get("arr") or ()) >= 8:
                        pairs.append((int(v["t"]), ta["arr"], tb["arr"]))
            if not ok or not pairs:
                continue
            # the same function: most number slots agree
            same = sum(1 for _, la, lb in pairs for x, y in zip(la, lb) if x == y)
            total = sum(len(la) for _, la, _ in pairs)
            if same * 2 < total:
                continue
            hit = False
            for tid, la, lb in pairs:
                if tid in done:
                    continue
                done.add(tid)
                t = self.tables.get(tid)
                if t is None:
                    continue
                for i, (x, y) in enumerate(zip(la, lb), 1):
                    if x == y or i in (self.executed.get(tid) or ()) or i in (self.runtime_decoded.get(tid) or ()):
                        continue        # (what the offline run executed itself is final already)
                    if isinstance(y, dict) and set(y) == {"t"} and y["t"] in tmap:
                        t.h[i] = self.tables[tmap[y["t"]]]     # (the same table of this run)
                    elif isinstance(y, dict) and set(y) != {"s"}:
                        continue        # (a table / function of the other run: no id here)
                    elif y is None:
                        t.h.pop(i, None)
                    else:
                        t.h[i] = self.val(y) if isinstance(y, dict) else y
                    self.runtime_decoded.setdefault(tid, set()).add(i)
                    nslot += 1
                    hit = True
            nprot += hit
        print("[*] real dump: %d instruction slots of %d functions taken from the real run" % (nslot, nprot),
              file=sys.stderr)

    def cap_of_proto(self, proto):
        """The capture whose proto (self) is this table."""
        m = self.__dict__.get("_cap_by_self")
        if m is None:
            m = self._cap_by_self = {id(c["self"]): c for c in self.protos.values()
                                     if isinstance(c.get("self"), LTable)}
        c = m.get(id(proto))
        if c is None and isinstance(proto, LTable) and proto.h.get(b"__jit") is True:
            # Round 41: an LPH_JIT function of the 15.1 layout: its maker left this table with
            # the mid function (driver._jit151_edits); it is the capture and the "proto"
            c = m[id(proto)] = {k.decode("latin-1"): v for k, v in proto.h.items() if isinstance(k, bytes)}
            c["self"] = proto
        return c

    def _lazy_late(self, d):
        """Lazy constants decoded at run time from an instruction's decoded
        operand, in a proto the runtime restored to its pre-run state (envlog
        CHAIN.unscramble, "late": [slot, ...]). The dump's operand is the
        undecoded one again, so they are not plain slots: they hold for the
        operand the lifter decodes for that instruction (each decodes once).
        -> {(tid, slot): value}"""
        late = {}
        for tid, t in d["tables"].items():
            for k in t.get("late") or ():
                key = S.norm_key(self.val(k))
                v = self.tables[int(tid)].h.pop(key, None)
                if v is not None:
                    late[(int(tid), key)] = v
        return late

    def _load_tables(self, tables):
        for tid in tables:
            self.tables[int(tid)] = LTable(tid=int(tid))
        for tid, t in tables.items():
            tb = self.tables[int(tid)]
            for i, v in enumerate(t["arr"], 1):
                if v is not None:
                    tb.h[i] = self.val(v)
                    if isinstance(tb.h[i], Buf):
                        self.buf_loc[id(tb.h[i])] = (tb.h[i], int(tid), i)
            for k, v in t["kv"]:
                kk = self.val(k)
                vv = self.val(v)
                if vv is not None:
                    tb.h[("opaque", id(kk)) if isinstance(kk, Expr) else S.norm_key(kk)] = vv
                    if isinstance(vv, Buf) and isinstance(kk, int):
                        self.buf_loc[id(vv)] = (vv, int(tid), kk)

    def _scope_pending(self, pending):
        """Round 34f (PENDING_PATCHES): the writes of the step that is asking, not committed
        yet (a micro-op chain decodes a pool entry and reads the constant in one step: the
        harness got the request before the decoded entry and read the string pool at the
        encoded offset, `buffer access out of bounds`). True when they changed the set."""
        paths = self.paths()
        changed = False
        for k, v in pending.items():
            if not isinstance(k[1], int):
                continue
            loc = self.buf_loc.get(k[0])
            if loc is not None:
                buf, tid, key = loc
                if isinstance(v, int) and buf.data[k[1]] != v and tid in paths:
                    kk = (",".join(str(x) for x in paths[tid]), key, k[1])
                    if self._scope_bw.get(kk) != v:
                        self._scope_bw[kk] = v
                        changed = True
                continue
            tid = self.tid_of.get(k[0])
            if tid is None or tid not in paths or isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            base = self.tables[tid].h.get(k[1])
            if isinstance(base, (int, float)) and base == v:
                continue
            kk = (",".join(str(x) for x in paths[tid]), k[1])
            if self._scope_tw.get(kk) != v:
                self._scope_tw[kk] = v
                changed = True
        return changed

    def fetch(self, rq, pending=None):
        """A missing lazy constant (request path `rq`) decoded right away by
        the live harness, instead of in the next constant round. Its new
        tables join the dump. -> the value, or None (no harness, failed,
        or asked before)."""
        if self.fetcher is None or (rq in self.fetched and rq not in self.refetch):
            return None
        self.refetch.discard(rq)
        self.fetched.add(rq)
        t0 = time.time()
        # the harness keeps what it got applied: only new or changed entries
        if PATCH_SCOPE and self.scope_on:
            bw = tw = None
            pend_ = bool(pending) and self._scope_pending(pending)
            if self._scope_collect() or self._scope_changed or pend_:
                # the whole set of this function: the harness reverts what it had applied
                send = format_patches(self._scope_bw, self._scope_tw)
                self._scope_changed = False
                self._scope_applied = bool(send)
            else:
                send = "="
        else:
            bw, tw = self._patch_delta()
            send = "+" + format_patches(bw, tw) if bw or tw else "="
        if LIVE_PATCHES == "0":
            send = "="      # (research: no in-place writes of the lifter go to the live harness)
        elif LIVE_PATCHES == "bytes" and bw is not None:
            send = "+" + format_patches(bw, {}) if bw else "="
        t1 = time.time()
        try:
            # a new reader's first request: the answer repeats every table
            # made since the dump (an earlier reader may have got them)
            first = not self._fetched_any
            self._fetched_any = True
            raw_ = self.fetcher([("*" if first else "") + rq], send)
            try:
                d = json.loads(raw_, strict=False)
            except ValueError as ex:
                # Round 34: one unreadable answer costs that request, not the live harness
                # (the `*` marker is asked again so no table of this answer is lost)
                self._fetched_any = not first
                self.fetch_bad = getattr(self, "fetch_bad", 0) + 1
                if self.fetch_bad <= 3:
                    print("[!] live constant request %s: unreadable answer (%s); request skipped"
                          % (rq[:60], str(ex)[:120]), file=sys.stderr)
                if self.fetch_bad > 50:
                    raise
                return None
            ft = self.fetch_time
            ft[0] += t1 - t0
            ft[1] += time.time() - t1
            ft[2] += d.get("t", 0)
            ft[3] += len(send)
        except Exception as ex:  # noqa: BLE001
            print("[!] live constant request failed (%s): back to constant rounds" % str(ex)[:200],
                  file=sys.stderr)
            self.fetcher = None
            return None
        # (answers repeat every table made since the dump: load the new ones)
        new = {tid: t for tid, t in (d.get("tables") or {}).items() if int(tid) not in self.tables}
        self._load_tables(new)
        for tid, t in new.items():
            if t.get("mt"):
                self.lazy.add(int(tid))
            if t.get("mtf"):
                self.decoder[int(tid)] = json.dumps(t["mtf"])
            self.tid_of[id(self.tables[int(tid)])] = int(tid)
        # Round 34: protos whose maker first ran while this request was decoded (a closure
        # instruction's lazy constant is its child's maker): captured like the dump's own
        for key, cap in (d.get("protos") or {}).items():
            if key in self.protos:
                continue
            c = self.protos[key] = {k: self.val(v) for k, v in cap.items()}
            self.__dict__.pop("_cap_by_self", None)
            self.__dict__.pop("_proto_tids", None)
            seq = c.get("__seq")
            if self._paths is not None and seq is not None:
                for nm, v in c.items():
                    if isinstance(v, LTable) and v.tid not in self._paths:
                        if nm in self.vm_names:
                            self._paths[v.tid] = [seq, nm]
                        else:
                            self._extend_paths(v, [seq, nm])
        val = None
        flog = os.environ.get("DEVIRT_FETCH_LOG")
        if flog:
            with open(flog, "a", encoding="utf-8") as f_:
                for path, v in d.get("values") or []:
                    f_.write("%s\t%s\t+%d tables +%d protos\t%s\n" % (
                        path, "null" if v is None else (json.dumps(v)[:60]),
                        len(new), len(d.get("protos") or {}), " | ".join(d.get("errs") or ())))
        for path, v in d.get("values") or []:
            val = self.val(v)
            if val is None:
                # (Round 34: counted, the driver reports them: a request the harness
                # answered with nothing leaves a `constant not decoded` in the text)
                self.__dict__.setdefault("fetch_null", set()).add(path)
                continue
            self.overrides[path] = val
            if path.startswith("!"):
                continue
            pre, _, last = path.rpartition(",")
            op = last.partition("@")[2]
            t = PathResolver(self).get(pre)
            if t is not None and op:
                self._add_operand(self._by_operand, t.tid, op, val)
            elif t is not None:
                # a plain slot: in the table, as a dump would have it
                k = int(last) if re.fullmatch(r"-?\d+", last) else last.encode("latin-1")
                t.h[S.norm_key(k)] = val
            if isinstance(val, LTable) and self._paths is not None and val.tid not in self._paths \
                    and not path.startswith("!"):
                self._extend_paths(val, path.split(","))
        return val

    def set_patch_scope(self, scope):
        """A new function is walked: its live requests see its own in-place writes only."""
        if not (PATCH_SCOPE and self.scope_on) or scope == self.patch_scope:
            return
        self.patch_scope = scope
        # (what the function walked before wrote after its last request is not this one's)
        self.buf_patch.take()
        self.tab_patch.take()
        self._scope_bw, self._scope_tw = {}, {}
        self._scope_changed = self._scope_applied

    def _scope_collect(self):
        """The current function's stable patches so far; True when they changed."""
        paths = self.paths()
        changed = False
        for d in self.extra_patches:
            d.take()        # (other functions' writes)
        for bid, off in self.buf_patch.take():
            v = self.buf_patch.get((bid, off))
            buf, tid, key = self.buf_loc[bid]
            if isinstance(v, int) and buf.data[off] != v and tid in paths:
                k = (",".join(str(x) for x in paths[tid]), key, off)
                if self._scope_bw.get(k) != v:
                    self._scope_bw[k] = v
                    changed = True
        for tid, key in self.tab_patch.take():
            v = self.tab_patch.get((tid, key))
            base = self.tables[tid].h.get(key)
            if tid in paths and not (isinstance(base, (int, float)) and base == v):
                k = (",".join(str(x) for x in paths[tid]), key)
                if self._scope_tw.get(k) != v:
                    self._scope_tw[k] = v
                    changed = True
        return changed

    def _patch_delta(self):
        """Stable patches written since the last live request that the
        harness session does not have yet: (bytes, table entries)."""
        paths = self.paths()
        bw, tw = {}, {}
        for d in (self.extra_patches[0], self.extra_patches[1]):
            for k in d.take():
                if k in d:
                    (bw if len(k) == 3 else tw)[k] = d[k]
        for bid, off in self.buf_patch.take():
            v = self.buf_patch.get((bid, off))
            buf, tid, key = self.buf_loc[bid]
            if isinstance(v, int) and buf.data[off] != v and tid in paths:
                bw[(",".join(str(x) for x in paths[tid]), key, off)] = v
        for tid, key in self.tab_patch.take():
            v = self.tab_patch.get((tid, key))
            base = self.tables[tid].h.get(key)
            if tid in paths and not (isinstance(base, (int, float)) and base == v):
                tw[(",".join(str(x) for x in paths[tid]), key)] = v
        for d in (bw, tw):
            for k in [k for k, v in d.items() if self._sent.get(k, d) == v]:
                del d[k]
            self._sent.update(d)
        return bw, tw

    def _extend_paths(self, root, path):
        paths = self._paths
        paths[root.tid] = path
        queue = [root]
        i = 0
        while i < len(queue):
            t = queue[i]
            i += 1
            for k, v in t.h.items():
                if isinstance(v, LTable) and v.tid not in paths and isinstance(k, int):
                    paths[v.tid] = paths[t.tid] + [k]
                    queue.append(v)

    def miss(self, why):
        self.misses[why] = self.misses.get(why, 0) + 1

    def same_operand(self, rq, tid):
        """A lazy constant depends only on the operand it is decoded from
        (`path,slot@v`): the operand indexes the constant pool of the table's
        decoder (its shared `__index` metamethod, "mtf" in the dump; one per
        VM implementation), so any table with the same decoder decoded for
        the same v (a plain slot t[k] with t[0][k] == v, or another `@v`
        result) gives the value without a request. Only scalars and flat
        tables of scalars (upvalue descriptors, rebuilt per decode): child
        protos are distinct objects. Without this a branch on such a constant
        stopped the walk once per round (StealAnEgg: one step per round)."""
        if os.environ.get("DEVIRT_NO_SAME_OPERAND"):
            return None
        op = rq.rpartition(",")[2].partition("@")[2]
        hit = self._by_operand.get((self.decoder.get(tid, tid), op))
        return hit[1] if hit and hit[0] is not None else None

    def _operand_facts(self):
        """(decoder, operand) -> (signature, value) for same_operand."""
        by = {}

        def add(tid, op, v):
            self._add_operand(by, tid, op, v)
        res = PathResolver(self)
        for path, v in self.overrides.items():
            pre, _, last = path.rpartition(",")
            slot, at, op = last.partition("@")
            if at:
                t = res.get(pre)
                add(t.tid if t is not None else None, op, v)
        for lt in self.lazy:
            t = self.tables[lt]
            k0 = lazy_operand_table(t)
            if not isinstance(k0, LTable):
                continue
            for k, v in t.h.items():
                op = k0.h.get(k) if type(k) is int and k >= 1 else None
                if type(op) in (int, float):
                    add(lt, S.fmt_num(op), v)
        self._add_oracle_operands(by)
        return by

    def _real_dump_gate(self):
        """Round 69: the enriched real-executor dump path (root callee unknown AND an
        execution trace present). Offline / normal from-dump lifts record a root callee,
        so they never take the new entry / oracle paths and stay byte-identical."""
        return self.root_callee is None and bool(getattr(self, "executed", None))

    def _add_oracle_operands(self, by):
        """Round 69: the dump's pre-decoded lazy constants ("oracle": [{dec, vals}],
        built with make_dumper --cfg oracle=true). `dec` is the decoder metamethod
        serialized exactly as a lazy table's "mtf" (self.decoder[tid]), so an oracle
        row keys into the same (decoder, operand) space as same_operand. Fills the
        constants of code that never ran (e.g. MISSING[1]). Gated to real dumps."""
        if not self._oracle_rows or not self._real_dump_gate():
            return
        n = 0
        for row in self._oracle_rows:
            if not isinstance(row, dict):
                continue
            dec = json.dumps(row.get("dec"))
            for pair in row.get("vals") or ():
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    continue
                v, enc_val = pair
                try:
                    op = S.fmt_num(v)
                except Exception:       # noqa: BLE001
                    continue
                val = self.val(enc_val)
                if val is None:
                    continue
                key = (dec, op)
                if key not in by:       # a real same_operand fact wins over the oracle
                    sig = ("v", type(val).__name__, repr(val)) if isinstance(val, (bytes, int, float, bool)) else ("o",)
                    by[key] = (sig, val)
                    n += 1
        if n and os.environ.get("DEVIRT_RUN_SUCC_DEBUG"):
            print("[oracle] loaded %d pre-decoded lazy constants from the dump" % n, file=sys.stderr)

    def entry_varargs(self, proto):
        """Round 69: the captured entry varargs for `proto` if it is the root VM proto the
        dump's "entry" field recorded (pid match). -> list of values, or None. Gated to
        real dumps so offline lifts keep modelling the entry `...` symbolically."""
        e = self.entry
        if e is None or not self._real_dump_gate():
            return None
        pid = self.pid_of_table.get(getattr(proto, "tid", None))
        if pid is None or e.get("pid") not in (pid, None):
            return None
        va = e.get("varargs")
        if not isinstance(va, list):
            return None
        out = []
        for x in va:
            try:
                out.append(self.val(x))
            except (KeyError, Exception):   # entry varargs may reference tables not in the snapshot
                out.append(None)
        return out

    def _add_operand(self, by, tid, op, v):
        if v is None or tid is None:
            return
        if isinstance(v, LTable):
            if any(isinstance(x, (LTable, OpaqueFn, Buf)) for x in v.h.values()):
                return
            sig = ("t", tuple(sorted((repr(k), repr(x)) for k, x in v.h.items())))
        elif isinstance(v, (bytes, int, float, bool)):
            sig = ("v", type(v).__name__, repr(v))
        else:
            return
        key = (self.decoder.get(tid, tid), op)
        old = by.get(key)
        if old is None:
            by[key] = (sig, v)
        elif old[0] != sig:
            by[key] = (None, None)      # disagree: never reuse

    def paths(self):
        """Shortest path to every table from a captured proto: [seq, name, key, key, ...]."""
        if self._paths is None:
            paths = {}
            queue = []
            for cap in self.protos.values():
                seq = cap.get("__seq")
                if seq is None:
                    continue
                for nm, v in cap.items():
                    if isinstance(v, LTable) and v.tid not in paths:
                        paths[v.tid] = [seq, nm]
                        if nm not in self.vm_names:   # the VM object: requests only, don't walk into it
                            queue.append(v)
            # tables that only exist as a decoded-on-request value (child protos
            # of code that never ran): reached through that request's path
            for rq, v in self.overrides.items():
                if isinstance(v, LTable) and v.tid not in paths and not rq.startswith("!"):
                    paths[v.tid] = rq.split(",")
                    queue.append(v)
            i = 0
            while True:
                while i < len(queue):
                    t = queue[i]
                    i += 1
                    for k, v in t.h.items():
                        if isinstance(v, LTable) and v.tid not in paths and isinstance(k, int):
                            paths[v.tid] = paths[t.tid] + [k]
                            queue.append(v)
                # tables held only by a late slot (a child proto descriptor
                # decoded from an instruction's operand, e.g. an LPH_JIT
                # helper's maker argument): reached through that slot
                grew = False
                for (tid, k), v in self.late.items():
                    if isinstance(v, LTable) and v.tid not in paths and tid in paths and isinstance(k, int):
                        paths[v.tid] = paths[tid] + [k]
                        queue.append(v)
                        grew = True
                if not grew:
                    break
            self._paths = paths
        return self._paths

    def val(self, v):
        if v is None or isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            return S.fix_int(v)
        if "s" in v:
            return bytes.fromhex(v["s"])
        if "t" in v:
            return self.tables[v["t"]]
        if "f" in v:
            return Builtin(v["f"])
        if "lf" in v:
            f = self.lfs.get(v["lf"])
            if f is None:
                f = self.lfs[v["lf"]] = OpaqueFn(v["lf"])
                pf = v.get("pf")
                if pf is not None and "t" in pf:
                    f.pf_tid = pf["t"]
                pm = v.get("pm")
                if pm is not None and "t" in pm:
                    f.pm_tid = pm["t"]      # v15.1: makes closures of this proto
            return f
        if "num" in v:
            return {"inf": float("inf"), "-inf": float("-inf"), "nan": float("nan"), "-0": -0.0}[v["num"]]
        if "b" in v:
            return Buf(bytes.fromhex(v["b"]))
        if "g" in v:
            return EnvTable() if v["g"] == "ENV" else Builtin(v["g"])
        if "vec" in v:
            return Vec([S.fix_int(self.val(x)) for x in v["vec"]])
        src = v.get("src") or ""
        return Opaque(v.get("u"), bytes.fromhex(src).decode("utf-8", "replace") if src else "")


_WRAPPER_KIND = {}


def _wrapper_kind(node):
    """'pack' for a vararg function returning `{...}` with a select('#')
    count, 'unpack' for a (table, i, j) function whose result is the table's
    elements (calls a builtin unpack / an unrolled one); None otherwise."""
    k = _WRAPPER_KIND.get(id(node))
    if k is not None or id(node) in _WRAPPER_KIND:
        return k
    kind = None
    nodes = list(iter_nodes(node["body"]))
    if node.get("vararg") and any(n.get("type") == "AstExprTable" and len(n["items"]) == 1 and
                                  n["items"][0]["value"]["type"] == "AstExprVarargs" for n in nodes) and \
            any(n.get("type") == "AstExprConstantString" and n.get("value") in ("#", b"#") for n in nodes):
        kind = "pack"
    elif not node.get("vararg") and len(node["args"]) in (3, 4) and \
            any(n.get("type") == "AstExprUnary" and n.get("op") == "Len" for n in nodes) and \
            any(n.get("type") == "AstStatReturn" and n["list"] and n["list"][0]["type"] == "AstExprCall"
                for n in nodes) and len(nodes) < 200:
        kind = "unpack"
    _WRAPPER_KIND[id(node)] = kind
    return kind


STICKY_VARARG = bool(os.environ.get("DEVIRT_STICKY_VARARG"))  # experimental (opt-in)


def _vararg_derived(v, depth=0):
    """a value made from the function's varargs (a packed list or its count)"""
    if isinstance(v, (S.SymList, S.TailCount)):
        return True
    # (the count form SymList.count_expr makes: TailCount + n; not values
    # computed from it later, like VARARG's `B - F - 1`)
    if isinstance(v, S.Bin) and depth == 0 and getattr(v, "op", None) == "Add":
        parts = [x for x in vars(v).values() if isinstance(x, Expr)]
        return any(isinstance(x, S.TailCount) for x in parts) and \
            all(isinstance(x, (S.TailCount, Const)) for x in parts)
    return False


def _tests_local(cond, decl):
    """does expression `cond` read the local declared at `decl`?"""
    for n in iter_nodes(cond):
        if n.get("type") == "AstExprLocal" and n["local"]["location"] == decl:
            return True
    return False


class OpaqueFn:
    """A Lua function value from the dump; bound to its AST later if known."""

    def __init__(self, lfid):
        self.lfid = lfid
        self.node = None
        self.env = None         # scope the function was made in (if known)
        self.pf_tid = None      # a VM closure: table id of its proto
        self.pm_tid = None      # v15.1: a closure-making function of this proto


class RegTop(Expr):
    """The register top after a multret call copied its results into
    registers start, start+1, ...: registers from `start` on hold the
    results of `tail` (a Multi tail). Read by the next instruction only
    (a call / return / SETLIST with a multret operand)."""

    def __init__(self, start, tail):
        self.start, self.tail = start, tail

    def ident(self):
        t = self.tail
        return (self.start, type(t).__name__, getattr(t, "t", None), getattr(t, "start", None))

    def __eq__(self, o):
        return isinstance(o, RegTop) and o.ident() == self.ident()

    def __hash__(self):
        return hash(self.ident())

    def __lt__(self, o):
        return repr(self.ident()) < repr(o.ident() if isinstance(o, RegTop) else o)

    def __repr__(self):
        return "RegTop%r" % (self.ident(),)


class FrameArg(Global):
    """The caller's register frame passed as a call argument (a register
    holding the frame, `s[k] = s`, in the argument range). LPH_ENCSTR-style
    decryptors store their result into it (Program._walk evaluates such calls
    in the runtime, see frame_call); if one stays unevaluated it renders as nil."""

    def __init__(self, reg):
        Global.__init__(self, "nil --[[ the caller's registers ]]")
        self.reg = reg


class RuntimeMaker:
    """The closure maker looked up for a proto that exists only at runtime
    (ProtoLifter.index): calling it gives that value itself."""


class VMTableRef(Global):
    """A runtime data table of Luraph's code (ProtoLifter.vm_table_value)."""

    def __init__(self, tid):
        Global.__init__(self, "LPH_TABLES[%d]" % tid)
        self.tid = tid


class SharedFn(Global):
    """A VM closure the payload gets from the VM object (`R[a] = vmobj[k]`).
    Script code cannot reach the VM object, so this is Luraph's runtime
    (fetched.lua: LPH_ENCFUNC's decryptor, which deserializes the decrypted
    function with the VM's Lua-level loader): not lifted, a stub function
    named after the order of first use (lift_program)."""

    def __init__(self, fn, n):
        Global.__init__(self, "luraph_runtime%d" % n)
        self.fn = fn


# --------------------------------------------------------------------------
# static model of one VM (one closure maker)

def iter_nodes(n):
    """Every dict node under n, pre-order (iterative: the AST is deep)."""
    stack = [n]
    pop, push = stack.pop, stack.extend
    while stack:
        n = pop()
        if type(n) is dict:
            yield n
            push(reversed([v for v in n.values() if type(v) is dict or type(v) is list]))
        elif type(n) is list:
            push(reversed(n))


def _normalize_v151_modes(body):
    """Luraph 15.1 starts the mode loops with
        if f==49 then c,K=s,f; while true do ... end else c,K=s,f end
        if K==146 then while true do ... end end ...
    (f: the proto's mode field). Rewritten in place (once) to the usual
    `c,K=s,f; if K==49 then while ... end end; if K==146 ...` shape."""
    for i, st in enumerate(body):
        if st.get("type") != "AstStatIf" or st.get("_v151"):
            continue
        tb = st["thenbody"]["body"]
        eb = st.get("elsebody")
        cond = vmmap.ungroup(st["condition"])
        if cond["type"] == "AstExprLocal" and not os.environ.get("DEVIRT_NO_MODE_ALIAS"):
            # `local X = S == 242` earlier in the closure (e20f3887): the test itself
            loc_ = cond["local"]["location"]
            for prev in body[:i]:
                if prev["type"] == "AstStatLocal":
                    for k_, v_ in enumerate(prev["vars"]):
                        if v_["location"] == loc_ and k_ < len(prev["values"]):
                            cond = vmmap.ungroup(prev["values"][k_])
        if len(tb) != 2 or tb[0]["type"] != "AstStatAssign" or tb[1]["type"] != "AstStatWhile" \
                or not eb or eb["type"] != "AstStatBlock" or len(eb["body"]) != 1 \
                or cond["type"] != "AstExprBinary" or cond["op"] != "CompareEq":
            continue
        asg = tb[0]
        if len(asg["vars"]) != 2 or len(asg["values"]) != 2 or \
                asg["values"][1]["type"] != "AstExprLocal" or cond["left"]["type"] != "AstExprLocal" or \
                asg["values"][1]["local"]["location"] != cond["left"]["local"]["location"] or \
                asg["vars"][1]["type"] != "AstExprLocal":
            continue
        mode = asg["vars"][1]
        nif = dict(st)
        nif["condition"] = dict(cond, left=dict(mode))
        nif["thenbody"] = dict(st["thenbody"], body=[tb[1]])
        nif["elsebody"] = None
        nif["_v151"] = True
        body[i:i + 1] = [asg, nif]
        return


class VMModel:
    def __init__(self, info, dispatch_nodes, ctor_funcs):
        self.info = info
        self.maker = info["maker"]
        self.vm = info["vm"]
        self.dispatch = {id(n) for n in dispatch_nodes}
        self.dispatch_nodes = list(dispatch_nodes)
        self.ctor_funcs = ctor_funcs
        self.maker_decls = {}
        for k, nm in vmmap._decls_in(self.maker).items():
            self.maker_decls.setdefault(nm, []).append(k)
        body = self.vm["body"]["body"]
        if info.get("layout") == "v151":
            _normalize_v151_modes(body)
        # prologue ... local V,c,I,j,J = T(function(...) <loops> end, ...) ; post
        self.tcall_idx = None
        for i, st in enumerate(body):
            if st["type"] == "AstStatLocal" and len(st["values"]) == 1 \
                    and st["values"][0]["type"] == "AstExprCall":
                args = st["values"][0]["args"]
                if args and args[0]["type"] == "AstExprFunction" and \
                        any(id(n) in self.dispatch for n in iter_nodes(args[0])):
                    self.tcall_idx = i
                    break
        if self.tcall_idx is not None:
            # handlers run inside a protected call; the code after it returns
            self.prologue = body[:self.tcall_idx]
            self.tstat = body[self.tcall_idx]
            self.post = body[self.tcall_idx + 1:]
            self.inner = self.tstat["values"][0]["args"][0]
        else:
            # the loops sit directly in the VM closure; handlers return directly
            self.prologue = []
            self.tstat = None
            self.post = None
            self.inner = self.vm
        self.inner_body = self.inner["body"]["body"]
        self._find_state_vars()

    def _find_state_vars(self):
        """Loop-state stack K (K={...,[x]=K}), the values saved in it
        (pseudo for-loop variables) and the open-upvalue list (sink)."""
        vm_decls = vmmap._decls_in(self.vm)
        self.special = {}
        self.kstack_key = None
        self.kstack_link = None
        # the link may go through a copy: `ad=K; K={[7]=ad,...}`
        alias = {}
        for n in iter_nodes(self.inner):
            if n.get("type") in ("AstStatAssign", "AstStatLocal"):
                for var, val in zip(n["vars"], n["values"]):
                    loc = var["location"] if n["type"] == "AstStatLocal" else \
                        var["local"]["location"] if var["type"] == "AstExprLocal" else None
                    if loc and val["type"] == "AstExprLocal":
                        alias.setdefault(loc, set()).add(val["local"]["location"])
        for n in iter_nodes(self.inner):
            if n.get("type") != "AstStatAssign":
                continue
            for var, val in zip(n["vars"], n["values"]):
                val = vmmap.ungroup(val)    # v14.x: `K = ({[1] = K, ...})`
                if var["type"] != "AstExprLocal" or val["type"] != "AstExprTable":
                    continue
                me = var["local"]["location"]
                if me not in vm_decls:
                    continue
                link = None
                saved = []
                for it in val["items"]:
                    v = vmmap.ungroup(it["value"])
                    if v["type"] == "AstExprLocal" and it["kind"] == "general" and \
                            (v["local"]["location"] == me or alias.get(v["local"]["location"]) == {me}):
                        link = it["key"]["value"]
                    elif v["type"] == "AstExprLocal":
                        saved.append(v["local"])
                if link is not None:
                    self.kstack_key = me
                    self.kstack_link = S.fix_int(link)
                    for loc in saved:
                        self.special[loc["location"]] = ("pseudo", loc["name"])
        # open upvalues: `local q = N; if q then for f in next, q, nil do`
        iterated = set()        # locals iterated with a generic for somewhere
        for n in iter_nodes(self.inner):
            if n.get("type") == "AstStatForIn" and len(n["values"]) >= 2 and \
                    n["values"][1]["type"] == "AstExprLocal":
                iterated.add(n["values"][1]["local"]["location"])
        for n in iter_nodes(self.inner):
            if n.get("type") != "AstStatLocal":
                continue
            for var, val in zip(n["vars"], n["values"]):
                if val["type"] == "AstExprLocal" and val["local"]["location"] in vm_decls \
                        and val["local"]["location"] not in self.special \
                        and var["location"] in iterated:
                    self.special[val["local"]["location"]] = "sink"
        # ... or iterated directly (`for q in next, S, nil do ... S[q] = nil`,
        # fetched.lua's first VM): without this its boxes look like live
        # frame slots, and a closed-over local merges with later uses of its
        # register
        cleared = set()
        for n in iter_nodes(self.inner):
            if n.get("type") == "AstStatAssign":
                for var, val in zip(n["vars"], n["values"]):
                    if var["type"] == "AstExprIndexExpr" and var["expr"]["type"] == "AstExprLocal" \
                            and val["type"] == "AstExprConstantNil":
                        cleared.add(var["expr"]["local"]["location"])
        for loc in iterated & cleared:
            if loc in vm_decls and loc not in self.special:
                self.special[loc] = "sink"

    def is_dispatch(self, node):
        return id(node) in self.dispatch

    # The maker is called as maker(vm, proto, upvals) in one layout; another
    # repeats parameter names, function(g, d, d, d, d, j): only the last `d`
    # is visible (the proto) and the upvalue list follows it.
    def proto_index(self):
        return self.info.get("proto_index", 1)

    def upvals_index(self):
        return self.info.get("upvals_index", 2)

    def maker_args(self, vmobj, proto, upvals):
        n = len(self.maker["args"])
        if self.proto_index() is None:
            # v15.1: the proto is the maker's scope (outer values); the
            # middle function only takes the upvalue list
            vals = [None] * max(n, self.upvals_index() + 1)
            vals[self.upvals_index()] = upvals
            return vals
        vals = [None] * max(n, 3)
        vals[0], vals[self.proto_index()], vals[self.upvals_index()] = vmobj, proto, upvals
        return vals

    def instr_array_decls(self):
        """Declaration keys of the maker-level locals the loop function
        indexes by the pc (`E[_]`, `D[_]`, `s[_+1]`): the proto's instruction
        arrays (opcodes and operands, rewritten in place by decryptors)."""
        cache = self.__dict__.get("_instr_decls")
        if cache is not None:
            return cache
        out = set()
        for w in self.dispatch_nodes:
            fetch = w["body"]["body"][0]
            v = vmmap.ungroup(fetch["values"][0])
            if v.get("type") != "AstExprIndexExpr" or v["index"].get("type") != "AstExprLocal":
                continue
            pc = v["index"]["local"]["location"]
            for n in iter_nodes(w):
                if n.get("type") == "AstExprIndexExpr" and n["expr"].get("type") == "AstExprLocal":
                    ix = vmmap.ungroup(n["index"])
                    direct = ix.get("type") == "AstExprLocal" and ix["local"]["location"] == pc
                    offset = (ix.get("type") == "AstExprBinary" and ix["op"] in ("Add", "Sub")
                              and ix["left"].get("type") == "AstExprLocal" and ix["left"]["local"]["location"] == pc)
                    if direct or offset:
                        out.add(n["expr"]["local"]["location"])
        self._instr_decls = out
        return out

    def proto_of(self, cap):
        p = cap.get("self")
        if p is not None or self.proto_index() is None:
            return p
        return cap.get(self.maker["args"][self.proto_index()]["name"])

    def vmobj_name(self):
        return self.info.get("vmobj_name") or self.maker["args"][0]["name"]

    def vmobj_of(self, cap):
        return cap.get(self.vmobj_name())


def find_ctor_funcs(root):
    """Functions in the top-level `setmetatable({...})` table constructor: key -> AstExprFunction."""
    best = None
    for n in iter_nodes(root):
        if n.get("type") == "AstExprTable":
            fns = sum(1 for it in n["items"] if it["value"]["type"] == "AstExprFunction")
            if best is None or fns > best[0]:
                best = (fns, n)
    out = {}
    if best:
        pos = 0
        for it in best[1]["items"]:
            if it["kind"] == "item":
                pos += 1        # positional items: t[1], t[2], ...
            if it["value"]["type"] != "AstExprFunction":
                continue
            if it["kind"] == "item":
                out[pos] = it["value"]
            elif it["kind"] == "record":
                out[it["key"]["value"].encode("latin-1")] = it["value"]
            elif it["kind"] == "general" and it["key"]["type"] == "AstExprConstantNumber":
                out[S.fix_int(it["key"]["value"])] = it["value"]
            elif it["kind"] == "general" and it["key"]["type"] == "AstExprConstantString":
                out[it["key"]["value"].encode("latin-1")] = it["value"]
    return out


# --------------------------------------------------------------------------
# IR (the shared classes are in ir.py)

class VMCrash(Unsupported):
    pass


class Overlay:
    """Path-sensitive writes to the proto's instruction arrays and buffers.
    Luraph decrypts code in place, in XOR layers (several decryptors can cover
    one slot); decryptors on different paths must not see each other's
    effects. Persistent chain of dicts; `h` hashes the content (vs the base)
    so equal overlays from different paths merge."""
    __slots__ = ("parent", "d", "h", "depth", "ids", "idn")
    MASK = (1 << 64) - 1

    def __init__(self, parent=None):
        self.parent = parent
        self.d = {}
        self.ids = set()        # Round 42: ids of the objects this node has keys of
        self.idn = 0            # len(d) when `ids` was last in step with it
        self.h = parent.h if parent else 0
        self.depth = parent.depth + 1 if parent else 0

    def get(self, key, base):
        o = self
        while o is not None:
            if key in o.d:
                return o.d[key]
            o = o.parent
        return base

    def set(self, key, value, base_value):
        old = self.get(key, base_value)
        if _differs(old, base_value):
            self.h = (self.h - hash((key, _hv(old)))) & self.MASK
        if _differs(value, base_value):
            self.h = (self.h + hash((key, _hv(value)))) & self.MASK
        if key not in self.d:
            if self.idn == len(self.d):
                self.ids.add(key[0])
                self.idn += 1
        self.d[key] = value

    def holds(self, oid):
        """Does this overlay (the node and its parents) have a key of the object `oid`?"""
        o = self
        while o is not None:
            if o.idn != len(o.d):
                # (the dict was filled directly: update(), a comprehension)
                o.ids = {k[0] for k in o.d}
                o.idn = len(o.d)
            if oid in o.ids:
                return True
            o = o.parent
        return False

    def flattened(self):
        if self.depth < 24:
            return self
        o = Overlay()
        chain = []
        x = self
        while x is not None:
            chain.append(x)
            x = x.parent
        for x in reversed(chain):
            o.d.update(x.d)
        o.h = self.h
        return o


# Round 39c: the key of a block decryptor (a numeric `for` storing into >= 3 instruction arrays)
# is carried and resolved like the in-place decryptors' key. DEVIRT_NO_BLOCK_KEYS=1 = off.
BLOCK_KEYS = not os.environ.get("DEVIRT_NO_BLOCK_KEYS")
JIT_LIBCALLS = not os.environ.get("DEVIRT_NO_JIT_LIBCALLS")      # Round 41
SYM_EXEC_SKIP = not os.environ.get("DEVIRT_NO_SYM_EXEC_SKIP")      # Round 41
OV_IDS = not os.environ.get("DEVIRT_NO_OV_IDS")      # Round 42 (speed)
RUN_SUCC = not os.environ.get("DEVIRT_NO_RUN_SUCC")      # Round 41: a symbolic jump follows the run

# Hot-path debug flags, read once at import instead of per state/instruction in the walk.
# Each deob.py run is a fresh process, so caching the env at import is behaviour-identical;
# it only removes an os.environ.get() (which re-encodes the key on Windows) from loops that
# run millions of times. Off = None/False for all of these in a normal run.
_D_DEBUG = os.environ.get("DEVIRT_DEBUG")
_D_PATCH = os.environ.get("DEVIRT_PATCH_DEBUG")
_D_SHADOW = os.environ.get("DEVIRT_SHADOW_DEBUG")
_D_RUNSUCC = os.environ.get("DEVIRT_RUN_SUCC_DEBUG")
_D_ERRSTEP = os.environ.get("DEVIRT_ERR_STEPPER")
_D_ERROP = os.environ.get("DEVIRT_ERR_OP")
_D_TB = os.environ.get("DEVIRT_TB")
_D_MEMKEY = os.environ.get("DEVIRT_MEMTRACE_KEY")


def lazy_operand_table(t):
    """The operand array a lazy constant table decodes its slot k from
    (`t[op][k]`): key 0 (15.0 and the first 15.1 layout) or key -2 (the
    second 15.1 layout: samplesecond's tables keep the decoder's cache keyed
    by operand at -1 and the field's operand array at -2; Round 25b).
    DEVIRT_NO_NEG_OPERANDS=1: key 0 only (old)."""
    k0 = t.get(0)
    if isinstance(k0, LTable) or os.environ.get("DEVIRT_NO_NEG_OPERANDS"):
        return k0
    k2 = t.get(-2)
    if not NO_OPKEY_PICK:
        # Round 39 (third 15.1 layout): operand array at -1, cache at -2: the longer array wins
        k1 = t.get(-1)
        if isinstance(k1, LTable) and isinstance(k2, LTable):
            return k1 if k1.length() > k2.length() else k2
    return k2 if isinstance(k2, LTable) else k0


NO_OPKEY_PICK = bool(os.environ.get("DEVIRT_NO_OPKEY_PICK"))


def _differs(a, b):
    return type(a) is not type(b) or not S.lua_eq(a, b)


def _hv(v):
    if isinstance(v, (int, float, bytes, bool)) or v is None:
        return v
    return id(v)


def _jkey(kv):
    """Sort key of State.jregs items: registers (numbers) first, then the
    VM tables held by loop-state locals (("pseudo", name) keys)."""
    k = kv[0]
    return (1, repr(k)) if isinstance(k, tuple) else (0, k if isinstance(k, (int, float)) else 0, repr(k))


class State:
    """(mode, pc, loop-stack, known jump-register values, array overlay) at an
    instruction boundary."""
    __slots__ = ("mode", "pc", "kstack", "jregs", "ov", "packs", "locs", "tops", "nloop", "shadow")

    def __init__(self, mode, pc, kstack, jregs=(), ov=None, packs=(), locs=(), tops=(), nloop=(), shadow=()):
        self.mode, self.pc, self.kstack, self.jregs, self.ov = mode, pc, kstack, jregs, ov
        self.shadow = shadow  # ((decl, number), ...): shadow registers with a known value (15.1 second layout)
        # native generic-for loops of an LPH_JIT step (JitStepper): ((loop key,
        # "head"|"body"|"exit", decisions up to the loop), ...), outermost first
        self.nloop = nloop
        self.packs = packs    # ((reg, SymList), ...): registers holding table.pack(...) results
        self.locs = locs      # ((decl, value), ...): carried loop-function locals (Stepper.carry)
        self.tops = tops      # ((decl, RegTop), ...): a multret top set by the previous instruction

    def key(self, link):
        d = 0
        k = self.kstack
        if isinstance(k, JitFrame):
            d, k = k.depth, None
        while isinstance(k, LTable):
            d += 1
            k = k.get(link)
        return (self.mode, self.pc, d, self.jregs, self.ov.h if self.ov is not None else 0,
                tuple((r, fmt_expr(l)) for r, l in self.packs), self.locs) + \
            ((self.tops,) if self.tops else ()) + \
            ((("nloop",) + self.nloop,) if self.nloop else ()) + \
            ((("shadow",) + self.shadow,) if self.shadow else ())


# --------------------------------------------------------------------------

WALK_MAX_ERRORS = 100    # request walks only (see Program._walk)
TAB_PATCH_MAX = int(os.environ.get("DEVIRT_TAB_PATCH_MAX", "300000"))   # Round 22: cap of the table patch log
MOVE_LIMIT = int(os.environ.get("DEVIRT_MOVE_LIMIT", str(1 << 16)))   # Round 22: elements one element-wise table.move may copy
REG_LIMIT = int(os.environ.get("DEVIRT_REG_LIMIT", "1024"))   # Round 22: highest VM register a path may touch
COUNT_LIMIT = int(os.environ.get("DEVIRT_COUNT_LIMIT", str(1 << 20)))   # Round 22: elements one unpack/move/pad may produce


def _reg_check(k):
    """A Luau function has at most 255 registers, so a VM register index far
    above that is only reached on a junk path (a register-clear loop with a
    random count declared 12,752 locals in one statement on 2153b779 and no
    emitted function could compile). Such a path crashes (_concrete_nil_error)."""
    if isinstance(k, (int, float)) and not isinstance(k, bool) and k > REG_LIMIT:
        raise Unsupported("allocation limit (register %s)" % (k,))
    return k


def _count_check(n, what):
    """A junk instruction on a dead path with a random operand asked for
    millions of registers/elements; the real VM never runs it, stepping it
    ate gigabytes. Such a path crashes (devirt._concrete_nil_error)."""
    if isinstance(n, int) and not isinstance(n, bool) and (n < -COUNT_LIMIT or n > COUNT_LIMIT):
        raise Unsupported("allocation limit (%s of %d)" % (what, n))
    return n
EXPR_LIMIT = int(os.environ.get("DEVIRT_EXPR_LIMIT", "200000"))   # Round 22: nodes of one emitted statement's expression tree (0 = off)


def _expr_kids(x):
    out = []
    for v in x.__dict__.values():
        if isinstance(v, (Expr, SymList, Multi)):
            out.append(v)
        elif isinstance(v, (list, tuple)):
            for y in v:
                if isinstance(y, (Expr, SymList, Multi)):
                    out.append(y)
                elif isinstance(y, tuple):
                    out += [z for z in y if isinstance(z, (Expr, SymList, Multi))]
    return out


def tree_size(root, limit):
    """Nodes of the expression *tree* under an IR statement/expression: a
    sub-expression shared by several parents (a value folded into a register
    that is read twice: `x = x .. x`) is counted at every place it appears,
    which is what formatting it costs. The lift of cf96f658 built such a DAG
    along the state machine; its text was exponential and formatting one
    block in merge_equivalent took 2 GB. Sizes are cached on the nodes
    (`_tsz`, an int the attribute walkers ignore). Raises Unsupported over
    `limit`, as the other junk-path guards do."""
    stack = [(root, False)]
    while stack:
        x, done = stack.pop()
        d = getattr(x, "__dict__", None)
        if d is None or isinstance(x, LTable):
            continue
        sz = d.get("_tsz")
        if done:
            n = 1
            for k in _expr_kids(x):
                kd = getattr(k, "__dict__", None)
                n += (kd.get("_tsz") or 1) if kd is not None else 1
            if n > limit:
                raise Unsupported("allocation limit (expression of %d nodes)" % n)
            d["_tsz"] = n
            continue
        if sz is not None:
            continue
        d["_tsz"] = 0   # in progress (a cycle counts as a leaf)
        stack.append((x, True))
        stack += [(k, False) for k in _expr_kids(x)]
    d = getattr(root, "__dict__", None)
    return d.get("_tsz", 1) if d is not None else 1


CFF_CONSTS = int(os.environ.get("DEVIRT_CFF_CONSTS", "6"))
CFF_RANGE = os.environ.get("DEVIRT_CFF_RANGE", "1") != "0"   # Round 23: state values inside the compare range
KSTACK_MAX = int(os.environ.get("DEVIRT_KSTACK_MAX", "32"))   # Round 23: linked frame stack depth bound (0 = off)


def _cff_in_range(lf, reg):
    """Round 23: a control-flow-flattening state register is dispatched by its
    own compare ladder, so every constant it is assigned lies inside the range
    of the constants it is compared with (cf96f658: r42 compared 0..260,
    assigned 0..260). Data registers compared at many sites fail this: a
    varint byte register (compared < 128 .. 249, assigned 1041, 16384) or a
    junk-multiply register (assigned 3645649086); promoting them multiplied
    the walk's states (r42 x r17 x r11). DEVIRT_CFF_RANGE=0: old rule."""
    if not CFF_RANGE:
        return True
    cc = lf.__dict__.get("cmp_consts", {}).get(reg)
    av = lf.const_vals.get(reg)
    if not cc or not av:
        return False
    lo, hi = min(cc) - 1, max(cc) + 1
    return all(lo <= v <= hi for v in av)   # Round 22: distinct constants a state register must have been assigned
CFF_SITES = int(os.environ.get("DEVIRT_CFF_SITES", "6"))   # Round 21: compare sites that make a register a state register (0 = off)
def _walk_mem_default():
    """Memory one function's walk may add before it is cut (MB): a quarter of the run's memory
    cap (deob.py --max-mem; the default cap is 60% of the RAM), between 1024 and 3072; 2048
    without a cap. (samplesecond's whole lift peaks at 1.5 GB: one function adding 2 GB is a
    walk that multiplies its states.)"""
    try:
        cap = int(os.environ.get("DEOB_MEM_CAPPED") or 0)
    except ValueError:
        cap = 0
    return max(1024, min(cap // 4, 3072)) if cap else 2048


# Round 36: a function whose walk multiplies its states (a huge main that jumps through
# several registers) used to grow until the whole run died with MemoryError, or the PC ran
# out of memory first. Its walk is now cut when it has added this much to the process: the
# function is lifted as far as the walk got (the rest is marked unlifted) and the run goes on.
# DEVIRT_WALK_MEM_MB=<MB>; 0 = no limit (old).
WALK_MEM_MB = int(os.environ.get("DEVIRT_WALK_MEM_MB") or _walk_mem_default())
WALK_MEM_KEEP = int(os.environ.get("DEVIRT_WALK_MEM_KEEP", "20000"))    # states kept of a cut walk
WALK_LIMIT = int(os.environ.get("DEVIRT_WALK_LIMIT", "3000000"))   # instruction states per function walk (was 400000:
# a big main function was cut off, leaving "unexplored successor" errors)
WALK_RESTARTS = 64       # walks per function (each new jump register / carried local restarts it;
                         # a stack VM finds its return-address slots one at a time)
MAX_STACK_DEPTHS = int(os.environ.get("DEVIRT_MAX_STACK_DEPTHS", 8))    # stack VM: distinct stack depths per pc (see Program._walk)
STACK_WALK_MAX = 30000   # stack VM: states per function before giving up on the carried stack pointer


class ProtoLifter:
    """Steps the instructions of one proto."""
    walk_only = False   # set for request-collecting walks (no text is produced)

    def __init__(self, vm, dump, vmobj, proto, upvals, globals_tab):
        self.vm = vm
        self.vmobj = vmobj
        self.dump = dump
        self.special = vm.special
        self.globals_tab = globals_tab
        self.out = []
        self.temp_prefix = ""
        self.tcount = 0
        self.proto_arrays = set()
        self.reg_arrays = set()      # bases of register-resident arrays (see reg_array)
        self.children = []
        self.requests = set()
        self.jump_regs = set()
        # Round 26: registers feeding a decryptor key local (Stepper shadow
        # key locals): their constant values are tracked like a jump
        # register's, but every assignment stays in the output (they hold
        # data too: a dropped store printed `nil(nil)` for a callee)
        self.key_regs = set()
        # Round 22: control-flow-flattening state registers (CFF_SITES): jump
        # registers whose value stays in the state after a read. A return
        # address is consumed by its jump; 15.1's `r42` is compared at every
        # ladder step and assigned once per state, so dropping it on the first
        # read left every later compare undecided (`if nil <= 260`).
        self.state_regs = set()
        self.cff_demoted = set()   # registers CFF_SITES must not promote again
        self.const_vals = {}       # register -> distinct int constants assigned (CFF_CONSTS)
        self.hint_ctx = HintCtx(self.const_vals, getattr(proto, "tid", None))     # (UPVAL_CONSTS: see _note_upval_consts)
        self.walk_restart = False  # set by emit: the walk must start over
        self.jvals = {}
        self.jread = set()
        self.stack_base = None       # stack VM: registers above this are its operand stack (Stepper.carry)
        self.captured_regs = set()   # registers captured by closures (calls may change them)
        self.frame_uses = set()      # (upvalue, register) read/written through captured frames
        self.packs = {}         # reg -> SymList (from the state; copied on first read per run)
        self.pack_copies = {}
        self.pack_read = set()
        self.pack_unstable = set()   # (reg, text) packs left out of walk states (see Program._walk)
        self.pack_killed = set()     # (reg, text) unread packs overwritten somewhere
        self.pack_unstable_regs = set()  # registers whose packs are left out of walk states (a new pack per loop trip)
        self.ov = None          # overlay of the current run (child of the state's)
        self.ov_base = None
        self.in_prologue = False
        self.cur_scope = None
        self.jstack = None           # LPH_JIT functions: the loop stack (JitFrame)
        self.proto = proto
        for v in proto.h.values():
            if isinstance(v, LTable) and not isinstance(vm, Jit151Model):
                self.proto_arrays.add(id(v))
        self.making = False
        if isinstance(proto, JitProto):
            # a function an LPH_JIT function defines: its environment is
            # where it was made
            self.maker_scope = proto.env
            return
        # run the closure maker itself: maker(e, proto, upvals) returns the VM
        # closure, whose environment is the maker scope with every array bound
        it = S.Interp(self)
        self.making = True
        outer = Scope()
        outer.vars.update(getattr(vm, "outer_vals", None) or {})
        if vm.proto_index() is None:
            # v15.1: the maker's locals are the proto's fields (per proto)
            cap = dump.cap_of_proto(proto)
            if cap is None:
                raise Unsupported("no capture for proto t%s" % getattr(proto, "tid", "?"))
            outer.vars.update({k: cap.get(nm) for k, nm in vm.info["outer"]})
            if not os.environ.get("DEVIRT_NO_V151_ARRAYS"):
                # the capture's proto is the opcode array itself: the other
                # instruction arrays (operands, decrypted in place) are the
                # maker-level tables the loop function indexes by the pc.
                # Registered, a decryptor's writes mark the instruction
                # mutated and it is dispatched again (DEVIRT_NO_V151_ARRAYS=1: old)
                decls = vm.instr_array_decls()
                for k, nm in vm.info["outer"]:
                    v = cap.get(nm)
                    if k in decls and isinstance(v, LTable):
                        self.proto_arrays.add(id(v))
        margs = vm.maker_args(vmobj, proto, upvals)
        if vm.info.get("mid_keys"):
            if not os.environ.get("DEVIRT_NO_PURE_BIT32"):
                import codegen as _cg
                _cg.PURE_BIT32 = True
            # Round 43 (Luraph 15.2): the mid function's per-closure keys: what the run passed
            # (capture field __mid), else what the parent's CLOSURE handler passed (make_closure)
            keys = None
            mid = cap.get("__mid") if vm.proto_index() is None else None
            if isinstance(mid, LTable):
                keys = [mid.get(i) for i in range(1, len(vm.maker["args"]) + 1)]
            if keys is None:
                keys = (dump.__dict__.get("mid_args") or {}).get(id(proto))
            for i, v in enumerate(keys or ()):
                if i < len(margs) and i != vm.upvals_index() and isinstance(v, (int, float))                         and not isinstance(v, bool):
                    margs[i] = v
        r = it.call_lua(LuaFunc(vm.maker, outer), Multi(margs))
        self.making = False
        f = r.first() if isinstance(r, Multi) else r
        if not isinstance(f, LuaFunc) or f.node is not vm.vm:
            raise Unsupported("closure maker did not return the VM closure")
        self.maker_scope = f.env

    # ---- setup: run the closure prologue
    def initial_state(self):
        self.in_prologue = True
        cs = Scope(self.maker_scope)
        # Round 69: a real-executor dump has no live entry state, so the root
        # proto's `...` is modelled symbolically and its registers (r0/r5) stay
        # unknown, stopping the walk. When the dump captured the root's entry
        # varargs ("entry" field), seed them so the prologue resolves those
        # registers. Gated inside entry_varargs() to real dumps only.
        _va = self.dump.entry_varargs(self.proto)
        if _va is not None:
            cs.vars["..."] = Multi(list(_va), None)
            if _D_RUNSUCC:
                print("[entry] seeded root proto t%s with %d captured entry varargs" % (
                    getattr(self.proto, "tid", "?"), len(_va)), file=sys.stderr)
        else:
            cs.vars["..."] = Multi([], VarargTail(1))
        self.cur_scope = cs
        it = S.Interp(self)
        it.exec_block(self.vm.prologue, cs)
        self.in_prologue = False
        self.closure_scope = cs
        return cs

    def state_packs(self):
        """The unread packs carried into the next state."""
        return tuple(sorted(((r, l) for r, l in self.packs.items() if r not in self.pack_read
                             and r not in self.pack_unstable_regs
                             and (r, fmt_expr(l)) not in self.pack_unstable), key=lambda kv: kv[0]))

    # ---- hooks used by luasym.Interp
    def is_dispatch(self, node):
        return self.vm.is_dispatch(node)

    def emit(self, st):
        if isinstance(st, Assign) and isinstance(st.target, Reg):
            v_ = st.value
            if NORETURN:
                # Round 52: which closures a register is ever given (a captured register loses
                # its fact at every call; one that only ever holds one closure still holds it)
                dc_ = self.__dict__.setdefault("def_clos", {}).setdefault(st.target.n, set())
                if len(dc_) < 3:
                    if isinstance(v_, ClosureExpr):
                        dc_.add(getattr(getattr(v_, "proto", None), "tid", None) or "?")
                        if getattr(getattr(v_, "proto", None), "tid", None) is not None:
                            self.__dict__.setdefault("def_clos_proto", {})[v_.proto.tid] = v_.proto
                    elif isinstance(v_, Reg):
                        # (a copy: counts as whatever that register is ever given, see _def_closure)
                        self.__dict__.setdefault("def_copy", {}).setdefault(st.target.n, set()).add(v_.n)
                    elif not (isinstance(v_, S.NewTable) or (isinstance(v_, Const) and not callable(v_.v))):
                        dc_.add("?")        # (anything that might be called; constants and new tables cannot)
            dp_ = self.__dict__.setdefault("def_pcs", {}).setdefault(st.target.n, set())
            if len(dp_) < 3:
                dp_.add(getattr(self, "cur_step_pc", None))     # (Round 48: SINGLE_DEF)
            lc = self.__dict__.setdefault("last_const", {})
            if isinstance(v_, Const) and isinstance(v_.v, int) and not isinstance(v_.v, bool):
                cv = self.const_vals.setdefault(st.target.n, set())
                if len(cv) < 64:
                    cv.add(v_.v)
                # last number written to each register, in visiting order
                # (the in-place decryptors' key: Stepper._shadow_keys)
                lc[st.target.n] = v_.v
            else:
                lc.pop(st.target.n, None)
            if isinstance(st.value, SymList):
                self.packs[st.target.n] = st.value
                self.pack_copies.pop(st.target.n, None)
            else:
                old = self.packs.pop(st.target.n, None)
                if old is not None and st.target.n not in self.pack_read:
                    self.pack_killed.add((st.target.n, fmt_expr(old)))
                self.pack_copies.pop(st.target.n, None)
        if isinstance(st, Assign) and isinstance(st.target, Reg) and (
                self.jvals.get(st.target.n) is FRAME or isinstance(self.jvals.get(st.target.n), HeldTable)):
            del self.jvals[st.target.n]
        if isinstance(st, Assign) and isinstance(st.target, Reg) and st.target.n in self.jump_regs \
                and self.stack_base is not None and isinstance(st.target.n, int) and st.target.n > self.stack_base:
            # a stack VM's operand stack slot (above the frame's locals) that
            # held a return address or mode: it holds data too, so the
            # statements all stay (dead stores are dropped later)
            v = st.value
            if isinstance(v, Const) and isinstance(v.v, int) and not isinstance(v.v, bool):
                self.jvals[st.target.n] = v.v
                if JWRITE_FRESH:
                    # Round 33: a constant written after a read in the same step is a new value,
                    # not the consumed one (re-dispatched instructions run several per step)
                    self.jread.discard(st.target.n)
            else:
                self.jvals.pop(st.target.n, None)
        elif isinstance(st, Assign) and isinstance(st.target, Reg) and st.target.n in self.key_regs \
                and st.target.n not in self.jump_regs:
            v = st.value
            if isinstance(v, Const) and isinstance(v.v, int) and not isinstance(v.v, bool):
                self.jvals[st.target.n] = v.v
                if KWRITE_FRESH:
                    # Round 33: a constant written after a read in the same step is a new value,
                    # not the consumed one (re-dispatched instructions run several per step)
                    self.jread.discard(st.target.n)
            else:
                self.jvals.pop(st.target.n, None)
            self.out.append(st)
            return
        elif isinstance(st, Assign) and isinstance(st.target, Reg) and st.target.n in self.jump_regs:
            v = st.value
            if isinstance(v, Const) and isinstance(v.v, int) and not isinstance(v.v, bool):
                self.jvals[st.target.n] = v.v
                if JWRITE_FRESH:
                    # Round 33: a constant written after a read in the same step is a new value,
                    # not the consumed one (re-dispatched instructions run several per step)
                    self.jread.discard(st.target.n)
            else:
                self.jvals.pop(st.target.n, None)
                if st.target.n in self.state_regs:
                    # Round 22: a state register assigned a computed value is
                    # unknown on that path (demoting it was tried and lost
                    # cf96f658's r42 to a shell path `r42 = r17 <= 155`, after
                    # which the ladder blew up again). The assignment stays in
                    # the output: a data register CFF_SITES promoted by mistake
                    # (`r11 = buffer.readu8(...)`) lost its definitions and
                    # every later read printed nil.
                    if _D_DEBUG:
                        print("[cff] r%d assigned %s: unknown on this path"
                              % (st.target.n, fmt_expr(v)[:60]), file=sys.stderr)
                    self.out.append(st)
                    return
            st.jump = True
        if EXPR_LIMIT:
            tree_size(st, EXPR_LIMIT)
        self.out.append(st)

    def _keep_old_reads(self, n, val):
        """A handler that read register n into a Lua local and then writes n
        (a stack VM's swap `k=s[w]; s[w]=s[p]; s[p]=k`): the local must keep
        the old value. Reads are symbolic `Reg(n)` objects; each one read
        earlier in this run is turned into a copy register assigned just
        before the write (its uses already emitted keep reading n)."""
        rr = self.__dict__.get("reg_reads")
        pend = rr.pop(n, None) if rr else None
        if not pend:
            return
        for obj, lst, pos in pend:
            if obj is val or obj.n != n:
                continue
            fresh = Reg(n)
            for st in lst[pos:]:
                _replace_ident(st, obj, fresh)
            if lst is not self.out:
                for st in self.out:
                    _replace_ident(st, obj, fresh)
            self.stale_n = getattr(self, "stale_n", 0) + 1
            tmp = STALE_BASE + self.stale_n
            self.out.append(Assign(Reg(tmp), Reg(n)))
            obj.n = tmp

    def new_temp(self):
        self.tcount += 1
        return "%s%d" % (self.temp_prefix, self.tcount)

    def special_get(self, sp, it):
        if sp == "sink":
            return OPENUPS
        if sp[0] == "reg":
            # a local of an LPH_JIT function (JitModel)
            return self.index(REGFILE, sp[1], it)
        if sp[0] == "jstack":
            return self.jstack
        if sp[0] == "upval":
            return Upval(sp[1])
        if sp[0] == "pseudo":
            d = self.depth(it)
            hit = getattr(self, "pseudo_run", {}).get((sp[1], d), _NOVAL)
            if hit is not _NOVAL:
                # written with a concrete value earlier in this instruction
                # (Luraph reuses a saved loop-state local as the opcode temp:
                # `j=x[KW]; if j>=32 then ...`)
                return hit
            hit = self.jvals.get(("pseudo", sp[1]), _NOVAL)
            if hit is not _NOVAL:
                return hit      # a VM table it holds (special_set)
            return Pseudo(sp[1], d)
        raise Unsupported(sp)

    def special_set(self, sp, v, it):
        if sp == "sink":
            return
        if sp[0] in ("reg", "jstack", "upval") and self.in_prologue:
            return      # (an LPH_JIT prologue run again: its writes belong to the entry)
        if sp[0] == "upval":
            self.emit(Assign(Upval(sp[1]), self.value_of(v)))
            return
        if sp[0] == "jstack":
            if isinstance(v, Multi):
                v = v.first()
            if v is None:
                self.jstack = JIT_BOTTOM
                return
            if isinstance(v, JitFrame):
                self.jstack = v         # pop
                return
            link = [k for k, x in v.h.items() if isinstance(x, JitFrame)] if isinstance(v, LTable) else []
            if isinstance(v, LTable) and v.tid is None and len(link) <= 1:
                # push: the other slots become loop variables of the new
                # depth. It links to the current frame, or (a loop right
                # after another one) replaces the top frame, or starts over
                # at the bottom (a literal nil link)
                parent = v.h[link[0]] if link else JIT_BOTTOM
                fr = JitFrame(link[0] if link else None, parent.depth + 1)
                if link:
                    fr.h[link[0]] = parent
                for k, x in v.h.items():
                    if not link or k != link[0]:
                        pv = Pseudo("JIT%s" % k, fr.depth)
                        self.emit(Assign(pv, self.value_of(x)))
                        fr.h[k] = pv
                self.jstack = fr
                return
            raise Unsupported("LPH_JIT loop stack set to %r (%s; stack %s)" % (
                v, {k: fmt_any(x) for k, x in v.h.items()} if isinstance(v, LTable) else "", fmt_any(self.jstack)))
        if sp[0] == "reg":
            if isinstance(v, Multi):
                v = v.first()
            if isinstance(v, JitFrame):
                # a loop-stack frame passing through a register (`v = N[k]; N = v`)
                self.jvals[sp[1]] = v
                return
            if isinstance(self.jvals.get(sp[1]), JitFrame):
                del self.jvals[sp[1]]
            if isinstance(v, LTable) and v.tid is None and v.h:
                # a table constructor, as one expression: its items may read
                # the register it is assigned to (`t = {t[2], t[3], t[4], t[1]}`)
                keys = sorted(v.h, key=lambda k: (not isinstance(k, int), repr(k)))
                seq = keys == list(range(1, len(keys) + 1))
                items = [(None if seq else self.as_expr(k), self.value_of(v.h[k])) for k in keys]
                self.newindex(REGFILE, sp[1], S.NewTable(items), it)
                return
            self.newindex(REGFILE, sp[1], v, it)
            return
        if sp[0] == "pseudo":
            d = self.depth(it)
            pr = getattr(self, "pseudo_run", None)
            if pr is None:
                pr = self.pseudo_run = {}
            cv = v.first() if isinstance(v, Multi) else v
            if os.environ.get("DEVIRT_PSEUDO"):
                print("   pseudo set %s_%s = %s at %s" % (sp[1], d, fmt_any(cv) if not isinstance(cv, LTable) else "LTable#%s" % cv.tid, getattr(self, "last_op", None)), file=sys.stderr)
            if isinstance(cv, (int, float, bytes)) and not isinstance(cv, bool):
                pr[(sp[1], d)] = cv
                if getattr(self, "in_dispatch_read", False):
                    return      # the opcode fetch: VM bookkeeping, not script code
            elif isinstance(cv, LTable) and cv.tid is not None and cv.h and self.library_name(cv) is None:
                # a VM table in a reused loop-state local (an operand array
                # as the opcode temp, realkidanhdomixi): VM bookkeeping,
                # read back within this instruction
                pr[(sp[1], d)] = cv
                # (and in later instructions: part of the walk state)
                # (the live local: still that table after a loop-stack push)
                self.jvals[("pseudo", sp[1])] = cv
                return
            else:
                pr.pop((sp[1], d), None)
            self.jvals.pop(("pseudo", sp[1]), None)
            self.emit(Assign(Pseudo(sp[1], d), self.value_of(v)))
            return
        raise Unsupported(sp)

    def depth(self, it):
        if isinstance(getattr(self, "jstack", None), JitFrame):
            return self.jstack.depth
        if not self.vm.kstack_key:
            return 0
        k = self.cur_scope.lookup(self.vm.kstack_key)
        kv = k.vars[self.vm.kstack_key] if k else None
        d = 0
        while isinstance(kv, LTable):
            d += 1
            kv = kv.get(self.vm.kstack_link)
        return d

    def jit_closure(self, fn):
        """A Lua function made inside an LPH_JIT function -> ClosureExpr
        lifted with its own JitModel. The outer locals it uses are upvalues:
        registers by reference, instruction temps with a symbolic value
        copied into a register first."""
        jm = _jit_nested_model(fn.node)
        if jm is None:
            raise Unsupported("a Lua function in an LPH_JIT function that is not a state machine")
        declared = _declared_in(fn.node)
        ups, upmap = [], {}
        for n in iter_nodes(fn.node):
            if n.get("type") != "AstExprLocal":
                continue
            loc = n["local"]["location"]
            if loc in declared or loc in upmap:
                continue
            sp = self.special.get(loc)
            if sp is not None and sp[0] == "reg":
                ups.append(Reg(sp[1]))
            elif sp is not None and sp[0] == "upval":
                ups.append(Upval(sp[1]))
            else:
                sc = fn.env.lookup(loc)
                v = sc.vars[loc] if sc is not None else None
                if not is_sym(v):
                    continue        # a fixed value: read through the environment
                self.tmp_regs = getattr(self, "tmp_regs", 0) + 1
                r = Reg(JIT_TMP + self.tmp_regs)
                self.emit(Assign(r, self.value_of(v)))
                ups.append(r)
            upmap[loc] = len(ups)
        c = ClosureExpr(JitProto(fn.env, upmap), ups)
        c.vm = jm
        for u in ups:
            if isinstance(u, Reg):
                self.captured_regs.add(u.n)
        self.children.append(c)
        return c

    def parallel_values(self, targets, vals, it):
        """`a, b = b, a` / `t[1], t[2] = t[2], t[1]`: Lua evaluates every value
        before assigning, but IR assignments are statements in order and
        register reads are references. A value that reads what an earlier
        target of the same statement writes (a register, or any table slot
        when a table store came first) is copied into a fresh register
        first."""
        regs = set()
        stored = False          # an earlier target stores into a table
        out = list(vals)
        for i, tg in enumerate(targets):
            x = out[i]
            if i > 0 and (regs or stored) and is_sym(x):
                hit = False
                for e in walk_expr(x):
                    if (isinstance(e, Reg) and e.n in regs) or (stored and isinstance(e, (Index, Pseudo))):
                        hit = True
                        break
                if hit:
                    self.tmp_regs = getattr(self, "tmp_regs", 0) + 1
                    t = Reg(JIT_TMP + self.tmp_regs)
                    self.emit(Assign(t, self.value_of(x)))
                    out[i] = t
            if tg[0] == "local":
                sp = self.special.get(tg[1]["location"])
                if sp is not None and sp[0] == "reg":
                    regs.add(sp[1])
            elif tg[0] == "index":
                if isinstance(tg[1], RegFile) and isinstance(tg[2], int):
                    regs.add(S.norm_key(tg[2]))
                elif is_sym(tg[1]) or isinstance(tg[1], JitFrame):
                    stored = True
        return out

    def global_value(self, name):
        v = self.globals_tab.get(name.encode("latin-1"))
        if v is None:
            # "Hardcode Globals" bakes script globals into handlers
            # (`R[a] = assert`): the value is the script's global.
            return Global(name)
        # Round 65: `_G` / `shared` are the executor's global tables. The harness holds
        # them as (near-empty) shadow tables; read as a VALUE (`rawget(_G, k)`, `local g =
        # _G`) they must render by NAME, not as their captured contents `{}` -- emitting
        # `{}` both reads wrong and sends the walk down a junk concrete path (the gist
        # watchdog hit the for-loop cap on `rawget({}, "Zoy0mK1borgRuntime")`).
        # `_G.field` indexing is unaffected (Global("_G") indexes the same). ENV_BY_NAME=0 = old.
        if ENV_BY_NAME and name in ("_G", "shared") and isinstance(v, LTable):
            return Global(name)
        return v

    def reg_array(self, key):
        """`R[base + e]`: Luraph keeps a local array in registers base..
        (fetched.lua: two 256-entry tables at 6 and 262). Lifted as a table
        `Reg(REG_ARRAY + base)` indexed by e, declared `{}` at entry."""
        if not (isinstance(key, S.Bin) and key.op == "Add"):
            return None
        a, b = key.a, key.b
        if isinstance(b, Const) and isinstance(b.v, int) and not isinstance(b.v, bool):
            a, b = b, a
        if not (isinstance(a, Const) and isinstance(a.v, int) and not isinstance(a.v, bool)):
            return None
        self.reg_arrays.add(a.v)
        return Reg(REG_ARRAY + a.v), b

    def library_name(self, t):
        for k, v in self.globals_tab.h.items():
            if v is t and isinstance(k, bytes):
                return k.decode("latin-1")
        if getattr(t, "tid", None) is not None and not os.environ.get("DEVIRT_NO_LIB_PATHS"):
            # Round 39d: fetched live by its global name: path [proto, field, Name], and it holds
            # that library's own functions (`Vector3.new`, `http.request`)
            p_ = self.dump.paths().get(t.tid)
            if p_ and len(p_) == 3 and isinstance(p_[2], str)                     and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", p_[2]) and p_[2].encode("latin-1") not in LUA_KEYWORDS                     and any(isinstance(v_, Builtin) and str(v_.name).startswith(p_[2] + ".") for v_ in t.h.values()):
                return p_[2]
        return None

    def set_global(self, name, v):
        # "Hardcode Globals" handler store (`deepcopy = R[a]`)
        self.emit(Assign(Global(name), self.value_of(v)))

    def varargs(self, scope):
        s = scope
        while s is not None:
            if "..." in s.vars:
                return s.vars["..."]
            s = s.parent
        raise Unsupported("varargs outside vararg function")

    def as_expr(self, v):
        if isinstance(v, BoxPart):
            return Index(Upval(v.idx), self.as_expr(v.k))
        if isinstance(v, BoxProxy):
            return Upval(v.idx)
        if isinstance(v, Expr):
            return v
        if isinstance(v, Vec):
            return v
        if v is None or isinstance(v, (bool, int, float, bytes)):
            return Const(v)
        if isinstance(v, Multi):
            return self.as_expr(v.first())
        if isinstance(v, EnvTable):
            return Global("_ENV")
        if isinstance(v, LuaFunc) and isinstance(self.vm, JitModel):
            return self.jit_closure(v)
        if isinstance(v, OpaqueFn) and v.pf_tid is not None and v.node is None:
            if _D_DEBUG:
                print("[shared] lf%d pf t%s const %r walk_only %s" % (
                    v.lfid, v.pf_tid, self.dump.__dict__.get("const_calls", {}).get(v.lfid, "?"), self.walk_only),
                    file=sys.stderr)
            if os.environ.get("DEVIRT_SHARED_TB") and v.lfid not in self.dump.shared:
                # research (Round 40): where a VM closure from the dump becomes a runtime stub
                import traceback
                print("[shared-tb] lf%d pf t%s pid %s in proto %s" % (
                    v.lfid, v.pf_tid, self.dump.pid_of_table.get(v.pf_tid), getattr(self, "pid", "?")), file=sys.stderr)
                traceback.print_stack(limit=9, file=sys.stderr)
            n = self.dump.shared.setdefault(v.lfid, len(self.dump.shared) + 1)
            return SharedFn(v, n)
        if isinstance(v, Buf):
            # a buffer constant (LPH_ENCFUNC: the encrypted function)
            t = self.new_temp()
            self.emit(CallStmt(t, Global("buffer.fromstring"), Multi([Const(bytes(v.data))])))
            return TempVal(t, 1)
        if isinstance(v, Builtin) and v.fn is None:
            # a library function as a value (`R[a] = tonumber` with Hardcode
            # Globals, `local char = string.char`)
            return Global(v.name)
        if isinstance(v, LuaFunc):
            got = self.plain_function_text(v)
            if got is not None:
                text, ups, boxes = got
                if boxes:
                    # it reads / writes captured locals through their upvalue
                    # boxes (`D[1][4][D[1][7]]`): a closure over those locals
                    c = PlainClosure(text if not ups else "(function(%s) return %s end)" % (
                        ", ".join(n for n, _ in ups), text), boxes)
                    for e in boxes:
                        if isinstance(e, MaybeBox):
                            self.captured_regs.add(e.reg)
                        elif isinstance(e, LTable):
                            for x in e.h.values():
                                if isinstance(x, int):
                                    self.captured_regs.add(x)
                    self.children.append(c)
                    if not ups:
                        return c
                    t = self.new_temp()
                    self.emit(CallStmt(t, c, Multi([self.as_expr(e) for _, e in ups])))
                    return TempVal(t, 1)
                if not ups:
                    if not os.environ.get("DEVIRT_NO_PLAIN_JIT") and not boxes:
                        # an LPH_JIT state machine reading only fixed outer values
                        # (`local V,t,r= true,0,q; while V do q=nil; if t<=3 then
                        # ...`): lift it like the functions an LPH_JIT function
                        # makes, not as its source text
                        jm = _jit_nested_model(v.node)
                        if jm is not None:
                            c = self.jit_closure(v)
                            c.fallback_text = text      # (kept if its lift is not clean)
                            return c
                    return Opaque("function", text)
                # (not lifted as an LPH_JIT state machine: the values it reads
                # through its environment are the VM's, not the script's)
                # it reads values of the enclosing function (a maker's upvalue
                # box `H[1]`): a factory called with them makes the closure
                names = ", ".join(n for n, _ in ups)
                t = self.new_temp()
                self.emit(CallStmt(t, Opaque("function", "(function(%s) return %s end)" % (names, text)),
                                   Multi([self.as_expr(e) for _, e in ups])))
                return TempVal(t, 1)
        if isinstance(v, LuaFunc):
            node = v.node if isinstance(getattr(v, "node", None), dict) else {}
            raise Unsupported("Lua function value %s in an expression" % (node.get("location"),))
        if isinstance(v, OpaqueFn) and v.pf_tid is None and v.node is not None:
            # a VM-object helper used as a value (`pcall(vmobj.P, ...)`,
            # Luraph's bootstrap probing error messages): its source text
            # Round 61 (14.9 / Luarmor): a VM function value with the AST + the scope it was
            # made in (env). _helper_text resolves outer locals with an EMPTY scope and so fails
            # on any helper that reads them; route it through the LuaFunc path, which uses the
            # real env (and handles its upvalues/boxes). On failure fall through to the stub
            # below -- same block loss as before, never worse. DEVIRT_NO_OPAQUE_LUAFUNC=1: off.
            if (v.env is not None and isinstance(v.node, dict) and v.node.get("type") == "AstExprFunction"
                    and not isinstance(self.vm, JitModel) and not os.environ.get("DEVIRT_NO_OPAQUE_LUAFUNC")):
                try:
                    return self.as_expr(LuaFunc(v.node, v.env))
                except Unsupported:
                    pass
            text = self._helper_text(v.node, None)
            if text is not None:
                return Opaque("function", text)
        if isinstance(v, RegFile) and not os.environ.get("DEVIRT_NO_FRAMEVAL"):
            # the caller's register frame passed as a lone call argument
            # (`F[a](F[b])` with `F[b] = F`): an LPH_ENCSTR-style decryptor
            return FrameArg(None)
        if isinstance(v, OpaqueFn):
            # Round 61: a VM function value we cannot reconstruct (no proto table, no usable
            # AST) -- like a VM-object closure (SharedFn): a named runtime stub instead of an
            # unlifted error block. DEVIRT_NO_SHARE_UNBOUND=1: the old hard error.
            if not os.environ.get("DEVIRT_NO_SHARE_UNBOUND"):
                n = self.dump.shared.setdefault(v.lfid, len(self.dump.shared) + 1)
                return SharedFn(v, n)
            raise Unsupported("Lua function lf%d (not bound to the VM source) in an expression" % v.lfid)
        raise Unsupported("value %r in an expression" % (v,))

    def refresh_closures(self):
        """Upvalue lists of the closures made by this instruction, as the
        handler left them (see make_closure)."""
        pend = self.__dict__.get("pending_closures")
        if not pend:
            return
        self.pending_closures = []
        for c in pend:
            ups = c.ups_table
            entries = []
            if c.up_base == 0 or ups.get(0) is not None:
                c.up_base = 0
                entries.append(ups.get(0))
            for i in range(1, ups.length() + 1):
                entries.append(ups.get(i))
            if len(entries) == 1 and entries[0] is None:
                entries = []
            entries = _snap_boxes(entries)
            c.upvals = entries
            for e in entries:
                if isinstance(e, MaybeBox):
                    self.captured_regs.add(e.reg)
                elif isinstance(e, Reg):
                    pass
                elif isinstance(e, LTable) and any(isinstance(x, RegFile) for x in e.h.values()):
                    for v in e.h.values():
                        if isinstance(v, int):
                            self.captured_regs.add(v)

    def _proto_tids(self):
        d = self.dump.__dict__
        if "_proto_tids" not in d:
            d["_proto_tids"] = {c.get("self").tid for c in self.dump.protos.values()
                                if isinstance(c.get("self"), LTable)}
        return d["_proto_tids"]

    def holdable(self, t):
        if os.environ.get("DEVIRT_NO_HOLD"):
            return False
        if id(t) in self.proto_arrays:
            return True
        if HOLD_PROTOS and t.tid is not None and t.tid in self._proto_tids():
            # a child proto pushed by a stack VM (`s[p]=h[E]`) for the
            # closure instruction after it (`w=s[p]; ... P=o[w[w[2]]](o,D,w)`)
            return True
        vals = list(t.h.values())
        return bool(vals) and len(vals) <= 64 and all(isinstance(x, OpaqueFn) and x.pf_tid is not None
                                                      for x in vals)

    def vm_table_value(self, t):
        """A runtime table of plain data (numbers, strings, booleans, nested
        such tables) that Luraph's code keeps in a register (bootstrap key
        tables, JNKIE's check tables): one shared table declared at the top
        of the program (`LPH_TABLES[tid]`), so every use is the same object."""
        reg = self.dump.__dict__.setdefault("vm_tables", {})
        if t.tid in reg:
            return VMTableRef(t.tid)
        todo, seen, n = [t], set(), 0
        while todo:
            x = todo.pop()
            if id(x) in seen:
                continue
            if x.tid is None:
                # (a table the interpreter made, not one of the VM's: e.g.
                # read by an LPH_JIT function through its environment)
                return None
            seen.add(id(x))
            for k, e in x.h.items():
                n += 1
                if n > 20000:
                    return None
                for y in (k, e):
                    if isinstance(y, LTable):
                        if y is self.proto or y.tid is None:
                            return None
                        todo.append(y)
                    elif not (y is None or isinstance(y, (bool, int, float, bytes))):
                        return None
        for x in seen:
            pass
        stack = [t]
        while stack:
            x = stack.pop()
            if x.tid in reg:
                continue
            reg[x.tid] = x
            for k, e in x.h.items():
                for y in (k, e):
                    if isinstance(y, LTable):
                        stack.append(y)
        return VMTableRef(t.tid)

    def plain_function_text(self, fn):
        """A trivial function Luraph compiles to plain Lua instead of bytecode
        (Script42: a closure op whose maker is `function() return function()
        return {} end end`): (its source text, [(name, expr)] values it reads
        from the enclosing code), if it reads outer locals only through
        index chains with known values."""
        node = fn.node
        lines = getattr(self.vm, "src_lines", None)
        if not isinstance(node, dict) or node.get("type") != "AstExprFunction" or not lines:
            return None
        declared = _declared_in(node)
        subst, ups, boxes = [], [], []
        if any(n.get("type") == "AstExprLocal" and n["local"]["location"] not in declared
               for n in iter_nodes(node)):
            # a loop-less LPH_JIT helper (`function(W,H,H) local L=H[H[8]];
            # return function(...) ... L[4] ... W[40]() end end`): its outer
            # locals are the VM object, the maker's constant array and its
            # upvalue boxes. Pure index chains over them become their values;
            # anything else that reads an outer local keeps it unliftable.
            got = self._outer_substitutions(node, fn.env, declared)
            if got is None:
                return None
            subst, ups, boxes = got
        text = _node_text(lines, node["location"], subst)
        # (an LPH_JIT helper can be a whole routine: Banana's SHA-256 is 22 KB)
        if text is None or len(text) > 100000:
            return None
        return text, ups, boxes

    _PURE_OUTER = ("AstExprLocal", "AstLocal", "AstExprIndexExpr", "AstExprIndexName", "AstExprGroup",
                   "AstExprConstantNumber", "AstExprConstantString", "AstExprConstantBool",
                   "AstExprConstantNil")

    def _outer_substitutions(self, fnode, env, declared):
        """([(location, text)], [(name, expr)]) for the maximal outer-local
        index chains in fnode (a symbolic value becomes a parameter name), or
        None if some outer local is used any other way."""
        out, ups, boxes = [], [], []

        def box_of(n):
            """The upvalue box entry when n is a box read `X[a][X[b]]`
            (the value of a captured local), else None."""
            if n.get("type") != "AstExprIndexExpr":
                return None
            a, b = n.get("expr"), n.get("index")
            if not (isinstance(a, dict) and isinstance(b, dict)
                    and a.get("type") in ("AstExprIndexExpr", "AstExprIndexName")
                    and b.get("type") in ("AstExprIndexExpr", "AstExprIndexName")):
                return None
            lines = self.vm.src_lines
            if _node_text(lines, a["expr"]["location"]) != _node_text(lines, b["expr"]["location"]):
                return None
            try:
                x = S.Interp(self).eval(a["expr"], env)
            except (Unsupported, KeyError, TypeError):
                return None
            if isinstance(x, (MaybeBox, BoxProxy)) or (
                    isinstance(x, LTable) and any(isinstance(v, RegFile) for v in x.h.values())
                    and any(isinstance(v, int) for v in x.h.values())):
                for i, e in enumerate(boxes):
                    if e is x or (isinstance(e, MaybeBox) and isinstance(x, MaybeBox) and e.reg == x.reg) or \
                            (isinstance(e, BoxProxy) and isinstance(x, BoxProxy) and e.idx == x.idx):
                        return i + 1
                boxes.append(x)
                return len(boxes)
            return None

        def render(v):
            if isinstance(v, OpaqueFn) and v.pf_tid is None:
                # a small VM helper (`P8=function(D,m) return D[4](m,1,m[D.V]) end`)
                return self._helper_text(v.node, None)
            if v is None or isinstance(v, (bool, int, float, bytes)):
                return fmt_const(v)
            if isinstance(v, Builtin):
                return v.name
            if isinstance(v, EnvTable):
                return "getfenv()"
            if isinstance(v, LTable):
                return self.library_name(v)
            if isinstance(v, Expr) and not isinstance(v, Missing):
                for name, e in ups:
                    if e == v:
                        return name
                ups.append(("LPH_UP%d" % (len(ups) + 1), v))
                return ups[-1][0]
            return None

        def visit(n):
            if isinstance(n, list):
                return all([visit(x) for x in n])
            if not isinstance(n, dict):
                return True
            t = n.get("type")
            if t == "AstExprCall" and n.get("self"):
                f = n.get("func") or {}
                o = f.get("expr") or {}
                if o.get("type") == "AstExprLocal" and o["local"]["location"] not in declared:
                    # `D:P8(x)` with D the VM object: the helper with its
                    # self parameter bound to it
                    obj = None
                    try:
                        obj = S.Interp(self).eval(o, env)
                        fn = self.index(obj, f["index"].encode("latin-1"), None) if isinstance(obj, LTable) else None
                    except (Unsupported, KeyError, TypeError):
                        fn = None
                    text = None
                    if fn is None and obj is not None and not isinstance(obj, LTable)                             and not os.environ.get("DEVIRT_NO_PLAIN_SELFCALL"):
                        # Round 45 (SixSense, LPH_NO_VIRTUALIZE): `I:GetLogHistory()` with I a
                        # value the function captured (an upvalue entry): the object is that
                        # value, the call stays a method call
                        bi_ = box_of(o)
                        ot_ = (" LPHBOX%d " % bi_) if bi_ is not None else render(obj)
                        if ot_ is not None:
                            out.append((o["location"], " %s " % ot_))
                            return visit(n.get("args"))
                    if isinstance(fn, OpaqueFn) and fn.pf_tid is None:
                        win = self._frame_window_call(n, fn, env, declared, fnode)
                        if win is not None:
                            vals, ktext = win
                            parts = []
                            for vi_, v in enumerate(vals):
                                if vi_ == 0:
                                    parts.append(None)      # (filled in below as `[0] = ...`)
                                    v0_ = v
                                    continue
                                if isinstance(v, Reg):
                                    # a parent register read by reference (a
                                    # captured local, like an upvalue box)
                                    for i, e in enumerate(boxes):
                                        if isinstance(e, MaybeBox) and e.reg == v.n:
                                            parts.append("\x01LPHBOX%d\x01" % (i + 1))
                                            break
                                    else:
                                        boxes.append(MaybeBox(v.n))
                                        parts.append("\x01LPHBOX%d\x01" % len(boxes))
                                else:
                                    parts.append(fmt_const(v))
                            if v0_ is _NOSLOT:
                                parts.pop(0)
                            elif isinstance(v0_, Reg):
                                for i, e in enumerate(boxes):
                                    if isinstance(e, MaybeBox) and e.reg == v0_.n:
                                        parts[0] = "[0] = \x01LPHBOX%d\x01" % (i + 1)
                                        break
                                else:
                                    boxes.append(MaybeBox(v0_.n))
                                    parts[0] = "[0] = \x01LPHBOX%d\x01" % len(boxes)
                            else:
                                parts[0] = "[0] = " + fmt_const(v0_)
                            out.append((n["location"], " ({%s})[%s] " % (", ".join(parts), ktext)))
                            return True
                        text = self._helper_text(fn.node, obj)
                    if text is None:
                        return False
                    out.append((f["location"], " %s " % text))
                    return visit(n.get("args"))
            if t in ("AstExprIndexExpr", "AstExprIndexName", "AstExprLocal"):
                sub = [x for x in iter_nodes(n) if "type" in x]
                locs = [x for x in sub if x.get("type") == "AstExprLocal"]
                if locs and all(x.get("type") in self._PURE_OUTER for x in sub) and \
                        all(x["local"]["location"] not in declared for x in locs):
                    bi = box_of(n)
                    if bi is not None:
                        out.append((n["location"], " \x01LPHBOX%d\x01 " % bi))
                        return True
                    val = None
                    try:
                        val = S.Interp(self).eval(n, env)
                        text = render(val)
                    except (Unsupported, KeyError, TypeError) as ex:
                        text = None
                        val = ex
                    if text is None:
                        if os.environ.get("DEVIRT_PLAIN_DEBUG"):
                            print("[plain] %s: %r %r" % (n["location"], val, {k_: (v_.get("location") if isinstance(v_, dict) else v_) for k_, v_ in getattr(val, "__dict__", {}).items()}), file=sys.stderr)
                            x = n
                            while isinstance(x, dict) and x.get("type") in ("AstExprIndexExpr", "AstExprIndexName"):
                                x = x["expr"]
                                try:
                                    xv = S.Interp(self).eval(x, env)
                                except Exception as ex2:  # noqa: BLE001
                                    xv = ex2
                                print("[plain]    %s -> %r %r" % (x.get("location"), xv,
                                      getattr(xv, "h", None) and {k_: type(v_).__name__ for k_, v_ in list(xv.h.items())[:8]}),
                                      file=sys.stderr)
                        if t == "AstExprLocal":
                            return False
                        # (a box read inside: `D[1][4][D[1][7]].StatusLabel`)
                        return all([visit(v) for k, v in n.items() if k != "location"])
                    # (spaced: `#H==L[4]then` must not become `0then`)
                    out.append((n["location"], " %s " % text))
                    return True
                if t == "AstExprLocal":
                    return n["local"]["location"] in declared
            # every chain is evaluated (not short-circuited): each missing
            # constant is requested in the same round
            return all([visit(v) for k, v in n.items() if k != "location"])

        return (out, ups, boxes) if visit(fnode["body"]) else None

    _WINDOW_RE = re.compile(rb"^function\s*\(\s*(\w+)\s*,\s*(\w+)\s*,\s*(\w+)\s*\)\s*return\s+\2\s*"
                            rb"\[\s*(\d+)\s*\]\s*\[\s*\2\s*\[\s*(\d+)\s*\]\s*\+\s*\3\s*\]\s*;?\s*end$")

    def _frame_window_call(self, call, fn, env, declared, fnode):
        """`vm:Xo(box, k)` with Xo = `function(_, b, k) return b[6][b[3]+k] end`:
        a read of the k-th register after a captured local (Luraph keeps a
        small array, e.g. ChaCha's quarter-round indices, in the parent's
        consecutive registers). -> ([value per offset 1..N] (a constant or the
        Reg), offset text), N from the closure's numeric for loops, or None."""
        lines = self.vm.src_lines
        src = _node_text(lines, fn.node["location"])
        wm = self._WINDOW_RE.match(src.encode("latin-1")) if src is not None else None
        if wm is None:
            return None
        f_file, f_base = int(wm.group(4)), int(wm.group(5))     # (Round 57: any box layout)
        args = call.get("args") or []
        if len(args) != 2:
            return None
        try:
            box = S.Interp(self).eval(args[0], env)
        except (Unsupported, KeyError, TypeError):
            return None
        if os.environ.get("DEVIRT_WINDOW_DEBUG"):
            print("[window] box %r h=%r" % (box, getattr(box, "h", None) and {k_: type(v_).__name__ + ":" + repr(v_)[:40] for k_, v_ in box.h.items()}), file=sys.stderr)
        if isinstance(box, MaybeBox) and isinstance(box.reg, int):
            # (Round 57: the box of a captured register as the 15.1 model keeps it)
            w_file, w_base = REGFILE, box.reg
        elif isinstance(box, LTable) and isinstance(box.h.get(f_base), int) and isinstance(box.h.get(f_file), RegFile):
            w_file, w_base = box.h[f_file], box.h[f_base]
        else:
            return None
        if any(isinstance(x, dict) and x.get("type") == "AstExprLocal" and x["local"]["location"] not in declared
               for x in iter_nodes(args[1])):
            return None
        n = self._window_size(fnode, (call.get("func") or {}).get("index"))
        if n is None:
            return None
        base = w_base
        vals = []
        for k in range(0, n + 1):
            if k == 0 and (f_file, f_base) == (6, 3):
                vals.append(_NOSLOT)        # (the older layout counts from 1: its text stays as it was)
                continue
            try:
                v = self.index(w_file, base + k, None)
            except Unsupported:
                if k == 0:
                    vals.append(None)
                    continue
                return None
            if isinstance(v, Const):
                v = v.v
            if k == 0 and not (isinstance(v, Reg) or v is None or isinstance(v, (int, float, bytes, bool)))                     and not os.environ.get("DEVIRT_WINDOW_SLOT0_STRICT"):
                # Round 61 (maru, 15.0 ChaCha): the captured local itself (a packed list) when
                # the closure only reads the registers after it (offsets from 1)
                vals.append(None)
                continue
            if not (isinstance(v, Reg) or v is None or isinstance(v, (int, float, bytes, bool))):
                if os.environ.get("DEVIRT_WINDOW_DEBUG"):
                    print("[window] slot %d: %r" % (base + k, v), file=sys.stderr)
                return None
            vals.append(v)
        ktext = _node_text(lines, args[1]["location"])
        if ktext is None:
            return None
        return vals, ktext

    def _window_size(self, fnode, name):
        """The largest offset the closure's window reads use: every offset is
        `i` or `i + c` with i a numeric for loop's variable over constant
        bounds. None if some offset is anything else."""
        loops = {}
        for x in iter_nodes(fnode):
            if isinstance(x, dict) and x.get("type") == "AstStatFor":
                lo, hi = x.get("from") or {}, x.get("to") or {}
                if lo.get("type") == "AstExprConstantNumber" and hi.get("type") == "AstExprConstantNumber":
                    loops[x["var"]["location"]] = int(max(lo["value"], hi["value"]))
        best = None
        for x in iter_nodes(fnode):
            if not (isinstance(x, dict) and x.get("type") == "AstExprCall" and x.get("self")):
                continue
            f = x.get("func") or {}
            if f.get("index") != name:
                continue
            a = (x.get("args") or [None, None])[-1]
            c = 0
            if isinstance(a, dict) and a.get("type") == "AstExprBinary" and a.get("op") == "Add" \
                    and (a.get("right") or {}).get("type") == "AstExprConstantNumber":
                c = int(a["right"]["value"])
                a = a["left"]
            if isinstance(a, dict) and a.get("type") == "AstExprLocal" and a["local"]["location"] not in loops \
                    and loops and not os.environ.get("DEVIRT_NO_WINDOW_LOCALS"):
                # Round 57: `T = X - 1; q:fz(r, T)`: a local of the function; it cannot pass the
                # widest loop's end plus the constant
                m = max(loops.values()) + c
                best = m if best is None else max(best, m)
                continue
            if not (isinstance(a, dict) and a.get("type") == "AstExprLocal" and a["local"]["location"] in loops):
                return None
            m = loops[a["local"]["location"]] + c
            best = m if best is None else max(best, m)
        return best if best is not None and 0 < best <= 256 else None

    def _helper_text(self, node, self_obj):
        """Source text of a VM helper function whose uses of the VM object
        are replaced by their values; with self_obj, its first parameter is
        that object and is dropped (`(function(m) return unpack(m,1,m.n) end)`)."""
        if not isinstance(node, dict) or node.get("type") != "AstExprFunction":
            return None
        lines = getattr(self.vm, "src_lines", None)
        if not lines:
            return None
        memo = self.__dict__.setdefault("_helper_memo", {})
        key = (node.get("location"), id(self_obj))
        if key in memo:
            return memo[key]
        memo[key] = None        # (recursive helpers stay unliftable)
        args = node.get("args") or []
        declared = _declared_in(node)
        scope = S.Scope()
        if self_obj is not None:
            if not args:
                return None
            declared.discard(args[0]["location"])
            scope.vars[args[0]["location"]] = self_obj
        got = self._outer_substitutions(node, scope, declared)
        if got is None or got[1] or got[2]:
            return None
        text = _node_text(lines, node["location"], got[0])
        if text is None:
            return None
        if self_obj is not None:
            text = re.sub(r"^function\s*\(\s*[A-Za-z_]\w*\s*,?\s*", "function(", text)
        text = "(%s)" % text
        memo[key] = text
        return text

    def sym_binop(self, op, a, b):
        if isinstance(a, SymList) or isinstance(b, SymList):
            raise Unsupported("arith on packed list")
        ts_ = self.__dict__.get("top_sum")
        if ts_ is not None and op == "Add" and (a == ts_[0] or b == ts_[0])                 and not isinstance(a, RegTop) and not isinstance(b, RegTop):
            try:
                if fmt_any(Bin(op, self.as_expr(a), self.as_expr(b))) == ts_[1]:
                    return ts_[2]
            except Unsupported:
                pass
        if ARITH_STR_CRASH and op in _ARITH_OPS:
            # Round 23: arithmetic with a constant string that does not convert
            # to a number raises in Luau whatever the other operand is, so the
            # path cannot continue (cf96f658 149:7303 `r39 = r91 % "Destroy"`,
            # a junk path that then looped through a generic-for setup to stack
            # depth 999). A crash of this path, like a concrete nil error.
            # DEVIRT_ARITH_STR_CRASH=0: old behaviour.
            for x in (a, b):
                v = x.v if isinstance(x, Const) else x
                if isinstance(v, bytes) and S.lua_num(v) is None:
                    raise Unsupported("arith on non-numeric string constant %r" % (v[:20],))
        return Bin(op, self.as_expr(a), self.as_expr(b))

    def len_other(self, a):
        # `#y[i]` of a by-value upvalue (a string or table the parent closed over)
        if isinstance(a, (BoxProxy, BoxPart)):
            return Un("Len", self.as_expr(a))
        return None

    def sym_forin(self, it, st, scope, m):
        """A generic for (in an LPH_JIT step) over values only known at run
        time: prep (iterator into a loop variable, the locals the loop
        needs into registers) -> head -> body -> head ... -> exit, as loop
        states the walk follows (JitStepper); loops.try_generic then writes
        the `for` statement. Returns True when the loop was handled."""
        state = getattr(self, "nloop_ctx", None)
        if state is None or os.environ.get("DEVIRT_NO_NATIVE_FORIN"):
            return False
        loc = st.get("location")
        if m is None:
            n = self.loop_seen.get(loc, 0)
            self.loop_seen[loc] = n + 1
            lkey = (loc, n)
            d = self.loop_dirs.get(lkey)
            if d is None:
                return False
            mode = d[1]
        else:
            lkey = (loc, self.loop_seen.get(loc, 1) - 1)
            mode = "prep"
            d = None
        if len(state.nloop) >= 6:
            raise Unsupported("native loops nested too deep")
        info = self.nloop_info.setdefault(lkey, {})
        if "assigned" not in info:
            info["assigned"] = _assigned_locals(st["body"]["body"])
        assigned = info["assigned"]
        # registers of the JIT function the body writes: not known any more
        for x in assigned:
            sp = self.special.get(x)
            if sp and sp[0] == "reg":
                self.jvals.pop(sp[1], None)
        # the locals in scope whose value the loop changes or that must be
        # read before it ran: one register each (the same in every replay)
        copies = []
        sc = scope
        seen = set()
        while sc is not None:
            for k, v in list(dict.items(sc.vars)):
                if k in seen or k == "..." or k in self.special:
                    continue
                seen.add(k)
                if k in assigned or _needs_copy(v):
                    if isinstance(v, Reg) and k not in assigned:
                        # a loop variable (written by its header only) or the
                        # copy of a local this loop does not assign
                        if v.n in self.nloop_vregs:
                            continue
                        owner = self.nloop_owner.get(v.n)
                        if owner is not None and owner not in assigned:
                            continue
                    copies.append((sc, k, v))
            if sc is getattr(self, "cur_scope", None):
                break
            sc = sc.parent
        regs = []
        for sc, k, v in sorted(copies, key=lambda c: str(c[1])):
            rk = (lkey, k)
            if rk not in self.nloop_regs:
                self.tmp_regs = getattr(self, "tmp_regs", 0) + 1
                self.nloop_regs[rk] = JIT_TMP + self.tmp_regs
                self.nloop_owner[JIT_TMP + self.tmp_regs] = k
            regs.append((sc, k, v, Reg(self.nloop_regs[rk])))
        if "vars" not in info:
            vs = []
            for i, var in enumerate(st["vars"]):
                self.tmp_regs = getattr(self, "tmp_regs", 0) + 1
                vs.append(Reg(JIT_TMP + self.tmp_regs))
                self.nloop_vregs.add(JIT_TMP + self.tmp_regs)
            info["vars"] = vs
            info["its"] = {}
        pre = tuple(dd[3] for dd in it.dlog)
        if mode == "prep":
            # one iterator variable per way into the loop: identical headers
            # would be merged into one with several preps (not a `for`)
            if pre not in info["its"]:
                self.nloop_count = getattr(self, "nloop_count", 0) + 1
                info["its"][pre] = Pseudo("nfi%d" % self.nloop_count, 0)
            info["it"] = info["its"][pre]
            g = GenIter(Multi([self.value_of(x) if not isinstance(x, SymList) else x for x in m.items], m.tail))
            g.has_vm = False
            n0 = len(self.out)
            for sc, k, v, r in regs:
                self.emit(Assign(r, self.value_of(v)))
            at = getattr(self, "forin_at", None)
            if at is not None and len(it.dlog) == at[1] and at[0] <= n0:
                # before the iterator call (no decision was made in between,
                # so no recorded statement position moves)
                cp = self.out[n0:]
                del self.out[n0:]
                self.out[at[0]:at[0]] = cp
            self.emit(Assign(info["it"], g))
            raise LoopJump(_loop_state(state, state.nloop + ((lkey, "head", pre),)))
        if self.loop_last == lkey:
            self.loop_mark = len(self.out)
        for sc, k, v, r in regs:
            sc.vars[k] = r
        if mode == "exit":
            return True
        inner = Scope(scope)
        for var, r in zip(st["vars"], info["vars"]):
            inner.vars[var["location"]] = r
        outer = state.nloop[:state.nloop.index(d)]
        head = _loop_state(state, outer + ((lkey, "head", d[2]),))
        ext = _loop_state(state, outer + ((lkey, "exit", d[2]),))
        target = head
        try:
            it.exec_block(st["body"]["body"], inner)
        except BreakSig:
            target = ext
        except ContinueSig:
            pass
        # the loop-carried values for the next iteration (parallel: read all first)
        upd = [(r, dict.get(sc.vars, k)) for sc, k, v, r in regs if dict.get(sc.vars, k) is not r]
        vals = [self.value_of(x) for _, x in upd]
        written = set()
        for (r, _), x in zip(upd, vals):
            if any(isinstance(y, Reg) and y.n in written for y in walk_expr(x)):
                raise Unsupported("native loop: crossed loop-carried updates")
            self.emit(Assign(r, x))
            written.add(r.n)
        raise LoopJump(target)

    def note_unrolled(self, f, s):
        """DEVIRT_UNROLL_AUDIT=1: report generic fors of LPH_JIT code that are
        unrolled over a table from the runtime snapshot (its contents at
        dump time, not necessarily when the loop runs)."""
        if not os.environ.get("DEVIRT_UNROLL_AUDIT") or getattr(self, "nloop_ctx", None) is None:
            return
        if isinstance(s, LTable) and s.tid is not None and s is not self.proto:
            print("[unroll] JIT loop over snapshot table t%s (%d entries) with %s" % (
                s.tid, len(s.h), type(f).__name__ + ":" + str(getattr(f, "name", ""))), file=sys.stderr)

    def script_table_value(self, v):
        """A table the script built in this function (`{a, b, c}` of captured
        values, no table id) used as a value: the `{...}` constructor. Only
        for script data (captured upvalues and run-time values, plain keys);
        the table is remembered so a later write to it is not lost silently."""
        if os.environ.get("DEVIRT_NO_SCRIPT_TABLES") or v.tid is not None or v.meta is not None:
            return None
        keys = list(v.h)
        if not keys or len(keys) > 200 or not all(isinstance(k, (int, bytes)) and not isinstance(k, bool)
                                                  for k in keys):
            return None
        vals = list(v.h.values())
        if not any(isinstance(x, (BoxProxy, BoxPart)) or is_sym(x) for x in vals):
            return None
        if not all(isinstance(x, (BoxProxy, BoxPart, bool, int, float, bytes)) or is_sym(x) for x in vals):
            return None
        keys.sort(key=lambda k: (not isinstance(k, int), k if isinstance(k, int) else 0, repr(k)))
        seq = keys == list(range(1, len(keys) + 1))
        items = [(None if seq else self.as_expr(k), self.as_expr(v.h[k])) for k in keys]
        if not hasattr(self, "written_tables"):
            self.written_tables = set()
        self.written_tables.add(id(v))
        self.written_keep = getattr(self, "written_keep", [])
        self.written_keep.append(v)     # (keeps the id unique while it is remembered)
        return S.NewTable(items)

    def unm_other(self, a):
        # `-y[i]` of a by-value upvalue (a number the parent closed over)
        if isinstance(a, (BoxProxy, BoxPart)):
            return Un("Minus", self.as_expr(a))
        return None

    def sym_unop(self, op, a):
        if isinstance(a, SymList):
            if op == "Len":
                return a.count_expr()
            raise Unsupported("unop on packed list")
        return Un(op, self.as_expr(a))

    def sym_and_or(self, kind, a, rhs):
        b = rhs()
        return Bin("And" if kind == "and" else "Or", self.as_expr(a), self.as_expr(b))

    # indexing
    def index(self, obj, key, it):
        if type(obj) is LTable and type(key) is not Multi:
            # (fast path: a plain table read)
            if id(obj) in getattr(self, "written_tables", ()):
                raise Unsupported("read of a table constructor that was already emitted")
            return self._index_table(obj, key)
        if isinstance(obj, Multi):
            obj = obj.first()
        if isinstance(key, Multi):
            key = key.first()
        if isinstance(obj, LTable) and id(obj) in getattr(self, "written_tables", ()):
            # written out as a `{...}` constructor already: whatever got it may
            # have changed it, the contents known here could be stale
            raise Unsupported("read of a table constructor that was already emitted")
        if isinstance(obj, RegFile):
            if is_sym(key):
                arr = self.reg_array(key)
                if arr is None:
                    raise Unsupported("symbolic register index")
                return Index(*arr)
            k = S.norm_key(key)
            if k is None:
                raise Unsupported("register index nil")
            _reg_check(k)
            if isinstance(k, (int, float)) and k < 1 and self.stack_base is not None:
                raise Unsupported("read below the stack VM's frame (register %s)" % k)
            if self.jvals.get(k) is FRAME:
                return obj
            if isinstance(self.jvals.get(k), HeldTable):
                h = self.jvals[k]
                if h.const:
                    self.read_taint = True
                return h.t
            if k in self.jvals:
                self.jread.add(k)
                return self.jvals[k]
            if k in self.packs:
                self.pack_read.add(k)
                c = self.pack_copies.get(k)
                if c is None:
                    src = self.packs[k]
                    c = SymList(src.items, src.tail, src.nkey)
                    c.extra = dict(src.extra)
                    self.pack_copies[k] = c
                return c
            r = Reg(k)
            if STALE_READS and self.stack_base is not None:
                rr = self.__dict__.get("reg_reads")
                if rr is not None:
                    rr.setdefault(k, []).append((r, self.out, len(self.out)))
            return r
        if isinstance(obj, EnvTable):
            if isinstance(key, bytes):
                return Global(key.decode("latin-1"))
            return Index(Global("_ENV"), self.as_expr(key))
        if isinstance(obj, UpContainer):
            return Upval(obj.idx)
        if isinstance(obj, UpList):
            if not isinstance(key, int):
                if _D_TB:
                    import traceback
                    print("-- upvalue index %r at op %s proto %s" % (key, getattr(self, "last_op", None),
                          getattr(getattr(self, "proto", None), "tid", None)), file=sys.stderr)
                    fr = sys._getframe()
                    while fr:
                        nd = fr.f_locals.get("node") or fr.f_locals.get("st")
                        if isinstance(nd, dict) and "location" in nd:
                            print("   node", nd.get("type"), nd["location"], file=sys.stderr)
                            break
                        fr = fr.f_back
                raise Unsupported("upvalue index %r" % (key,))
            return obj.get(key)
        if isinstance(obj, FrameProxy):
            if not isinstance(key, int):
                raise Unsupported("symbolic index into a captured frame")
            self.frame_uses.add((obj.idx, key))
            return Upval((obj.idx, key))
        if isinstance(obj, OpenUps):
            if not isinstance(key, int):
                raise Unsupported("open upvalue index %r" % (key,))
            return MaybeBox(key)
        if isinstance(obj, MaybeBox):
            return None
        if isinstance(obj, BoxProxy):
            if is_sym(key):
                return Index(Upval(obj.idx), self.as_expr(key))
            return BoxPart(obj.idx, key)
        if isinstance(obj, BoxPart):
            if isinstance(key, BoxPart) and key.idx == obj.idx:
                return Upval(obj.idx)
            return Index(self.as_expr(obj), self.as_expr(key))
        if isinstance(obj, LTable):
            return self._index_table(obj, key)
        if isinstance(obj, SymList):
            return self.symlist_get(obj, key)
        if isinstance(obj, Expr):
            return Index(obj, self.as_expr(key))
        if (isinstance(obj, Builtin) and obj.fn is None and obj.name in LIBRARY_TABLES
                and isinstance(key, bytes)):
            # Round 32: a library table captured as a value (dump {"g": "math"}):
            # its members are the library functions (`math.floor`), as Program.globals names them
            if re.fullmatch(rb"[A-Za-z_][A-Za-z0-9_]*", key) and key not in LUA_KEYWORDS:
                return Builtin(obj.name + "." + key.decode("ascii"))
            return Index(Global(obj.name), Const(key))
        if obj is None:
            raise Unsupported("index nil")
        raise Unsupported("index %r" % (obj,))

    def _index_table(self, obj, key):
        """index() of a concrete LTable (split out: the most frequent case)."""
        if is_sym(key) and obj is self.vmobj and isinstance(key, Index) and isinstance(key.key, Index) \
                and key.key.obj == key.obj and isinstance(key.key.key, Const):
            # the maker of a proto computed at runtime (`vmobj[P[P[k]]]`,
            # LPH_ENCFUNC's decrypted function): the closure is that value
            return RuntimeMaker()
        if is_sym(key):
            if self.walk_only and any(isinstance(x, Missing) for x in walk_expr(key)):
                # a closure op reading its not yet decoded proto
                # (`P[P[1]]`): requested already, walk on
                return Missing(None)
            if _D_TB:
                print("   table tid=%s path=%s items=%s" % (obj.tid, self.dump.paths().get(obj.tid), str(list(obj.h.items())[:12])), file=sys.stderr)
            if obj is self.proto and not os.environ.get("DEVIRT_NO_PROTO_CRASH"):
                # Round 50 (14.7): the function's own proto read at a script value: only
                # Luraph's LPH_CRASH() expansion does that (see value_of)
                raise VMCrash()
            raise Unsupported("symbolic index into a concrete VM table (key %s)" % fmt_expr(key))
        v = obj.get(key)
        if self.ov_base is not None and obj.tid is not None:
            if _IDX_DEBUG and id(obj) in self.proto_arrays and _IDX_DEBUG == "%s:%s" % (self.proto.tid, key):
                o_ = self.cur_ov()
                ch_ = []
                while o_ is not None and len(ch_) < 40:
                    ch_.append((type(o_).__name__, len(o_.d), (id(obj), S.norm_key(key)) in o_.d))
                    o_ = getattr(o_, "parent", None)
                print("[idx] proto t%s arr t%s[%s]: table %r, overlay %r; chain %s" % (
                    self.proto.tid, obj.tid, key, v, self.cur_ov().get((id(obj), S.norm_key(key)), v), ch_), file=sys.stderr)
            v = self.cur_ov().get((id(obj), S.norm_key(key)), v)
            pc_ = self.__dict__.get("disp_pc")
            if EXEC_FREEZE and pc_ is not None and type(key) is int and pc_ <= key <= pc_ + 8                     and id(obj) in self.proto_arrays:
                fz_ = self.__dict__.get("frozen")
                if fz_ and (id(obj), key) in fz_:
                    v = fz_[(id(obj), key)]
                sr_ = self.__dict__.get("step_reads")
                if sr_ is not None:
                    sr_.add((id(obj), key))
        if v is None and (obj.tid, S.norm_key(key)) in self.dump.late:
            # decoded at run time for this instruction's decoded operand
            return self.dump.late[(obj.tid, S.norm_key(key))]
        if obj.tid in self.dump.lazy and isinstance(key, int) and self.ov_base is not None:
            # lazy constants are decoded from the instruction's operand
            # (obj[0] is that operand array): if this path decrypted the
            # operand, the constant must be decoded for the new value
            k0 = lazy_operand_table(obj)
            if isinstance(k0, LTable):
                base = k0.get(key)
                cur = self.cur_ov().get((id(k0), key), base)
                pc_ = self.__dict__.get("disp_pc") if EXEC_FREEZE else None
                if _IDX_DEBUG and _IDX_DEBUG == "%s:%s" % (self.proto.tid, key):
                    fz_ = self.__dict__.get("frozen") or {}
                    print("[idx-lazy] t%s[%s] operand table t%s: base %r gov %r frozen %r disp_pc %r" % (
                        obj.tid, key, k0.tid, base, cur, fz_.get((id(k0), key), "-"), pc_), file=sys.stderr)
                if pc_ is not None and pc_ <= key <= pc_ + 8:
                    fz_ = self.__dict__.get("frozen")
                    if fz_ and (id(k0), key) in fz_:
                        cur = fz_[(id(k0), key)]    # (Round 51: the operand this instruction ran with)
                    sr_ = self.__dict__.get("step_reads")
                    if sr_ is not None:
                        sr_.add((id(k0), key))      # (the constant's operand is read by this instruction)
                if _differs(cur, base) and not isinstance(cur, (int, float)):
                    raise Unsupported("instruction operand %s is not a number" % (fmt_any(cur),))
                if _differs(cur, base):
                    path = self.dump.paths().get(obj.tid)
                    if path is None:
                        self.dump.miss("override without path")
                        return Missing(key)
                    rq = ",".join(str(x) for x in path) + ",%d@%s" % (key, S.fmt_num(cur))
                    if self.dump.overrides.get(rq) is not None:
                        return self.dump.overrides[rq]
                    same = self.dump.same_operand(rq, obj.tid)
                    if same is not None:
                        return same
                    self.requests.add(rq)
                    got = self.dump.fetch(rq, self._pending_writes())
                    if got is not None:
                        return got
                    # (a failed decode stays unknown; asked again next round)
                    self.dump.miss("override failed" if rq in self.dump.overrides else "override requested")
                    return Missing(key)
        if v is None and obj.tid in self.dump.lazy and isinstance(key, (int, bytes)):
            path = self.dump.paths().get(obj.tid)
            k = key.decode("latin-1") if isinstance(key, bytes) else key
            # (Round 34: a name with a quote, backslash or control character would break the
            # request line and its JSON echo: "Invalid control character", live harness lost)
            if path is not None and not (isinstance(k, str) and (k.isdigit() or "," in k or ";" in k
                                                                 or re.search(r"[^\x20-\x7e]|[\"\\=]", k))):
                rq = ",".join(str(x) for x in path + [k])
                if self.dump.overrides.get(rq) is not None:
                    # decoded inside a table that exists only as a request result
                    return self.dump.overrides[rq]
                k0 = lazy_operand_table(obj)
                op = k0.get(key) if isinstance(k0, LTable) and isinstance(key, int) else None
                if type(op) in (int, float):
                    same = self.dump.same_operand("%d@%s" % (key, S.fmt_num(op)), obj.tid)
                    if same is not None:
                        return same
                self.requests.add(rq)
                got = self.dump.fetch(rq, self._pending_writes())
                if got is not None:
                    return got
            if not self.making:
                if NAME_GLOBALS and isinstance(key, bytes) and path is not None and len(path) == 2 \
                        and re.fullmatch(rb"[A-Za-z_][A-Za-z0-9_]*", key) and key not in LUA_KEYWORDS:
                    # Round 34: a name the runtime has no value for in the VM's table of the
                    # script's globals (a maker-level table read by name): a global the script
                    # itself defines later, or one that does not exist. Lifted as that global,
                    # not as an undecoded constant (samplefirst: `Alive()`, `Equip(...)`, 445
                    # markers). DEVIRT_NAME_GLOBALS=0 = old.
                    self.dump.miss("name lifted as a global")
                    return Global(key.decode("latin-1"))
                if (NAME_GLOBALS and isinstance(key, bytes) and path is not None and len(path) >= 3
                        and all(isinstance(x_, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", x_)
                                and x_.encode("latin-1") not in LUA_KEYWORDS for x_ in path[2:])
                        and re.fullmatch(rb"[A-Za-z_][A-Za-z0-9_]*", key) and key not in LUA_KEYWORDS):
                    # Round 36: the same one level down: a field the runtime has no value for in a
                    # table that is itself a global of the script (request `<proto>,w,_G,Stop`
                    # answered with nothing: `_G.Stop`, a flag the user may set, nil in the run).
                    # Lifted as that field read; it was samplesecond's last undecoded marker.
                    e_ = Global(path[2])
                    for x_ in path[3:]:
                        e_ = Index(e_, Const(x_.encode("latin-1")))
                    self.dump.miss("field of a global lifted by name")
                    return Index(e_, Const(key))
                self.dump.miss("plain, path" if path is not None else "plain, no path")
                if os.environ.get("DEVIRT_MISS_LOG"):
                    _miss_log(self, obj, key, path)     # (Round 36, research: which table, held by whom)
                v = Missing(key)
        if (GLOBAL_FN_NAMES and isinstance(v, OpaqueFn) and v.pf_tid is not None and v.node is None
                and isinstance(key, bytes) and not self.making and obj.tid in self.dump.lazy
                and re.fullmatch(rb"[A-Za-z_][A-Za-z0-9_]*", key) and key not in LUA_KEYWORDS):
            # Round 40: the same read as Round 34's "name lifted as a global", in a run that got
            # far enough to define the global: its value is a VM closure of the script (not in
            # the dump's protos). The script calls it by that name; without this the closure
            # became a luraph_runtimeN stub (samplefirst run as its game: Invoke, Alive, ...).
            path = self.dump.paths().get(obj.tid)
            if path is not None and len(path) == 2 and const_vm_closure(self.dump, v, None) is None:
                self.dump.global_fns = getattr(self.dump, "global_fns", 0) + 1
                return Global(key.decode("latin-1"))
        return v

    def symlist_get(self, lst, key):
        if key == lst.nkey or (lst.nkey is None and key == b"n"):
            return lst.count_expr()
        if isinstance(key, int) and key >= 1:
            if key <= len(lst.items):
                return lst.items[key - 1]
            if lst.tail is not None:
                return lst.tail.at(key - len(lst.items))
            return None
        if key in lst.extra:
            return lst.extra[key]
        raise Unsupported("packed list index %r" % (key,))

    def newindex(self, obj, key, v, it):
        if isinstance(key, Multi):
            key = key.first()
        if isinstance(obj, RegFile):
            if is_sym(key):
                arr = self.reg_array(key)
                if arr is None:
                    raise Unsupported("symbolic register store")
                self.emit(Assign(Index(*arr), self.value_of(v)))
                return
            if isinstance(v, RegFile):
                self.jvals[S.norm_key(key)] = FRAME
                return
            if isinstance(v, (int, float)) and not isinstance(v, bool) and key is not None \
                    and not is_sym(key) and getattr(self, "read_taint", False):
                # computed from a folded runtime-helper result (const_vm_closure):
                # Luraph patches instruction operands with it, so it stays known
                self.out.append(Assign(Reg(S.norm_key(key)), Const(v)))
                self.jvals[S.norm_key(key)] = HeldTable(v, const=True)
                return
            if isinstance(v, OpaqueFn) and key is not None and not is_sym(key) and v.pf_tid is not None \
                    and v.node is None and const_vm_closure(self.dump, v, None) is not None:
                # a constant runtime helper (const_vm_closure): its calls fold
                self.out.append(Assign(Reg(S.norm_key(key)), Const(None)))
                self.jvals[S.norm_key(key)] = HeldTable(v)
                return
            if isinstance(v, LTable) and key is not None and not is_sym(key) and self.holdable(v):
                # one of this proto's own instruction arrays (the function
                # patches its later instructions through a register) or a
                # table of Luraph's runtime closures: the register keeps the
                # concrete table, so writes go to the path overlay and calls
                # of its closures can be evaluated
                self.out.append(Assign(Reg(S.norm_key(key)), Const(None)))
                self.jvals[S.norm_key(key)] = HeldTable(v)
                return
            if isinstance(key, (int, float)) and key < 1 and self.stack_base is not None:
                raise Unsupported("store below the stack VM's frame (register %s)" % key)
            if isinstance(v, LTable) and v.tid is None and len(v.h) == 1:
                # AST-side writes can place Luraph's one-slot n-count table
                # into R[a]. Preserve this concrete literal; keep other
                # populated VM tables guarded until their identity is modeled.
                table_key, table_value = next(iter(v.h.items()))
                if table_key == b"n" and type(table_value) is int:
                    v = S.NewTable([(self.as_expr(table_key), self.as_expr(table_value))])
            if key is None:
                raise Unsupported("register index nil")
            n = _reg_check(S.norm_key(key))
            val = self.value_of(v)
            if STALE_READS and self.stack_base is not None:
                self._keep_old_reads(n, val)
            self.emit(Assign(Reg(n), val))
            return
        if isinstance(obj, FrameProxy):
            if not isinstance(key, int):
                raise Unsupported("symbolic store into a captured frame")
            self.frame_uses.add((obj.idx, key))
            self.emit(Assign(Upval((obj.idx, key)), self.value_of(v)))
            return
        if isinstance(obj, EnvTable):
            tgt = Global(key.decode("latin-1")) if isinstance(key, bytes) else Index(Global("_ENV"), self.as_expr(key))
            self.emit(Assign(tgt, self.value_of(v)))
            return
        if isinstance(obj, UpContainer):
            self.emit(Assign(Upval(obj.idx), self.value_of(v)))
            return
        if isinstance(obj, OpenUps):
            if v is None and isinstance(key, int):
                self.emit(Close(key))
            return
        if isinstance(obj, MaybeBox):
            return
        if isinstance(obj, BoxPart):
            if isinstance(key, BoxPart) and key.idx == obj.idx:
                self.emit(Assign(Upval(obj.idx), self.value_of(v)))
            else:
                self.emit(Assign(Index(self.as_expr(obj), self.as_expr(key)), self.value_of(v)))
            return
        if isinstance(obj, BoxProxy):
            self.emit(Assign(Index(Upval(obj.idx), self.as_expr(key)), self.value_of(v)))
            return
        if isinstance(obj, JitFrame) and obj.depth > 0:
            k = S.norm_key(key)
            if k == obj.link:
                raise Unsupported("store into an LPH_JIT loop stack link")
            pv = Pseudo("JIT%s" % k, obj.depth)
            self.emit(Assign(pv, self.value_of(v)))
            obj.h[k] = pv
            return
        if isinstance(obj, LTable):
            if is_sym(key):
                if any(isinstance(x, Missing) for x in walk_expr(key)):
                    raise Unsupported("needs a constant that is not decoded yet")
                raise Unsupported("symbolic key store into a concrete VM table")
            if os.environ.get("DEVIRT_XSTORE_DEBUG") and isinstance(key, int) and obj.tid is not None \
                    and id(obj) not in self.proto_arrays and len(obj.h) > 20:
                print("[xstore] proto t%s pc %s: t%s[%s] = %r (was %r)" % (
                    self.proto.tid, getattr(self, "cur_step_pc", None), obj.tid, key, v if not is_sym(v) else fmt_any(v), obj.get(key)),
                    file=sys.stderr)
            if BOX_CLOSE and v is obj and obj.tid is None and len(obj.h) <= 3:
                # Round 50 (14.7): the close op turns an open box (`{register, register file}`)
                # into a closed one that holds itself (`E[2] = E; E[3] = k[x]; E[1] = 3`): the
                # captured local's scope ends here (what the JIT sink's nil store says)
                vals_ = list(obj.h.values())
                if any(isinstance(x, RegFile) for x in vals_):
                    regs_ = [x for x in vals_ if type(x) is int]
                    if len(regs_) == 1:
                        self.emit(Close(regs_[0]))
            if id(obj) in self.proto_arrays:
                if (is_sym(v) or isinstance(v, (Multi, SymList))) and SYM_EXEC_SKIP and self.ov_base is not None \
                        and obj.tid is not None and isinstance(key, int) and (
                            key in (self.dump.executed.get(obj.tid) or ())
                            or key in (self.dump.runtime_decoded.get(obj.tid) or ())):
                    # Round 41: the run executed this instruction: the dump holds its decrypted
                    # word, whatever key the walk does not know here
                    self.dump.executed_skips += 1
                    self.mutated = True
                    return
                if is_sym(v) and not isinstance(v, (Multi, SymList)) and not os.environ.get("DEVIRT_NO_PATCH_FACTS") \
                        and (self.vm.info.get("layout") != "v151" or os.environ.get("DEVIRT_PATCH_FACTS_151")):
                    # Round 43 (14.9): an instruction operand patched from a register that
                    # holds a constant on this path (`r24 = 0; r24 += 74; r24 += 112;
                    # arr[pc] = r24`, 14.9's integrity counters): the walk's facts know it
                    fv_ = _shadow_fact(self, v, force=True)
                    if fv_ is not None:
                        v = fv_
                if is_sym(v) or isinstance(v, (Multi, SymList)):
                    # an instruction operand patched with a run-time value
                    if _D_PATCH:
                        print("[patch] arr#%s[%r] = %r (dump has %r)" % (obj.tid, key, v, obj.get(key)), file=sys.stderr)
                        if isinstance(v, TempVal):
                            for st_ in getattr(self, "out", None) or []:
                                if isinstance(st_, CallStmt) and st_.t.rsplit("_", 1)[0] == v.t.rsplit("_", 1)[0]:
                                    print("   from T%s = %s(%s)" % (st_.t, fmt_any(st_.fn), ", ".join(fmt_any(x) for x in st_.args.items)), file=sys.stderr)
                    raise Unsupported("symbolic value stored into the instruction arrays")
                if _D_PATCH == "2":
                    print("[patch-w] arr#%s[%r] = %r (dump has %r) at %s pc %s keys %s" % (obj.tid, key, v, obj.get(key), getattr(self, "last_op", None), getattr(self, "cur_step_pc", None), {k_: v_ for k_, v_ in self.jvals.items() if isinstance(k_, int) and k_ >= 1500000}), file=sys.stderr)
                self.mutated = True
            if self.ov_base is not None and obj.tid is not None:
                ex = self.dump.executed.get(obj.tid)
                if ex and isinstance(key, int) and key in ex:
                    # the run executed this instruction: its words in the dump
                    # are post-run (decrypted); a decryptor the walk re-runs
                    # over them would XOR them a second time
                    self.dump.executed_skips += 1
                    if _D_PATCH:
                        print("[exec] arr#%s[%r]: kept dumped %r, dropped %r" % (obj.tid, key, obj.get(key), v), file=sys.stderr)
                    return
                rd = self.dump.runtime_decoded.get(obj.tid)
                if rd and isinstance(key, int) and key in rd:
                    # the run already decrypted this slot in place (Round 21):
                    # the dumped word is the real one, a second XOR would garble it
                    self.dump.runtime_decoded_skips += 1
                    if _D_PATCH:
                        print("[rdec] arr#%s[%r]: kept dumped %r, dropped %r" % (obj.tid, key, obj.get(key), v), file=sys.stderr)
                    return
                if _D_PATCH == "2":
                    # DEVIRT_PATCH_DEBUG=2: every write into a dumped table, concrete ones too
                    print("[write] arr#%s[%r] = %r (dump has %r)" % (obj.tid, key, v, obj.get(key)), file=sys.stderr)
                if LIVE_PCS and getattr(self, "live_frozen", False) and isinstance(key, int) and key in getattr(self, "live_pcs", ())                         and key != getattr(self, "cur_step_pc", None)                         and (id(obj) in self.proto_arrays or isinstance(v, (int, float))
                             or os.environ.get("DEVIRT_NO_UNPACK_OV")):
                    # (Round 43: a table or nil stored into a table that is not an instruction
                    # array is no decryptor's write: 15.2's CLOSURE argument list `X[f]=G`)
                    # Round 29: the walk already ran this slot's dumped words as
                    # a finished instruction (no decryptor of the path touched
                    # it, it did not rewrite itself): the dump holds it decrypted
                    # (the run executed it). A later decryptor over it is a junk
                    # path's (it would XOR real code a second time)
                    self.__dict__["live_skips"] = getattr(self, "live_skips", 0) + 1
                    self.__dict__.setdefault("live_dropped", []).append(((id(obj), S.norm_key(key)), v, obj.get(key)))
                    if _D_PATCH:
                        print("[live] arr#%s[%r]: kept dumped %r, dropped %r" % (obj.tid, key, obj.get(key), v), file=sys.stderr)
                    return
                if getattr(self, "revert_suppress", False) and id(obj) in self.proto_arrays \
                        and key != getattr(self, "cur_step_pc", None) and obj.get(key) == v:
                    co_ = self.cur_ov()
                    if co_ is not None and co_.get((id(obj), S.norm_key(key)), v) != v:
                        self.__dict__["revert_skips"] = getattr(self, "revert_skips", 0) + 1
                        return
                # tables from the dump are shared by all paths: path-local writes
                if id(obj) in self.proto_arrays and obj.get(key) != v:
                    # Round 70: a proto-array write that is actually applied and changes the
                    # word (a real in-place decryption), not one the exec/live freeze dropped.
                    # Gates the self re-dispatch so a dropped self-write does not loop forever.
                    self.arr_changed = True
                self.write_ov((id(obj), S.norm_key(key)), v, obj.get(key))
                return
            if id(obj) in getattr(self, "written_tables", ()):
                # it was already written out as a `{...}` constructor: a later
                # write would not reach the output
                raise Unsupported("write to a table constructor that was already emitted")
            if id(obj) in self.proto_arrays and obj.get(key) != v:
                self.arr_changed = True
            obj.set(key, v)
            return
        if isinstance(obj, SymList):
            if key == lst_nkey(obj):
                return  # count updates are implied by the list shape
            if isinstance(key, int) and key >= 1:
                while len(obj.items) < key and obj.tail is None:
                    obj.items.append(None)
                if key <= len(obj.items):
                    obj.items[key - 1] = v
                    return
            obj.extra[key] = v
            return
        if isinstance(obj, Expr):
            self.emit(Assign(Index(obj, self.as_expr(key)), self.value_of(v)))
            return
        raise Unsupported("newindex %r" % (obj,))

    def long_for(self, it, a, b, c):
        """luasym hook: may a handler loop run past FOR_LIMIT? Yes when everything this step
        wrote so far went into a bytecode buffer (the lazy blob instruction's decryption)."""
        if not LONG_BUF_FOR or self.ov is None or self.out:
            return False
        try:
            if not c or (b - a) / c > S.FOR_HARD:
                return False
        except TypeError:
            return False
        o, base, n = self.ov, self.ov_base, 0
        bufs, arrs = self.dump.buf_loc, self.proto_arrays
        while o is not None and o is not base:
            for k in o.d:
                if k[0] in bufs:
                    n += 1
                elif k[0] in arrs:
                    return False        # (it rewrites instructions: a range decryptor)
            o = o.parent
        if os.environ.get("DEVIRT_LONGFOR_DEBUG"):
            print("[long-for] pc %s: %s..%s step %s, %d buffer writes so far" % (
                self.__dict__.get("cur_step_pc"), a, b, c, n), file=sys.stderr)
        return n >= 1000

    def cur_ov(self):
        return self.ov if self.ov is not None else self.ov_base

    def _pending_writes(self):
        """This step's in-place writes so far (its path overlay: not committed yet), without the
        instruction arrays. None when there are none or PENDING_PATCHES is off."""
        if not PENDING_PATCHES:
            return None
        o, base = self.ov, self.ov_base
        out = None
        chain = []
        while o is not None and o is not base and len(chain) < 64:
            chain.append(o.d)
            o = o.parent
        for d in reversed(chain):
            for k, v in d.items():
                if k[0] not in self.proto_arrays:
                    if out is None:
                        out = {}
                    out[k] = v
        return out

    def write_ov(self, key, v, base):
        pc_ = getattr(self, "cur_step_pc", None)
        if key[1] == pc_:
            self.self_wrote = True
        if UNDO_GUARD and pc_ is not None and type(v) is int:
            # Round 34: Luraph puts the same range decryptor on both sides of a branch (each
            # real path runs one of them). The walk visits both sides over one overlay, so the
            # second copy XORed the slots back to their encrypted words and everything behind
            # the join was garbage (samplesecond _runZipline: "index 'Enabled'", "allocation
            # limit (register 279964408)"). An instruction whose every write (8 or more) puts
            # back exactly the word the last write of one other instruction replaced is that
            # second copy (single slots do that by chance: the masks are 7 bits wide). The pair
            # is recorded when the step ends (Program._walk_inner) and the walk repeated; from
            # then on the second copy's writes are dropped. DEVIRT_UNDO_GUARD=0 = old.
            hist = self.__dict__.setdefault("ov_hist", {})
            co_ = self.cur_ov()
            cur = co_.get(key, base) if co_ is not None else base
            h_ = hist.get(key)
            rev = h_ is not None and h_[1] != pc_ and h_[2] == cur and h_[0] == v and cur != v
            if rev and (h_[1], pc_) in self.__dict__.get("undo_pairs", ()):
                if _D_PATCH:
                    print("[undo] slot %r: kept %r (written at pc %s), dropped %r from pc %s"
                          % (key[1], cur, h_[1], v, pc_), file=sys.stderr)
                return
            if os.environ.get("DEVIRT_UNDO_DEBUG") == str(key[1]):
                print("[undo-dbg] slot %r pc %s cur %r v %r hist %r rev %r sw %s" % (
                    key[1], pc_, cur, v, h_, rev, self.__dict__.get("step_writes") is not None), file=sys.stderr)
            sw_ = self.__dict__.get("step_writes")
            if sw_ is not None and key[1] != pc_:
                # (not its own slot: a decryptor marks itself done there)
                sw_.append(h_[1] if rev else None)
            if cur != v:
                hist[key] = (cur, pc_, v)
        if self.ov is None:
            self.ov = Overlay(self.ov_base)
        if PATH_REWRITE:
            # (the values this path wrote into the slot, in order: _merge_path_writes)
            sq_ = self.__dict__.setdefault("ov_seq", {})
            l_ = sq_.get(key)
            if l_ is None:
                sq_[key] = [v]
            elif len(l_) < 8:
                l_.append(v)
        self.ov.set(key, v, base)

    def check_decision(self, cond):
        # (forking both ways here in request walks was tried: same functions
        # per round on StealAnEgg, but walks into junk code; not worth it)
        if any(isinstance(x, Missing) for x in walk_expr(cond)):
            raise Unsupported("needs a constant that is not decoded yet")

    def value_of(self, v):
        """Value for an IR assignment: expressions, constants, closures, lists."""
        if isinstance(v, Multi):
            v = v.first()
        if isinstance(v, GenIterMaker):
            g = GenIter(v.args)
            g.has_vm = getattr(v, "has_vm", True)
            return g
        if isinstance(v, (ClosureExpr, GenIter)):
            return v
        if isinstance(v, LuaFunc) and isinstance(self.vm, JitModel):
            return self.jit_closure(v)
        if isinstance(v, SymList):
            return v
        if isinstance(v, LTable):
            if v is self.proto:
                # only Luraph's LPH_CRASH() expansion touches the VM's own
                # proto (it scrambles it, then spins forever)
                raise VMCrash()
            if v.h:
                lib = self.library_name(v)
                if lib is not None:
                    # a whole library as a value (`R[a] = string`, Hardcode Globals)
                    return Global(lib)
                if _D_TB:
                    print("   store table tid=%s path=%s items=%s" % (v.tid, self.dump.paths().get(v.tid), str(list(v.h.items())[:12])[:600]), file=sys.stderr)
                    import traceback
                    print("".join(traceback.format_stack(limit=9)[:-1]), file=sys.stderr)
                if v is self.vmobj and getattr(self, "allow_vmobj_value", True):
                    # Luraph's own code (bootstrap stage decryptors) passing
                    # its VM object around: not script data, kept opaque
                    self.dump.__dict__["uses_vmobj"] = True
                    return Global("LPH_VM")
                g = self.vm_table_value(v)
                if g is not None:
                    return g
                g = self.script_table_value(v)
                if g is not None:
                    return g
                if v.tid is not None and not os.environ.get("DEVIRT_NO_GLOBAL_TABLES"):
                    # Round 45 (SixSense: `crypt`): a table the globals table holds under a
                    # name (an executor library the harness provides): the global itself
                    pth_ = self.dump.paths().get(v.tid)
                    if pth_ and len(pth_) == 3 and isinstance(pth_[-1], str)                             and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", pth_[-1]) and not all(
                                isinstance(k_, int) for k_ in v.h):
                        return Global(pth_[-1])
                raise Unsupported("storing a non-empty VM table into a register")
            # Round 65: an EMPTY table whose dump path names it `_G` / `shared` is the
            # executor's global table (the harness holds it as an empty shadow). Read as a
            # value it must render by that name, not as `{}` -- `rawget(_G, k)` not
            # `rawget({}, k)`. A plain script `{}` has no such path, so it is untouched.
            if ENV_BY_NAME and v.tid is not None and not os.environ.get("DEVIRT_NO_GLOBAL_TABLES"):
                pth_ = self.dump.paths().get(v.tid)
                if pth_ and isinstance(pth_[-1], str) and pth_[-1] in ("_G", "shared"):
                    return Global(pth_[-1])
            return S.NewTable()
        return self.as_expr(v)

    # calls
    def call_builtin(self, fn, args, it, stat):
        name = fn.name
        a = args
        wt = getattr(self, "written_tables", None)
        if wt and any(isinstance(x, LTable) and id(x) in wt for x in a.items):
            raise Unsupported("library call on a table constructor that was already emitted")
        if name in ("table.create",):
            if self.in_prologue:
                return RegFile()
            return LTable()
        if name == "getfenv":
            return EnvTable()
        if name == "setfenv":
            return Multi(a.items[:1])
        if name == "table.pack":
            return SymList(a.items, a.tail, nkey=b"n")
        if name in ("unpack", "table.unpack"):
            return self.unpack(a)
        if name == "table.move":
            return self.tmove(a)
        if name == "select":
            n = a.items[0] if a.items else None
            rest = Multi(a.items[1:], a.tail)
            if n == b"#":
                if rest.tail is None:
                    return len(rest.items)
                return TailCount(rest.tail) if not rest.items else Bin("Add", TailCount(rest.tail), Const(len(rest.items)))
            if isinstance(n, int):
                k = n - 1
                if k <= len(rest.items):
                    return Multi(rest.items[k:], rest.tail)
                return Multi([], rest.tail.drop(k - len(rest.items)) if rest.tail else None)
            raise Unsupported("select with %r" % (n,))
        if name == "coroutine.wrap":
            return GenIterMaker()
        if name == "next" and a.items and isinstance(a.items[0], OpenUps):
            return None
        if name.startswith("buffer.") and a.items and isinstance(a.items[0], Buf) and self.ov_base is not None:
            r = self.buffer_op(name, a.items)
            if r is not NotImplemented:
                return r
        if name in S.CONCRETE:
            vals = a.items
            if a.tail is not None or any(is_sym(x) or isinstance(x, (SymList, Multi)) for x in vals):
                if name.startswith("bit32.") and a.tail is None and all(is_sym(x) or isinstance(x, int) for x in vals):
                    # a handler for the script's own bit32 call (`x = bit32.bxor(y, K)`
                    # compiled into a dedicated opcode): the real call
                    t = self.new_temp()
                    self.emit(CallStmt(t, Global(name), Multi([self.value_of(x) for x in vals])))
                    return Multi([], TempTail(t))
                if JIT_LIBCALLS and isinstance(self.vm, JitModel) and not self.making and "." in name \
                        and all(is_sym(x) or x is None or isinstance(x, (bool, int, float, bytes)) for x in vals):
                    # Round 41: the script's own library call in natively compiled code
                    t = self.new_temp()
                    self.emit(CallStmt(t, Global(name), Multi([self.value_of(x) for x in vals], a.tail)))
                    return Multi([], TempTail(t))
                if _D_TB:
                    print("   builtin %s args=%s" % (name, [fmt_any(x) if not isinstance(x, Buf) else "Buf" for x in vals]), file=sys.stderr)
                raise Unsupported("builtin %s on symbolic values" % name)
            try:
                r = S.CONCRETE[name](*vals)
            except (struct.error, IndexError, ValueError, TypeError, OverflowError) as ex:
                if _D_TB:
                    print("   builtin %s failed at %s, args=%s" % (name, getattr(it, "cur_node_loc", None), [fmt_any(x) if not isinstance(x, Buf) else "Buf"
                                                               for x in vals]), file=sys.stderr)
                raise Unsupported("%s failed: %s" % (name, ex))
            return r
        if name == "string.unpack":
            r = self.string_unpack(a)
            if r is not NotImplemented:
                return r
        if _D_TB:
            print("   builtin %s args=%s" % (name, [fmt_any(x) if not isinstance(x, Buf) else "Buf" for x in a.items]), file=sys.stderr)
        raise Unsupported("builtin " + name)

    def string_unpack(self, a):
        """string.unpack: folded when the format and data are constants
        (S.lua_unpack), else the real call (Luraph's handlers reinterpret
        numbers through string.pack/unpack)."""
        vals = a.items
        if a.tail is None and vals and all(isinstance(x, (bytes, int, float)) and not isinstance(x, bool)
                                           for x in vals):
            try:
                return Multi(list(S.lua_unpack(*vals)))
            except (struct.error, ValueError, TypeError, IndexError, OverflowError, NotImplementedError):
                pass
        if any(isinstance(x, (SymList, LTable, Buf, RegFile)) for x in vals):
            return NotImplemented
        t = self.new_temp()
        self.emit(CallStmt(t, Global("string.unpack"), Multi([self.value_of(x) for x in vals], a.tail)))
        return Multi([], TempTail(t))

    def buffer_op(self, name, args):
        """Byte reads/writes of VM buffers go through the path overlay."""
        b = args[0]
        if name in ("buffer.readu8", "buffer.readi8") and len(args) >= 2 and isinstance(args[1], int):
            v = self.cur_ov().get((id(b), args[1]), None)
            if v is None:
                return NotImplemented
            return v - 256 if name == "buffer.readi8" and v >= 128 else v
        if name in ("buffer.writeu8", "buffer.writei8") and len(args) >= 3 and isinstance(args[1], int) \
                and isinstance(args[2], (int, float)):
            off = args[1]
            self.write_ov((id(b), off), int(args[2]) & 255, b.data[off])
            return Multi([])
        if name.startswith("buffer.write") or name.startswith("buffer.read"):
            # wider accesses: only safe when the overlay has no bytes of this
            # buffer; otherwise composed from the overlay (Round 22, from the
            # root tree's static pipeline work of 2026-11-05: 2153b779's
            # lift stopped at its first block on "wide buffer access after
            # in-place decryption at 55:58")
            if OV_IDS:
                ov_ = self.cur_ov()
                touched = ov_ is not None and ov_.holds(id(b))
            else:
                touched = any(k[0] == id(b) for k in self._ov_keys())
            # Round 34: a wide write into a buffer of the dump (the string pool: Luraph XORs a
            # string's 4-byte words in place before its first use, then the tail bytes one by
            # one) always goes through the overlay. Before, the first words written while the
            # overlay had no byte of that buffer yet were written straight into the dump's
            # copy: no patch reached the runtime, which then decoded the constant from the
            # still encrypted pool ("Grappling Hook" came out as 12 bytes XOR 0xD9 + "ok";
            # samplesecond: 614 such string literals). DEVIRT_WIDE_WRITES=0 = old.
            dump_write = WIDE_WRITES and name.startswith("buffer.write") and id(b) in self.dump.buf_loc
            if touched or dump_write:
                r = self.wide_buffer_op(name, args)
                if r is not NotImplemented:
                    return r
                if touched:
                    raise Unsupported("wide buffer access after in-place decryption")
        return NotImplemented

    _WIDE = {"u16": "<H", "i16": "<h", "u32": "<I", "i32": "<i", "f32": "<f", "f64": "<d"}

    def wide_buffer_op(self, name, args):
        """Fixed-width read/write at a concrete offset of a buffer that has
        overlay (decrypted) bytes: a read composes its value byte by byte
        from the overlay, falling back to the buffer's original bytes; a
        write is split into overlay bytes. Anything else is NotImplemented."""
        import struct
        b = args[0]
        data = getattr(b, "data", None)
        kind = name[len("buffer.read"):] if name.startswith("buffer.read") else name[len("buffer.write"):]
        fmt = self._WIDE.get(kind)
        if fmt is None or data is None or len(args) < 2 or not isinstance(args[1], int)                 or isinstance(args[1], bool):
            return NotImplemented
        off, width = args[1], struct.calcsize(fmt)
        if off < 0 or off + width > len(data):
            return NotImplemented
        if name.startswith("buffer.read"):
            ov = self.cur_ov()
            raw = bytearray()
            for i in range(width):
                v = ov.get((id(b), off + i), None)
                if v is not None and (not isinstance(v, int) or isinstance(v, bool)):
                    return NotImplemented   # a symbolic byte: cannot compose
                raw.append(data[off + i] if v is None else v & 255)
            return struct.unpack(fmt, bytes(raw))[0]
        if len(args) < 3 or not isinstance(args[2], (int, float)) or isinstance(args[2], bool):
            return NotImplemented
        val = args[2]
        if fmt[1] in "fd":
            raw = struct.pack(fmt, float(val))
        else:
            raw = struct.pack(fmt.upper(), int(val) & ((1 << (8 * width)) - 1))
        for i in range(width):
            self.write_ov((id(b), off + i), raw[i], data[off + i])
        return Multi([])

    def _ov_keys(self):
        o = self.cur_ov()
        keys = set()
        while o is not None:
            keys |= set(o.d)
            o = o.parent
        return keys

    def sym_for(self, it, st, a, b, c, scope):
        """`for K=F,y do I+=1; W[K]=r[I] end` (or `W[K]=g[L+S]; S+=1`): a
        multret call's results / the varargs (r, a packed list with a
        symbolic length) copied into registers F, F+1, ...: the known ones
        become assignments, the rest the register top (RegTop; it replaces
        the top local the handler sets, see Stepper.run_once)."""
        body = list(st["body"]["body"])
        # Round 50 (14.7): the copy is wrapped in a check that is always true
        # (`if d[30]~=d[52] then k[x]=n[F+y] end; y+=1`): the statement inside it
        for i_, x_ in enumerate(body):
            while x_.get("type") == "AstStatIf" and not x_.get("elsebody") and len(x_["thenbody"]["body"]) == 1:
                try:
                    cv_ = it.eval(x_["condition"], scope)
                except Unsupported:
                    break
                if is_sym(cv_) or not S.truthy(cv_):
                    break
                x_ = x_["thenbody"]["body"][0]
            body[i_] = x_
        if not isinstance(a, int) or isinstance(a, bool) or c != 1 or len(body) != 2:
            return False

        def is_inc(x):
            return x["type"] == "AstStatCompoundAssign" and x["var"]["type"] == "AstExprLocal" and \
                x["value"]["type"] == "AstExprConstantNumber" and S.fix_int(x["value"]["value"]) == 1 and \
                x.get("op") in ("Add", None)
        if is_inc(body[0]):
            inc, cp, inc_first = body[0], body[1], True
        elif is_inc(body[1]):
            inc, cp, inc_first = body[1], body[0], False
        else:
            return False
        if cp["type"] != "AstStatAssign" or len(cp["vars"]) != 1:
            return False
        cv, tv = vmmap.ungroup(cp["values"][0]), vmmap.ungroup(cp["vars"][0])
        if tv["type"] != "AstExprIndexExpr" or cv["type"] != "AstExprIndexExpr":
            return False
        ti = vmmap.ungroup(tv["index"])
        if ti.get("type") != "AstExprLocal" or ti["local"]["location"] != st["var"]["location"]:
            return False
        ivar = inc["var"]["local"]
        if any(n.get("type") == "AstExprLocal" and n["local"]["location"] == st["var"]["location"]
               for n in iter_nodes(cv)):
            return False
        W = it.eval(tv["expr"], scope)
        r = it.eval(cv["expr"], scope)
        if not isinstance(W, RegFile) or not isinstance(r, SymList) or r.tail is None:
            return False
        i0 = it.getvar(scope, ivar)
        if not isinstance(i0, int) or isinstance(i0, bool):
            return False
        if inc_first:
            it.setvar(scope, ivar, i0 + 1)
        try:
            p = it.eval(cv["index"], scope)
        finally:
            it.setvar(scope, ivar, i0)
        if not isinstance(p, int) or isinstance(p, bool) or p < 1:
            return False
        if p - 1 <= len(r.items):
            items, tail = r.items[p - 1:], r.tail
        else:
            items, tail = [], r.tail.drop(p - 1 - len(r.items))
        for k, v in enumerate(items):
            self.emit(Assign(Reg(_reg_check(a + k)), self.value_of(v) if v is not None else Const(None)))
        top = RegTop(a + len(items), tail)
        top.src_tail = r.tail
        self.new_tops.append(top)
        sc = scope
        while sc is not None:
            for k, v in list(dict.items(sc.vars)):
                if v is b:
                    sc.vars[k] = top
            sc = sc.parent
        it.setvar(scope, ivar, top)
        # Round 50 (14.7): the handler computes the top again (`O = o + r`) instead of reusing
        # the loop limit: the same sum gives the top (see sym_binop)
        if isinstance(b, Bin) and b.op == "Add":
            self.top_sum = (a, fmt_any(b), top)
        return True

    def regs_to_top(self, start, top):
        regs = [FrameArg(n) if self.jvals.get(n) is FRAME else Reg(n) for n in range(start, top.start)]
        return Multi(regs, top.tail if start <= top.start else top.tail.drop(start - top.start))

    def unpack(self, a):
        t = a.items[0] if a.items else None
        i = a.items[1] if len(a.items) > 1 else 1
        j = a.items[2] if len(a.items) > 2 else None
        if isinstance(t, RegFile) and isinstance(j, RegTop) and isinstance(i, int):
            return self.regs_to_top(i, j)
        if isinstance(t, RegFile):
            if not isinstance(i, int) or not isinstance(j, int):
                raise Unsupported("unpack registers with symbolic range")
            return Multi([FrameArg(n) if self.jvals.get(n) is FRAME else Reg(n) for n in range(i, _count_check(j - i, "unpack") + i + 1)])
        if isinstance(t, SymList):
            if i != 1:
                raise Unsupported("unpack packed list from %r" % (i,))
            if j is None or is_sym(j) or (isinstance(j, int) and t.tail is not None and j >= len(t.items)):
                if isinstance(j, int) and t.tail is None:
                    return Multi(pad(t.items, j))
                return Multi(t.items, t.tail)
            return Multi(pad(t.items, j))
        if isinstance(t, LTable):
            if j is None:
                j = t.length()
            ov_ = self.cur_ov() if t.tid is not None else None
            if ov_ is not None and not os.environ.get("DEVIRT_NO_UNPACK_OV"):
                # Round 43 (Luraph 15.2 CLOSURE: `X[f]=G; r=mid(unpack(X,1,X[-1])); X[f]=nil`):
                # a dumped table's slots written on this path are in the path overlay
                return Multi([ov_.get((id(t), n), t.get(n))
                              for n in range(i, _count_check(j - i, "unpack") + i + 1)])
            return Multi([t.get(n) for n in range(i, _count_check(j - i, "unpack") + i + 1)])
        if isinstance(t, Expr):
            # a table in a register (e.g. a table.pack result read a second
            # time): a real unpack call
            tt = self.new_temp()
            self.emit(CallStmt(tt, Global("table.unpack"),
                               Multi([self.value_of(x) if x is not None else Const(None) for x in a.items], a.tail)))
            return Multi([], TempTail(tt))
        raise Unsupported("unpack %r" % (t,))

    def tmove(self, a):
        src, f, e, t, dst = (a.items + [None] * 5)[:5]
        if dst is None:
            dst = src
        if isinstance(src, SymList) and src is dst:
            # shift right in place: move(d, 1, count, T, d)
            if f == 1 and isinstance(t, int):
                src.items = [None] * (_count_check(t, "table.move") - 1) + src.items
                return dst
            raise Unsupported("in-place move of packed list")
        if isinstance(src, RegFile) and isinstance(e, RegTop) and isinstance(f, int) and \
                isinstance(t, int) and isinstance(dst, Expr):
            # SETLIST with a multret tail in registers
            m = self.regs_to_top(f, e)
            self.emit(SetList(dst, t, Multi([self.value_of(x) for x in m.items], m.tail)))
            return dst
        if is_sym(f) or is_sym(t):
            raise Unsupported("table.move with symbolic positions")
        if is_sym(e) and isinstance(src, SymList) and f == 1 and isinstance(dst, Expr) and isinstance(t, int):
            # SETLIST with a multret tail: tbl[t...] = unpack(list)
            self.emit(SetList(dst, t, Multi([self.value_of(x) if x is not None else Const(None) for x in src.items],
                                            src.tail)))
            return dst
        if is_sym(e) and isinstance(src, Expr) and isinstance(dst, Expr):
            # a pack held in a register that is no longer tracked: the real call
            tt = self.new_temp()
            self.emit(CallStmt(tt, Global("table.move"),
                               Multi([self.value_of(x) if x is not None else Const(None) for x in a.items])))
            return dst
        if is_sym(e):
            raise Unsupported("table.move with symbolic end")
        n = e - f + 1
        # Round 22: this element-wise path emits/writes one value per element;
        # a junk handler at cf96f658 149:7090 asked for a huge count and ate
        # 2 GB in one step (DEVIRT_MOVE_LIMIT; a real VM moves registers/
        # varargs, tens to hundreds of elements)
        if isinstance(n, int) and n > MOVE_LIMIT:
            raise Unsupported("allocation limit (table.move of %d)" % n)
        for k in range(n):
            v = self.elem(src, f + k)
            self.put(dst, t + k, v)
        return dst

    def elem(self, src, i):
        if isinstance(src, RegFile):
            return Reg(i)
        if isinstance(src, SymList):
            return self.symlist_get(src, i)
        if isinstance(src, LTable):
            return src.get(i)
        raise Unsupported("move from %r" % (src,))

    def put(self, dst, i, v):
        if isinstance(dst, RegFile):
            self.emit(Assign(Reg(_reg_check(i)), self.value_of(v) if v is not None else Const(None)))
        elif isinstance(dst, Expr):
            self.emit(Assign(Index(dst, Const(i)), self.value_of(v) if v is not None else Const(None)))
        elif isinstance(dst, SymList):
            while len(dst.items) < i and dst.tail is None:
                dst.items.append(None)
            if i <= len(dst.items):
                dst.items[i - 1] = v
            else:
                raise Unsupported("store past a packed list's tail")
        elif isinstance(dst, LTable):
            dst.set(i, v)
        else:
            raise Unsupported("move into %r" % (dst,))

    def call_symbolic(self, fn, args, it, stat):
        if isinstance(fn, GenIterMaker):
            fn.args = args
            # older builds prime it with (vm, f, s, ctl); v15 (K, z, V) with (f, s, ctl)
            first = args.items[0] if args.items else None
            fn.has_vm = first is not None and (first is self.vmobj or isinstance(first, LTable) and
                                               first is getattr(self, "vmobj", None)) \
                or (len(args.items) >= 4 and args.tail is None)
            if self.vm.proto_index() != 0:
                fn.has_vm = True
            return Multi([])
        if isinstance(fn, RuntimeMaker):
            vals = args.items
            pi = self.vm.proto_index()
            return Multi([vals[pi] if pi is not None and len(vals) > pi else None])
        if isinstance(fn, OpaqueFn) and fn.pm_tid is not None:
            # v15.1 CLOSURE: `v[c](nil, nil, upvals)`, v[c] made for the child proto
            proto = self.dump.tables.get(fn.pm_tid)
            cap = self.dump.cap_of_proto(proto) if proto is not None else None
            if cap is None:
                raise Unsupported("closure of an uncaptured proto t%s" % fn.pm_tid)
            prog = getattr(self.dump, "prog", None)
            tag_ = cap.get("__maker")
            pinfo = _PLAIN_MAKERS.get(tag_.decode("latin-1")) if isinstance(tag_, bytes) else None
            if pinfo is not None:
                outer_ = Scope()
                outer_.vars.update({k: cap.get(nm) for k, nm in pinfo["outer"]})
                return it.call_lua(LuaFunc(pinfo["maker"], outer_), args)
            return self.make_closure(args, prog.vm_of(cap) if prog else None, proto=proto)
        if isinstance(fn, OpaqueFn):
            node = self.vm_fn_node(fn)
            if node is not None and node is self.vm.maker:
                return self.make_closure(args)
            if getattr(fn, "env", None) is not None and node is not None:
                kind = _wrapper_kind(node)
                if kind == "pack" and args.tail is not None:
                    # `function(...) local n=select('#',...) ... return n,{...} end`
                    sl = SymList(list(args.items), args.tail)
                    return Multi([sl.count_expr(), sl])
                if kind == "unpack":
                    vals = list(args.items)
                    tops = [x for x in vals if isinstance(x, RegTop)]
                    regf = [x for x in vals if isinstance(x, RegFile)]
                    ints = [x for x in vals if isinstance(x, int) and not isinstance(x, bool)]
                    if tops and regf and len(ints) == 1:
                        return self.regs_to_top(ints[0], tops[0])
            target = getattr(self.vm, "siblings", {}).get(id(node)) if node is not None else None
            if target is not None:
                return self.make_closure(args, target)
            if node is not None:
                return it.call_lua(LuaFunc(node, getattr(fn, "env", None) or Scope()), args)
            if fn.pf_tid is None:
                raise Unsupported("call of unknown VM function lf%d" % fn.lfid)
            got = const_vm_closure(self.dump, fn, args)
            if got is not None:
                self.read_taint = True
                return Multi([got])
            # a VM closure kept in the VM object: an ordinary call (as_expr)
        if isinstance(fn, Multi):
            fn = fn.first()
        if isinstance(fn, (GenIterMaker,)):
            return Multi([])
        if self.walk_only and any(isinstance(x, Missing) for x in walk_expr(fn)):
            # e.g. a closure handler using its not yet decoded proto: the
            # proto is requested already, the rest of the function still counts
            return Multi([Missing(None)])
        if os.environ.get("DEVIRT_CALLEE_DEBUG") and isinstance(fn, LTable):
            print("[callee] table tid=%s path=%s keys=%s args=%s" % (fn.tid, self.dump.paths().get(fn.tid) if fn.tid is not None else None,
                  [(k, type(v).__name__) for k, v in list(fn.h.items())[:8]], [type(x).__name__ for x in args.items]), file=sys.stderr)
        fe = self.as_expr(fn) if not isinstance(fn, (ClosureExpr,)) else fn
        t = self.new_temp()
        self.emit(CallStmt(t, fe, Multi([self.value_of(x) if not isinstance(x, SymList) else x
                                         for x in args.items], args.tail)))
        return Multi([], TempTail(t))

    def vm_fn_node(self, fn):
        return fn.node

    def make_closure(self, args, vm=None, proto=None):
        """A VM closure of the proto in args; vm: the interpreter (VMModel)
        whose maker was called, when it is not this proto's."""
        vals = args.items
        vm = vm or self.vm
        pi, ui = vm.proto_index(), vm.upvals_index()
        if proto is None:
            proto = vals[pi] if pi is not None and len(vals) > pi else None
        ups = vals[ui] if len(vals) > ui else None
        if self.walk_only and not isinstance(proto, LTable) and \
                any(isinstance(x, Missing) for x in walk_expr(proto)):
            # the child proto is requested already; walking on finds the
            # constants the rest of this function needs in the same round
            # (stopping here asked for one closure per round: a long chain)
            return Missing(None)
        if not isinstance(proto, LTable):
            raise Unsupported("closure of non-proto")
        entries = []
        base = 1
        if isinstance(ups, LTable):
            if ups.get(0) is not None and (vm.proto_index() == 0 or os.environ.get("DEVIRT_UP_BASE0")) \
                    and not os.environ.get("DEVIRT_UP_BASE1"):
                # the (K, z, V) maker layout numbers upvalues from 0
                # (GETUPVAL reads z[0] for the first one)
                base = 0
                entries.append(ups.get(0))
            for i in range(1, ups.length() + 1):
                entries.append(ups.get(i))
        if vm.info.get("mid_keys"):
            self.dump.__dict__.setdefault("mid_args", {}).setdefault(id(proto), list(vals))
            if os.environ.get("DEVIRT_MIDKEY_DEBUG"):
                print("[mid-keys] ui=%s vals=%r ups=%r %s" % (ui, vals, ups, {k: v for k, v in ups.h.items()} if isinstance(ups, LTable) else None), file=sys.stderr)
        entries = _snap_boxes(entries)
        c = ClosureExpr(proto, entries)
        c.up_base = base
        if isinstance(ups, LTable) and ups.tid is None:
            # a fresh list the closure op fills after making the closure
            # (v15: `y = #I > 0 and {}; r = maker(F, y); ... for A = 1, #I do
            # y[A-1] = box / W[h] / z[h] end`): read again after the handler
            c.ups_table = ups
            self.__dict__.setdefault("pending_closures", []).append(c)
        c.vm = vm
        for e in entries:
            if isinstance(e, MaybeBox):
                self.captured_regs.add(e.reg)
            if isinstance(e, LTable):
                hv = list(e.h.values())
                if any(isinstance(x, RegFile) for x in hv):
                    for v in hv:
                        if isinstance(v, int):
                            self.captured_regs.add(v)
        self.children.append(c)
        return c


def _snap_boxes(entries):
    """Round 50 (14.7): an upvalue box the handler made as a plain table (`{[1]=K, [2]=k}`,
    kept in the VM's open-upvalue table) is rewritten when the VM closes it (`E[1]=3; E[2]=E;
    E[3]=k[x]`), and the closure made earlier still pointed at that table: the register it
    captured was lost (`nil = {}` in the child). The closure keeps a copy of the box as it
    was when the closure was made. DEVIRT_NO_BOX_SNAP=1: off."""
    if os.environ.get("DEVIRT_NO_BOX_SNAP"):
        return entries
    out = []
    for e in entries:
        if type(e) is LTable and e.tid is None and getattr(e, "meta", None) is None:
            vals = list(e.h.values())
            if any(isinstance(x, RegFile) for x in vals):
                n = LTable()
                n.h = dict(e.h)
                e = n
            elif any(x is e for x in vals) and sum(1 for x in vals if isinstance(x, Reg)) == 1:
                # already closed in the same step (`E[1]=3; E[2]=E; E[3]=k[x]`): it was the
                # box of register x when the closure took it
                n = LTable()
                n.h = {1: next(x.n for x in vals if isinstance(x, Reg)), 2: REGFILE}
                e = n
        out.append(e)
    return out


def lst_nkey(lst):
    return lst.nkey if lst.nkey is not None else b"n"


def pad(items, n):
    _count_check(n, "pad")
    items = list(items[:n])
    while len(items) < n:
        items.append(None)
    return items


class PlainClosure(ClosureExpr):
    """A plain-Lua function (Luraph left it unvirtualized) that uses captured
    locals of the function being lifted through their upvalue boxes: text
    has \x01LPHBOXi\x01 where it reads upvals[i-1]; the lifter fills in the
    local names once the parent's variables are named."""

    def __init__(self, text, boxes):
        ClosureExpr.__init__(self, None, boxes)
        self.text = text

    def __repr__(self):
        return "plainfn(%d)" % len(self.text)


class OpenUps:
    """Luraph's table of open upvalue boxes (register -> box). Reads give a
    MaybeBox (a by-reference capture of that register); storing nil into it
    is the close op: the captured local's scope ends there."""


OPENUPS = OpenUps()
# research: DEVIRT_JV_DEBUG="pc,pc:reg,reg" prints the jump-register values a state carries
_JV_DEBUG = (lambda v: ({int(x) for x in v.split(":")[0].split(",")}, {int(x) for x in v.split(":")[1].split(",")}) if v else None)(os.environ.get("DEVIRT_JV_DEBUG"))
LONG_BUF_FOR = not os.environ.get("DEVIRT_NO_LONG_BUF_FOR")      # Round 51
STALE_UNDO = not os.environ.get("DEVIRT_NO_STALE_UNDO")      # Round 51
# Round 51, opt-in (DEVIRT_EXEC_FREEZE=1): an instruction slot that already ran keeps its words
# when a later range decryptor rewrites it. Not needed once the junk decryptor that showed the
# problem (SixSense fn52) is no longer walked (TYPE_FACTS); with it on, one name came out wrong.
EXEC_FREEZE = bool(os.environ.get("DEVIRT_EXEC_FREEZE"))
_IDX_DEBUG = os.environ.get("DEVIRT_IDX_DEBUG")      # research: "<proto tid>:<pc>"
BOX_CLOSE = not os.environ.get("DEVIRT_NO_BOX_CLOSE")      # Round 50


class MaybeBox:
    def __init__(self, reg):
        self.reg = reg

    def __repr__(self):     # (stable: structure.merge_equivalent compares text)
        return "box(r%s)" % self.reg


class UpList:
    """The upvalue list of the proto being lifted. y[i] is a BoxProxy, or a
    FrameProxy for the upvalues that hold the parent's whole register frame."""

    def __init__(self, frames=()):
        self.boxes = {}
        self.frames = set(frames)

    def get(self, i):
        b = self.boxes.get(i)
        if b is None:
            b = self.boxes[i] = FrameProxy(i) if i in self.frames else BoxProxy(i)
        return b


REGFILE = RegFile()

class HeldTable:
    """jvals marker: a register holding a concrete VM table (see
    ProtoLifter.holdable). Compared by the table's identity."""
    __slots__ = ("t", "const")

    def __init__(self, t, const=False):
        self.t = t
        self.const = const

    def __eq__(self, o):
        if not isinstance(o, HeldTable) or o.const != self.const:
            return False
        return o.t == self.t and type(o.t) is type(self.t) if self.const else o.t is self.t

    def __hash__(self):
        return hash(("held", self.t if self.const else id(self.t)))

    def __repr__(self):
        if self.const:
            return "<held %r>" % (self.t,)
        return "<held %s>" % (getattr(self.t, "tid", None) or getattr(self.t, "lfid", None),)


# `s[k] = s`: a register holding the VM frame itself (jvals marker). Closures
# capture it by value and read the parent's locals as upv[i][reg].
FRAME = "<frame>"


class FrameProxy:
    """Upvalue i holding the parent's register frame: upv[i][r] is the
    parent's register r (Upval((i, r)))."""

    def __init__(self, idx):
        self.idx = idx

    def __repr__(self):
        return "frameproxy(%s)" % (self.idx,)


class BoxProxy:
    """Upvalue i. Luraph keeps shared upvalues in boxes read as box[a][box[b]];
    by-value upvalues are used directly (y[i], y[i][k])."""

    def __init__(self, idx):
        self.idx = idx

    def __repr__(self):
        return "boxproxy(%s)" % (self.idx,)


class BoxPart(Expr):
    """box[k] of upvalue `idx`: either half of a box access, or (if used any
    other way) the by-value upvalue indexed with constant k."""

    def __init__(self, idx, k):
        self.idx, self.k = idx, k


def walk_expr(e):
    stack = [e]
    while stack:
        x = stack.pop()
        if isinstance(x, Expr):
            yield x
            stack += [v for v in x.__dict__.values() if isinstance(v, Expr)]
            if isinstance(x, S.NewTable):
                stack += [y for kv in x.items for y in kv if isinstance(y, Expr)]


# ---- register facts for the constant propagation in Program._walk

def meet(a, b):
    """Facts true on both paths: equal facts stay; a constant and a
    truthiness (or two constants) that agree on truthiness give that truthiness."""
    out = {}
    for r, f in a.items():
        g = b.get(r)
        if g is None:
            continue
        if g == f:
            out[r] = f
            continue
        if r == -777:
            # (Round 34, UPALIAS_KEY: the upvalue copies both paths agree on)
            both = f[1] & g[1]
            if both:
                out[r] = ("alias", both)
            continue
        if r == -778:
            continue        # (CAPS_KEY: the union, below)
        if r == -779:
            both = f[1] & g[1]      # (DEFS_KEY: the comparisons both paths hold)
            if both:
                out[r] = ("defs", both)
            continue
        if r == -780:
            continue        # (UPCH_KEY: the union, below)
        if r == -781:
            both = f[1] & g[1]      # (UPT_KEY: the copies both paths hold)
            if both:
                out[r] = ("upt", both)
            continue
        ta, tb = truth_of(f), truth_of(g)
        if ta is not None and ta == tb:
            out[r] = ("t",) if ta else ("f",)
    ca, cb = a.get(-778), b.get(-778)
    if ca is not None or cb is not None:
        # (Round 34, CAPS_KEY: registers a closure made on either path captures)
        out[-778] = ("caps", (ca[1] if ca else frozenset()) | (cb[1] if cb else frozenset()))
    ua, ub = a.get(-780), b.get(-780)
    if ua is not None or ub is not None:
        # (Round 34f, UPCH_KEY: registers that hold an upvalue's number; the set of the first
        # arrival stays: what is read from it is a candidate checked by a walk, and a set that
        # grew at every merge had each state walked again and again)
        out[-780] = ua if ua is not None else ub
    return out


# Round 34: builtins whose result is never nil/false (a string or a number whatever the
# arguments). Luraph tests such a result (`r1 = typeof(x); r1 = not r1; r1 = not r1; if r1 then
# <real> else <junk>`): undecided, the junk side was lifted as code. samplesecond _runZipline:
# its two holes ("index 'Enabled'", "allocation limit (register 279964408)") and a garbled
# string sat in such a junk block. DEVIRT_TRUTHY_CALLS=0 = old.
TRUTHY_CALLS = os.environ.get("DEVIRT_TRUTHY_CALLS", "1") not in ("0", "")
TRUTHY_RESULT = frozenset((
    "typeof", "type", "tostring", "os.clock", "os.time", "os.date", "tick", "time",
    "string.format", "string.rep", "string.sub", "string.lower", "string.upper", "string.len",
    "string.reverse", "string.char", "string.split", "table.concat", "table.create", "table.clone",
    "table.pack", "buffer.create",
    "math.floor", "math.ceil", "math.abs", "math.max", "math.min", "math.sqrt", "math.random",
    "math.clamp", "math.round", "math.sign", "math.sin", "math.cos", "math.pow", "math.exp",
    "math.log",
    "Vector3.new", "Vector2.new", "CFrame.new", "CFrame.Angles", "CFrame.lookAt", "CFrame.fromEulerAnglesXYZ",
    "Color3.new", "Color3.fromRGB", "Color3.fromHSV", "UDim2.new", "UDim2.fromScale", "UDim2.fromOffset",
    "UDim.new", "Instance.new", "TweenInfo.new", "Ray.new", "Region3.new", "Rect.new",
    "NumberRange.new", "NumberSequence.new", "ColorSequence.new", "RaycastParams.new", "OverlapParams.new"))
# library functions that always exist (the value is truthy) and never run script code, so a call
# of one cannot store into an upvalue (UPVAL_ALIAS keeps its pairs across such a call)
_LIB_PREFIX = ("math.", "string.", "table.", "os.", "bit32.", "buffer.", "utf8.", "Vector3.", "Vector2.",
               "CFrame.", "Color3.", "UDim2.", "UDim.", "TweenInfo.", "Ray.", "Region3.", "Rect.",
               "NumberRange.", "NumberSequence.", "ColorSequence.", "RaycastParams.", "OverlapParams.")
_RUNS_CALLBACK = frozenset(("table.sort", "table.foreach", "table.foreachi", "string.gsub"))
_BASE_PURE = frozenset(("typeof", "type", "tostring", "tonumber", "tick", "time", "select", "rawget", "rawset",
                        "rawequal", "rawlen", "unpack", "next", "Instance.new", "assert"))


def _pure_builtin(name):
    return (name in _BASE_PURE or name.startswith(_LIB_PREFIX)) and name not in _RUNS_CALLBACK


TABLE_FACTS = not os.environ.get("DEVIRT_NO_TABLE_FACTS")      # Round 41
KT_KEY = -791       # facts: ("kt",) while some register holds a known table (KTab)
KM_KEY = -792       # facts: ("km", temp, (values...)): the results of the last folded multi-result call


class _KtUnknown:
    def __repr__(self):
        return "<unknown>"


_KT_UNK = _KtUnknown()


class KTab:
    # Round 41, fact payload: a table made in this function (`r = {}`) whose slots written
    # with constant keys are known. tid: the register it was made in; items: frozenset of
    # (key, value), value _KT_UNK for a slot written with a value the facts do not know.

    def __init__(self, tid, items):
        self.tid, self.items = tid, items
        self._d = None

    def __eq__(self, o):
        return isinstance(o, KTab) and o.tid == self.tid and o.items == self.items

    def __ne__(self, o):
        return not self.__eq__(o)

    def __hash__(self):
        return hash((self.tid, self.items))

    def d(self):
        if self._d is None:
            self._d = dict(self.items)
        return self._d

    def __repr__(self):
        return "ktab(r%s, %d slots)" % (self.tid, len(self.items))


def _sf_norm(form):
    def f(*a):
        if len(a) != 1 or not isinstance(a[0], bytes):
            return None
        import unicodedata
        try:
            return [unicodedata.normalize(form, a[0].decode("utf-8")).encode("utf-8")]
        except (UnicodeError, ValueError):
            return None
    return f


def _sf_byte(*a):
    if not a or not isinstance(a[0], bytes) or len(a) > 3 or any(type(x) is not int for x in a[1:]):
        return None
    s_, n = a[0], len(a[0])
    i = a[1] if len(a) > 1 else 1
    j = a[2] if len(a) > 2 else i
    if i < 0:
        i = n + i + 1
    if j < 0:
        j = n + j + 1
    i, j = max(i, 1), min(j, n)
    if j - i + 1 > 4096:
        return None
    return [s_[k - 1] for k in range(i, j + 1)]


_STR_FOLD = {"utf8.nfdnormalize": _sf_norm("NFD"), "utf8.nfcnormalize": _sf_norm("NFC"), "string.byte": _sf_byte}


NUM_FOLD = not os.environ.get("DEVIRT_NO_NUM_FOLD")      # Round 50
_PACK_SIZES = {"b": 1, "B": 1, "h": 2, "H": 2, "i": 4, "I": 4, "l": 8, "L": 8, "j": 4, "J": 4, "T": 4,
               "f": 4, "d": 8, "n": 8, "x": 1}


def _pack_items(fmt):
    """a string.pack format of fixed-size items -> [(option, size, little endian)], None when it
    has anything else (strings, alignment)"""
    out, little, i = [], True, 0
    while i < len(fmt):
        c = chr(fmt[i])
        i += 1
        if c == " ":
            continue
        if c in "<=":
            little = True
            continue
        if c == ">":
            little = False
            continue
        if c == "c":
            j = i
            while j < len(fmt) and 48 <= fmt[j] <= 57:
                j += 1
            if j == i or j - i > 6:
                return None
            out.append(("c", int(fmt[i:j]), little))
            i = j
            continue
        size = _PACK_SIZES.get(c)
        if size is None:
            return None
        if c in "iI":
            j = i
            while j < len(fmt) and 48 <= fmt[j] <= 57:
                j += 1
            if j > i:
                size = int(fmt[i:j])
                i = j
                if not 1 <= size <= 16:
                    return None
        elif i < len(fmt) and 48 <= fmt[i] <= 57:
            return None
        out.append((c, size, little))
    return out


def _nf_packsize(*a):
    if len(a) != 1 or not isinstance(a[0], bytes):
        return None
    items = _pack_items(a[0])
    return None if items is None else [sum(size for _, size, _ in items)]


def _nf_unpack(*a):
    if not 2 <= len(a) <= 3 or not isinstance(a[0], bytes) or not isinstance(a[1], bytes):
        return None
    items = _pack_items(a[0])
    pos = a[2] if len(a) == 3 else 1
    if items is None or type(pos) is not int or pos < 1:
        return None
    import struct
    pos -= 1
    out = []
    for c, size, little in items:
        raw = a[1][pos:pos + size]
        if len(raw) != size:
            return None
        pos += size
        if c == "x":
            continue
        if c == "c":
            out.append(raw)
            continue
        if c in "fdn":
            out.append(struct.unpack(("<" if little else ">") + ("f" if c == "f" else "d"), raw)[0])
        else:
            v = int.from_bytes(raw, "little" if little else "big", signed=c in "bhilj")
            if size > 8 or abs(v) > 2 ** 53:
                return None
            out.append(v)
    return out + [pos + 1]


def _nf_modf(*a):
    if len(a) != 1 or not _fact_num(a[0]) or a[0] != a[0] or a[0] in (float("inf"), float("-inf")):
        return None
    import math
    fr, whole = math.modf(a[0])
    return [whole, fr]


def _nf_len(*a):
    return [len(a[0])] if len(a) == 1 and isinstance(a[0], bytes) else None


_NUM_FOLD = {"string.packsize": _nf_packsize, "string.unpack": _nf_unpack, "math.modf": _nf_modf,
             "string.len": _nf_len, "string.byte": _sf_byte}


def _num_fold(name, vals):
    """the results of library function `name` on constants, None when not folded"""
    f = _NUM_FOLD.get(name)
    if f is not None:
        rs = f(*vals)
    elif name in _FACT_PURE and all(_fact_num(v) for v in vals):
        r = S.CONCRETE[name](*vals)
        if isinstance(r, Multi):
            r = r.first() if r.items else None
        rs = [r] if _fact_num(r) else None
    else:
        return None
    if rs is None:
        return None
    return [int(r) if isinstance(r, float) and r == int(r) and abs(r) < 2 ** 53 else r for r in rs]
_STR_GLOBALS = {}


def _str_global(name):
    g = _STR_GLOBALS.get(name)
    if g is None:
        g = _STR_GLOBALS[name] = Global(name)
    return g


def _ktab_of(facts, e):
    if isinstance(e, Reg):
        f = facts.get(e.n)
        if f is not None and f[0] == "t" and len(f) > 1 and isinstance(f[1], KTab):
            return f[1]
    return None


def _ktab_all(facts, tid, new):
    """Every register holding the known table `tid` gets the fact `new`."""
    for r, f in list(facts.items()):
        if type(r) is int and f[0] == "t" and len(f) > 1 and isinstance(f[1], KTab) and f[1].tid == tid:
            facts[r] = new


def _kt_const(v):
    return v is not None and v[0] == "c" and (isinstance(v[1], (int, float, bytes, bool)))


KD_KEY = -793       # facts: ("kd", frozenset(registers / call temps whose constant derives from a known table))


def _kd_update(st, facts):
    """TABLE_FACTS, after a statement's own facts: KD_KEY."""
    kd = facts.get(KD_KEY)
    cur = kd[1] if kd is not None and kd[0] == "kd" else frozenset()
    new = cur
    if isinstance(st, Assign) and isinstance(st.target, Reg):
        v, n = st.value, st.target.n
        f = facts.get(n)
        hit = False
        if f is not None and f[0] == "c":
            if isinstance(v, Index) and isinstance(v.obj, Reg) and _ktab_of(facts, v.obj) is not None:
                hit = True
            elif cur and isinstance(v, Expr):
                for x in walk_expr(v):
                    if (isinstance(x, Reg) and x.n in cur) or (isinstance(x, TempVal) and ("T", x.t, x.i) in cur):
                        hit = True
                        break
        if hit:
            new = cur | {n}
        elif n in cur:
            new = cur - {n}
    elif isinstance(st, CallStmt) and cur:
        for a_ in st.args.items:
            if isinstance(a_, Expr) and any((isinstance(x, Reg) and x.n in cur)
                                            or (isinstance(x, TempVal) and ("T", x.t, x.i) in cur)
                                            for x in walk_expr(a_)):
                new = cur | {("T", st.t, 1)}
                break
    if new is not cur:
        if new:
            facts[KD_KEY] = ("kd", frozenset(new))
        else:
            facts.pop(KD_KEY, None)


def _apply_stmt_facts_kd(st, facts, lf):
    _apply_stmt_facts_0(st, facts, lf)
    if TABLE_FACTS and KT_KEY in facts and isinstance(st, (Assign, CallStmt)):
        try:
            _kd_update(st, facts)
        except Exception:       # noqa: BLE001 (a hint must never stop the walk)
            facts.pop(KD_KEY, None)


def _ktab_pre(st, facts, lf):
    """TABLE_FACTS, before a statement's own facts: stores into a known table, and tables
    that stop being known because they escape."""
    esc = set()

    def scan(e):
        if not isinstance(e, Expr):
            return
        for x in walk_expr(e):
            if isinstance(x, Reg):
                if _ktab_of(facts, x) is not None:
                    esc.add(x.n)
            elif isinstance(x, ClosureExpr):
                for u in getattr(x, "upvals", None) or ():
                    if isinstance(u, MaybeBox) and _ktab_of(facts, Reg(u.reg)) is not None:
                        esc.add(u.reg)
                    elif isinstance(u, Expr):
                        scan(u)

    upd = None
    if isinstance(st, Assign):
        tgt, val = st.target, st.value
        if isinstance(tgt, Reg):
            if isinstance(val, Reg) or (isinstance(val, Index) and isinstance(val.obj, Reg)
                                        and isinstance(val.key, Const)):
                pass        # a copy (alias) / a read
            else:
                scan(val)
        elif isinstance(tgt, Index) and isinstance(tgt.obj, Reg):
            kt = _ktab_of(facts, tgt.obj)
            scan(val)
            scan(tgt.key)
            if kt is not None and tgt.obj.n not in esc:
                k = tgt.key.v if isinstance(tgt.key, Const) else None
                if type(k) is int or isinstance(k, bytes):
                    v = eval_fact(val, facts)
                    d = dict(kt.items)
                    if v is not None and v[0] == "c" and v[1] is None:
                        d.pop(k, None)
                    else:
                        d[k] = v[1] if _kt_const(v) else _KT_UNK
                    upd = (kt.tid, ("t", KTab(kt.tid, frozenset(d.items()))))
                else:
                    upd = (kt.tid, ("t",))
        else:
            scan(tgt)
            scan(val)
    elif isinstance(st, CallStmt):
        scan(st.fn)
        for x in st.args.items:
            scan(x)
    elif isinstance(st, SetList):
        kt = _ktab_of(facts, st.tbl)
        if kt is None:
            scan(st.tbl)
        for x in st.values.items:
            scan(x)
        if kt is not None and st.tbl.n not in esc and type(st.start) is int:
            d = dict(kt.items)
            pos, ok = st.start, True
            for x in st.values.items:
                v = eval_fact(x, facts)
                d[pos] = v[1] if _kt_const(v) else _KT_UNK
                pos += 1
            tail = st.values.tail
            if tail is not None:
                km = facts.get(KM_KEY)
                if isinstance(tail, TempTail) and km is not None and km[0] == "km" and km[1] == tail.t:
                    for v in km[2][tail.start - 1:]:
                        d[pos] = v
                        pos += 1
                else:
                    ok = False
            upd = (kt.tid, ("t", KTab(kt.tid, frozenset(d.items()))) if ok else ("t",))
        if os.environ.get("DEVIRT_SINGLE_DEBUG"):
            km_ = facts.get(KM_KEY)
            print("[setlist] tbl r%s kt %s esc %s start %r tail %s km %s" % (
                getattr(st.tbl, "n", "?"), kt is not None, sorted(esc), st.start,
                getattr(st.values.tail, "t", None), (km_[1], len(km_[2])) if km_ else None), file=sys.stderr)
    if upd is not None:
        _ktab_all(facts, upd[0], upd[1])
    for n in esc:
        kt = _ktab_of(facts, Reg(n))
        if kt is not None:
            _ktab_all(facts, kt.tid, ("t",))


_STR_LIBS = {n.split(".")[0] for n in _STR_FOLD}       # utf8, string


def fact_of(value):
    """Fact for a register assigned `value` (an IR expression)."""
    if isinstance(value, Const):
        v = value.v
        if isinstance(v, (int, float, bytes, bool)) or v is None:
            return ("c", v)
    if isinstance(value, ClosureExpr):
        return ("t", value)     # (frame_call evaluates calls of it)
    if TABLE_SWITCH and isinstance(value, VMTableRef):
        return ("t", value)     # (Round 55: reads of it by a known key are facts)
    if TABLE_FACTS and isinstance(value, Global) and value.name in _STR_FOLD:
        return ("t", _str_global(value.name))       # (Round 41: folded on constants)
    if TABLE_FACTS and type(value) is Global and value.name in _STR_LIBS:
        return ("t", value)     # (Round 48: the library itself; its functions fold, see apply_stmt_facts)
    if TABLE_FACTS and isinstance(value, Index) and isinstance(value.obj, Global) and isinstance(value.key, Const)             and isinstance(value.key.v, bytes) and value.obj.name + "." + value.key.v.decode("latin-1") in _STR_FOLD:
        return ("t", _str_global(value.obj.name + "." + value.key.v.decode("latin-1")))     # (`utf8["nfdnormalize"]`)
    if TRUTHY_CALLS and isinstance(value, Global) and (value.name in TRUTHY_RESULT or _pure_builtin(value.name)):
        return ("t", value)     # (Round 34: a library function; apply_stmt_facts knows what calls of it give)
    if isinstance(value, (S.NewTable, Vec, Opaque)):
        return ("t",)
    return None


FACT_ARITH = not os.environ.get("DEVIRT_NO_FACT_ARITH")
KEYREG_KEEP = bool(os.environ.get("DEVIRT_KEYREG_KEEP"))   # (tried, off: states multiplied, out of memory)
SHADOW_MEET = os.environ.get("DEVIRT_SHADOW_MEET", "first") not in ("0", "")   # Round 29 default: first arrival wins
SHADOW_MEET_FIRST = os.environ.get("DEVIRT_SHADOW_MEET", "first") == "first"   # "restart": differing keys dropped, walk repeated
SHADOW_FILL = os.environ.get("DEVIRT_SHADOW_FILL", "0") not in ("0", "")   # Round 33 (opt-in, no effect on samplesecond): a key known on one arriving path fills the others
SHADOW_MEET_RESTARTS = int(os.environ.get("DEVIRT_SHADOW_MEET_RESTARTS", "8"))


SHADOW_FACTS = os.environ.get("DEVIRT_SHADOW_FACTS", "first") not in ("0", "")   # Round 29 default (needs LIVE_PCS)
SHADOW_FACTS_FIRST = os.environ.get("DEVIRT_SHADOW_FACTS", "first") == "first"   # "meet": merged facts + re-steps
PC_FACTS = bool(os.environ.get("DEVIRT_PC_FACTS"))   # opt-in (Round 29: request walks of samplesecond > 10 min)
FACT_RESTEP = not os.environ.get("DEVIRT_NO_FACT_RESTEP")
RETADDR_KEEP = os.environ.get("DEVIRT_RETADDR_KEEP", "0") not in ("0", "")   # opt-in: broke the full samplesecond lift (1233 fn / 587 unlifted)
LIVE_PCS = os.environ.get("DEVIRT_LIVE_PCS", "1") not in ("0", "")   # Round 29 default: no second decryption of dumped-live slots


_SF_MAX = int(os.environ["DEVIRT_SHADOW_FACTS_MAX"]) if os.environ.get("DEVIRT_SHADOW_FACTS_MAX") else None
_SF_COUNT = 0


# Round 34: in the first (facts keys off) walk a decryptor key copied from a register the walk
# does not track is read from the walk's facts instead of promoting that register and walking
# the function again from the start (one restart per key-mixing site: 31 of 35 walks of
# samplesecond's main function). "last": only where the visiting-order guess has no number
# (exactly the cases that restarted); "first": before that guess too; "0": old.
KEYREG_FACTS = os.environ.get("DEVIRT_KEYREG_FACTS", "0")
KEYREG_DEFER = os.environ.get("DEVIRT_KEYREG_DEFER", "1") not in ("0", "")


def _shadow_fact(lf, v, force=False):
    """Round 29: the value of a decryptor key written from a register or an
    expression this step does not know (the chunk VM's key mixing reads data
    registers that earlier instructions loaded with constants: `r7 = r5 + r6;
    z = r7`): evaluated under the walk's facts for this state (constant
    propagation along the feasible edges, lf.cur_facts) plus this step's own
    statements so far. The registers whose incoming facts were used are
    recorded (lf.fact_deps): the node is stepped again when they change
    (DEVIRT_NO_SHADOW_FACTS=1 = old)."""
    cf = getattr(lf, "cur_facts", None)
    if not SHADOW_FACTS or cf is None or (getattr(lf, "sf_off", False) and not force):
        if SHADOW_FACTS and cf is None and not getattr(lf, "sf_off", False):
            lf.fact_wanted = True       # (Round 33: a step made without the walk's facts, see _skip_empty)
        return None
    f = dict(cf)
    used = set(expr_regs(v)) if is_sym(v) else set()
    if SINGLE_DEF:
        # Round 48 (AquaKL: key material loaded once into captured registers, `r165 =
        # bytes[20]`, mixed into the key thousands of instructions later): the fact of a
        # captured register is dropped at the first call. A register this function assigns at
        # ONE instruction, always with the same number, still holds that number.
        dp_, dvs_ = lf.__dict__.get("def_pcs") or {}, lf.__dict__.get("def_vals") or {}
        need_ = set(used)
        for st_ in getattr(lf, "out", None) or []:
            if isinstance(st_, (Assign, CallStmt)):
                for x in _stmt_exprs(st_):
                    need_ |= set(expr_regs(x))
        for x in need_:
            n_ = x.n if isinstance(x, Reg) else x
            if isinstance(n_, int) and n_ < SHADOW_BASE and (f.get(n_) is None or f[n_][0] != "c")                     and len(dp_.get(n_, ())) == 1 and len(dvs_.get(n_, ())) == 1:
                f[n_] = ("c", next(iter(dvs_[n_])))
            elif os.environ.get("DEVIRT_SINGLE_DEBUG") and isinstance(n_, int) and n_ < SHADOW_BASE                     and (f.get(n_) is None or f[n_][0] != "c"):
                print("[single] pc %s r%s: def pcs %s vals %s fact %r" % (getattr(lf, "cur_step_pc", None), n_,
                      sorted(dp_.get(n_, ()), key=str), sorted(dvs_.get(n_, ())), f.get(n_)), file=sys.stderr)
    for st_ in getattr(lf, "out", None) or []:
        if isinstance(st_, CallStmt) and any(isinstance(x, FrameArg) for x in st_.args.items):
            f = {}
            used = set()
            continue
        if isinstance(st_, (Assign, CallStmt)):
            for x in _stmt_exprs(st_):
                used |= set(expr_regs(x))
            apply_stmt_facts(st_, f, lf)
    r = eval_fact(v, f)
    if r is None or r[0] != "c" or not isinstance(r[1], int) or isinstance(r[1], bool):
        if _D_SHADOW == "2":
            print("   no fact (pc %s) for %s: facts %s; incoming facts of the registers this step read: %s" % (
                getattr(lf, "cur_step_pc", None),
                fmt_any(v), {x.n: f.get(x.n) for x in (expr_regs(v) if is_sym(v) else [])},
                {(x.n if isinstance(x, Reg) else x): cf.get(x.n if isinstance(x, Reg) else x) for x in used}), file=sys.stderr)
        return None
    if _SF_MAX is not None:
        # research: apply only the first N fact keys (bisection of a lost lift)
        global _SF_COUNT
        _SF_COUNT += 1
        if _SF_COUNT > _SF_MAX:
            return None
        if _SF_COUNT == _SF_MAX:
            print("[sf-last] #%d %s = %r" % (_SF_COUNT, fmt_any(v), r[1]), file=sys.stderr)
    deps = lf.__dict__.setdefault("fact_deps", {})
    for x in used:
        n = x.n if isinstance(x, Reg) else x
        if n in cf:
            deps[n] = cf[n]
        else:
            deps.setdefault(n, None)
    return r[1]


def _pc_from_facts(root, n, f, fin):
    """Round 29: a computed next pc/mode whose registers the walk's facts
    know on this edge (`pc = r53 + 1`, r53 loaded with a constant by an
    earlier instruction, the chunk VM's call/return pairs): the leaf's
    outcome becomes that state. The incoming facts it relied on are recorded
    on the instruction's node (fact_deps): when a merge changes them the
    instruction is stepped again (DEVIRT_NO_PC_FACTS=1 = old)."""
    ns = n.outcome.state
    vals = []
    for x in (ns.pc, ns.mode):
        if isinstance(x, int) or not is_sym(x):
            vals.append(x)
            continue
        r = eval_fact(x, f)
        if r is None or r[0] != "c" or not isinstance(r[1], int) or isinstance(r[1], bool):
            return
        vals.append(r[1])
    used = set()
    for x in (ns.pc, ns.mode):
        if is_sym(x):
            used |= {r.n for r in expr_regs(x)}
    stack = [root]
    while stack:
        m = stack.pop()
        if m is None:
            continue
        for st_ in m.stmts:
            for x in _stmt_exprs(st_):
                used |= {r.n for r in expr_regs(x)}
            if isinstance(st_, Assign) and isinstance(st_.target, Reg):
                used.add(st_.target.n)
        if m.cond is not None:
            used |= {r.n for r in expr_regs(m.cond)}
        stack += [m.then, m.els]
    deps = root.__dict__.setdefault("fact_deps", {})
    for r in used:
        deps[r] = fin.get(r)
    if _D_DEBUG:
        print("[pc-facts] %s / %s -> %r / %r" % (fmt_any(ns.pc), fmt_any(ns.mode), vals[0], vals[1]), file=sys.stderr)
    n.outcome = Next(State(vals[1], vals[0], ns.kstack, ns.jregs, ns.ov, ns.packs, ns.locs, ns.tops, ns.nloop, ns.shadow))


def _shadow_meet(lf, ns, link, core_map):
    """Round 29: the decryptor keys (shadow locals) are now often known
    numbers (walk facts), and each distinct key tuple made its own state: the
    same code was walked once per path's key (samplefirst pid 69: 45,170
    states, every string ~25 times, out of memory with the key registers
    kept). Constant propagation semantics instead: where states that differ
    only in key values meet (same mode, pc and everything else), the keys
    that differ become unknown there (the pseudo-register, as before Round
    29). Merge points are recorded per (mode, pc) in lf.shadow_meet and the
    walk is repeated with them applied (DEVIRT_NO_SHADOW_MEET=1 = off)."""
    sm = lf.__dict__.setdefault("shadow_meet", {})
    sh = ns.shadow
    drop = sm.get((ns.mode, ns.pc))
    if drop:
        sh = tuple((d, v) for d, v in sh if d not in drop)
    fill = lf.__dict__.setdefault("shadow_fill", {})
    if SHADOW_FILL and fill.get((ns.mode, ns.pc)):
        # Round 33: keys another arrival at this pc knew (see below)
        have = dict(sh)
        add = [(d, v) for d, v in fill[(ns.mode, ns.pc)].items() if d not in have]
        if add:
            sh = tuple(sorted(list(sh) + add))
    core = State(ns.mode, ns.pc, ns.kstack, ns.jregs, ns.ov, ns.packs, ns.locs, ns.tops, ns.nloop, ()).key(link)
    prev = core_map.get(core)
    if prev is None:
        core_map[core] = sh
    elif prev != sh and SHADOW_MEET_FIRST:
        # DEVIRT_SHADOW_MEET=first: the first arrival's keys win (no restart)
        if SHADOW_FILL:
            # Round 33: ... but a key the first arrival did not know and this one does is the
            # same key on both paths (Luraph keeps the keys equal where paths join): it is
            # recorded for this pc and the walk repeated, so the decryptors behind the join
            # run with a number instead of the pseudo-register (DEVIRT_SHADOW_FILL=0 = off)
            a_ = dict(prev)
            extra = {d: v for d, v in sh if d not in a_}
            known = fill.setdefault((ns.mode, ns.pc), {})
            new = {d: v for d, v in extra.items() if d not in known}
            if new:
                known.update(new)
                lf.shadow_meet_new = True
                if _D_SHADOW:
                    print("[shadow-fill] %s:%s %s" % (ns.mode, ns.pc, sorted(new.items())), file=sys.stderr)
        sh = prev
    elif prev != sh:
        a, b = dict(prev), dict(sh)
        diff = {d for d in set(a) | set(b) if a.get(d) != b.get(d)}
        sm.setdefault((ns.mode, ns.pc), set()).update(diff)
        lf.shadow_meet_new = True
        if _D_SHADOW:
            print("[shadow-meet] %s:%s drops %s" % (ns.mode, ns.pc, sorted(diff)), file=sys.stderr)
        sh = tuple((d, v) for d, v in sh if d not in diff)
        core_map[core] = sh
    if sh != ns.shadow:
        ns = State(ns.mode, ns.pc, ns.kstack, ns.jregs, ns.ov, ns.packs, ns.locs, ns.tops, ns.nloop, sh)
    return ns


def _ov_has_pc(ov, pc):
    o = ov
    while o is not None:
        for k_ in o.d:
            if k_[1] == pc:
                return True
        o = o.parent
    return False


def _node_writes_pc(st, pc):
    """Did the step just made write the instruction slot it ran (a
    self-decrypting instruction: rewrite, `h -= 1`)?"""
    ov = getattr(st, "last_step_ov", None)
    return ov is not None and pc in ov


def _stmt_exprs(st):
    if isinstance(st, Assign):
        return [st.value]
    if isinstance(st, CallStmt):
        return list(st.args.items)
    return []


KWRITE_FRESH = os.environ.get("DEVIRT_KWRITE_FRESH", "0") not in ("0", "")   # the same for decryptor-key source registers (opt-in)
JWRITE_FRESH = os.environ.get("DEVIRT_JWRITE_FRESH", "1") not in ("0", "")   # 0 = a read earlier in the step still consumes
RETADDR_NARROW = os.environ.get("DEVIRT_RETADDR_NARROW", "0") not in ("0", "")   # opt-in: the samplesecond dump lift did not finish in 20 min (base 174 s)


def _jread(lf, next_pc):
    """Round 33: the registers whose known value a read consumed in this step. A return-address
    register (lf.pc_regs: `R[a] = pc; ...; pc = R[a] + 1`) is consumed only by the jump that uses
    it (the next pc is its value + 1); an ordinary read in between (a copy, a compare) leaves it
    known, so the return is not a symbolic next pc. Opt-in (DEVIRT_RETADDR_NARROW=1): kept values multiply states."""
    jr = lf.jread
    pcr = getattr(lf, "pc_regs", None)
    if not (RETADDR_NARROW and pcr and jr and lf.stack_base is None and isinstance(next_pc, int)):
        return jr
    keep = {k for k in jr if k in pcr and isinstance(lf.jvals.get(k), int) and next_pc != lf.jvals[k] + 1}
    return (jr - keep) if keep else jr


def _keep_regs(lf):
    """Round 29: decryptor-key source registers (ProtoLifter.key_regs) keep
    their known value in the next state after a read: the chunk VM reads them
    several times while mixing its keys (`r4 = z; r5 = h; r4 = r5 - r4`), and
    the jump-register rule (a read consumes the value) left every later
    mixing step symbolic (DEVIRT_NO_KEYREG_KEEP=1 = old)."""
    if RETADDR_KEEP and lf.stack_base is None and getattr(lf, "pc_regs", None) and getattr(lf, "mixed_keys", False):
        # Round 29c: registers whose value became a computed next pc (the
        # chunk VM's `R[a] = pc; ...; pc = R[a] + 1` call/return pairs) keep
        # their value after a read: the subroutine may read the return
        # address before it returns (opt-in via DEVIRT_RETADDR_KEEP=1)
        return lf.pc_regs | (lf.key_regs if KEYREG_KEEP else set())
    if os.environ.get("DEVIRT_JREG_KEEP_ALL"):
        # research: no register value is consumed by a read
        return lf.jump_regs | lf.key_regs
    return lf.key_regs if KEYREG_KEEP else ()
_FACT_ARITH_OPS = ("Add", "Sub", "Mul", "Div", "FloorDiv", "Mod", "Pow")
_FACT_EXACT = 2 ** 53
_FACT_PURE = frozenset(k for k in S.CONCRETE if k.startswith("bit32.") or k in (
    "math.floor", "math.ceil", "math.abs", "math.max", "math.min"))


def _fact_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


PRESTEP_FACTS = os.environ.get("DEVIRT_PRESTEP_FACTS", "1") not in ("0", "")
NAN_GUARD = os.environ.get("DEVIRT_NAN_GUARD", "1") not in ("0", "")


NONNAN = os.environ.get("DEVIRT_NONNAN", "1") not in ("0", "")
_NOT_NAN = "not-NaN"        # (payload of a ("t", ...) fact: a value an ordered comparison held for)


def _is_u32_mod(e):
    return isinstance(e, Bin) and e.op == "Mod" and isinstance(e.b, Const) and e.b.v == 4294967296


# Round 34f: Luraph mixes its key accumulator with a number the script computes at run time
# (`os.clock()`, a distance) through an identity that cancels it:
#     x = u32(r8); r7 = mul32(K, x); r8 = mul32(K, bnot(x)); r6 = r6 + r7 + r8; r4 = u32(r6)
# K*x + K*~x is -K (mod 2^32) whatever x is, so r4 is a constant, but the walk's facts had no
# value for x and lost the accumulator there (samplesecond tbl69.run: "symbolic value stored
# into the instruction arrays"; fn12: "allocation limit"). The u32 normalisation of an unknown
# value now gives the fact ("m", source, (v1, v2, v3)): the value for three sample inputs of
# that one unknown. Arithmetic and bit32 calls work on the three in step; a result that is the
# same for all three is a constant. DEVIRT_MBA_SAMPLES=0 = old.
MBA_SAMPLES = os.environ.get("DEVIRT_MBA_SAMPLES", "1") not in ("0", "")
_MBA_X = (0x1234ABCD, 0xFEDCBA98, 0x8001F003)


def _u32_norm_of(e):
    """X of `(X % 2^32) - ((X % 2^32) % 1)` (Luraph's u32 normalisation), else None."""
    if isinstance(e, Bin) and e.op == "Sub" and _is_u32_mod(e.a) and isinstance(e.b, Bin) and e.b.op == "Mod" \
            and isinstance(e.b.b, Const) and e.b.b.v == 1 and _is_u32_mod(e.b.a) \
            and fmt_expr(e.a.a) == fmt_expr(e.b.a.a):
        return e.a.a
    return None


def _m_src(fs):
    """The one sample source among the facts; None when there is none, or two different ones."""
    src = None
    for f in fs:
        if f is not None and f[0] == "m":
            if src is None:
                src = f[1]
            elif src != f[1]:
                return None
    return src


def _m_vals(f, src):
    if f is None:
        return None
    if f[0] == "c" and _fact_num(f[1]):
        return (f[1],) * 3
    if f[0] == "m" and f[1] == src:
        return f[2]
    return None


def _m_pack(src, vals):
    if any(v is None or not _fact_num(v) for v in vals):
        return None
    if vals[0] == vals[1] == vals[2]:
        return ("c", vals[0])
    return ("m", src, tuple(vals))


def _arith_c(op, x, y):
    """One arithmetic step of the facts on two numbers (None: not computable)."""
    try:
        r = S.arith(op, float(x) if isinstance(y, float) else x, float(y) if isinstance(x, float) else y)
    except (Unsupported, OverflowError, ValueError, ZeroDivisionError):
        return None
    if isinstance(r, int) and abs(r) > _FACT_EXACT:
        # past 2^53 a Luau double rounds: redo it in doubles
        try:
            r = S.fix_int(float(S.arith(op, float(x), float(y))))
        except (Unsupported, OverflowError, ValueError, ZeroDivisionError):
            return None
    return r


def eval_fact(e, facts):
    """Concrete value of an IR expression under the facts, or a truthiness
    ("t"/"f"), or None when unknown."""
    if isinstance(e, Const):
        return ("c", e.v)
    if isinstance(e, Reg):
        return facts.get(e.n)
    if FACT_ARITH and isinstance(e, TempVal):
        return facts.get(("T", e.t, e.i))
    if isinstance(e, Un) and e.op == "Not":
        a = eval_fact(e.a, facts)
        t = truth_of(a)
        if t is None and isinstance(e.a, Reg):
            d_ = facts.get(UPT_KEY)
            if d_ is not None and e.a.n in d_[1]:
                return ("c", False)     # (a copy of an upvalue the parent keeps a truthy value in)
        return None if t is None else ("c", not t)
    if FACT_ARITH and isinstance(e, Un) and e.op == "Minus":
        a = eval_fact(e.a, facts)
        if a and a[0] == "c" and _fact_num(a[1]):
            return ("c", S.fix_int(-a[1]) if isinstance(a[1], float) else -a[1])
        if MBA_SAMPLES and a and a[0] == "m":
            return _m_pack(a[1], [S.fix_int(-v) if isinstance(v, float) else -v for v in a[2]])
        return None
    if FACT_ARITH and isinstance(e, Bin) and e.op in _FACT_ARITH_OPS:
        # Round 29: integer arithmetic of known registers (the chunk VM's
        # key mixing `n = 2461431616 + 118984984 ... if n + 482128306 ==
        # 203176708`, an opaque predicate): folded so the branch is decided
        # and its dead side (self-decrypting stores of junk) is not walked
        # (DEVIRT_NO_FACT_ARITH=1 = old)
        a, b = eval_fact(e.a, facts), eval_fact(e.b, facts)
        if a and b and a[0] == "c" and b[0] == "c" and _fact_num(a[1]) and _fact_num(b[1]):
            r = _arith_c(e.op, a[1], b[1])
            return None if r is None else ("c", r)
        if MBA_SAMPLES:
            src = _m_src((a, b))
            if src is not None:
                va, vb = _m_vals(a, src), _m_vals(b, src)
                if va and vb:
                    return _m_pack(src, [_arith_c(e.op, x, y) for x, y in zip(va, vb)])
            elif _u32_norm_of(e) is not None and (a is None or a[0] == "t"):
                # (the u32 of a value the facts do not know: one fresh unknown)
                return ("m", id(e), _MBA_X)
        return None
    if NAN_GUARD and isinstance(e, Bin) and e.op in ("CompareNe", "CompareEq") and _is_u32_mod(e.a)             and _is_u32_mod(e.b) and fmt_expr(e.a) == fmt_expr(e.b):
        # Round 33: Luraph's u32 normalisation `if x % 2^32 ~= x % 2^32 then r = 0 else r = ... end`
        # (a NaN guard around its constant arithmetic): the two sides are the same number, the
        # `r = 0` side is dead. Walking it gave every such constant a second, wrong value (and
        # every path behind it twice). DEVIRT_NAN_GUARD=0 = both sides walked.
        return ("c", e.op == "CompareEq")
    if NONNAN and isinstance(e, Bin) and e.op in ("CompareEq", "CompareNe") and isinstance(e.a, Reg) \
            and isinstance(e.b, Reg) and e.a.n == e.b.n:
        fa_ = facts.get(e.a.n)
        if fa_ is not None and (fa_[0] == "m" or (fa_[0] == "t" and len(fa_) > 1 and fa_[1] is _NOT_NAN)):
            return ("c", e.op == "CompareEq")
    if isinstance(e, Bin) and e.op.startswith("Compare"):
        a, b = eval_fact(e.a, facts), eval_fact(e.b, facts)
        if a and b and a[0] == "c" and b[0] == "c":
            try:
                x, y = a[1], b[1]
                if e.op == "CompareEq":
                    return ("c", S.lua_eq(x, y))
                if e.op == "CompareNe":
                    return ("c", not S.lua_eq(x, y))
                if isinstance(x, bool) or isinstance(y, bool) or x is None or y is None:
                    return None
                if isinstance(x, bytes) != isinstance(y, bytes):
                    return None
                return ("c", {"CompareLt": x < y, "CompareLe": x <= y, "CompareGt": x > y,
                              "CompareGe": x >= y}[e.op])
            except TypeError:
                return None
    return None


def truth_of(f):
    if f is None:
        return None
    if f[0] == "c":
        return S.truthy(f[1])
    return f[0] == "t" or f[0] == "m"       # ("m": a number, whatever it is)


def edge_facts(cond, taken, facts):
    """Facts implied by taking one side of a branch on `cond`."""
    f = dict(facts)
    c = cond
    neg = False
    while isinstance(c, Un) and c.op == "Not":
        c, neg = c.a, not neg
    t = taken != neg
    if isinstance(c, Reg):
        if c.n not in f or f[c.n][0] not in ("c", "m"):
            f[c.n] = ("t",) if t else ("f",)
        if CMP_DEFS and DEFS_KEY in f:
            if t:
                _defs_known_true(c.n, f)
            else:
                _defs_known_false(c.n, f)
    elif OPERAND_TRUTHY and isinstance(c, Bin) and c.op in _ORDER_CMP:
        for o in (c.a, c.b):
            if isinstance(o, Reg):
                fo_ = f.get(o.n)
                if t and NONNAN and (fo_ is None or fo_ == ("t",)):
                    # Round 34f: the comparison holds, so neither side is NaN: `x ~= x` behind
                    # it is false (Luraph: `if n >= 50 then ... r1 = (r10 ~= r10); if r1 then
                    # <junk decryptor>`; samplesecond fn29: "compare None", "allocation limit")
                    f[o.n] = ("t", _NOT_NAN)
                elif fo_ is None:
                    f[o.n] = ("t",)
    elif isinstance(c, Bin) and c.op in ("CompareEq", "CompareNe"):
        eq = t if c.op == "CompareEq" else not t
        if eq:
            if TYPE_FACTS and TYPE_KEY in f and len(f[TYPE_KEY]) == 2 and f[TYPE_KEY][0] == "ty":
                r_, k_ = (c.a, c.b) if isinstance(c.a, Reg) else (c.b, c.a)
                if isinstance(r_, Reg) and isinstance(k_, Const) and isinstance(k_.v, bytes)                         and k_.v not in (b"nil", b"boolean"):
                    for a_, x_ in f[TYPE_KEY][1]:
                        if a_ == r_.n and f.get(x_) is None:
                            f[x_] = ("t",)      # (its type is a name other than nil / boolean)
            if isinstance(c.a, Reg) and isinstance(c.b, Const):
                f[c.a.n] = ("c", c.b.v)
            elif isinstance(c.b, Reg) and isinstance(c.a, Const):
                f[c.b.n] = ("c", c.a.v)
    return f


INDEX_TRUTHY = os.environ.get("DEVIRT_INDEX_TRUTHY", "1") not in ("0", "")


def _indexed_regs(st):
    """Registers a statement indexes or calls: they hold a truthy value where it completes."""
    out = []
    try:
        exprs = list(_stmt_exprs(st))
        if isinstance(st, Assign) and isinstance(st.target, Index):
            exprs.append(st.target)
        if isinstance(st, CallStmt) and isinstance(st.fn, Reg):
            out.append(st.fn.n)
        for e in exprs:
            for x in walk_expr(e):
                if isinstance(x, Index) and isinstance(x.obj, Reg):
                    out.append(x.obj.n)
    except Exception:       # noqa: BLE001
        return []
    return out


# Round 34f: a register used as an operand of arithmetic, a concatenation or an ordered
# comparison, or passed to a library function that raises on nil (`table.clear(r4)`,
# `pairs(r2)`, `math.floor(r3)`), holds a truthy value once the statement has completed. Luraph
# tests such registers too (`r3 = up1; r2 = r2 + r3; r3 = not r3; r3 = not r3; if r3 then <real
# decryptor> else <junk decryptor>`; `table.clear(r4); r4 = not r4; r4 = not r4; if r4`):
# undecided, both decryptors ran over the same slots. DEVIRT_OPERAND_TRUTHY=0 = old.
OPERAND_TRUTHY = os.environ.get("DEVIRT_OPERAND_TRUTHY", "1") not in ("0", "")
_STRICT_BIN = frozenset(("Add", "Sub", "Mul", "Div", "FloorDiv", "Mod", "Pow", "Concat",
                         "CompareLt", "CompareLe", "CompareGt", "CompareGe"))
_ORDER_CMP = frozenset(("CompareLt", "CompareLe", "CompareGt", "CompareGe"))
# argument positions (0-based) that must not be nil/false; None = every argument given
_STRICT_ARGS = {
    "table.clear": (0,), "table.insert": (0,), "table.remove": (0,), "table.sort": (0,),
    "table.concat": (0,), "table.find": (0,), "table.clone": (0,), "table.unpack": (0,),
    "table.freeze": (0,), "table.isfrozen": (0,), "table.maxn": (0,), "table.getn": (0,),
    "table.move": (0, 1, 2, 3), "table.create": (0,),
    "unpack": (0,), "pairs": (0,), "ipairs": (0,), "next": (0,), "setmetatable": (0,),
    "rawget": (0,), "rawset": (0,), "rawlen": (0,),
    "string.len": (0,), "string.sub": (0, 1), "string.lower": (0,), "string.upper": (0,),
    "string.find": (0, 1), "string.match": (0, 1), "string.gmatch": (0, 1), "string.gsub": (0, 1, 2),
    "string.format": (0,), "string.rep": (0, 1), "string.byte": (0,), "string.split": (0,),
    "string.reverse": (0,),
    "math.floor": None, "math.ceil": None, "math.abs": None, "math.sqrt": None, "math.sin": None,
    "math.cos": None, "math.tan": None, "math.max": None, "math.min": None, "math.clamp": None,
    "math.round": None, "math.sign": None, "math.pow": None, "math.exp": None, "math.fmod": None,
    "math.atan2": None, "math.rad": None, "math.deg": None,
    "bit32.band": None, "bit32.bor": None, "bit32.bxor": None, "bit32.bnot": None,
    "bit32.lshift": None, "bit32.rshift": None, "bit32.arshift": None, "bit32.lrotate": None,
    "bit32.rrotate": None, "bit32.extract": None, "bit32.countlz": None, "bit32.countrz": None,
}


def _strict_regs_of(e, out):
    for x in walk_expr(e):
        if isinstance(x, Bin) and x.op in _STRICT_BIN:
            for o in (x.a, x.b):
                if isinstance(o, Reg):
                    out.append(o.n)
        elif isinstance(x, Un) and x.op in ("Minus", "Len") and isinstance(x.a, Reg):
            out.append(x.a.n)


def _operand_regs(st, facts):
    """Registers a statement uses where nil/false would raise: truthy once it completes."""
    out = []
    try:
        for e in _stmt_exprs(st):
            _strict_regs_of(e, out)
        if isinstance(st, CallStmt):
            g = st.fn
            if isinstance(g, Reg):
                ff = facts.get(g.n)
                g = ff[1] if ff and ff[0] == "t" and len(ff) > 1 else None
            if isinstance(g, Global) and g.name in _STRICT_ARGS:
                pos = _STRICT_ARGS[g.name]
                for i, a in enumerate(st.args.items):
                    if isinstance(a, Reg) and (pos is None or i in pos):
                        out.append(a.n)
    except Exception:       # noqa: BLE001
        return []
    return out


# Round 34: Luraph 15.1 mixes a function's decryptor key with an argument where every caller
# passes the same number (`local function fn(a) ... h = bor(h, bxor(a, h))`, called as
# `fn(341806216)`): without that number the key of the whole function is unknown. A call
# through a register the walk's facts know to hold a closure records its constant numeric
# arguments for that proto (Program.call_consts); the callee's walk takes `r = vararg[i]` as
# that number when every recorded call agrees and it is not a small number (a key, not a
# count or an index). DEVIRT_ARG_CONSTS=0 = old.
ARG_CONSTS = os.environ.get("DEVIRT_ARG_CONSTS", "1") not in ("0", "")
ARG_CONST_MIN = 65536


def _note_call_consts(lf, proto, st, facts):
    prog = getattr(getattr(lf, "dump", None), "prog", None)
    if prog is None:
        return
    consts = {}
    if st.args.tail is None:
        for i, x in enumerate(st.args.items, 1):
            v = eval_fact(x, facts) if x is not None else None
            if v is not None and v[0] == "c" and isinstance(v[1], int) and not isinstance(v[1], bool):
                consts[i] = v[1]
    sites = prog.__dict__.setdefault("call_consts", {}).setdefault(id(proto), {})
    if len(sites) < 64 or id(st) in sites:
        sites[id(st)] = consts
    if getattr(proto, "tid", None) is not None:
        prog.__dict__.setdefault("call_consts_tid", {})[proto.tid] = sites


# Round 39d: see lift_program. ARG_SEED: {proto table id: {argument index: number}} of the
# pass before; ARG_RELIFT off = one pass.
ARG_SEED = {}
ARG_RELIFT = not os.environ.get("DEVIRT_NO_ARG_RELIFT")


def _note_arg_use(prog, proto, consts):
    """Remember with which argument numbers this proto was walked (lift_program compares
    them with what the whole pass found)."""
    if prog is not None and getattr(proto, "tid", None) is not None:
        prog.__dict__.setdefault("arg_used", {}).setdefault(proto.tid, (proto, dict(consts) if consts else None))


def _stale_arg_consts(prog):
    """-> ({tid: numbers} for every proto with numbers, number of protos walked without theirs)"""
    seed, stale = {}, 0
    for tid, sites in prog.__dict__.get("call_consts_tid", {}).items():
        lst = list(sites.values())
        if not lst:
            continue
        out = {i: v for i, v in lst[0].items() if abs(v) >= ARG_CONST_MIN and all(s_.get(i) == v for s_ in lst)}
        if out:
            seed[tid] = out
    for tid, (proto, used) in prog.__dict__.get("arg_used", {}).items():
        if seed.get(tid) and seed[tid] != (used or {}):
            stale += 1
    return seed, stale


def arg_consts_for(prog, proto):
    """{argument index: number} every recorded call of the proto passes."""
    if not ARG_CONSTS or prog is None:
        return None
    sites = prog.__dict__.get("call_consts", {}).get(id(proto))
    if not sites:
        # Round 39d: no call walked yet in this pass: what the pass before found
        seed = ARG_SEED.get(getattr(proto, "tid", None))
        return dict(seed) if seed else None
    lst = list(sites.values())
    out = {i: v for i, v in lst[0].items() if abs(v) >= ARG_CONST_MIN and all(s.get(i) == v for s in lst)}
    if out and _D_SHADOW:
        print("[arg-consts] proto t%s: %s (%d call sites)" % (proto.tid, out, len(lst)), file=sys.stderr)
    return out or None


# Round 34: registers loaded from the same upvalue with no call or upvalue store in between
# hold the same value: when one of them is called or indexed (so it is not nil/false) the
# others are truthy too. Luraph tests the other copy (`r7 = up6; r2 = up6; r2(...); r4 = not
# r7; if r4 then <junk> else <real>`); undecided, the junk side reached shared code first
# with the key accumulator of a path that does not exist, and every decryptor behind it ran
# with a wrong key (samplesecond _runThievingMonkey: "arith on non-numeric string constant
# 'portal'", "allocation limit"). Kept in the facts under UPALIAS_KEY as ("alias", {(reg,
# upvalue)}). DEVIRT_UPVAL_ALIAS=0 = old.
UPVAL_ALIAS = os.environ.get("DEVIRT_UPVAL_ALIAS", "1") not in ("0", "")
UPALIAS_KEY = -777


def _upalias_update(st, facts, truthy):
    al = facts.get(UPALIAS_KEY)
    pairs = set(al[1]) if al else set()
    old = frozenset(pairs)
    if truthy and pairs:
        ups = {u for r, u in pairs if r in truthy}
        for r, u in pairs:
            if u in ups and facts.get(r) is None:
                facts[r] = ("t",)
    if isinstance(st, CallStmt):
        g_ = st.fn
        if isinstance(g_, Reg):
            ff_ = facts.get(g_.n)
            g_ = ff_[1] if ff_ and ff_[0] == "t" and len(ff_) > 1 else None
        if not (TRUTHY_CALLS and isinstance(g_, Global) and _pure_builtin(g_.name)):
            pairs.clear()       # the callee may store into the upvalue: later loads are new values
    elif isinstance(st, Assign):
        if isinstance(st.target, Reg):
            n = st.target.n
            src = {u for r, u in pairs if isinstance(st.value, Reg) and r == st.value.n}
            pairs = {(r, u) for r, u in pairs if r != n}
            if isinstance(st.value, Upval):
                pairs.add((n, st.value.idx))
            for u in src:
                pairs.add((n, u))
        elif isinstance(st.target, Upval):
            pairs = {(r, u) for r, u in pairs if u != st.target.idx}
    if frozenset(pairs) != old:
        if pairs:
            facts[UPALIAS_KEY] = ("alias", frozenset(pairs))
        else:
            facts.pop(UPALIAS_KEY, None)


NUM_TRUTHY = os.environ.get("DEVIRT_NUM_TRUTHY", "1") not in ("0", "")
UNDO_GUARD = os.environ.get("DEVIRT_UNDO_GUARD", "0") not in ("0", "")   # opt-in: no confirmed case yet (the _runZipline pair has different masks)
_TRUTHY_BIN = frozenset(("Add", "Sub", "Mul", "Div", "FloorDiv", "Mod", "Pow", "Concat"))


def _always_truthy(e, facts):
    if isinstance(e, Bin) and e.op in _TRUTHY_BIN:
        return True
    if isinstance(e, Un) and e.op in ("Minus", "Len"):
        return True
    if isinstance(e, TempVal):
        f = facts.get(("T", e.t, e.i))
        return bool(f) and f[0] == "t"
    return False


# Round 34: a call only changes a captured register once a closure capturing it exists on this
# path. The set of captured registers is per function, so the fact of a register that a closure
# made much later captures was dropped at every call from the function's first instruction on:
# Luraph keeps its key accumulator in such a register (`r8 = r1` at entry, r8 reused as a
# captured local later), and with nested functions now captured during the lift every key of
# samplesecond's _runThievingMonkey behind the first call was unknown. The registers captured so
# far travel in the facts under CAPS_KEY as ("caps", frozenset). DEVIRT_CAPS_FLOW=0 = old.
CAPS_FLOW = os.environ.get("DEVIRT_CAPS_FLOW", "1") not in ("0", "")
CAPS_KEY = -778


def _closure_caps(c):
    out = set()
    for e in getattr(c, "upvals", None) or ():
        if isinstance(e, MaybeBox):
            out.add(e.reg)
        elif isinstance(e, Reg):
            out.add(e.n)
        elif isinstance(e, LTable):
            for v in e.h.values():
                if isinstance(v, int):
                    out.add(v)
    return out


def _note_caps(st, facts):
    found = None
    try:
        for x in _stmt_exprs(st):
            for y in [x] + list(walk_expr(x)):
                if isinstance(y, ClosureExpr):
                    found = (found or set()) | _closure_caps(y)
    except Exception:       # noqa: BLE001
        return
    if found:
        old = facts.get(CAPS_KEY)
        new = frozenset(found) | (old[1] if old else frozenset())
        if old is None or new != old[1]:
            facts[CAPS_KEY] = ("caps", new)


# Round 34: `r5 = (r4 == "table"); assert(r5, msg)` leaves r4 == "table" behind (assert would
# have thrown), and so does the true side of `if r5`. Luraph then tests the same comparison again
# (`r4 = (r4 == "table"); if r4 then <real: decrypt the next block> else <junk decrypt>`);
# undecided, both decryptors ran over the same slots (samplesecond fromCapturedRuntime: "builtin
# bit32.bor on symbolic values", 15 copies). The comparisons a register holds travel in the facts
# under DEFS_KEY as ("defs", frozenset((reg, op, compared reg, constant))). DEVIRT_CMP_DEFS=0 = old.
CMP_DEFS = os.environ.get("DEVIRT_CMP_DEFS", "1") not in ("0", "")
DEFS_KEY = -779


TYPE_FACTS = not os.environ.get("DEVIRT_NO_TYPE_FACTS")      # Round 51
TYPE_KEY = -7931    # facts: ("ty", frozenset((register holding type(x), register x)))


def _type_assign(st, facts):
    """`r = T[1]` where T is the call `type(x)` / `typeof(x)` (or a copy of such a register)."""
    n = st.target.n
    d = facts.get(TYPE_KEY)
    if d is not None and (len(d) != 2 or d[0] != "ty"):
        # (two different sets met at a join: the walk's meet leaves a bare marker)
        facts.pop(TYPE_KEY, None)
        d = None
    cur = d[1] if d else frozenset()
    new = cur
    if cur and any(a == n or x == n for a, x in cur):
        new = frozenset(e for e in cur if e[0] != n and e[1] != n)
    v = st.value
    if isinstance(v, TempVal) and v.i == 1:
        ty = facts.get(("T", v.t, "ty"))
        if ty is not None and ty[1] != n:
            new = new | {(n, ty[1])}
    elif isinstance(v, Reg) and cur:
        add = {(n, x) for a, x in cur if a == v.n and x != n}
        if add:
            new = new | add
    if new is not cur:
        if new:
            facts[TYPE_KEY] = ("ty", new)
        else:
            facts.pop(TYPE_KEY, None)


def _defs_assign(st, facts):
    n = st.target.n
    d = facts.get(DEFS_KEY)
    cur = d[1] if d else frozenset()
    new = cur
    if cur and any(x[0] == n or x[2] == n for x in cur):
        new = frozenset(x for x in cur if x[0] != n and x[2] != n)
    v = st.value
    if isinstance(v, Bin) and v.op in ("CompareEq", "CompareNe"):
        a, c = None, None
        if isinstance(v.a, Reg) and isinstance(v.b, Const):
            a, c = v.a.n, v.b.v
        elif isinstance(v.b, Reg) and isinstance(v.a, Const):
            a, c = v.b.n, v.a.v
        if a is not None and a != n and (isinstance(c, (bytes, int, bool)) or c is None):
            new = new | {(n, v.op, a, c)}
    if new is not cur:
        if new:
            facts[DEFS_KEY] = ("defs", new)
        else:
            facts.pop(DEFS_KEY, None)


def _defs_known_true(reg, facts):
    """Register `reg` is known truthy: what its comparison says about the compared register."""
    d = facts.get(DEFS_KEY)
    if not d:
        return
    for r, op, a, c in d[1]:
        if r == reg and op == "CompareEq":
            f = facts.get(a)
            if f is None or f[0] != "c":
                facts[a] = ("c", c)


def _defs_known_false(reg, facts):
    d = facts.get(DEFS_KEY)
    if not d:
        return
    for r, op, a, c in d[1]:
        if r == reg and op == "CompareNe":
            f = facts.get(a)
            if f is None or f[0] != "c":
                facts[a] = ("c", c)


# Round 34: the same for an upvalue: `r2 = up6; r3 = z; r2 = bor(r3, r2); z = r2` mixes a
# number the enclosing function holds in a captured local into the key. Where a closure is made
# the walk's facts for the captured registers are recorded per proto (Program.upval_consts); the
# callee's walk takes `r = upN` as that number when every recorded site agrees (samplesecond:
# protos 183 and 643, "symbolic value stored into the instruction arrays"). DEVIRT_UPVAL_CONSTS=0 = old.
UPVAL_CONSTS = os.environ.get("DEVIRT_UPVAL_CONSTS", "1") not in ("0", "")


class HintCtx:
    """What a closure creation site keeps of the walk that recorded it: the walk's number
    (`gen`, only the lifter's last walk counts), whether that lifter's result was the one
    kept (`final`) and the lifter's register -> constants map."""
    __slots__ = ("gen", "final", "const_vals", "tid", "alt_vals")

    def __init__(self, const_vals, tid=None):
        self.gen, self.final, self.const_vals, self.tid = 0, False, const_vals, tid
        self.alt_vals = {}      # Round 40b (CAP_ALTS): register -> numbers it may hold later


class UpFn:
    """Fact payload: the register holds a closure of an enclosing function (read from an
    upvalue); `proto` is that closure's proto (Round 39d)."""
    __slots__ = ("proto",)

    def __init__(self, proto):
        self.proto = proto


UPFN = not os.environ.get("DEVIRT_NO_UPFN")
_UPFN_CACHE = {}


def _upfn(proto):
    """One UpFn per proto: facts that meet at a join compare equal."""
    f = _UPFN_CACHE.get(id(proto))
    if f is None or f.proto is not proto:
        f = _UPFN_CACHE[id(proto)] = UpFn(proto)
    return f


def _record_upval_site(lf, prog, key, y, facts, kind):
    """One site of the closure `y` in the parent's walk: what the facts say its captured
    registers hold there. kind "make": where the closure is created; "use": where the register
    holding it is called, passed to a call or stored."""
    consts, regs, raw = {}, {}, {}
    own = getattr(lf, "upval_consts", None) or {}
    own_t = getattr(lf, "upval_truthy", None) or ()
    for i, e in enumerate(getattr(y, "upvals", None) or (), getattr(y, "up_base", 1)):
        f = None
        if isinstance(e, MaybeBox):
            f = facts.get(e.reg)
            regs[i] = e.reg
        elif isinstance(e, Reg):
            f = facts.get(e.n)
            regs[i] = e.n
        elif isinstance(e, LTable):
            vals = list(e.h.values())
            ints = [v for v in vals if isinstance(v, int) and not isinstance(v, bool)]
            if len(ints) == 1 and any(isinstance(v, RegFile) for v in vals):
                f = facts.get(ints[0])
                regs[i] = ints[0]
        elif hasattr(e, "idx") and e.idx in own:
            f = ("c", own[e.idx])       # (the parent's own upvalue, handed down)
        elif hasattr(e, "idx") and e.idx in own_t:
            f = ("t",)                  # (... and what the grandparent keeps in it is truthy)
        if f and f[0] == "c" and isinstance(f[1], int) and not isinstance(f[1], bool) and abs(f[1]) >= ARG_CONST_MIN:
            consts[i] = f[1]
        if f is not None and f[0] in ("c", "m", "t"):
            raw[i] = f if f[0] == "c" else (f[0],)
        if UPFN and kind == "make":
            # Round 39d: an upvalue that is a closure of the parent (or one handed down to it)
            pr_ = None
            if f and f[0] == "t" and len(f) > 1:
                if isinstance(f[1], ClosureExpr) and isinstance(f[1].proto, LTable):
                    pr_ = f[1].proto
                elif isinstance(f[1], UpFn):
                    pr_ = f[1].proto
            elif f is None and hasattr(e, "idx"):
                pr_ = (getattr(lf, "upval_closures", None) or {}).get(e.idx)
            if pr_ is not None:
                prog.__dict__.setdefault("upval_closures", {}).setdefault(id(y.proto), {})[i] = pr_
    sites = prog.__dict__.setdefault("upval_consts", {}).setdefault(id(y.proto), {})
    if kind == "upd":
        key = ("upd", id(lf.hint_ctx), tuple(sorted(consts.items())))      # (one site per value)
    if len(sites) < (256 if kind == "upd" else 64) or key in sites:
        # (the walk and its generation: only the last walk of the lifter that
        # produced the parent's output counts, see _hint_sites)
        ctx = lf.hint_ctx
        sites[key] = (consts, regs, ctx, ctx.gen, raw, kind)
    if kind == "make":
        cc = lf.__dict__.setdefault("cap_closures", {})
        for r_ in regs.values():
            d_ = cc.setdefault(r_, {})
            if len(d_) < 16:
                d_[id(y)] = y


def _note_upval_consts(lf, st, facts):
    prog = getattr(getattr(lf, "dump", None), "prog", None)
    if prog is None:
        return
    try:
        for x in _stmt_exprs(st):
            for y in [x] + list(walk_expr(x)):
                if isinstance(y, ClosureExpr) and isinstance(y.proto, LTable):
                    _record_upval_site(lf, prog, id(st), y, facts, "make")
        if not UPVAL_USE:
            return
        # Round 34f: Luraph changes the captured key right after it makes the closure
        # (`local k = 77126366; local function f() ... bxor(C, k) ... end; k = bxor(k, 97958731);
        # pcall(f)`): what the closure reads is the register's value where the closure is USED.
        used = []
        if isinstance(st, CallStmt):
            if isinstance(st.fn, Reg):
                used.append(st.fn.n)
            used += [a_.n for a_ in st.args.items if isinstance(a_, Reg)]
        elif isinstance(st, Assign) and not isinstance(st.target, Reg):
            used += [x_.n for x_ in walk_expr(st.value) if isinstance(x_, Reg)]      # (stored: it escapes)
        for n_ in used:
            f = facts.get(n_)
            if f and f[0] == "t" and len(f) > 1 and isinstance(f[1], ClosureExpr) and isinstance(f[1].proto, LTable):
                _record_upval_site(lf, prog, (id(st), n_), f[1], facts, "use")
    except Exception:       # noqa: BLE001 (a hint must never stop the walk)
        return


UPVAL_USE = os.environ.get("DEVIRT_UPVAL_USE", "1") not in ("0", "")
_KEY_BIN = frozenset(("Add", "Sub", "Mul", "FloorDiv", "Mod", "CompareEq", "CompareNe"))


def _big_const(e):
    return isinstance(e, Const) and type(e.v) is int and abs(e.v) >= ARG_CONST_MIN


def _solve_chain(chain, c2):
    """The upvalue's number for which the chain of steps ends in c2 (None: not invertible)."""
    x = c2
    for op, c in reversed(chain):
        if op == "add":
            x = x - c
        elif op == "rsub":
            x = c - x
        elif op == "xor":
            if not (0 <= x < 4294967296 and 0 <= c < 4294967296):
                return None
            x = x ^ c
    return x if isinstance(x, int) and 0 <= x < 2 ** 53 else None


UPCH_KEY = -780


def _upch_const(e, facts):
    if isinstance(e, Const):
        return e.v if type(e.v) is int else None
    if isinstance(e, Reg):
        f = facts.get(e.n)
        return f[1] if f and f[0] == "c" and type(f[1]) is int else None
    return None


def _upch_solved(lf, idx, chain, c):
    x = _solve_chain(chain, c)
    if x is not None and x >= ARG_CONST_MIN:
        lf.__dict__.setdefault("upval_solved", {}).setdefault(idx, set()).add(x)


def _note_cond_solve(lf, cond, facts):
    """A branch condition `rN == C` / `rN ~= C` on a register that holds an upvalue's number."""
    try:
        d = facts.get(UPCH_KEY)
        if not d:
            return
        c = cond
        while isinstance(c, Un) and c.op == "Not":
            c = c.a
        if not (isinstance(c, Bin) and c.op in ("CompareEq", "CompareNe")):
            return
        for r_, k_ in ((c.a, c.b), (c.b, c.a)):
            if isinstance(r_, Reg):
                v_ = _upch_const(k_, facts)
                if v_ is not None and abs(v_) >= ARG_CONST_MIN:
                    for e in d[1]:
                        if e[0] == r_.n:
                            lf.__dict__.setdefault("upval_keylike", set()).add(e[1])
                            _upch_solved(lf, e[1], e[2], v_)
    except Exception:       # noqa: BLE001
        return


_UPCH_CACHE = {}


def _upch_regs(ents):
    """{register or temp: (entries)} of a UPCH set (cached per set: the walk applies the same
    facts to the same statements many times)."""
    r = _UPCH_CACHE.get(ents)
    if r is None:
        if len(_UPCH_CACHE) > 20000:
            _UPCH_CACHE.clear()
        r = {}
        for e in ents:
            r[e[0]] = r.get(e[0], ()) + (e,)
        _UPCH_CACHE[ents] = r
    return r


def _upch_update(st, facts, lf):
    """Which registers hold an upvalue's number, and through which steps (`+ C`, `C -`, bxor
    with C): facts[UPCH_KEY] = ("upch", frozenset((register or temp, upvalue index, steps))),
    per path (a state keeps the set of its first arrival, see meet). An upvalue mixed with a
    large number is key material (lf.upval_keylike; UPVAL_ALTS only retries those); a comparison
    of such a register with a large number gives the value that makes it an equality
    (lf.upval_solved: Luraph's key checks are written against the real value)."""
    d = facts.get(UPCH_KEY)
    if d is None:
        if isinstance(st, Assign) and isinstance(st.value, Upval) and isinstance(st.target, Reg):
            facts[UPCH_KEY] = ("upch", frozenset(((st.target.n, st.value.idx, ()),)))
        return
    ents = d[1]
    byreg = _upch_regs(ents)
    try:
        kl = None
        add = []
        drop = None
        if isinstance(st, CallStmt):
            if not (isinstance(st.fn, Global) and st.fn.name.startswith("bit32.")):
                return
            items = st.args.items
            hit = [a_ for a_ in items if isinstance(a_, Reg) and a_.n in byreg]
            if not hit:
                return
            kl = [e[1] for a_ in hit for e in byreg[a_.n]]
            if st.fn.name == "bit32.bxor" and len(items) == 2 and len(hit) == 1:
                c_ = _upch_const(items[1] if items[0] is hit[0] else items[0], facts)
                if c_ is not None:
                    add = [(("T", st.t, 1), e[1], e[2] + (("xor", c_),)) for e in byreg[hit[0].n] if len(e[2]) < 6]
        else:
            t = st.target
            if not isinstance(t, Reg):
                return
            n, v = t.n, st.value
            if isinstance(v, Upval):
                add = [(n, v.idx, ())]
            elif isinstance(v, Reg):
                if v.n in byreg:
                    add = [(n,) + e[1:] for e in byreg[v.n]]
            elif isinstance(v, TempVal):
                es = byreg.get(("T", v.t, v.i))
                if es:
                    add = [(n,) + e[1:] for e in es]
            elif isinstance(v, Bin):
                for r_, k_, left in ((v.a, v.b, True), (v.b, v.a, False)):
                    if isinstance(r_, Reg) and r_.n in byreg:
                        c_ = _upch_const(k_, facts)
                        if c_ is None:
                            continue
                        for e in byreg[r_.n]:
                            if v.op == "Add":
                                add.append((n, e[1], e[2] + (("add", c_),)))
                            elif v.op == "Sub":
                                add.append((n, e[1], e[2] + ((("add", -c_),) if left else (("rsub", c_),))))
                            elif v.op in ("CompareEq", "CompareNe") and abs(c_) >= ARG_CONST_MIN:
                                _upch_solved(lf, e[1], e[2], c_)
                            if v.op in _KEY_BIN and abs(c_) >= ARG_CONST_MIN:
                                kl = (kl or []) + [e[1]]
                        break
            if n in byreg:
                drop = n
            elif not add:
                return
        if kl:
            lf.__dict__.setdefault("upval_keylike", set()).update(kl)
        if not add and drop is None:
            return
        new = set(ents) if drop is None else {e for e in ents if e[0] != drop}
        for e in add:
            if len(e[2]) <= 6:
                new.add(e)
        if len(new) > 12:
            new = {e for e in new if not isinstance(e[0], tuple)}       # (temps of old instructions)
            if len(new) > 12:
                new = set(sorted(new, key=repr)[:12])
        if new != ents:
            if new:
                facts[UPCH_KEY] = ("upch", frozenset(new))
            else:
                facts.pop(UPCH_KEY, None)
    except Exception:       # noqa: BLE001 (a hint must never stop the walk)
        return


def _hint_sites(sites, every=False):
    """The recorded sites that count: those of the parent's final walk when one is marked
    (FunctionLifter.lift sets hint_ctx.final), of each lifter's last walk generation; the
    sites where the closure is used when there are any, else the one where it is made
    (`every`: both kinds)."""
    lst = [s_ for s_ in sites.values() if isinstance(s_, tuple)]
    fin = [s_ for s_ in lst if s_[2].final]
    lst = fin or lst
    lst = [s_ for s_ in lst if s_[3] == s_[2].gen] or lst
    if every:
        return lst
    use = [s_ for s_ in lst if s_[5] == "use"]
    return use or [s_ for s_ in lst if s_[5] == "make"] or lst


def upval_consts_for(prog, proto):
    """{upvalue index: number} every recorded creation site of the proto's closure agrees on."""
    if not UPVAL_CONSTS or prog is None:
        return None
    sites = prog.__dict__.get("upval_consts", {}).get(id(proto))
    if not sites:
        return None
    lst = _hint_sites(sites)
    if not lst:
        return None
    every = _hint_sites(sites, every=True)
    make = [s_ for s_ in every if s_[5] == "make"]
    out = {i: v for i, v in make[0][0].items() if all(s_[0].get(i) == v for s_ in make)} if make else {}
    made = dict(out)
    for kind_ in ("use", "upd"):
        # (the sites of this kind that know the register must agree: behind the first call the
        # facts of a captured register are gone, the key is the same there. A number the parent
        # stores after it made the closure counts most, then what a use site knows.)
        ks = [s_ for s_ in every if s_[5] == kind_]
        for i in {i_ for s_ in ks for i_ in s_[0]}:
            vals = {s_[0][i] for s_ in ks if i in s_[0]}
            if kind_ == "upd":
                vals.discard(made.get(i))       # (the first store, before the closure is made)
            if len(vals) == 1:
                out[i] = next(iter(vals))
            elif kind_ == "use" and len(vals) > 1:
                out.pop(i, None)
    if out and _D_SHADOW:
        print("[upval-consts] proto t%s: %s (%d sites)" % (proto.tid, out, len(lst)), file=sys.stderr)
    return out or None


# Round 34f: Luraph tests a captured local it knows is never nil (a local function, a table made
# once) with a materialised `not`: `r4 = up1; r4 = not r4; if r4 then <junk decryptor> ...`.
# The child cannot know what an upvalue holds; the parent's walk does: an upvalue whose register
# holds a truthy value where the closure is made (and at every use site that still knows it) is
# "truthy per the parent". That only decides `not r` / `not not r` of a register loaded from it
# (facts[UPT_KEY]); a plain `if r then` of the script stays a two-sided branch, the upvalue may
# be set to nil later. DEVIRT_UPVAL_TRUTHY=0 = old.
UPVAL_TRUTHY = os.environ.get("DEVIRT_UPVAL_TRUTHY", "1") not in ("0", "")
UPT_KEY = -781


def _raw_truthy(f):
    return f[0] in ("t", "m") or (f[0] == "c" and S.truthy(f[1]))


def upval_truthy_for(prog, proto):
    if not (UPVAL_CONSTS and UPVAL_TRUTHY) or prog is None:
        return None
    sites = prog.__dict__.get("upval_consts", {}).get(id(proto))
    if not sites:
        return None
    every = _hint_sites(sites, every=True)
    make = [s_ for s_ in every if s_[5] == "make"]
    if not make:
        return None
    out = {i for i, f in make[0][4].items() if _raw_truthy(f)}
    for s_ in make[1:]:
        out = {i for i in out if i in s_[4] and _raw_truthy(s_[4][i])}
    for s_ in every:
        if s_[5] != "make":
            out = {i for i in out if i not in s_[4] or _raw_truthy(s_[4][i])}
    return frozenset(out) or None


def _byte_list(kt):
    """a KTab that is a list of at least 8 bytes (keys 1..n, values 0..255)"""
    try:
        d = dict(kt.items)
    except (TypeError, ValueError):
        return False
    n = len(d)
    return n >= 8 and all(isinstance(d.get(i), int) and not isinstance(d.get(i), bool) and 0 <= d[i] <= 255
                          for i in range(1, n + 1))


def _upt_update(st, facts, lf):
    """facts[UPT_KEY] = ("upt", frozenset(registers that hold a copy of an upvalue the parent
    keeps a truthy value in)); an assignment to the register ends it, a copy carries it."""
    d = facts.get(UPT_KEY)
    n, v = st.target.n, st.value
    has = d is not None and n in d[1]
    if isinstance(v, Upval):
        ut = getattr(lf, "upval_truthy", None)
        add = bool(ut) and v.idx in ut
    else:
        add = d is not None and isinstance(v, Reg) and v.n in d[1]
    if add == has:
        return
    s_ = set(d[1]) if d else set()
    if add:
        s_.add(n)
    else:
        s_.discard(n)
    if s_:
        facts[UPT_KEY] = ("upt", frozenset(s_))
    else:
        facts.pop(UPT_KEY, None)


def upval_alternatives(prog, proto):
    """{upvalue index: [numbers]}: the other constants the parent's walk assigned to the
    register an upvalue captures (it may hold another one by the time the closure runs)."""
    if not (UPVAL_CONSTS and UPVAL_ALTS) or prog is None:
        return {}
    sites = prog.__dict__.get("upval_consts", {}).get(id(proto))
    if not sites:
        return {}
    out = {}
    for consts, regs, ctx, _gen, _raw, _kind in _hint_sites(sites, every=True):
        for i, v in consts.items():
            out.setdefault(i, set()).add(v)     # (what another site knew: where it is made, a use)
        cv = ctx.const_vals or {}
        for i, r in regs.items():
            vals = cv.get(r) or ()
            if len(vals) >= 64:
                continue        # (a counter, not a key)
            for v in vals:
                if isinstance(v, int) and not isinstance(v, bool) and abs(v) >= ARG_CONST_MIN:
                    out.setdefault(i, set()).add(v)
            for v in (getattr(ctx, "alt_vals", None) or {}).get(r) or ():
                out.setdefault(i, set()).add(v)     # (Round 40b: CAP_ALTS)
    return {i: sorted(v) for i, v in out.items()}


UPVAL_ALTS = os.environ.get("DEVIRT_UPVAL_ALTS", "1") not in ("0", "")
UPVAL_ALT_MAX = int(os.environ.get("DEVIRT_UPVAL_ALT_MAX", "24"))    # walks tried per function
UPVAL_ALT_BUDGET = float(os.environ.get("DEVIRT_UPVAL_ALT_BUDGET", "60"))    # seconds of retries per function


CAP_ALTS = not os.environ.get("DEVIRT_NO_CAP_ALTS")      # Round 40b
_CAPALT_MAX = 8


def _capalt_vals(e, facts, lf, alts):
    """(numbers `e` may hold, True when they are alternatives and not a fact)"""
    f = eval_fact(e, facts)
    if f is not None and f[0] == "c":
        return ((f[1],), False) if type(f[1]) is int else (None, False)
    if isinstance(e, TempVal):
        v = alts.get(("T", e.t, e.i))
        return (tuple(v), True) if v else (None, False)
    if isinstance(e, Reg):
        v = alts.get(e.n)
        if v:
            return tuple(v), True
        cc = lf.__dict__.get("cap_closures")
        if cc and e.n in cc:
            # a register a closure made earlier captures: its fact went with the first call
            vals = sorted(x for x in lf.const_vals.get(e.n, ()) if abs(x) >= ARG_CONST_MIN)
            if 0 < len(vals) <= _CAPALT_MAX:
                return tuple(vals), True
    return None, False


def _capalt_update(st, facts, lf):
    """CAP_ALTS (see output/round40/patch_capalts.py): numbers computed from a captured
    register whose fact is gone, per register / call temp (lf.cap_alts); stored into a
    captured register they become alternatives of the closures' upvalue."""
    alts = lf.__dict__.setdefault("cap_alts", {})
    cc = lf.__dict__.get("cap_closures")
    if not alts and not cc:
        return
    if isinstance(st, CallStmt):
        key = ("T", st.t, 1)
        res = None
        if isinstance(st.fn, Global) and st.fn.name.startswith("bit32.") and st.fn.name in _FACT_PURE \
                and st.args.tail is None and 1 <= len(st.args.items) <= 3:
            cols = [_capalt_vals(x, facts, lf, alts) for x in st.args.items]
            if all(c[0] for c in cols) and any(c[1] for c in cols):
                combos = [()]
                for c in cols:
                    combos = [t_ + (v,) for t_ in combos for v in c[0]]
                    if len(combos) > 2 * _CAPALT_MAX:
                        combos = None
                        break
                res = set()
                for t_ in combos or ():
                    try:
                        r = S.CONCRETE[st.fn.name](*t_)
                    except Exception:       # noqa: BLE001
                        continue
                    if isinstance(r, Multi):
                        r = r.first() if r.items else None
                    if type(r) is int:
                        res.add(r)
        if res:
            alts[key] = frozenset(res)
        else:
            alts.pop(key, None)
        return
    if not (isinstance(st, Assign) and isinstance(st.target, Reg)):
        return
    v, new = st.value, None
    if isinstance(v, (Reg, TempVal)):
        vals, fa = _capalt_vals(v, facts, lf, alts)
        if vals and fa:
            new = frozenset(vals)
    elif isinstance(v, Bin) and v.op in ("Add", "Sub"):
        a, fa = _capalt_vals(v.a, facts, lf, alts)
        b, fb = _capalt_vals(v.b, facts, lf, alts)
        if a and b and (fa or fb) and len(a) * len(b) <= 2 * _CAPALT_MAX:
            rs = {_arith_c(v.op, x, y) for x in a for y in b}
            new = frozenset(r for r in rs if type(r) is int) or None
    n = st.target.n
    if not new:
        alts.pop(n, None)
        return
    alts[n] = new
    if cc and n in cc:
        av = lf.hint_ctx.alt_vals.setdefault(n, set())
        for x in new:
            if abs(x) >= ARG_CONST_MIN and len(av) < 2 * _CAPALT_MAX:
                av.add(x)


def apply_stmt_facts(st, facts, lf):
    return _apply_stmt_facts_kd(st, facts, lf)


def _apply_stmt_facts_0(st, facts, lf):
    if TABLE_FACTS and KT_KEY in facts and isinstance(st, (Assign, CallStmt, SetList)):
        try:
            _ktab_pre(st, facts, lf)
        except Exception:       # noqa: BLE001 (a hint must never stop the walk)
            for r_ in [r_ for r_, f_ in facts.items() if type(r_) is int and f_[0] == "t" and len(f_) > 1
                       and isinstance(f_[1], KTab)]:
                facts[r_] = ("t",)
    if CAP_ALTS and isinstance(st, (Assign, CallStmt)):
        try:
            _capalt_update(st, facts, lf)
        except Exception:       # noqa: BLE001 (a hint must never stop the walk)
            pass
    if CAPS_FLOW and isinstance(st, (Assign, CallStmt)):
        _note_caps(st, facts)
    if UPVAL_CONSTS and isinstance(st, (Assign, CallStmt)):
        _note_upval_consts(lf, st, facts)
        _upch_update(st, facts, lf)
    if CMP_DEFS and isinstance(st, CallStmt) and st.args.items and isinstance(st.args.items[0], Reg):
        g_ = st.fn
        if isinstance(g_, Reg):
            ff_ = facts.get(g_.n)
            g_ = ff_[1] if ff_ and ff_[0] == "t" and len(ff_) > 1 else None
        if isinstance(g_, Global) and g_.name == "assert":
            r_ = st.args.items[0].n
            if facts.get(r_) is None:
                facts[r_] = ("t",)
            _defs_known_true(r_, facts)
    truthy_ = ()
    if INDEX_TRUTHY and isinstance(st, (Assign, CallStmt)):
        # Round 33: `r4 = r6[k]` succeeded, so r6 is not nil/false. Luraph's opaque predicates
        # test exactly such values (`r4 = not r6; r4 = not r4; if r4 then <real> else <junk
        # decryptors>`); undecided, the junk side's decryptors re-patched slots of the real
        # side (samplesecond proto 231: "allocation limit"). DEVIRT_INDEX_TRUTHY=0 = old.
        truthy_ = _indexed_regs(st)
        for n_ in truthy_:
            if facts.get(n_) is None:
                facts[n_] = ("t",)
    if OPERAND_TRUTHY and isinstance(st, (Assign, CallStmt)):
        for n_ in _operand_regs(st, facts):
            if facts.get(n_) is None:
                facts[n_] = ("t",)
    if UPVAL_ALIAS and isinstance(st, (Assign, CallStmt)) and (
            UPALIAS_KEY in facts or (isinstance(st, Assign) and isinstance(st.value, Upval))):
        _upalias_update(st, facts, truthy_)
    if isinstance(st, Assign) and isinstance(st.target, Reg):
        if TYPE_FACTS and (TYPE_KEY in facts or isinstance(st.value, TempVal)):
            _type_assign(st, facts)
        fv = fact_of(st.value)
        if TABLE_FACTS:
            if isinstance(st.value, S.NewTable):
                # (the table this register held before, if other registers still alias it)
                _ktab_all(facts, st.target.n, ("t",))
                fv = ("t", KTab(st.target.n, frozenset()))
                facts[KT_KEY] = ("kt",)
            elif fv is None and isinstance(st.value, Index) and isinstance(st.value.obj, Reg) \
                    and isinstance(st.value.key, Const):
                b_, k_ = facts.get(st.value.obj.n), st.value.key.v
                if b_ is not None and b_[0] == "t" and len(b_) > 1 and isinstance(b_[1], KTab):
                    v_ = b_[1].d().get(k_, _KT_UNK) if (type(k_) is int or isinstance(k_, bytes)) else _KT_UNK
                    if v_ is not _KT_UNK:
                        fv = ("c", v_)
                elif b_ is not None and b_[0] == "c" and isinstance(b_[1], bytes) and isinstance(k_, bytes) \
                        and "string." + k_.decode("latin-1") in _STR_FOLD:
                    fv = ("t", _str_global("string." + k_.decode("latin-1")))     # (`s:byte`)
                elif b_ is not None and b_[0] == "t" and len(b_) > 1 and type(b_[1]) is Global and isinstance(k_, bytes)                         and b_[1].name + "." + k_.decode("latin-1") in _STR_FOLD:
                    # Round 48 (AquaKL): `r2 = utf8` and `r2 = r2["nfdnormalize"]` as two instructions
                    fv = ("t", _str_global(b_[1].name + "." + k_.decode("latin-1")))
        if fv is None and TABLE_SWITCH and isinstance(st.value, Index) and isinstance(st.value.obj, Reg)                 and lf is not None:
            b_ = facts.get(st.value.obj.n)
            if b_ is not None and b_[0] == "t" and len(b_) > 1 and isinstance(b_[1], VMTableRef):
                k_ = st.value.key
                kv_ = _NOVAL
                if isinstance(k_, Const):
                    kv_ = k_.v
                elif isinstance(k_, Reg):
                    kf_ = facts.get(k_.n)
                    if kf_ is not None and kf_[0] == "c":
                        kv_ = kf_[1]
                    else:
                        lf.__dict__.setdefault("vmtab_selects", set()).add(k_.n)
                t_ = lf.dump.tables.get(b_[1].tid)
                if kv_ is not _NOVAL and isinstance(t_, LTable) and (type(kv_) is int or isinstance(kv_, bytes)):
                    v_ = t_.get(kv_)
                    if isinstance(v_, (int, float, bytes)) and not isinstance(v_, bool):
                        fv = ("c", v_)
        if fv is None and isinstance(st.value, Reg):
            fv = facts.get(st.value.n)
            if NORETURN and (fv is None or fv == ("t",)) and lf is not None:
                # Round 52: a copy of a register that is only ever given one closure (a captured
                # local holding a function: its fact is gone after the first call)
                pr_ = (lf.__dict__.get("def_clos_proto") or {}).get(_def_closure(lf, st.value.n))
                if pr_ is not None:
                    fv = ("t", _upfn(pr_))
        if fv is None and isinstance(st.value, Vararg):
            ac_ = getattr(lf, "arg_consts", None)
            if ac_ and st.value.i in ac_:
                fv = ("c", ac_[st.value.i])
        if isinstance(st.value, Upval):
            lf.__dict__.setdefault("upval_read", set()).add(st.value.idx)
        if fv is None and isinstance(st.value, Upval):
            uc_ = getattr(lf, "upval_consts", None)
            if uc_ and st.value.idx in uc_:
                fv = ("c", uc_[st.value.idx])
            elif UPFN:
                ucl_ = getattr(lf, "upval_closures", None)
                if ucl_ and st.value.idx in ucl_:
                    fv = ("t", _upfn(ucl_[st.value.idx]))
        if fv is None and not os.environ.get("DEVIRT_NO_FACT_EVAL") \
                and isinstance(st.value, (Bin, Un, TempVal)):
            # Round 21: a comparison of known registers (15.1's state machine:
            # `r7 = r42 <= 238` with r42 = 260 known) is a fact too, so the
            # branch on r7 is decided and the dead side is not walked
            fv = eval_fact(st.value, facts)
            if fv is not None and fv[0] != "c" and not (MBA_SAMPLES and fv[0] == "m"):
                fv = None
        if fv is None and NUM_TRUTHY and _always_truthy(st.value, facts):
            # Round 34: the result of arithmetic, a concatenation, a length or a bit32/math
            # call is a number or a string whatever its operands are: never nil/false. Luraph
            # tests such a register (`r8 = r9 - r8; ...; r2 = not r8; r2 = not r2; if r2 then
            # <real> else <junk>`): undecided, the junk side's range decryptor ran over the
            # same slots as the real side's and undid it (samplesecond _runZipline: "index
            # 'Enabled'", "allocation limit (register 279964408)"). DEVIRT_NUM_TRUTHY=0 = old.
            fv = ("t",)
        if SINGLE_DEF and fv is not None and fv[0] == "c" and isinstance(fv[1], int) and not isinstance(fv[1], bool)                 and isinstance(st.target.n, int) and st.target.n < SHADOW_BASE:
            dv_ = lf.__dict__.setdefault("def_vals", {}).setdefault(st.target.n, set())
            if len(dv_) < 3:
                dv_.add(fv[1])
        if SINGLE_DEF and isinstance(st.target.n, int) and st.target.n < SHADOW_BASE and not (
                fv is not None and fv[0] == "c" and (fv[1] is None or (isinstance(fv[1], int) and not isinstance(fv[1], bool)))):
            lf.__dict__.setdefault("def_bad", set()).add(st.target.n)   # (given something else too)
        if os.environ.get("DEVIRT_SINGLE_DEBUG") and st.target.n in (87, 89) and isinstance(st.value, Index) and isinstance(st.value.obj, Reg):
            fo_ = facts.get(st.value.obj.n)
            print("[single-idx] r%s = r%s[..]: table fact %s %s" % (st.target.n, st.value.obj.n, fo_[:1] if fo_ else None,
                  (type(fo_[1]).__name__, len(dict(fo_[1].items)) if isinstance(fo_[1], KTab) else "") if fo_ and len(fo_) > 1 else ""), file=sys.stderr)
        if os.environ.get("DEVIRT_SINGLE_DEBUG") and st.target.n in (165, 168, 87, 89):
            print("[single-def] pc %s r%s = %s -> %r bad %s" % (getattr(lf, "cur_step_pc", None), st.target.n, fmt_any(st.value)[:50],
                  fv if fv is None or fv[0] == "c" else fv[:1], st.target.n in (lf.__dict__.get("def_bad") or ())), file=sys.stderr)
        if fv is None:
            facts.pop(st.target.n, None)
        else:
            facts[st.target.n] = fv
            if UPVAL_USE and fv[0] == "c" and type(fv[1]) is int and abs(fv[1]) >= ARG_CONST_MIN:
                cc_ = lf.__dict__.get("cap_closures")
                if cc_ and st.target.n in cc_ and not isinstance(st.value, ClosureExpr):
                    # (a number stored into a register a closure made earlier captures)
                    prog_ = getattr(getattr(lf, "dump", None), "prog", None)
                    if prog_ is not None:
                        for y_ in list(cc_[st.target.n].values()):
                            _record_upval_site(lf, prog_, (id(st), id(y_)), y_, facts, "upd")
        if CMP_DEFS and (DEFS_KEY in facts or isinstance(st.value, Bin)):
            _defs_assign(st, facts)
        if os.environ.get("DEVIRT_CAPT_DEBUG") and isinstance(st.target, Reg) and st.target.n in (19, 64, 103, 17):
            d0_ = facts.get(UPT_KEY)
            print("[upt] assign r%s = %s: %s" % (st.target.n, fmt_any(st.value)[:40], sorted(d0_[1]) if d0_ else None), file=sys.stderr)
        if UPVAL_TRUTHY and (UPT_KEY in facts or isinstance(st.value, Upval)):
            # (after the value was evaluated: `r4 = not r4` reads the copy it replaces)
            _upt_update(st, facts, lf)
    elif isinstance(st, CallStmt):
        if TABLE_FACTS and st.args.tail is None:
            g_ = st.fn
            if isinstance(g_, Reg):
                ff_ = facts.get(g_.n)
                g_ = ff_[1] if ff_ and ff_[0] == "t" and len(ff_) > 1 else None
            if os.environ.get("DEVIRT_SINGLE_DEBUG") and len(st.args.items) in (1, 3):
                a0_ = eval_fact(st.args.items[0], facts)
                if (isinstance(g_, Global) and g_.name in _STR_FOLD) or (a0_ and a0_[0] == "c" and isinstance(a0_[1], bytes) and len(a0_[1]) > 12):
                    print("[strfold] callee %s args %s" % (getattr(g_, "name", type(g_).__name__),
                          [(v_[0], type(v_[1]).__name__ if len(v_) > 1 else "") if v_ else None for v_ in [eval_fact(x, facts) for x in st.args.items]]), file=sys.stderr)
            if isinstance(g_, Global) and g_.name in _STR_FOLD:
                vals_ = [eval_fact(x, facts) for x in st.args.items]
                rs_ = None
                if all(_kt_const(v) for v in vals_):
                    try:
                        rs_ = _STR_FOLD[g_.name](*[v[1] for v in vals_])
                    except Exception:       # noqa: BLE001
                        rs_ = None
                if rs_ is not None:
                    for i_, r_ in enumerate(rs_[:64], 1):
                        facts[("T", st.t, i_)] = ("c", r_)
                    if len(rs_) != 1:
                        facts[KM_KEY] = ("km", st.t, tuple(rs_))
        if os.environ.get("DEVIRT_NUMFOLD_DEBUG"):
            print("[numfold] fn %s (%s) tail %r args %s has %r" % (fmt_any(st.fn), facts.get(st.fn.n) if isinstance(st.fn, Reg) else "-", st.args.tail,
                  [eval_fact(x, facts) for x in st.args.items], facts.get(("T", st.t, 1))), file=sys.stderr)
        if TYPE_FACTS and st.args.tail is None and len(st.args.items) == 1 and isinstance(st.args.items[0], Reg):
            g_ = st.fn
            if isinstance(g_, Reg):
                ff_ = facts.get(g_.n)
                g_ = ff_[1] if ff_ and ff_[0] == "t" and len(ff_) > 1 else None
            if isinstance(g_, Global) and g_.name in ("type", "typeof"):
                facts[("T", st.t, "ty")] = ("ty", st.args.items[0].n)
        if NUM_FOLD and st.args.tail is None and ("T", st.t, 1) not in facts:
            g_ = st.fn
            if isinstance(g_, Reg):
                ff_ = facts.get(g_.n)
                g_ = ff_[1] if ff_ and ff_[0] == "t" and len(ff_) > 1 else None
            if isinstance(g_, Global) and (g_.name in _NUM_FOLD or (g_.name in _FACT_PURE and g_ is not st.fn)):
                vals_ = [eval_fact(x, facts) for x in st.args.items]
                while vals_ and vals_[-1] is not None and vals_[-1][0] == "c" and vals_[-1][1] is None:
                    vals_.pop()         # (`string.byte(s, 3, nil)`)
                rs_ = None
                if all(v is not None and v[0] == "c" and (_fact_num(v[1]) or isinstance(v[1], bytes)) for v in vals_):
                    try:
                        rs_ = _num_fold(g_.name, [v[1] for v in vals_])
                    except Exception:       # noqa: BLE001 (a hint must never stop the walk)
                        rs_ = None
                if rs_:
                    for i_, r_ in enumerate(rs_[:8], 1):
                        facts[("T", st.t, i_)] = ("c", r_)
        if TRUTHY_CALLS:
            g_ = st.fn
            if isinstance(g_, Reg):
                ff_ = facts.get(g_.n)
                g_ = ff_[1] if ff_ and ff_[0] == "t" and len(ff_) > 1 else None
            if isinstance(g_, Global) and g_.name in TRUTHY_RESULT and ("T", st.t, 1) not in facts:
                facts[("T", st.t, 1)] = ("t",)
        if ARG_CONSTS and isinstance(st.fn, Reg):
            ff_ = facts.get(st.fn.n)
            if ff_ and ff_[0] == "t" and len(ff_) > 1 and isinstance(ff_[1], ClosureExpr)                     and isinstance(ff_[1].proto, LTable):
                _note_call_consts(lf, ff_[1].proto, st, facts)
            elif ff_ and ff_[0] == "t" and len(ff_) > 1 and isinstance(ff_[1], UpFn):
                _note_call_consts(lf, ff_[1].proto, st, facts)
        if FACT_ARITH and isinstance(st.fn, Global) and st.fn.name in _FACT_PURE                 and st.args.tail is None:
            # Round 29: `bit32.band(r5, 65535)` with r5 known (the chunk VM's
            # 32-bit multiply in its key mixing): the result is a fact for this
            # instruction (temps never outlive their instruction; propagate
            # drops these keys before the successor facts)
            vals = [eval_fact(x, facts) for x in st.args.items]
            if all(v is not None and v[0] == "c" and _fact_num(v[1]) for v in vals):
                try:
                    r = S.CONCRETE[st.fn.name](*[v[1] for v in vals])
                except Exception:
                    r = None
                if isinstance(r, Multi):
                    r = r.first() if r.items else None
                if _fact_num(r) or isinstance(r, bool):
                    facts[("T", st.t, 1)] = ("c", r)
            elif MBA_SAMPLES and st.fn.name.startswith("bit32.") and st.fn.name != "bit32.btest":
                src_ = _m_src(vals)
                cols_ = [_m_vals(v, src_) for v in vals] if src_ is not None else None
                if cols_ and all(cols_):
                    rs_ = []
                    for j_ in range(3):
                        try:
                            r = S.CONCRETE[st.fn.name](*[c_[j_] for c_ in cols_])
                        except Exception:       # noqa: BLE001
                            r = None
                        if isinstance(r, Multi):
                            r = r.first() if r.items else None
                        rs_.append(r)
                    fm_ = _m_pack(src_, rs_)
                    if fm_ is not None:
                        facts[("T", st.t, 1)] = fm_
            if NUM_TRUTHY and ("T", st.t, 1) not in facts and st.fn.name not in ("bit32.btest",):
                facts[("T", st.t, 1)] = ("t",)      # (a number, whatever it is)
            return
        if VALUE_CALLS and isinstance(st.fn, Reg) and st.args.tail is None and st.args.items:
            got_ = value_call(st, facts, lf)
            prev_ = getattr(st, "value_eval", None)
            if got_ is None or (prev_ is not None and prev_ != got_):
                st.value_eval = False
            elif prev_ is None:
                st.value_eval = got_
            if st.value_eval:
                facts[("T", st.t, 1)] = ("c", st.value_eval)
                return      # (it ran in the runtime: Luraph's own routine, it touches no register)
        if any(isinstance(x, FrameArg) for x in st.args.items):
            writes = frame_call(st, facts, lf)
            prev = getattr(st, "frame_eval", None)
            if writes is None or (prev is not None and prev != writes):
                st.frame_eval = False
            elif prev is None:
                st.frame_eval = writes
            if not st.frame_eval:
                facts.clear()       # it may write any register
                return
            for r, v in st.frame_eval.items():
                facts[r] = ("c", v)
        # a call can change registers captured by closures (upvalue boxes)
        live_ = facts.get(CAPS_KEY) if CAPS_FLOW else None
        keep_ = None
        if os.environ.get("DEVIRT_CAPT_DEBUG"):
            d0_ = facts.get(UPT_KEY)
            print("[upt] call %s: %s" % (st.t, sorted(d0_[1]) if d0_ else None), file=sys.stderr)
        if os.environ.get("DEVIRT_CAPT_DEBUG") and int(os.environ["DEVIRT_CAPT_DEBUG"]) in facts:
            r_ = int(os.environ["DEVIRT_CAPT_DEBUG"])
            print("[capt] call %s: r%d fact %r captured %s live %s" % (st.t, r_, facts[r_][:1] + tuple(type(x).__name__ for x in facts[r_][1:]),
                  r_ in lf.captured_regs, live_ is not None and r_ in live_[1]), file=sys.stderr)
        for r in list(facts):
            if r in lf.captured_regs and (not CAPS_FLOW or (live_ is not None and r in live_[1])):
                f_ = facts[r]
                if isinstance(r, int) and f_ and f_[0] == "t" and len(f_) > 1 and isinstance(f_[1], ClosureExpr)                         and UPVAL_TRUTHY and not os.environ.get("DEVIRT_NO_CAP_TRUTHY"):
                    # Round 45 (samplefirst 48:401): a captured local that holds a function
                    # (a local function of the script). The call may assign it, so its value
                    # is gone, but Luraph only tests such a local with a materialised
                    # `not` / `not not` because it is never nil: that test alone stays decided
                    # (facts[UPT_KEY], as for upvalues: Round 34f)
                    keep_ = keep_ or set()
                    keep_.add(r)
                if SINGLE_DEF and isinstance(r, int) and f_ and f_[0] == "t" and len(f_) > 1 and isinstance(f_[1], KTab) and _byte_list(f_[1]):
                    # Round 48 (AquaKL): the byte list of a normalised string (Luraph's engine-keyed
                    # constants) in a captured register: closures read it, nothing rewrites it
                    continue
                if SINGLE_DEF and isinstance(r, int) and f_ and f_[0] == "c" and isinstance(f_[1], int)                        and not isinstance(f_[1], bool) and r not in (lf.__dict__.get("def_bad") or ())                         and (lf.__dict__.get("def_vals") or {}).get(r) == {f_[1]}:
                    # Round 48 (AquaKL): key material in a captured register (`r165 = bytes[20]`,
                    # read thousands of instructions later): this function only ever gives it
                    # that one number (or nil), so the call leaves it
                    continue
                del facts[r]
        if keep_:
            d_ = facts.get(UPT_KEY)
            facts[UPT_KEY] = ("upt", frozenset(keep_ | (set(d_[1]) if d_ else set())))


# Round 43 (14.8): LPH_ENCSTR as a plain call: `r = decrypt("<bytes>")` with decrypt a closure
# without upvalues made in this function and every argument a constant, one of them a string of
# bytes that is not text. The runtime runs it ("!proto!V/args", envlog callPath): one string
# back = the plaintext; anything else (an error, no string, several results) leaves the call as
# it is. DEVIRT_NO_VALUE_CALLS=1: off.
VALUE_CALLS = not os.environ.get("DEVIRT_NO_VALUE_CALLS")


def _binary_string(b):
    """Not text: has control or high bytes (an encrypted string; a script's own arguments are
    names and messages)."""
    return len(b) >= 4 and sum(1 for c in b if c < 9 or 13 < c < 32 or c >= 127) * 4 >= len(b)


def value_call(st, facts, lf):
    f = eval_fact(st.fn, facts)
    c = f[1] if f and f[0] == "t" and len(f) > 1 else None
    if not isinstance(c, ClosureExpr) or c.upvals or not isinstance(c.proto, LTable):
        return None
    if getattr(lf.dump, "fetch", None) is None:
        return None
    specs, binary = ["V"], False
    for x in st.args.items:
        if isinstance(x, FrameArg):
            return None
        v = eval_fact(x, facts)
        if v is None or v[0] != "c":
            return None
        if isinstance(v[1], bytes):
            binary = binary or _binary_string(v[1])
            specs.append("s" + v[1].hex())
        elif isinstance(v[1], (int, float)) and not isinstance(v[1], bool) and v[1] == v[1] \
                and abs(v[1]) != float("inf"):
            specs.append("n" + S.fmt_num(v[1]))
        else:
            return None
    if not binary:
        return None
    path = lf.dump.paths().get(c.proto.tid)
    if path is None:
        return None
    rq = "!%s!%s" % ("~".join(str(x) for x in path), "/".join(specs))
    got = lf.dump.overrides.get(rq)
    if got is None:
        lf.requests.add(rq)
        got = lf.dump.fetch(rq)
    if not isinstance(got, LTable) or not isinstance(got.h.get(1), bytes):
        return None
    c.frame_evaluated = True    # (codegen.drop_dead_packs drops the closure once unused)
    return got.h[1]


def frame_call(st, facts, lf):
    """A call that gets the caller's register frame (FrameArg), of a closure
    without upvalues, all other arguments constant: run it in the runtime on
    a fresh table ("!proto!args" request, envlog callPath). -> {register:
    value} it wrote (LPH_ENCSTR-style decryptors: the plaintext), or None."""
    f = eval_fact(st.fn, facts) if isinstance(st.fn, Reg) else None
    c = f[1] if f and f[0] == "t" and len(f) > 1 else None
    if not isinstance(c, ClosureExpr) or c.upvals or not isinstance(c.proto, LTable) or st.args.tail is not None:
        return None
    path = lf.dump.paths().get(c.proto.tid)
    if path is None:
        return None
    specs = []
    for x in st.args.items:
        v = eval_fact(x, facts) if not isinstance(x, FrameArg) else ("F",)
        if v is None or v[0] not in ("c", "F"):
            return None
        if v[0] == "F":
            specs.append("F")
        elif v[1] is None:
            specs.append("z")
        elif isinstance(v[1], bool):
            specs.append("t" if v[1] else "f")
        elif isinstance(v[1], bytes):
            specs.append("s" + v[1].hex())
        elif isinstance(v[1], (int, float)) and v[1] == v[1] and abs(v[1]) != float("inf"):
            specs.append("n" + S.fmt_num(v[1]))
        else:
            return None
    rq = "!%s!%s" % ("~".join(str(x) for x in path), "/".join(specs))
    got = lf.dump.overrides.get(rq)
    if got is None:
        lf.requests.add(rq)
        got = lf.dump.fetch(rq)
    if not isinstance(got, LTable):
        return None
    out = {}
    for k, v in got.h.items():
        if not isinstance(k, int) or not isinstance(v, (bytes, int, float, bool)):
            return None
        out[k] = v
    c.frame_evaluated = True    # (codegen.drop_dead_packs drops it once unused)
    return out


def drop_idle_closes(order, captured):
    """Close ops of registers no closure of this function captures: no-ops
    (Luraph closes whole ranges), but they would keep otherwise identical
    copies of an instruction apart (structure.merge_equivalent)."""
    stack = [n for _, n in order]
    while stack:
        n = stack.pop()
        if n is None:
            continue
        if any(isinstance(x, Close) and x.reg not in captured for x in n.stmts):
            n.stmts = [x for x in n.stmts if not (isinstance(x, Close) and x.reg not in captured)]
        stack += [n.then, n.els]


def _temp_uses(n, t):
    """How many times the instruction's IR tree reads temp t (values and tails)."""
    cnt = 0
    stack = [n]
    seen = set()
    while stack:
        x = stack.pop()
        if x is None or isinstance(x, (str, bytes, int, float, bool)) or id(x) in seen:
            continue
        seen.add(id(x))
        if isinstance(x, (TempVal, TempTail)) and x.t == t:
            cnt += 1
            continue
        if isinstance(x, (list, tuple)):
            stack.extend(x)
        elif isinstance(x, (Node, IRStmt, Expr, Multi)):
            stack.extend(v for k, v in x.__dict__.items() if k != "t") if hasattr(x, "__dict__") else None
    return cnt


def apply_frame_calls(order):
    """Evaluated frame-writing calls (frame_call) -> the register writes."""
    stack = [n for _, n in order]
    while stack:
        n = stack.pop()
        if n is None:
            continue
        if any(getattr(x, "frame_eval", None) or getattr(x, "value_eval", None) for x in n.stmts):
            new = []
            vals = {}
            # (Round 43) a value call goes only when its temp is read by plain stores right here
            plain = {}
            for x in n.stmts:
                if isinstance(x, Assign) and isinstance(x.value, TempVal):
                    plain[x.value.t] = plain.get(x.value.t, 0) + 1
            for x in n.stmts:
                w = getattr(x, "frame_eval", None)
                ve = getattr(x, "value_eval", None)
                if w:
                    new += [Assign(Reg(r), Const(v)) for r, v in sorted(w.items())]
                elif ve and isinstance(x, CallStmt) and plain.get(x.t)                         and plain[x.t] == _temp_uses(n, x.t):
                    vals[x.t] = ve      # (Round 43: a decryptor call the runtime evaluated)
                elif vals and isinstance(x, Assign) and isinstance(x.value, TempVal) and x.value.t in vals:
                    new.append(Assign(x.target, Const(vals[x.value.t] if x.value.i == 1 else None)))
                else:
                    new.append(x)
            n.stmts = new
        stack += [n.then, n.els]


def _replace_ident(x, obj, new, depth=0):
    """Replace the object `obj` (by identity) inside an IR statement/expression."""
    if depth > 60:
        return
    d = getattr(x, "__dict__", None)
    if d is None:
        return
    for k, v in list(d.items()):
        if v is obj:
            setattr(x, k, new)
        elif isinstance(v, (Expr, IRStmt, Multi)):
            _replace_ident(v, obj, new, depth + 1)
        elif isinstance(v, list):
            for i, e in enumerate(v):
                if e is obj:
                    v[i] = new
                elif isinstance(e, (Expr, IRStmt, Multi)):
                    _replace_ident(e, obj, new, depth + 1)
                elif isinstance(e, tuple):
                    if any(y is obj for y in e):
                        v[i] = tuple(new if y is obj else y for y in e)
                    for y in e:
                        if isinstance(y, (Expr, IRStmt, Multi)):
                            _replace_ident(y, obj, new, depth + 1)


NORETURN = not os.environ.get("DEVIRT_NO_NORETURN")      # Round 52
NORETURN_TIDS = set()       # table ids of protos whose walk has no return path (this pass)
NORETURN_SEED = set()       # ... found by the pass before (lift_program)
NORETURN_USED = [0]
DEFCLOS_NOW = {}        # proto table id -> {register: table id of the one closure it is given}
DEFCLOS_SEED = {}       # ... of the pass before
NORETURN_STATS = {}
NORETURN_ERR_STATES = int(os.environ.get("DEVIRT_NORETURN_ERR_STATES", "20"))
NORETURN_MAX_STATES = int(os.environ.get("DEVIRT_NORETURN_STATES", "64"))


def _never_returns(order):
    """The walk of a (small) function has no return and no failed instruction."""
    if not order or len(order) > NORETURN_MAX_STATES:
        return False
    for _, n in order:
        stack = [n]
        while stack:
            x = stack.pop()
            if x is None:
                continue
            if getattr(x, "error", None):
                # (a failed instruction: the function may return behind it. Small functions
                # only, DEVIRT_NORETURN_ERR_STATES: AquaKL's spin function is 16 states with
                # one instruction that fails)
                if len(order) > NORETURN_ERR_STATES:
                    return False
                continue
            if x.cond is not None:
                stack.append(x.then)
                stack.append(x.els)
            elif not isinstance(x.outcome, (Next, Crash)):
                return False
    return True


def _def_closure(lf, r):
    """The table id of the one closure register r is ever given, or None. Copies of registers
    that are only given constants (a declaration, a number) do not count."""
    d = lf.__dict__
    if DEFCLOS_SEED:
        seed = DEFCLOS_SEED.get(getattr(lf.proto, "tid", None))
        if seed and r in seed:
            return seed[r]
    dc = (d.get("def_clos") or {}).get(r)
    if not dc or len(dc) != 1:
        return None
    tid = next(iter(dc))
    if tid == "?":
        return None
    if r in (d.get("captured_regs") or ()):
        # a captured local that is given a closure once (`local function f`): the register's
        # earlier life (AquaKL: `r130 = r30` in a block of moves, r30 a number) is another value
        return tid
    for src in (d.get("def_copy") or {}).get(r, ()):
        if (d.get("def_clos") or {}).get(src) or (d.get("def_copy") or {}).get(src):
            return None
    return tid


def _noreturn_call(st, f, lf=None):
    """st calls a closure known never to return (by the facts of its callee register)."""
    g = st.fn
    r = g.n if isinstance(g, Reg) else None
    if isinstance(g, Reg):
        ff = f.get(g.n)
        g = ff[1] if ff and ff[0] == "t" and len(ff) > 1 else None
    pr = getattr(g, "proto", None) if isinstance(g, (ClosureExpr, UpFn)) else None
    tid = getattr(pr, "tid", None)
    if tid is None and r is not None and lf is not None:
        tid = _def_closure(lf, r)
    if os.environ.get("DEVIRT_NORETURN_DEBUG"):
        NORETURN_STATS[(type(g).__name__, tid in NORETURN_TIDS or tid in NORETURN_SEED)] =             NORETURN_STATS.get((type(g).__name__, tid in NORETURN_TIDS or tid in NORETURN_SEED), 0) + 1
    return tid is not None and (tid in NORETURN_TIDS or tid in NORETURN_SEED)


TABLE_SWITCH = not os.environ.get("DEVIRT_NO_TABLE_SWITCH")      # Round 55
TABLE_SWITCH_MAX = int(os.environ.get("DEVIRT_TABLE_SWITCH_MAX", "128"))


def _table_switch(n, f, lf):
    """n ends in `a = b[c]` with b one of Luraph's data tables and c a switch register whose
    value is not known here: n becomes `if c == k1 then a = T[k1] (next, c known) elseif ...`."""
    st = n.stmts[-1]
    if not (isinstance(st, Assign) and isinstance(st.target, Reg) and isinstance(st.value, Index)
            and isinstance(st.value.obj, Reg) and isinstance(st.value.key, Reg)):
        return
    c = st.value.key.n
    if c not in lf.switch_regs or st.target.n == c:
        return
    # (the facts before this statement: nothing else in the node may set b or c)
    if any(isinstance(x, Assign) and isinstance(x.target, Reg) and x.target.n in (c, st.value.obj.n)
           for x in n.stmts[:-1]):
        return
    cf = f.get(c)
    if cf is not None and cf[0] == "c":
        return
    b = f.get(st.value.obj.n)
    if not (b is not None and b[0] == "t" and len(b) > 1 and isinstance(b[1], VMTableRef)):
        return
    t = lf.dump.tables.get(b[1].tid)
    if not isinstance(t, LTable):
        return
    keys = sorted(k for k, v in t.h.items() if type(k) is int and type(v) is int)
    if not keys or len(keys) > TABLE_SWITCH_MAX or len(keys) != len(t.h):
        return
    ns = n.outcome.state
    tree = Node([st], outcome=Crash())      # (no such key: nil arithmetic, the VM raises)
    for k in reversed(keys):
        jr = dict(ns.jregs)
        jr[c] = k
        leaf = Node([Assign(Reg(st.target.n), Const(t.h[k]))],
                    outcome=Next(State(ns.mode, ns.pc, ns.kstack, tuple(sorted(jr.items(), key=_jkey)), ns.ov,
                                       ns.packs, ns.locs, ns.tops, ns.nloop, ns.shadow)))
        tree = Node([], cond=Bin("CompareEq", Reg(c), Const(k)), then=leaf, els=tree)
    del n.stmts[-1]
    n.cond, n.then, n.els, n.outcome = tree.cond, tree.then, tree.els, None
    lf.__dict__["switch_made"] = lf.__dict__.get("switch_made", 0) + 1


def propagate(node, facts, succ, lf):
    """Walk one instruction's IR tree under the facts, collecting feasible
    successors with their facts."""
    fin = dict(facts) if PC_FACTS else None
    stack = [(node, facts)]
    while stack:
        n, f = stack.pop()
        if n is None:
            continue
        cut_ = False
        if TABLE_SWITCH and n.stmts and n.cond is None and isinstance(n.outcome, Next)                 and lf.__dict__.get("switch_regs"):
            _table_switch(n, f, lf)
        for i_, st in enumerate(n.stmts):
            if NORETURN and isinstance(st, CallStmt) and (NORETURN_TIDS or NORETURN_SEED) and _noreturn_call(st, f, lf):
                # the path ends in this call
                del n.stmts[i_ + 1:]
                n.cond = n.then = n.els = None
                n.outcome = Crash()
                NORETURN_USED[0] += 1
                cut_ = True
                break
            apply_stmt_facts(st, f, lf)
        if cut_:
            continue
        if n.cond is not None:
            if UPVAL_CONSTS and UPCH_KEY in f:
                _note_cond_solve(lf, n.cond, f)
            v = truth_of(eval_fact(n.cond, f))
            n.decided = getattr(n, "decided", "unset")
            if v is None:
                n.decided = None
                stack.append((n.then, edge_facts(n.cond, True, f)))
                stack.append((n.els, edge_facts(n.cond, False, f)))
            else:
                if n.decided == "unset":
                    n.decided = v
                elif n.decided is not None and n.decided != v:
                    n.decided = None
                stack.append((n.then if v else n.els, f))
        elif isinstance(n.outcome, Next):
            ns_ = n.outcome.state
            if PC_FACTS and (not isinstance(ns_.pc, int) or not isinstance(ns_.mode, int)):
                _pc_from_facts(node, n, f, fin)
            if FACT_ARITH and any(type(k_) is tuple for k_ in f):
                f = {k_: v_ for k_, v_ in f.items() if type(k_) is not tuple}
            succ.append((n.outcome.state, f, n))
    return None


# Round 34: the first-arrival facts (the ones decryptor keys are read from) of a state now come
# from its predecessor's first-arrival facts. They used to be a copy of the predecessor's merged
# facts at that moment: a state first reached after its predecessor had met a second path got
# facts without the key accumulator (it differs between a junk and a real path), and every key
# mixed from it behind that point was unknown (samplesecond _runThievingMonkey: 22 holes of
# "symbolic value stored into the instruction arrays"). DEVIRT_FIRST_CHAIN=0 = old.
FIRST_CHAIN = os.environ.get("DEVIRT_FIRST_CHAIN", "1") not in ("0", "")


def first_facts_out(node, facts, lf):
    """{id(leaf node): facts} of one instruction's tree under `facts`; nothing in the tree is
    changed (propagate() records branch decisions on the nodes)."""
    out = {}
    stack = [(node, facts)]
    while stack:
        n, f = stack.pop()
        if n is None:
            continue
        for st in n.stmts:
            apply_stmt_facts(st, f, lf)
        if n.cond is not None:
            v = truth_of(eval_fact(n.cond, f))
            if v is None:
                stack.append((n.then, edge_facts(n.cond, True, f)))
                stack.append((n.els, edge_facts(n.cond, False, f)))
            else:
                stack.append((n.then if v else n.els, f))
        elif isinstance(n.outcome, Next):
            if FACT_ARITH and any(type(k_) is tuple for k_ in f):
                f = {k_: v_ for k_, v_ in f.items() if type(k_) is not tuple}
            out[id(n)] = f
    return out


def expr_regs(e):
    """Registers read by an expression."""
    out = []
    stack = [e]
    while stack:
        x = stack.pop()
        if isinstance(x, Reg):
            out.append(x)
        elif isinstance(x, Expr):
            stack += [v for v in x.__dict__.values() if isinstance(v, Expr)]
            if isinstance(x, S.NewTable):
                stack += [y for kv in x.items for y in kv if isinstance(y, Expr)]
    return out


class GenIterMaker:
    """coroutine.wrap(helper) of Luraph's generic-for: called once with
    (vm, f, s, ctl); then stored as the loop state and called per iteration."""

    def __init__(self):
        self.args = None


# --------------------------------------------------------------------------
# stepping

class _AccessLog(dict):
    """A scope's variables that remember which ones were read before being
    written, and which were written (Stepper.carry)."""
    __slots__ = ("read_first", "written", "recent", "rreads", "pending", "shadow", "lf")

    def __init__(self, *a):
        super().__init__(*a)
        self.read_first = set()
        self.written = set()
        self.recent = set()     # written by the instruction running now (micro-op fusion)
        self.rreads = set()     # read by the instruction running now
        self.pending = set()    # written by the chain and not read since (DEVIRT_FUSE_MODE=consume)
        self.shadow = None      # Stepper.shadow: {decl: (name, Reg index, init)} (15.1 second layout)
        self.lf = None

    def __getitem__(self, k):
        if k not in self.written:
            self.read_first.add(k)
            if self.shadow and k in self.shadow:
                self.lf.shadow_used.add(k)
        self.rreads.add(k)
        return dict.__getitem__(self, k)

    def __setitem__(self, k, v):
        if self.shadow and k in self.shadow:
            # a shadow register: the store is emitted like a register write
            # and the local reads the pseudo-register from here on
            idx = self.shadow[k][1]
            if isinstance(v, Reg) and isinstance(v.n, int) and k in self.lf.shadow_keys:
                # the in-place decryptors' key, copied from a register whose
                # value this instruction does not know: the last number the
                # walk wrote to that register (visiting order, like the
                # decryptors' own overlay; DEVIRT_SHADOW_DEBUG=1 logs it)
                lc = self.lf.__dict__.get("last_const", {}).get(v.n)
                # Round 26: the value the register holds on THIS path wins over
                # the visiting-order guess (a decryptor key resolved from
                # another path gave garbage operands: "allocation limit
                # (register 31996)" blocks inside real code; DEVIRT_NO_SHADOW_PATHVAL=1 = old)
                cur = dict.get(self, v.n)
                if isinstance(cur, Const):
                    cur = cur.v
                if isinstance(cur, int) and not isinstance(cur, bool) and not os.environ.get("DEVIRT_NO_SHADOW_PATHVAL"):
                    if _D_SHADOW:
                        print("[shadow] %s <- r%d: path value %r (visiting-order guess %r)" % (self.shadow[k][0], v.n, cur, lc), file=sys.stderr)
                    v = Const(cur)
                elif _shadow_fact(self.lf, v, KEYREG_FACTS == "first") is not None:
                    fv_ = _shadow_fact(self.lf, v, KEYREG_FACTS == "first")
                    if _D_SHADOW:
                        print("[shadow] %s <- r%d: walk facts %r (visiting-order guess %r)" % (self.shadow[k][0], v.n, fv_, lc), file=sys.stderr)
                    v = Const(fv_)
                elif isinstance(lc, int) and not isinstance(lc, bool):
                    if _D_SHADOW:
                        print("[shadow] %s <- r%d: last number written %r" % (self.shadow[k][0], v.n, lc), file=sys.stderr)
                    v = Const(lc)
                elif KEYREG_FACTS == "last" and _shadow_fact(self.lf, v, True) is not None:
                    fv_ = _shadow_fact(self.lf, v, True)
                    if _D_SHADOW:
                        print("[shadow] %s <- r%d: walk facts %r (first walk, no restart)" % (self.shadow[k][0], v.n, fv_), file=sys.stderr)
                    v = Const(fv_)
            if is_sym(v) and not isinstance(v, (Reg, Const)) and k in self.lf.shadow_keys:
                fv_ = _shadow_fact(self.lf, v)
                if fv_ is not None:
                    if _D_SHADOW:
                        print("[shadow] %s <- %s: walk facts %r" % (self.shadow[k][0], fmt_any(v), fv_), file=sys.stderr)
                    v = Const(fv_)
            self.lf.emit(Assign(Reg(idx), self.lf.value_of(v)))
            cv = v.v if isinstance(v, Const) else v
            if _D_SHADOW:
                print("[shadow-write] %s = %r at %s" % (self.shadow[k][0], cv, getattr(self.lf, "last_op", None)), file=sys.stderr)
                if is_sym(cv) and _D_SHADOW == "2":
                    print("   key_regs %s jvals %s" % (sorted(x for x in self.lf.key_regs if isinstance(x, int)),
                          {a: b for a, b in self.lf.jvals.items() if isinstance(a, int) and isinstance(b, (int, float))}), file=sys.stderr)
                    for st_ in (getattr(self.lf, "out", None) or [])[-8:]:
                        print("   out: %s" % fmt_stmt(st_), file=sys.stderr)
            if k in self.lf.shadow_keys and is_sym(cv) and self.shadow[k][2] is None \
                    and not os.environ.get("DEVIRT_NO_SHADOW_KEYREGS"):
                # (only for the Round 26 key locals, init None: the first-layout
                # keys W/w/S are copies of registers written by earlier
                # instructions, which last_const resolves; promoting those
                # registers lost functions held in them: e20f3887 `(nil)(a, b)`)
                # Round 26: a decryptor key computed from data registers
                # (`r4 = z; r5 = h; r4 = r5 - r4; h = r4`): the registers that
                # feed it are tracked like jump registers from now on, so the
                # arithmetic folds on the next walk (the same restart rule as
                # a computed jump through a register)
                regs = {r.n for r in expr_regs(cv) if isinstance(r.n, int)}
                # ... and the registers those were computed from in this step
                # (`r4 = r5 - r4` leaves r4 unknown once it is tracked: follow
                # the step's own assignments back to their sources)
                want = set(regs)
                for st_ in reversed(getattr(self.lf, "out", []) or []):
                    if isinstance(st_, Assign) and isinstance(st_.target, Reg) and st_.target.n in want:
                        for r_ in expr_regs(st_.value):
                            if isinstance(r_.n, int) and r_.n not in want:
                                want.add(r_.n)
                pend = self.lf.__dict__.setdefault("pending_key_regs", set())
                regs = want - self.lf.jump_regs - self.lf.key_regs - pend
                if regs:
                    if _D_SHADOW:
                        print("[shadow] %s <- symbolic %r: tracking registers %s" % (self.shadow[k][0], cv, sorted(regs)), file=sys.stderr)
                    # (applied when the walk restarts: changing the jump
                    # registers inside a step would mix decision paths of
                    # different shapes in the step's tree)
                    pend |= regs
                    # Round 34: the walk used to start over at once, one register per
                    # key-mixing site (31 of 35 walks of samplesecond's main function, and
                    # a function with more than WALK_RESTARTS sites never reached its
                    # second, facts-keyed walk). The key is as unknown right after that
                    # restart as it is now, so the walk goes on and starts over once,
                    # at its end, with every register found (DEVIRT_KEYREG_DEFER=0 = old)
                    if not KEYREG_DEFER:
                        self.lf.walk_restart = True
            if isinstance(cv, int) and not isinstance(cv, bool):
                v = cv      # known number: carried in State.locs (decryptors fold)
            else:
                v = Reg(idx)
        self.written.add(k)
        self.recent.add(k)
        dict.__setitem__(self, k, v)


class Stepper:
    def __init__(self, vm, lifter):
        self.vm = vm
        self.lf = lifter
        cs = lifter.initial_state()
        self.cs = cs
        # locate mode / pc variables from the dispatch loops
        self.loops = []   # (index in inner body, if-node, while-node)
        self.loop_pre = {}   # loop inner-body index -> position of the dispatch
                             # loop within the mode branch's then-body
        for i, st in enumerate(vm.inner_body):
            if st["type"] == "AstStatIf":
                tb = st["thenbody"]["body"]
                # Usually the dispatch `while true` is the first statement of the
                # mode branch (tb[0]). Some v15 layouts put a statement the
                # handlers use (a `local ... = P[t]` declaration) before it, so
                # scan for the first dispatch loop instead of only checking tb[0];
                # otherwise the branch is skipped, left in vm.dispatch, and run
                # inline as prologue where it raises an uncaught YieldSig.
                for k_, s_ in enumerate(tb):
                    if s_["type"] in vmmap.DISPATCH_LOOPS and vm.is_dispatch(s_):
                        self.loops.append((i, st, s_))
                        self.loop_pre[i] = k_
                        break
        self.mode_decl = None
        if not self.loops:
            # small scripts: Luraph emits only the opcodes used, sometimes all
            # in one mode, and then the loop sits in the function without a
            # mode `if` (mode is always 0 then)
            for i, st in enumerate(vm.inner_body):
                if st["type"] in vmmap.DISPATCH_LOOPS and vm.is_dispatch(st):
                    self.loops.append((i, None, st))
                    break
        if not self.loops:
            raise Unsupported("no dispatch loops in the VM function")
        w = self.loops[0][2]
        pcname = vmmap.ungroup(w["body"]["body"][0]["values"][0])["index"]["local"]
        self.pc_decl = pcname["location"]
        # mode test of each loop: `if MODE==K then`, or `if a then` with
        # `local a = MODE==K` earlier in the loop function (evaluated here
        # directly, since the state's mode is set after the prologue ran)
        self.conds = {}
        for i, st, _ in self.loops:
            if st is None:
                continue
            cond = st["condition"]
            if cond["type"] == "AstExprLocal":
                cond = self._local_value(cond["local"]["location"], i) or cond
            self.conds[i] = cond
            if self.mode_decl is None and cond["type"] == "AstExprBinary":
                mv = cond["left"] if cond["left"]["type"] == "AstExprLocal" else cond["right"]
                self.mode_decl = mv["local"]["location"]
        self.first_inner = self.loops[0][0]
        self.gov = Overlay()
        # Loop-function locals that carry a value from one instruction to the
        # next (a stack VM's stack pointer: `local M=G` in the prologue,
        # handlers `M+=1;R[M]=...`). Found while walking: a prologue local a
        # handler reads before writing it and some handler writes, holding
        # an integer. Their values are part of the state (State.locs); a new
        # one restarts the walk (`new_carry`, like a new jump register).
        self.carry = set()
        self.read_first = set()
        self.written = set()
        self.not_carried = set()
        self.new_carry = False
        self.fixed_decls = {d for d in (self.pc_decl, self.mode_decl, vm.kstack_key) if d}
        self.sp_cands = self._stack_pointer_candidates()
        # 15.1 second layout: VM-closure locals the handlers hand values
        # through (shadow registers W/w/S; nil scratch M/I), see _shadow_locals
        # (Round 34: both are scans of the VM's source, the same for each of its protos:
        # memoized on the VM model; DEVIRT_NO_VM_MEMO=1 = old)
        vmemo_ = None if os.environ.get("DEVIRT_NO_VM_MEMO") or _D_SHADOW             else self.vm.__dict__.setdefault("_stepper_memo", {})
        mk_ = (type(self).__name__, self.pc_decl, tuple(id(w_) for _, _, w_ in self.loops))
        if vmemo_ is not None and ("sl",) + mk_ in vmemo_:
            self.shadow = dict(vmemo_[("sl",) + mk_])
        else:
            self.shadow = self._shadow_locals()
            if vmemo_ is not None:
                vmemo_[("sl",) + mk_] = dict(self.shadow)
        self.vm_scratch = {k for k, (nm, init) in self._vm_level_locals().items()
                           if init is None} - self.fixed_decls
        self.lf.shadow_init = []    # (known values travel in State.shadow; no entry initialisers)
        if vmemo_ is not None and ("sk",) + mk_ in vmemo_:
            self.lf.shadow_keys = set(vmemo_[("sk",) + mk_])
        else:
            self.lf.shadow_keys = self._shadow_keys()
            if vmemo_ is not None:
                vmemo_[("sk",) + mk_] = set(self.lf.shadow_keys)
        # Round 29c: the chunk-VM layout (decryptor keys without a literal
        # entry value, mixed by the program): return addresses are kept
        self.lf.mixed_keys = any(self.shadow[k][2] is None for k in self.lf.shadow_keys if k in self.shadow)
        self.lf.shadow_used = set()
        # Dispatch-mode selectors are constant for every instruction state
        # produced by this stepper. Cache only when every selector can be
        # proven to read the mode local and literals; uncommon selector shapes
        # keep using the original interpreter evaluation path.
        self._mode_loop_cache = {}
        self._cache_mode_loop = self._selectors_depend_only_on_mode()

    @staticmethod
    def _mode_selector_expr(expr, mode_decl):
        """Conservatively recognize a selector expression based on mode/literals."""
        if not isinstance(expr, dict):
            return False
        kind = expr.get("type")
        if kind == "AstExprLocal":
            return expr.get("local", {}).get("location") == mode_decl
        if kind in ("AstExprConstantNumber", "AstExprConstantString",
                    "AstExprConstantBool", "AstExprConstantNil", "AstExprNil"):
            return True
        if kind == "AstExprGroup":
            return Stepper._mode_selector_expr(expr.get("expression"), mode_decl)
        if kind in ("AstExprBinary", "AstExprUnary"):
            children = [value for key, value in expr.items()
                        if key not in ("type", "op") and isinstance(value, dict)]
            return bool(children) and all(Stepper._mode_selector_expr(child, mode_decl)
                                          for child in children)
        return False

    def _selectors_depend_only_on_mode(self):
        if self.mode_decl is None:
            return False
        for i, st, _ in self.loops:
            if st is None:
                continue
            if not self._mode_selector_expr(self.conds.get(i), self.mode_decl):
                return False
        return True

    @staticmethod
    def _mode_cache_key(mode):
        # Avoid invoking custom equality/hash behavior on symbolic values.
        if type(mode) in (int, bool, str, bytes, type(None)):
            return type(mode), mode
        return None

    def _stack_pointer_candidates(self):
        """Prologue locals the handlers use directly as a register index
        (`R[M]`): only these can be a stack pointer. (A register VM's
        multret top is carried too, but the lifter models it otherwise.)"""
        # (per VM: every function of the VM runs the same loop function)
        cache = self.vm.__dict__.setdefault("_sp_cands", {})
        if None not in cache:
            # every local indexing a local: `x[y]` (which x is the register file is per call)
            pairs = set()
            for _, _, w in self.loops:
                for n in iter_nodes(w):
                    if n.get("type") == "AstExprIndexExpr" and n["expr"].get("type") == "AstExprLocal" \
                            and n["index"].get("type") == "AstExprLocal":
                        pairs.add((n["expr"]["local"]["location"], n["index"]["local"]["location"]))
            cache[None] = pairs
        _, inner = self._fresh_scopes(None, S.Interp(self.lf))
        self.lf.out = []
        self.lf.pseudo_run = {}
        regfiles = {k for k, v in inner.vars.items() if isinstance(v, RegFile)}
        if not regfiles and OUTER_SP:
            # the stack and its pointer declared one level up, in the proto's
            # closure (`local p,E,K,s = H,O,g,table.create(n)`; the loop
            # function only uses them): the same candidates, copied into the
            # loop function's scope each run (see _fresh_scopes)
            outer = inner.parent.vars if inner.parent is not None else {}
            regfiles = {k for k, v in outer.items() if isinstance(v, RegFile)}
            cands = {i for r, i in cache[None] if r in regfiles} & (set(outer) - set(inner.vars))
            cands = {k for k in cands if isinstance(outer.get(k), int) and not isinstance(outer.get(k), bool)
                     and k not in self.fixed_decls}
            # (used only once a walk of this function ends in a pop-and-jump
            # through a register: see Program._walk)
            self.sp_outer_pending = cands
            return set()
        out = {i for r, i in cache[None] if r in regfiles} & set(inner.vars)
        if out and not os.environ.get("DEVIRT_SP_LITERAL"):
            # Round 43 (14.8): a local the prologue starts at a number literal (`local o,c,v,U
            # = 1,1,1,0`) is the register VM's multret top, which 14.8 also uses as a scratch
            # index (`c=p[o]; K[c]=K[c]()`). A stack pointer starts at the frame size, a proto
            # field. Carried as one, the function became a "stack VM" with base 1 and its
            # register 0 was "below the frame".
            for st_ in self.vm.inner_body[:self.first_inner]:
                if st_["type"] != "AstStatLocal":
                    continue
                for i_, v_ in enumerate(st_["vars"]):
                    e_ = vmmap.ungroup(st_["values"][i_]) if i_ < len(st_["values"]) else None
                    if e_ is not None and e_["type"] == "AstExprConstantNumber":
                        out.discard(v_["location"])
        return out

    def _vm_level_locals(self):
        """{decl: (name, init expr or None)} of the VM closure's own locals
        (declared before the protected call that runs the dispatch loops).
        Second 15.1 layout only (DEVIRT_NO_SHADOW=1: off)."""
        out = {}
        if self.vm.info.get("layout") != "v151" or os.environ.get("DEVIRT_NO_SHADOW"):
            return out
        if self.vm.tstat is None:
            # Round 41: the loops sit in the VM closure itself: its locals that start as a number
            # or as `X[<number>]` (the two keys taken from the proto), not the scratch locals
            if os.environ.get("DEVIRT_NO_SHADOW_L1"):
                return out
            for st in self.vm.inner_body[:self.first_inner]:
                if st["type"] != "AstStatLocal":
                    continue
                for i, v in enumerate(st["vars"]):
                    init = st["values"][i] if i < len(st["values"]) else None
                    e = vmmap.ungroup(init) if init is not None else None
                    if e is not None and (e["type"] == "AstExprConstantNumber" or (
                            e["type"] == "AstExprIndexExpr" and e["index"].get("type") == "AstExprConstantNumber")):
                        out[v["location"]] = (v["name"], init)
            return out
        for st in self.vm.prologue:
            if st["type"] == "AstStatLocal":
                for i, v in enumerate(st["vars"]):
                    out[v["location"]] = (v["name"], st["values"][i] if i < len(st["values"]) else None)
        return out

    def _shadow_locals(self):
        """Shadow registers of the second 15.1 layout: VM-closure locals that
        start as a number and that handlers overwrite with a register value
        (`w = C[D[_]]`, `S = C[E[_]]`); later handlers read them as operands
        or as the in-place decryptors' key. Resetting them to their initial
        number at every instruction (the loop-function scope is rebuilt per
        step) lost the handed-over values. They are carried like registers:
        {decl: (name, Reg index SHADOW_BASE + i, initial value)}."""
        all_c = {k: (nm, init) for k, (nm, init) in self._vm_level_locals().items()
                 if k not in self.fixed_decls and k not in self.lf.special}
        cands = {k: v for k, v in all_c.items()
                 if v[1] is not None and vmmap.ungroup(v[1])["type"] == "AstExprConstantNumber"}
        if not all_c:
            return {}
        writes = {}
        for _, _, w in self.loops:
            for n in iter_nodes(w):
                if n.get("type") == "AstStatAssign":
                    for x, e in zip(n["vars"], n["values"]):
                        if x.get("type") == "AstExprLocal" and x["local"]["location"] in all_c:
                            writes.setdefault(x["local"]["location"], []).append(vmmap.ungroup(e))
                elif n.get("type") == "AstStatCompoundAssign":
                    x = n["var"]
                    if x.get("type") == "AstExprLocal" and x["local"]["location"] in all_c:
                        writes.setdefault(x["local"]["location"], []).append(None)
        out = {}
        for k, es in sorted(writes.items(), key=lambda kv: all_c[kv[0]][0]):
            if k in cands and all(e is not None and e["type"] == "AstExprIndexExpr" and e["expr"].get("type") == "AstExprLocal"
                                  for e in es):
                out[k] = (cands[k][0], SHADOW_BASE + len(out), vmmap.ungroup(cands[k][1])["value"])
        # Round 26: the loadstring'd-chunk VMs (samplefirst/samplesecond) key
        # their in-place decryptors with VM-closure locals that start as an
        # alias/index (`local h = o[1]`) and that handlers roll with
        # arithmetic (`h = band(H*Ys + ..., 2^32-1)`). Rebuilding the loop
        # scope per instruction reset them, so every never-executed pc was
        # decrypted with the entry key: garbage operands ("allocation limit
        # (register 31996)" inside real code). Any local a re-dispatching
        # handler reads and some handler writes is carried too; its entry
        # value is whatever the prologue evaluates to (DEVIRT_NO_SHADOW_KEYLOCALS=1: old)
        if not os.environ.get("DEVIRT_NO_SHADOW_KEYLOCALS"):
            keys = self._redispatch_reads(set(all_c))
            for k in sorted(keys & set(writes), key=lambda k: all_c[k][0]):
                if k not in out:
                    init = all_c[k][1]
                    lit = vmmap.ungroup(init)["value"] if init is not None and vmmap.ungroup(init)["type"] == "AstExprConstantNumber" else None
                    out[k] = (all_c[k][0], SHADOW_BASE + len(out), lit)
        if out and _D_SHADOW:
            print("[shadow] " + ", ".join("%s -> Reg(%d) (init %r)" % v for v in out.values()), file=sys.stderr)
        return out

    def _redispatch_reads(self, decls):
        """The locals of `decls` read inside a re-dispatching handler (one
        that steps the pc back, `_ -= 1` / `_ = _ - 1`: an in-place
        decryptor); marks those statements `_redispatch`."""
        keys = set()
        if not decls:
            return keys
        for _, _, w in self.loops:
            for n in iter_nodes(w):
                dec = False
                if n.get("type") == "AstStatCompoundAssign" and n.get("op") == "Sub" \
                        and n["var"].get("type") == "AstExprLocal" and n["var"]["local"]["location"] == self.pc_decl:
                    dec = True
                elif n.get("type") == "AstStatAssign" and len(n["vars"]) == 1 and n["vars"][0].get("type") == "AstExprLocal" \
                        and n["vars"][0]["local"]["location"] == self.pc_decl:
                    e = vmmap.ungroup(n["values"][0])
                    dec = e.get("type") == "AstExprBinary" and e["op"] == "Sub"
                if dec:
                    n["_redispatch"] = True
                elif BLOCK_KEYS and n.get("type") == "AstStatFor" and n.get("_redispatch") is None:
                    # Round 39c: a block decryptor (see BLOCK_KEYS)
                    arrays = set()
                    for st_ in (n.get("body") or {}).get("body", []):
                        if st_.get("type") == "AstStatAssign" and len(st_["vars"]) == 1 \
                                and st_["vars"][0].get("type") == "AstExprIndexExpr" \
                                and st_["vars"][0]["expr"].get("type") == "AstExprLocal":
                            arrays.add(st_["vars"][0]["expr"]["local"]["location"])
                    n["_redispatch"] = len(arrays) >= 3

        def mark(block, inside):
            body = block.get("body", []) if block.get("type") == "AstStatBlock" else []
            if any(st.get("_redispatch") for st in body):
                inside = True
            if inside:
                for x in iter_nodes(block):
                    if x.get("type") == "AstExprLocal" and x["local"]["location"] in decls:
                        keys.add(x["local"]["location"])
                return
            for st in body:
                if st.get("type") == "AstStatIf":
                    mark(st["thenbody"], False)
                    eb = st.get("elsebody")
                    if eb and eb.get("type") == "AstStatBlock":
                        mark(eb, False)
                    elif eb:
                        mark({"type": "AstStatBlock", "body": [eb]}, False)
        for _, _, w in self.loops:
            mark(w["body"], False)
        return keys

    def commit_writes(self, writes, writer_pc=None, writer=None):
        if STALE_UNDO and writes.d and self.lf.vm.info.get("layout") == "v151":
            w_ = self.lf.__dict__.get("disp_state") or writer
            if w_ is not None and type(w_[1]) is int:
                dump_, pa_, gd_ = self.lf.dump, self.lf.proto_arrays, self.gov.d
                log_ = self.__dict__.setdefault("writer_log", {}).setdefault(w_, [])
                for k_, new_ in writes.d.items():
                    if k_[0] in pa_ and type(k_[1]) is int and len(log_) < 20000:
                        old_ = gd_.get(k_, _NOSLOT)
                        if old_ is _NOSLOT:
                            t_ = dump_.tables.get(dump_.tid_of.get(k_[0]))
                            old_ = t_.get(k_[1]) if isinstance(t_, LTable) else None
                        if type(old_) is int and type(new_) is int and old_ != new_:
                            log_.append((k_, old_ ^ new_))
        """An instruction's in-place writes (decryption) become the walk's: the stepper-wide
        overlay, and the patch logs the live harness is sent."""
        if writes.d:
            self.gov_epoch = getattr(self, "gov_epoch", 0) + 1
        if EXEC_FREEZE and writes.d and self.lf.vm.info.get("layout") == "v151":
            ex_ = self.__dict__.get("exec_slots")
            sr_ = self.lf.__dict__.get("step_reads")
            if ex_ or sr_:
                fz_ = self.__dict__.setdefault("frozen", {})
                dump_ = self.lf.dump
                # (the writer's own slots are its "done" mark / a lazy instruction rewriting
                # itself: never frozen; a commit outside a step has no writer)
                wp_ = self.lf.__dict__.get("disp_pc")
                if wp_ is None:
                    wp_ = writer_pc     # (held writes, committed after the step)
                for k_ in writes.d:
                    if sr_:
                        sr_.discard(k_)         # (this instruction's own range: not "ran before")
                    if wp_ is not None and k_[1] == wp_ and k_[0] in self.lf.proto_arrays:
                        # its own slot (the "done" mark, a lazy instruction's decoded form):
                        # that is what ran from here on
                        if ex_ is None:
                            ex_ = self.__dict__.setdefault("exec_slots", set())
                        ex_.add(k_)
                    if ex_ and k_ in ex_ and k_ not in fz_ and wp_ is not None and type(k_[1]) is int                             and not wp_ <= k_[1] <= wp_ + 8:
                        t_ = dump_.tables.get(dump_.tid_of.get(k_[0]))
                        old_ = self.gov.d.get(k_, t_.get(k_[1]) if isinstance(t_, LTable) else None)
                        if old_ is not None and old_ != writes.d[k_]:
                            fz_[k_] = old_
        if _IDX_DEBUG and writes.d and _IDX_DEBUG.split(":")[0] == str(getattr(self.lf.proto, "tid", None)):
            print("[freeze] commit at pc %s: %d writes, exec_slots %d, step_reads %s, frozen %d, stepper %x" % (
                self.lf.__dict__.get("cur_step_pc"), len(writes.d), len(self.__dict__.get("exec_slots") or ()),
                len(self.lf.__dict__.get("step_reads") or ()) if self.lf.__dict__.get("step_reads") is not None else None,
                len(self.__dict__.get("frozen") or ()), id(self) & 0xffffff), file=sys.stderr)
            kq_ = int(_IDX_DEBUG.split(":")[1])
            print("   slot %d: written %s, in exec_slots %s, frozen %s, disp_pc %s writer_pc %s" % (
                kq_, [v_ for k_, v_ in writes.d.items() if k_[1] == kq_],
                [k_[1] for k_ in (self.__dict__.get("exec_slots") or ()) if k_[1] == kq_],
                [v_ for k_, v_ in (self.__dict__.get("frozen") or {}).items() if k_[1] == kq_],
                self.lf.__dict__.get("disp_pc"), writer_pc), file=sys.stderr)
        self.gov.d.update(writes.d)
        dump = self.lf.dump
        for k, v in writes.d.items():
            if k[0] in dump.buf_loc and isinstance(k[1], int):
                dump.buf_patch[k] = v
            elif k[0] in dump.tid_of and k[0] not in self.lf.proto_arrays and                             isinstance(k[1], int) and isinstance(v, (int, float)) and not isinstance(v, bool):
                if len(dump.tab_patch) >= TAB_PATCH_MAX:
                    # Round 22: 15.1's junk decryptors on dead paths wrote
                    # millions of slots of other protos' arrays; the patch
                    # log (sent to the runtime for constants of code that
                    # never ran) then ate all memory. Keep the first
                    # TAB_PATCH_MAX, report the rest once.
                    if not getattr(dump, "tab_patch_overflow", False):
                        dump.tab_patch_overflow = True
                        hist = {}
                        for (tid_, _) in dump.tab_patch:
                            hist[tid_] = hist.get(tid_, 0) + 1
                        top = sorted(hist.items(), key=lambda kv: -kv[1])[:5]
                        print("[!] table patch log full (%d entries, DEVIRT_TAB_PATCH_MAX): later in-place writes of "
                              "never-run code are not sent to the runtime; busiest tables %s" % (TAB_PATCH_MAX, top),
                              file=sys.stderr)
                else:
                    dump.tab_patch[(dump.tid_of[k[0]], k[1])] = v

    def _shadow_keys(self):
        """The shadow registers read by a re-dispatching handler (an in-place
        decryptor: it writes the instruction arrays and steps the pc back,
        `_ -= 1` / `_ = _ - 1`): the decryption keys."""
        shadow = getattr(self, "shadow", {})
        keys = self._redispatch_reads(set(shadow))
        if keys and _D_SHADOW:
            print("[shadow] decryptor keys: %s" % sorted(shadow[k][0] for k in keys), file=sys.stderr)
        return keys

    def _local_value(self, loc, before):
        """The expression a local of the loop function holds at statement
        `before`: its declaration, or (15.1 second layout: `local p = B==14;
        if p then ... end p = B==94; if p then ...`) the last top-level
        assignment to it before that statement (DEVIRT_NO_MODE_ASSIGN=1: old)."""
        found = None
        for st in self.vm.inner_body[:before]:
            if st["type"] == "AstStatLocal":
                for k, v in enumerate(st["vars"]):
                    if v["location"] == loc and k < len(st["values"]):
                        found = st["values"][k]
            elif st["type"] == "AstStatAssign" and not os.environ.get("DEVIRT_NO_MODE_ASSIGN"):
                for k, v in enumerate(st["vars"]):
                    if v["type"] == "AstExprLocal" and v["local"]["location"] == loc and k < len(st["values"]):
                        found = st["values"][k]
        return found

    def initial(self):
        it = S.Interp(self.lf)
        cs, inner = self._fresh_scopes(None, it)
        pc = inner.lookup(self.pc_decl).vars[self.pc_decl]
        mode = inner.lookup(self.mode_decl).vars[self.mode_decl] if self.mode_decl else 0
        # Round 68: from a real executor dump the loop-function prologue reads
        # the initial pc from live VM state we do not have, so it evaluates to
        # None and the dispatch loop lifts to a bare `while true do end`. The
        # dump's execution trace records which pcs of this proto's array ran;
        # seed the walk at the lowest executed pc (the dispatch hub / entry) so
        # the handlers inline the way an offline lift resolves them. run_succ
        # and the facts walk then follow the recorded successors.
        if pc is None and not isinstance(pc, (int, float)):
            ex = self.lf.dump.executed.get(getattr(self.lf.proto, "tid", None))
            if ex:
                pc = min(ex)
                if os.environ.get("DEVIRT_INITIAL_DEBUG"):
                    print("[initial] seeded pc=%r from executed trace (%d pcs)" % (
                        pc, len(ex)), file=sys.stderr)
        ks = inner.lookup(self.vm.kstack_key) if self.vm.kstack_key else None
        locs = self._carried(inner)
        if locs:
            # a carried local indexes the registers: a stack pointer, whose
            # initial value is the frame size (the slots above: operand stack)
            self.lf.stack_base = min(v for _, v in locs)
        if _D_SHADOW and getattr(self, "shadow", None):
            print("[shadow-entry] " + ", ".join("%s=%r" % (nm, dict.get(inner.vars, k)) for k, (nm, _, _) in self.shadow.items()),
                  file=sys.stderr)
        if os.environ.get("DEVIRT_INITIAL_DEBUG"):
            print("[initial] proto t%s pc=%r mode=%r pc_decl=%r locs=%r ks=%r" % (
                getattr(self.lf.proto, "tid", "?"), pc, mode, self.pc_decl, locs,
                (ks.vars[self.vm.kstack_key] if ks else None)), file=sys.stderr)
        return State(mode, pc, ks.vars[self.vm.kstack_key] if ks else None, locs=locs,
                     shadow=self._shadow_vals(inner))

    def _carried(self, inner):
        """State.locs: the carried locals' current values."""
        out = []
        for k in sorted(self.carry):
            v = inner.vars.get(k)
            if not (isinstance(v, int) and not isinstance(v, bool)):
                raise Unsupported("symbolic value of a VM local carried between instructions (%r)" % (v,))
            out.append((k, v))
        return tuple(out)

    def _shadow_vals(self, inner):
        """State.shadow: the shadow registers whose value is a known number."""
        out = []
        for k in sorted(getattr(self, "shadow", {})):
            v = dict.get(inner.vars, k)
            if isinstance(v, Const):
                v = v.v
            if isinstance(v, int) and not isinstance(v, bool):
                out.append((k, v))
        return tuple(out)

    def _fresh_scopes(self, state, it):
        """Scopes at the top of the loop function, before the first loop;
        pc / mode / loop stack set from `state` (None: initial values)."""
        cs = Scope(self.cs.parent)
        cs.vars = dict(self.cs.vars)
        inner = Scope(cs)
        inner.vars["..."] = cs.vars["..."]
        self.lf.cur_scope = inner
        self.lf.in_prologue = True
        it.exec_block(self.vm.inner_body[:self.first_inner], inner)
        self.lf.in_prologue = False
        if not os.environ.get("DEVIRT_NO_LATE_LOCALS"):
            # loop-function locals declared between the dispatch loops (mode
            # tests `local L = B==y` after an earlier loop, then `L = B==z`):
            # declared here so the statements run after a loop's break can
            # assign them (the declaration itself is not re-run per state)
            for st in self.vm.inner_body[self.first_inner:]:
                if st["type"] == "AstStatLocal":
                    for v in st["vars"]:
                        if v["location"] not in inner.vars:
                            inner.vars[v["location"]] = None
        for k in getattr(self, "sp_outer", ()):
            if k not in inner.vars and k in cs.vars:
                inner.vars[k] = cs.vars[k]
        for k, v in getattr(self, "sticky", {}).items():
            if k in inner.vars and inner.vars[k] is None:
                inner.vars[k] = v
        for k, (nm, idx, init) in getattr(self, "shadow", {}).items():
            # the VM closure's constant at entry; a known number travels in
            # state.locs (set below); otherwise the pseudo-register. A key
            # local without a literal entry value (Round 26) keeps what the
            # prologue evaluated at entry
            if state is None:
                if init is not None:
                    inner.vars[k] = init
                else:
                    # (`local h = o[1]` runs in the VM closure's own scope,
                    # not in the loop function: copy its entry value in)
                    sc_ = inner.lookup(k)
                    inner.vars[k] = sc_.vars[k] if sc_ is not None else None
            else:
                inner.vars[k] = Reg(idx)
        for k in getattr(self, "vm_scratch", ()):
            # declared in the VM closure: a copy in the loop-function scope
            # so that handler reads/writes are logged (micro-op fusing)
            if k not in inner.vars:
                sc_ = inner.lookup(k)
                inner.vars[k] = sc_.vars[k] if sc_ is not None else None
        if state is not None:
            inner.lookup(self.pc_decl).vars[self.pc_decl] = state.pc
            if self.mode_decl:
                inner.lookup(self.mode_decl).vars[self.mode_decl] = state.mode
            if self.vm.kstack_key:
                inner.lookup(self.vm.kstack_key).vars[self.vm.kstack_key] = state.kstack
            for k, v in state.locs:
                inner.vars[k] = v
            for k, v in getattr(state, "shadow", ()):
                inner.vars[k] = v
            for k, v in getattr(state, "tops", ()):
                sc = inner.lookup(k)
                if sc is not None:
                    sc.vars[k] = v
        return cs, inner

    def run_once(self, state, decisions, tprefix):
        lf = self.lf
        lf.out = []
        lf.top_sum = None
        lf.nloop_ctx = None
        lf.loop_mark = None
        lf.pseudo_run = {}
        lf.tcount = 0
        lf.temp_prefix = tprefix
        lf.mutated = False
        lf.arr_changed = False      # Round 70: a proto-array write was actually applied with a new word this step
        lf.read_taint = False
        lf.jvals = dict(state.jregs) if state is not None else {}
        lf.jread = set()
        lf.live_dropped = []
        lf.ov_seq = {}
        lf.reg_reads = {}
        lf.stale_n = 0
        # one overlay per proto: Luraph's in-place decryptors dominate the code
        # they decrypt, so applying them in visiting order is what the VM does
        lf.ov_base = self.gov
        lf.ov = None
        lf.nil_crash = False
        lf.packs = dict(state.packs) if state is not None else {}
        lf.pack_copies = {}
        lf.pack_read = set()
        lf.new_tops = []
        it = S.Interp(lf)
        it.decisions = list(decisions)
        cs, inner = self._fresh_scopes(state, it)
        inner.vars = acc = _AccessLog(inner.vars)
        acc.shadow = getattr(self, "shadow", None) or None
        acc.lf = lf
        loop_i = None
        cache_key = (self._mode_cache_key(state.mode)
                     if state is not None and self._cache_mode_loop else None)
        if cache_key is not None:
            loop_i = self._mode_loop_cache.get(cache_key)
        if loop_i is None:
            for i, st, w in self.loops:
                if st is None or S.truthy(it.eval(self.conds[i], inner)):
                    loop_i = (i, st, w)
                    break
            if loop_i is not None and cache_key is not None:
                self._mode_loop_cache[cache_key] = loop_i
        if loop_i is None:
            raise Unsupported("mode %r selects no dispatch loop" % (state.mode,))
        i, st, w = loop_i
        pre_k = self.loop_pre.get(i, 0)
        if pre_k and st is not None:
            # statements of the mode branch that precede the dispatch loop (a
            # local the handlers use): run them in `inner` so the loop body and
            # the post-break tail below both see the values. When pre_k == 0
            # (the usual layout) this is a no-op and behaviour is unchanged.
            #
            # Round 69 (real-executor dump only): the mode-branch's register
            # restore (`pc, r.. = L388, ..`) assigns the pc from a carried
            # local that holds live VM state we do not have, so offline it is a
            # frozen constant. Run on every step it would clobber the walk's own
            # pc coordinate (seeded from the executed trace, advanced by the
            # handlers / run_succ) and pin the walk to one instruction. Keep the
            # other restores but preserve the walk's pc. Gated to real dumps
            # (root callee unknown AND an execution trace present) so normal
            # offline / from-dump lifts, where pc is authoritative live state,
            # are untouched.
            _rpc = state.pc if (RUN_SUCC and isinstance(state.pc, int)
                                and self.lf.dump.root_callee is None
                                and getattr(self.lf.dump, "executed", None)
                                and state.pc in self.lf.dump.executed.get(getattr(self.lf.proto, "tid", None), ())) else None
            it.exec_block(st["thenbody"]["body"][:pre_k], inner)
            if _rpc is not None:
                _psc = inner.lookup(self.pc_decl)
                if _psc is not None and _psc.vars.get(self.pc_decl) != _rpc:
                    _psc.vars[self.pc_decl] = _rpc
                    if _D_RUNSUCC:
                        print("[pc-keep] %s:%s: pc kept across the mode-branch register restore "
                              "(it would have reset to the carried live-state value)" % (state.mode, _rpc), file=sys.stderr)
        try:
            lf.last_op = (state.mode, it.eval(w["body"]["body"][0]["values"][0], inner))
        except Unsupported:
            lf.last_op = (state.mode, None)
        outcome = None
        lf.pseudo_run = {}
        try:
            try:
                body = w["body"]["body"]
                bsc = Scope(inner)
                lf.in_dispatch_read = True
                try:
                    it.exec_stmt(body[0], bsc)
                finally:
                    lf.in_dispatch_read = False
                it.exec_block(body[1:], bsc)
                # micro-op chains (`F=W` / `I=Z[H]` / `F=F[I];I=M[H];S=i[H]` /
                # `F[I]=S`): handlers that hand scratch values (registers,
                # operands, fresh tables) to the next instruction through a
                # loop-function local run as one step
                nfuse = 0
                fuse_pcs_ = {state.pc} if FUSE_REPEAT else None
                while self._fuses_next(it, inner, acc, w):
                    nfuse += 1
                    if FUSE_MAX and nfuse > FUSE_MAX:
                        raise Unsupported("micro-op chain does not end")
                    if fuse_pcs_ is not None:
                        # Round 42: the chain is back at an instruction it already ran: a loop.
                        # The step ends here; the loop is a cycle of states like any other
                        sc_ = inner.lookup(self.pc_decl)
                        pc_ = sc_.vars.get(self.pc_decl) if sc_ is not None else None
                        if type(pc_) is int:
                            if pc_ in fuse_pcs_:
                                break
                            fuse_pcs_.add(pc_)
                    acc.recent = set()
                    acc.rreads = set()
                    if lf.new_tops:
                        self._settle_tops(cs)
                    bsc = Scope(inner)
                    lf.in_dispatch_read = True
                    try:
                        it.exec_stmt(body[0], bsc)
                    finally:
                        lf.in_dispatch_read = False
                    it.exec_block(body[1:], bsc)
                outcome = ("next",)
            except BreakSig:
                # rest of the loop's if-body, then the following statements
                try:
                    if st is not None:
                        it.exec_block(st["thenbody"]["body"][pre_k + 1:], Scope(inner))
                    it.exec_block(self.vm.inner_body[i + 1:], inner)
                    outcome = ("ret", Multi([]))
                except YieldSig:
                    outcome = ("next",)
        except VMCrash:
            return it, Crash()
        except Unsupported as e:
            # A run that took a branch and then fails on a concrete nil (an
            # in-place decryptor reading past the end of the code arrays:
            # bit32.bxor(nil, k); indexing nil; comparing nil) would raise
            # the same error in the real VM: that path never continues. It is
            # a Crash of this path only, so the other paths of the instruction
            # (the real code) still get lifted. Typical case: a lazy operand
            # decoder, a conditional jump fused after it, and a junk branch
            # into a bogus decrypt-ahead instruction (KaitunLevi).
            # DEVIRT_NO_NIL_CRASH=1: old behaviour (the whole instruction fails).
            if NIL_CRASH and it.dlog and _concrete_nil_error(e):
                lf.nil_crash = True
                return it, Crash()
            # Cut-off (user-requested): on a REAL-executor dump, a decided-path
            # instruction we cannot model must not abort the whole lift. Skip it
            # (leave a hole) and continue along the recorded execution trace, so
            # the downstream functions still lift instead of nothing past the
            # first unliftable op. DEVIRT_NO_SKIP_ERR=1 restores the old raise.
            if (RUN_SUCC and not it.dlog and lf.dump._real_dump_gate()
                    and not os.environ.get("DEVIRT_NO_SKIP_ERR")):
                try:
                    cur_pc = inner.lookup(self.pc_decl).vars[self.pc_decl]
                except Exception:
                    cur_pc = None
                tid = getattr(lf.proto, "tid", None)
                nx = lf.dump.run_successor(lf.proto, cur_pc) if isinstance(cur_pc, int) else None
                if (isinstance(cur_pc, int) and isinstance(nx, int) and nx != cur_pc
                        and cur_pc in lf.dump.executed.get(tid, ())):
                    try:
                        it.emit(CallStmt(None, Opaque("hole", "_devirt_skipped"),
                                         Multi([Const(str(e)[:60])])))
                    except Exception:
                        pass
                    inner.lookup(self.pc_decl).vars[self.pc_decl] = nx
                    lf.__dict__["skipped_errs"] = lf.__dict__.get("skipped_errs", 0) + 1
                    outcome = ("next",)
                    if _D_RUNSUCC:
                        print("[skip-err] skipped pc %s (%s) -> run_succ %s"
                              % (cur_pc, str(e)[:50], nx), file=sys.stderr)
                else:
                    raise
            else:
                raise
        except ReturnSig as r:
            if self.vm.post is None:
                outcome = ("ret", r.values)
            else:
                outcome = ("ret", self.post_return(it, cs, r.values))
        if outcome[0] == "ret" and outcome is not None and len(outcome) == 2 and outcome[1] is None:
            outcome = ("ret", Multi([]))
        if outcome[0] == "ret":
            m = outcome[1] if isinstance(outcome[1], Multi) else Multi([outcome[1]])
            outcome = ("ret", Multi([lf.value_of(x) if not isinstance(x, SymList) else x for x in m.items], m.tail))
        self._note_access(acc)
        if outcome[0] == "next":
            def get(k):
                return inner.lookup(k).vars[k]
            locs = self._carried(inner)
            sb = lf.stack_base
            if sb is not None and locs:
                # operand stack slots: a value stays known while it is on the
                # stack (reads peek, they don't consume it); above the top it is dead
                top = max(v for _, v in locs)
                jr = tuple(sorted(((k, v) for k, v in lf.jvals.items() if (k not in lf.jread or k in lf.state_regs or k in _keep_regs(lf))
                                  and not (isinstance(k, int) and k > top)), key=_jkey))
            else:
                jrd = _jread(lf, get(self.pc_decl))
                jr = tuple(sorted(((k, v) for k, v in lf.jvals.items() if k not in jrd or k in lf.state_regs or k in _keep_regs(lf)), key=_jkey))
            tops = ()
            if lf.new_tops:
                self._settle_tops(cs)
                ids = {id(t) for t in lf.new_tops}
                tops = tuple(sorted((k, v) for sc in (cs, inner) for k, v in dict.items(sc.vars)
                                    if isinstance(v, RegTop) and id(v) in ids))
            nxt = State(get(self.mode_decl) if self.mode_decl else 0, get(self.pc_decl), get(self.vm.kstack_key) if self.vm.kstack_key else None,
                        jr, None, lf.state_packs(), locs, tops, shadow=self._shadow_vals(inner))
            return it, Next(nxt)
        return it, Ret(outcome[1])

    def _settle_tops(self, cs):
        """The top local a handler set after a multret copy (`G=F+I`, I
        counting the varargs; `G=y`): the register top."""
        base = self.cs.vars
        for top in self.lf.new_tops:
            tails = (top.tail, getattr(top, "src_tail", None))
            for k, v in list(dict.items(cs.vars)):
                if v is not base.get(k) and isinstance(v, Expr) and not isinstance(v, RegTop) and \
                        any(isinstance(x, TailCount) and any(x.tail is t for t in tails if t is not None)
                            for x in walk_expr(v)):
                    cs.vars[k] = top

    def _scratch_decls(self):
        """Loop-function locals declared without a value before the loops
        (`local r,t,F,y,S,B,p,I,h`): handlers' scratch space."""
        sc = getattr(self, "_scratch", None)
        if sc is None:
            sc = set()
            for st in self.vm.inner_body[:self.first_inner]:
                if st["type"] == "AstStatLocal" and not st["values"]:
                    sc.update(v["location"] for v in st["vars"])
                elif st["type"] == "AstStatLocal" and len(st["vars"]) > len(st["values"]) and \
                        st["values"][-1]["type"] not in ("AstExprCall", "AstExprVarargs") and \
                        not os.environ.get("DEVIRT_NO_V149_SCRATCH"):
                    # v14.9: `local P,t,p,e,V,Q=h[24](l),1.0,(h[38]())`: e, V, Q start nil
                    sc.update(v["location"] for v in st["vars"][len(st["values"]):])
            sc |= getattr(self, "vm_scratch", set())
            sc -= self.fixed_decls
            sc -= set(self.lf.special)
            self._scratch = sc
        return sc

    def _handler_reads_first(self, w, op, conc=None):
        """Scratch locals the handler of opcode `op` (dispatch loop w) may
        read before writing them (static, conservative over its branches)."""
        cache = self.__dict__.setdefault("_hrf", {})
        key = (id(w), op, conc is not None)
        if key in cache:
            return cache[key]
        scratch = self._scratch_decls()
        # Round 34: the answer is a property of the VM's source unless an opaque predicate
        # was decided on this function's state (conc): shared by every stepper of the VM
        vkey = (id(w), op, frozenset(scratch), self.pc_decl)
        vmemo = None if os.environ.get("DEVIRT_NO_VM_MEMO") else self.vm.__dict__.setdefault("_hrf_memo", {})
        if vmemo is not None and vkey in vmemo:
            cache[key] = vmemo[vkey]
            return cache[key]
        used_conc = [False]
        body = w["body"]["body"]
        uname = body[0]["vars"][0]["location"] if body[0]["type"] == "AstStatLocal" else None
        if body[0]["type"] == "AstStatAssign" and body[0]["vars"] and \
                body[0]["vars"][0]["type"] == "AstExprLocal" and not os.environ.get("DEVIRT_NO_ASSIGN_OPCODE"):
            # the opcode fetched into a declared local (`j=x[KW]`, realkidanhdomixi;
            # `l,z=C[u]`, kaigod)
            uname = body[0]["vars"][0]["local"]["location"]
        # 15.1 second layout: `local b = op >= 13; if b then` (see vmmap._op_aliases)
        aliases = {}
        if uname and not os.environ.get("DEVIRT_NO_ALIAS_DISPATCH"):
            # (Round 34: memoized on the VM model, 17% of a big walk went into this scan)
            am_ = self.vm.__dict__.setdefault("_op_alias_memo", {})
            ak_ = (id(w), repr(uname))
            if ak_ not in am_:
                am_[ak_] = (w, vmmap._op_aliases(w["body"], None, uname))
            aliases = am_[ak_][1]

        def ev(c):
            r = ev0(c)
            if r is None and conc is not None and not _tests_local(c, uname):
                # v14.9 opaque predicates (`if h[25]==h[36] then <junk> else
                # <opcode tree>`): evaluated on the VM's concrete state
                used_conc[0] = True
                r = conc(c)
            return r

        def ev0(c):
            c = vmmap.ungroup(c)
            t = c["type"]
            if t == "AstExprLocal" and aliases:
                a = aliases.get(c["local"]["location"])
                return None if a is None else ev0(a)
            if t == "AstExprUnary" and c["op"] == "Not":
                r = ev0(c["expr"])
                return None if r is None else not r
            if t != "AstExprBinary":
                return None
            l, r, o = vmmap.ungroup(c["left"]), vmmap.ungroup(c["right"]), c["op"]
            if l["type"] == "AstExprLocal" and l["local"]["location"] == uname and r["type"] == "AstExprConstantNumber":
                k = r["value"]
            elif r["type"] == "AstExprLocal" and r["local"]["location"] == uname and l["type"] == "AstExprConstantNumber":
                k = l["value"]
                o = {"CompareLt": "CompareGt", "CompareGt": "CompareLt",
                     "CompareLe": "CompareGe", "CompareGe": "CompareLe"}.get(o, o)
            else:
                return None
            f = {"CompareLt": op < k, "CompareLe": op <= k, "CompareGt": op > k, "CompareGe": op >= k,
                 "CompareEq": op == k, "CompareNe": op != k}.get(o)
            return f

        reads = set()
        written = set()
        pure = [True]       # only assigns scratch locals (and the pc)

        def rd(e):
            for n in iter_nodes(e):
                if n.get("type") == "AstExprLocal":
                    k = n["local"]["location"]
                    if k in scratch and k not in written:
                        reads.add(k)

        def block(stmts):
            for st in stmts:
                t = st["type"]
                if t == "AstStatIf":
                    r = ev(st["condition"])
                    if r is None:
                        rd(st["condition"])
                        rd(st["thenbody"])
                        if st.get("elsebody"):
                            rd(st["elsebody"])
                        continue
                    b = st["thenbody"] if r else st.get("elsebody")
                    if b is not None:
                        block(b["body"] if b["type"] == "AstStatBlock" else [b])
                elif t == "AstStatAssign":
                    if not all(v["type"] == "AstExprLocal" and v["local"]["location"] in scratch
                               for v in st["vars"]):
                        pure[0] = False
                    elif any(v["local"]["location"] == self.pc_decl for v in st["vars"]) and \
                            not os.environ.get("DEVIRT_FUSE_JUMPS"):
                        # a jump (`pc = if r then a else b`): control flow,
                        # not a micro-op; fusing it runs the script's own
                        # loops inside one instruction (realkidanhdomixi)
                        pure[0] = False
                    for v in st["values"]:
                        rd(v)
                    for v in st["vars"]:
                        if v["type"] != "AstExprLocal":
                            rd(v)
                    for v in st["vars"]:
                        if v["type"] == "AstExprLocal":
                            written.add(v["local"]["location"])
                elif t == "AstStatBlock":
                    block(st["body"])
                elif t == "AstStatLocal" and not os.environ.get("DEVIRT_NO_V149_SCRATCH") and \
                        all(vmmap.ungroup(v)["type"] in ("AstExprConstantNumber", "AstExprConstantBool",
                                                         "AstExprConstantNil", "AstExprConstantString")
                            for v in st["values"]):
                    # v14.9: `local v = (181)` before the opcode tree (an
                    # opaque-predicate helper, not VM state)
                    continue
                elif t == "AstStatCompoundAssign" and st["var"]["type"] == "AstExprLocal" and \
                        st["var"]["local"]["location"] == self.pc_decl:
                    rd(st)
                else:
                    pure[0] = False
                    rd(st)
        block(body[1:])
        cache[key] = (reads, pure[0] and bool(written))
        if vmemo is not None and not used_conc[0]:
            vmemo[vkey] = cache[key]
        return cache[key]

    def _fuses_next(self, it, inner, acc, w):
        """The next instruction reads a scratch local this step wrote."""
        if self.mode_decl and inner.lookup(self.mode_decl) is not None:
            pass
        # what the instruction that just ran wrote (not everything the chain
        # wrote so far: VM state locals written once would fuse every later
        # handler that reads them, an endless chain - kaigod)
        # DEVIRT_FUSE_MODE: accum (default: everything the chain wrote; new.lua
        # needs values handed over several steps), recent (the last
        # instruction's writes), consume (written and not read since).
        # Experimental alternatives; both change new.lua's output.
        acc.pending = (acc.pending - acc.rreads) | acc.recent
        mode = os.environ.get("DEVIRT_FUSE_MODE", "accum")
        src = acc.written if mode == "accum" else acc.recent if mode == "recent" else acc.pending
        wrote = set(src) & self._scratch_decls()
        wrote.discard(self.pc_decl)
        if not wrote:
            return False
        # a generic-for prep (TFORPREP) jumping to its TFORLOOP: kept
        # apart, the loop recognizer needs the prep / header split
        # (Round 42: only the statements added since the last look; the whole list was scanned
        # at every round of a chain)
        out_ = self.lf.out
        gi_ = self.__dict__.get("_gi_seen")
        if gi_ is None or gi_[0] is not out_ or gi_[1] > len(out_):
            gi_ = self._gi_seen = [out_, 0, False]
        if not gi_[2]:
            for x in out_[gi_[1]:]:
                if isinstance(x, Assign) and isinstance(x.value, GenIter):
                    gi_[2] = True
                    break
        gi_[1] = len(out_)
        if gi_[2]:
            return False
        try:
            op = it.eval(w["body"]["body"][0]["values"][0], inner)
        except Unsupported:
            return False
        if not isinstance(op, int) or isinstance(op, bool):
            return False
        conc = None
        if not os.environ.get("DEVIRT_NO_V149_SCRATCH"):
            def conc(c):
                try:
                    v = S.Interp(self.lf).eval(c, inner)
                except Exception:
                    return None
                if v is None or v is False:
                    return False
                if v is True or (isinstance(v, (int, float)) and not isinstance(v, bool)) or isinstance(v, bytes):
                    return True
                return None
        reads, pure = self._handler_reads_first(w, op, conc)
        if os.environ.get("DEVIRT_FUSE_DEBUG"):
            print("[fuse] pc", inner.lookup(self.pc_decl).vars[self.pc_decl], "op", op, "wrote", wrote,
                  "reads", reads, "pure", pure, file=sys.stderr)
        return bool(reads & wrote) or pure

    def _note_access(self, acc):
        """Collect which prologue locals handlers read first / write; a new
        carried local (see __init__) sets `new_carry`."""
        if STICKY_VARARG:
            # Luraph 14.9 packs the varargs once at function entry
            # (`B, Z = pack(...)`) into scratch locals that VARARG reads many
            # instructions later: keep them for every later instruction
            sticky = self.__dict__.setdefault("sticky", {})
            for k in acc.written:
                if k in sticky:
                    continue
                v = dict.get(acc, k)
                if _vararg_derived(v):
                    sticky[k] = v
                    if os.environ.get("DEVIRT_STICKY_DEBUG"):
                        print("[sticky]", k, type(v).__name__, file=sys.stderr)
        if getattr(self, "no_carry", False):
            return
        self.read_first |= acc.read_first
        self.written |= acc.written
        for k in (self.read_first & self.written & self.sp_cands) - self.carry - self.not_carried - self.fixed_decls:
            v = dict.get(acc, k)
            if k in self.lf.special or not (isinstance(v, int) and not isinstance(v, bool)):
                self.not_carried.add(k)
                continue
            self.carry.add(k)
            self.new_carry = True

    def post_return(self, it, cs, values):
        """The handler returned from the protected function: run the code after it."""
        vals = it.adjust(values, 4)
        ps = Scope(cs)
        names = self.vm.tstat["vars"]
        ps.vars[names[0]["location"]] = True
        for v, x in zip(names[1:], vals):
            ps.vars[v["location"]] = x
        try:
            it.exec_block(self.vm.post, ps)
        except ReturnSig as r:
            return r.values
        return Multi([])

    def _reverts(self, ov, state):
        """Does this path put most of the slots it writes back to their dumped words?"""
        if ov is None or not ov.d:
            return False
        lf = self.lf
        gov, tid_of, tables = self.gov.d, lf.dump.tid_of, lf.dump.tables
        n = rv = 0
        for k, v in ov.d.items():
            if k[0] not in lf.proto_arrays or not isinstance(k[1], int) or k[1] == state.pc:
                continue
            n += 1
            cur = gov.get(k, _NOSLOT)
            if cur is _NOSLOT or cur == v:
                continue
            tid = tid_of.get(k[0])
            if tid is not None and tables[tid].get(k[1]) == v:
                rv += 1
        return rv >= REVERT_MIN and rv * 2 > n

    def step(self, state, tprefix):
        """All paths of one instruction -> Node tree (REVERT_GUARD: a step that undoes a range
        decryption is made again without those writes)."""
        lf = self.lf
        lf.revert_suppress = False
        if not REVERT_GUARD:
            return self._step_paths(state, tprefix)
        try:
            try:
                return self._step_paths(state, tprefix)
            except _RevertRetry:
                pass
            except Unsupported:
                if not self._reverts(getattr(lf, "ov", None), state):
                    raise
            lf.revert_suppress = True
            lf.revert_steps = getattr(lf, "revert_steps", 0) + 1
            if _D_PATCH or _D_SHADOW:
                print("[revert] %s:%s: its writes put a decrypted range back to the dumped words; stepped again "
                      "without them" % (state.mode, state.pc), file=sys.stderr)
            return self._step_paths(state, tprefix)
        finally:
            lf.revert_suppress = False

    def _step_paths(self, state, tprefix):
        if _JV_DEBUG and state.pc in _JV_DEBUG[0]:
            print("[jv] step %s:%s jregs %s; jump_regs has it %s, state_regs %s, no_jump %s, jread %s" % (
                state.mode, state.pc, {k_: v_ for k_, v_ in state.jregs if k_ in _JV_DEBUG[1]},
                [r_ in self.lf.jump_regs for r_ in _JV_DEBUG[1]], [r_ in self.lf.state_regs for r_ in _JV_DEBUG[1]],
                [r_ in self.lf.__dict__.get("no_jump_regs", ()) for r_ in _JV_DEBUG[1]],
                [r_ in self.lf.jread for r_ in _JV_DEBUG[1]]), file=sys.stderr)
        if not EXEC_FREEZE:
            lf_ = self.lf
            prev_ = lf_.__dict__.get("disp_state")
            lf_.disp_state = (state.mode, state.pc)
            if STALE_UNDO:
                self.__dict__.setdefault("walk_reached", set()).add(lf_.disp_state)
            try:
                return self._step_paths0(state, tprefix)
            finally:
                lf_.disp_state = prev_
        # Round 51: which instruction slots this dispatch read (they "ran" with those words)
        lf = self.lf
        prev_ = (lf.__dict__.get("disp_pc"), lf.__dict__.get("step_reads"))
        lf.disp_pc, lf.step_reads = state.pc, set()
        lf.frozen = self.__dict__.get("frozen")
        try:
            return self._step_paths0(state, tprefix)
        finally:
            if lf.step_reads:
                self.__dict__.setdefault("exec_slots", set()).update(lf.step_reads)
            lf.disp_pc, lf.step_reads = prev_

    def _step_paths0(self, state, tprefix):
        """All paths of one instruction -> Node tree. Decoders re-dispatch."""
        for _ in range(8):
            paths = []
            writes = None
            have_writes = False
            first_ok = True
            nil_paths = 0
            extra = []
            path_ovs = []       # (Round 34) per path: (its overlay or None, feasible under the walk's facts)
            drops_by_ov = {}    # (Round 34, LIVE_VOTE) id(path overlay) -> writes the frozen-slot rule dropped
            seq_by_ov = {}      # (Round 34f, PATH_REWRITE) id(path overlay) -> {slot: [values written, in order]}
            path_ocs = []       # (Round 34f, HELD_WRITES) the outcome of each path_ovs entry
            held = []
            dec0 = list(getattr(self, "_dec0", None) or ())
            todo = [dec0]
            while todo:
                dec = todo.pop()
                it, oc = self.run_once(state, dec, tprefix)
                if self.lf.ov is not None and getattr(self.lf, "ov_seq", None):
                    seq_by_ov[id(self.lf.ov)] = self.lf.ov_seq
                if self.lf.ov is not None and getattr(self.lf, "live_dropped", None):
                    drops_by_ov[id(self.lf.ov)] = list(self.lf.live_dropped)
                self.lf.refresh_closures()
                if len(paths) > 64:
                    if os.environ.get("DEVIRT_PATHS_DEBUG"):
                        import ir as _ir
                        print("[paths] state %r: %d paths" % (getattr(state, "pc", None), len(paths)), file=sys.stderr)
                        for st_ in paths[2][2][:30]:
                            print("   out: " + _ir.fmt_stmt(st_)[:200], file=sys.stderr)
                        for tk, dl, _o, _oc in paths[:6]:
                            print("   path " + " | ".join("%s=%s" % (_ir.fmt_expr(d[2]) if not isinstance(d[2], (bool, int, float, str, type(None))) else repr(d[2]), d[3]) for d in dl)[:600], file=sys.stderr)
                    raise Unsupported("too many paths in one instruction")
                taken = [d[3] for d in it.dlog]
                for j in range(len(dec), len(taken)):
                    todo.append(taken[:j] + [not taken[j]])
                mark = getattr(self.lf, "loop_mark", None)
                if mark is not None:
                    # a native loop's body/exit replayed from the start of the
                    # instruction: keep what follows the loop point only (the
                    # code before it is in the loop's prep/body states)
                    np_ = len(dec0)
                    if [d[3] for d in it.dlog[:np_]] != dec0:
                        raise Unsupported("native loop replay took another path")
                    dl = [(a, pos - mark, c, d) for a, pos, c, d in it.dlog[np_:]]
                    paths.append((taken[np_:], dl, list(self.lf.out)[mark:], oc))
                else:
                    paths.append((taken, it.dlog, list(self.lf.out), oc))
                if not getattr(self.lf, "nil_crash", False):
                    self.lf.infeasible_soft = False
                    path_ovs.append((self.lf.ov, (not FEASIBLE_ONLY) or self.lf.cur_facts is None
                                     or _path_feasible(self.lf, paths[-1])))
                    path_ocs.append((oc, self.lf.infeasible_soft))
                if getattr(self.lf, "nil_crash", False):
                    nil_paths += 1
                elif FEASIBLE_WRITES and have_writes and not first_ok and self.lf.ov is not None                         and _path_feasible(self.lf, paths[-1]):
                    # Round 33: the first path took a branch the facts rule out (an opaque
                    # predicate on a key: `if z == K`), this one did not: where both patched
                    # the same slot this path's value is the instruction that really runs
                    # (first path wins was the old rule; DEVIRT_FEASIBLE_WRITES=0)
                    if writes is not None:
                        extra.insert(0, writes)
                    writes = self.lf.ov
                    first_ok = True
                elif not have_writes:
                    writes = self.lf.ov
                    have_writes = True
                    first_ok = (not FEASIBLE_WRITES) or _path_feasible(self.lf, paths[-1])
                elif ALL_PATH_WRITES and self.lf.ov is not None:
                    # a later path's own writes (e.g. a decrypt-ahead
                    # instruction fused after a conditional jump on that
                    # path only): commit them too, except slots another path
                    # wrote differently
                    extra.append(self.lf.ov)
            if nil_paths and nil_paths == len(paths):
                raise Unsupported("every path of the instruction fails on a nil value")
            if FEASIBLE_ONLY and self.lf.cur_facts is not None and len(path_ovs) > 1 and \
                    any(f_ for _, f_ in path_ovs) and not all(f_ for _, f_ in path_ovs):
                # Round 34: only the paths the walk's facts allow commit their in-place writes.
                # A path the facts rule out (the junk side of `if z + K == C then <decryptor>
                # ...`) used to commit its decryptor whenever the allowed path wrote nothing
                # itself (samplesecond _surfaceRouteGoal: "allocation limit (register 22900)").
                # DEVIRT_FEASIBLE_ONLY=0 = old.
                good_ = [o_ for o_, f_ in path_ovs if f_ and o_ is not None]
                writes = good_[0] if good_ else None
                extra = good_[1:]
                if HELD_WRITES:
                    held = [(oc_, o_) for (o_, f_), (oc_, soft_) in zip(path_ovs, path_ocs)
                            if not f_ and soft_ and o_ is not None and o_.d and isinstance(oc_, Next)]
            elif LOOKAHEAD_CONFLICT and self.lf.cur_facts is None and len(path_ovs) > 1 and \
                    any(o_ is not None and o_.d for o_, _ in path_ovs):
                # ... and a look-ahead step (no facts) of a branch with in-place writes on some
                # path commits nothing: the walk steps the state itself, with its facts.
                self.lf.fact_wanted = True
                writes, extra = None, []
            if LOOKAHEAD_CONFLICT and extra and writes is not None and self.lf.cur_facts is None                     and _paths_conflict(writes, extra):
                # Round 34: a look-ahead step (Program._skip_empty, no walk facts) of a branch
                # whose two sides each decrypt the same slots differently (`if h == K then
                # <decryptor A> else <decryptor B>`, one of them junk): which side is real is
                # what the facts decide. Committed here, the first path's decryptor won and
                # marked itself done before the walk stepped the state with its facts
                # (samplesecond _runFountainPipe: "allocation limit (register 1573117)").
                # Nothing is committed; the walk steps the state itself.
                # DEVIRT_LOOKAHEAD_CONFLICT=0 = old.
                self.lf.fact_wanted = True
                writes, extra = None, []
            if extra:
                writes = _merge_path_writes(writes, extra, seq_by_ov)
            if LIVE_VOTE and writes is not None and drops_by_ov:
                # Round 34: a range decryptor most of whose slots are NOT frozen is a real one;
                # the few frozen slots in its range were garbage the facts-off walk happened to
                # step without an error (samplesecond moneyValue: slots 45-47 of a 31-slot
                # range; "compare None", "allocation limit"). Their writes are applied after
                # all, the slots leave the frozen set and the walk is repeated.
                # DEVIRT_LIVE_VOTE=0 = old.
                dr_ = [d_ for o_ in [writes] + list(extra or []) for d_ in drops_by_ov.get(id(o_), ())]
                if not dr_ and len(drops_by_ov) == 1:
                    dr_ = list(next(iter(drops_by_ov.values())))
                napp_ = sum(1 for k_ in writes.d if isinstance(k_[1], int) and k_[1] != state.pc)
                if dr_ and napp_ >= 8 and napp_ >= 3 * len(dr_):
                    lp_ = getattr(self.lf, "live_pcs", None)
                    for k_, v_, b_ in dr_:
                        writes.set(k_, v_, b_)
                        if lp_ is not None:
                            lp_.discard(k_[1])
                    self.lf.live_unfrozen = True
                    if _D_PATCH or _D_SHADOW:
                        print("[live-vote] pc %s: %d slots written, %d frozen writes applied after all (pcs %s)"
                              % (state.pc, napp_, len(dr_), sorted({k_[1] for k_, _, _ in dr_})[:12]), file=sys.stderr)
            if REVERT_GUARD and not self.lf.revert_suppress and any(
                    o_ is not None and self._reverts(o_, state) for o_, _ in path_ovs):
                raise _RevertRetry()
            if writes is not None:
                # commit this instruction's in-place writes (decryption) once
                if writes.d and os.environ.get("DEVIRT_WRITES_LOG"):
                    # research (Round 39d): DEVIRT_WRITES_LOG=<pid,pid|all>: which instruction slots
                    # each instruction of these protos rewrites (a block decryptor shows its range)
                    pid_ = str(self.lf.dump.pid_of_table.get(getattr(self.lf.proto, "tid", None)))
                    if os.environ["DEVIRT_WRITES_LOG"] == "all" or pid_ in os.environ["DEVIRT_WRITES_LOG"].split(","):
                        per_ = {}
                        for k_, v_ in writes.d.items():
                            if isinstance(k_[1], int):
                                per_.setdefault(k_[0], []).append((k_[1], v_))
                        parts_ = []
                        for n_, (a_, lst_) in enumerate(sorted(per_.items(), key=lambda kv: min(x_[0] for x_ in kv[1]))):
                            lst_.sort()
                            if lst_[-1][0] > 4000:
                                parts_.append("buffer/other: %d slots" % len(lst_))
                            elif len(lst_) <= 14:
                                parts_.append("arr%d " % n_ + " ".join("%d=%s" % x_ for x_ in lst_))
                            else:
                                parts_.append("arr%d pcs %d..%d (%d)" % (n_, lst_[0][0], lst_[-1][0], len(lst_)))
                        print("[writes] pid %s at %s:%s op %s keys %s -> %s" % (
                            pid_, state.mode, state.pc, getattr(self.lf, "last_op", None),
                            [v_ for _, v_ in (getattr(state, "shadow", None) or ())], "; ".join(parts_)),
                              file=sys.stderr)
                self.commit_writes(writes)
            if len(paths) == 1 and not paths[0][2] and isinstance(paths[0][3], Next) \
                    and self.lf.mutated and paths[0][3].state.pc == state.pc \
                    and not paths[0][3].state.nloop and not state.nloop \
                    and not (self.lf.dump._real_dump_gate() and not self.lf.arr_changed):
                # a decoder rewrote this instruction: dispatch it again.
                # Round 70 (real-executor dump only): but not when every write this step was
                # dropped by the executed/live freeze (the dumped word is already the decoded
                # one, so re-dispatching re-runs the same decoder forever: hub #9's 103:11225).
                # The handler then returns Next(same pc) once and the walk treats it as an
                # ordinary self-edge (run_succ can advance it).
                state = paths[0][3].state
                continue
            if os.environ.get("DEVIRT_REDISPATCH_DEBUG") and self.lf.mutated:
                print("[redispatch] %s:%s not re-dispatched: paths=%d stmts=%s outcome=%s next_pc=%s" % (
                    state.mode, state.pc, len(paths), [len(p_[2]) for p_ in paths],
                    type(paths[0][3]).__name__, getattr(getattr(paths[0][3], "state", None), "pc", None)), file=sys.stderr)
                for st_ in paths[0][2][:6]:
                    print("    out: " + fmt_stmt(st_)[:160], file=sys.stderr)
            node = build_tree(paths, 0, 0)
            node.op = self.lf.last_op
            for oc_, o_ in held:
                # (committed when the walk's facts come to allow the path, where the slot still
                # holds what it held now: another decryptor may have done the same work since)
                oc_.held = (o_, {k_: self.gov.d.get(k_, _NOSLOT) for k_ in o_.d})
            return node
        raise Unsupported("instruction keeps re-decoding itself")


OUTER_SP = not os.environ.get("DEVIRT_NO_OUTER_SP")
TRACE_KEY = os.environ.get("DEVIRT_TRACE_KEY")     # research: print the walk at one mode:pc
HOLD_PROTOS = not os.environ.get("DEVIRT_NO_HOLD_PROTOS")     # Lifter.holdable
STALE_READS = not os.environ.get("DEVIRT_NO_STALE_READS")     # Lifter._keep_old_reads
STALE_BASE = 900000     # copy registers of _keep_old_reads (above any frame)
OUTER_SP_REQUESTS = bool(os.environ.get("DEVIRT_OUTER_SP_REQUESTS"))   # also in request walks (slower; the lift decodes their constants live)
_OUTER_SP_FAILED = {}   # (script, proto tid) -> False: its try failed (lift rounds re-read the dump)
OUTER_SP_RESTARTS = int(os.environ.get("DEVIRT_OUTER_SP_RESTARTS", 400))   # a stack VM finds its return slots one by one
OUTER_SP_WALK_MAX = int(os.environ.get("DEVIRT_OUTER_SP_MAX", 16000))   # states of such a try before giving up
EMPTY_MEMO = not os.environ.get("DEVIRT_NO_EMPTY_MEMO")
NIL_CRASH = os.environ.get("DEVIRT_NO_NIL_CRASH") != "1"
_NIL_ERR = re.compile(r"NoneType|index nil|compare None|compare .* None$|of nil|on nil|for loop limit|allocation limit"
                      r"|arith on non-numeric string constant")
ARITH_STR_CRASH = os.environ.get("DEVIRT_ARITH_STR_CRASH", "1") != "0"
_ARITH_OPS = ("Add", "Sub", "Mul", "Div", "FloorDiv", "Mod", "Pow")


ALL_PATH_WRITES = os.environ.get("DEVIRT_FIRST_PATH_WRITES") != "1"
FEASIBLE_WRITES = os.environ.get("DEVIRT_FEASIBLE_WRITES", "1") not in ("0", "")


def _path_feasible(lf, path):
    """False when one of the path's branch decisions contradicts what the facts say (the walk's
    facts for this state, if any, plus the path's own statements up to the branch)."""
    taken, dlog, out, oc = path
    lf.infeasible_soft = False
    try:
        f = dict(getattr(lf, "cur_facts", None) or {})
        done = 0
        for d in dlog:
            pos, cond, dec = d[1], d[2], d[3]
            if not isinstance(pos, int) or pos < done:
                return True
            for st_ in out[done:pos]:
                if isinstance(st_, (Assign, CallStmt)):
                    apply_stmt_facts(st_, f, lf)
            done = pos
            if isinstance(cond, Expr):
                v = truth_of(eval_fact(cond, f))
                if v is not None and bool(v) != bool(dec):
                    # (HELD_WRITES: "soft" = the script's own test of a register the facts only
                    # know the truthiness of, a fact of the path that led here; an opaque
                    # predicate tests a computed constant or a comparison)
                    c_ = cond
                    while isinstance(c_, Un) and c_.op == "Not":
                        c_ = c_.a
                    ff_ = f.get(c_.n) if isinstance(c_, Reg) else None
                    lf.infeasible_soft = bool(ff_ is not None and ff_[0] in ("t", "f") and (len(ff_) == 1 or ff_[1] is _NOT_NAN))
                    return False
    except Exception:       # noqa: BLE001 (a feasibility guess must never stop a step)
        return True
    return True


LOOKAHEAD_CONFLICT = os.environ.get("DEVIRT_LOOKAHEAD_CONFLICT", "1") not in ("0", "")
# Round 34f: FEASIBLE_ONLY judges a path by the facts of the state's FIRST arrival. A state first
# reached with `r1` false and later with r1 unknown (`m = a and a.b; ... if m then <decryptor>
# ...`) lost the decryptor of its r1-true side for good: the facts allowed that side later, the
# state is not stepped again, and the side's code was walked from its encrypted words
# (samplesecond: `return "Instance", r45`, "allocation limit (register 5939)"). The writes of
# a path the facts rule out now wait on the path's outcome and are committed when the walk
# first follows it. Only for a path ruled out by the script's own test of a register whose
# truthiness alone is known (`if r1`, r1 false on the path that came first): the junk side of
# an opaque predicate (a comparison, a `not not x` temp) stays dropped, a later junk path that
# blurs the facts must not bring its decryptor back. DEVIRT_HELD_WRITES=0 = old.
HELD_WRITES = os.environ.get("DEVIRT_HELD_WRITES", "1") not in ("0", "")
_NOSLOT = object()
# Round 34f: an instruction whose writes put eight or more slots (most of what it writes) back
# to their dumped words, slots the walk had changed, is a second copy of a range decryptor
# that already ran (Luraph puts one on each side of a branch; in a real run only one side
# runs, the walk visits both over one overlay). Its step is repeated with those writes
# dropped, so what follows it in the same step reads the decrypted words.
# DEVIRT_REVERT_GUARD=0 = old.
REVERT_GUARD = os.environ.get("DEVIRT_REVERT_GUARD", "1") not in ("0", "")
REVERT_MIN = int(os.environ.get("DEVIRT_REVERT_MIN", "8"))


class _RevertRetry(Exception):
    pass
FEASIBLE_ONLY = os.environ.get("DEVIRT_FEASIBLE_ONLY", "1") not in ("0", "")
LIVE_VOTE = os.environ.get("DEVIRT_LIVE_VOTE", "1") not in ("0", "")
NAME_GLOBALS = os.environ.get("DEVIRT_NAME_GLOBALS", "1") not in ("0", "")
ENV_BY_NAME = os.environ.get("DEVIRT_ENV_BY_NAME") not in (None, "0", "")   # Round 65: opt-in. `_G`/`shared` read as a value render by name not their `{}` shadow; ON doubles SixSense var-spilling, so default OFF
GLOBAL_FN_NAMES = not os.environ.get("DEVIRT_NO_GLOBAL_FN_NAMES")     # Round 40
GOV_RESET = os.environ.get("DEVIRT_GOV_RESET", "0")
GOV_RESET = "" if GOV_RESET in ("0", "") else GOV_RESET


def _paths_conflict(first, extra):
    """Did two paths of one instruction write different values into the same slot?"""
    seen = dict(first.d)
    for o in extra:
        for k, v in o.d.items():
            if k in seen and _differs(seen[k], v):
                return True
            seen.setdefault(k, v)
    return False


# Round 34f: two paths of one instruction that left different words in a slot were a conflict
# (first path wins). When the second path wrote the first path's word and then went on (a
# micro-op chain: both sides of a branch run the same range decryptor; one side then runs a
# decrypted lazy-constant decoder, which stores the decoded constant and rewrites itself into
# a no-op), its word is the later state of the slot, not another decryption of it. Dropped, the
# decoder stayed armed while its constant was committed as decoded: the next visit decoded the
# constant a second time (samplesecond: `buffer.readu8 failed ... offset 323634842`, the lazy
# string offset XORed back). DEVIRT_PATH_REWRITE=0 = old.
PATH_REWRITE = os.environ.get("DEVIRT_PATH_REWRITE", "1") not in ("0", "")


def _merge_path_writes(first, extra, seqs=None):
    """Stepper.step: the overlay writes to commit for one instruction. The
    first path's writes, plus every slot a later path wrote that no other
    path wrote with a different value (conflicting slots: first path wins,
    the old rule; a path that wrote the other's word first and then another
    one: its last word, PATH_REWRITE)."""
    merged = Overlay(first.parent if first is not None else None)
    seen = {}
    conflict = set()
    later = {}
    for o in ([first] if first is not None else []) + extra:
        sq = seqs.get(id(o)) if (PATH_REWRITE and seqs) else None
        for k, v in o.d.items():
            if k in seen and _differs(seen[k], v):
                l_ = sq.get(k) if sq else None
                if l_ and len(l_) > 1 and any(not _differs(x_, seen[k]) for x_ in l_[:-1]):
                    later[k] = v        # (this path went on from the word the other one left)
                else:
                    conflict.add(k)
            else:
                seen.setdefault(k, v)
    if first is not None:
        merged.d.update(first.d)
    for k, v in seen.items():
        if k not in merged.d and k not in conflict:
            merged.d[k] = v
    for k, v in later.items():
        if k not in conflict:
            merged.d[k] = v
    return merged


_RSS_CALL = None


def _rss_mb():
    """Current working set in MB (Windows psapi), else 0."""
    try:
        if os.name == "nt":
            import ctypes
            DWORD, HANDLE = ctypes.c_ulong, ctypes.c_void_p     # (no ctypes.wintypes: see deob.py)
            global _RSS_CALL
            if _RSS_CALL is None:
                class PMC(ctypes.Structure):
                    _fields_ = [("cb", DWORD), ("PageFaultCount", DWORD),
                                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
                k32 = ctypes.windll.kernel32
                k32.GetCurrentProcess.restype = HANDLE
                ctypes.windll.psapi.GetProcessMemoryInfo.argtypes = [HANDLE, ctypes.c_void_p, DWORD]
                _RSS_CALL = (PMC, k32.GetCurrentProcess(), ctypes.windll.psapi.GetProcessMemoryInfo)
            PMC, me, info = _RSS_CALL
            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            if info(me, ctypes.byref(pmc), pmc.cb):
                return int(pmc.WorkingSetSize >> 20)
    except Exception:
        pass
    return 0


def _concrete_nil_error(e):
    """Lifter errors that mean the run hit a concrete nil (the real VM raises there too)."""
    return bool(_NIL_ERR.search(str(e)))


FUSE_REPEAT = int(os.environ.get("DEVIRT_FUSE_REPEAT", "1"))      # Round 42
FUSE_MAX = int(os.environ.get("DEVIRT_FUSE_MAX", "0"))      # 0: no cap (kaigod fuses long chains)
JIT_ENTRY = -(1 << 40)     # pc of a JIT function's entry: its prologue (JitStepper)
JIT_TMP = 900000           # registers for parallel assignments (ProtoLifter.parallel_values)


def jit_maker_parts(node):
    """LPH_JIT functions are VM-object methods `function(g, upvals, P) local
    W = P[P[k]]; return function(params) <prologue> while c do <if tree on
    a state variable> end end`: plain Lua (a control-flow-flattened state
    machine over the constant array W), not bytecode. -> (index of the proto
    parameter, the inner function) for such a maker, else None."""
    if not isinstance(node, dict) or node.get("type") != "AstExprFunction":
        return None
    body = node["body"]["body"]
    if len(body) != 2 or body[0]["type"] != "AstStatLocal" or body[1]["type"] != "AstStatReturn":
        return None
    vals, ret = body[0]["values"], body[1]["list"]
    if len(vals) != 1 or len(ret) != 1 or ret[0]["type"] != "AstExprFunction":
        return None
    v = vals[0]
    if v["type"] != "AstExprIndexExpr" or v["expr"]["type"] != "AstExprLocal" \
            or v["index"]["type"] != "AstExprIndexExpr" or v["index"]["expr"]["type"] != "AstExprLocal":
        return None
    p = v["expr"]["local"]["location"]
    if v["index"]["expr"]["local"]["location"] != p:
        return None
    pis = [i for i, a in enumerate(node["args"]) if a["location"] == p]
    inner = ret[0]
    if not pis or not any(st["type"] == "AstStatWhile" for st in inner["body"]["body"]):
        return None
    return pis[-1], inner


class JitModel(VMModel):
    """An LPH_JIT function (jit_maker_parts), lifted like a one-mode VM: one
    pass of its dispatch loop is an instruction, the state variable is the
    pc, and its parameters and the locals of its prologue are registers
    (except those holding a fixed value, see JitStepper). Registered as a
    sibling maker: the closure op that calls this maker makes a ClosureExpr
    with this model."""

    def __init__(self, maker, ctor, pi, inner):
        self.info = {"maker": maker, "vm": inner, "proto_index": pi, "upvals_index": 1}
        self.maker, self.vm, self.ctor_funcs = maker, inner, ctor
        self.maker_decls = {}
        self.inner = inner
        self.inner_body = inner["body"]["body"]
        self.prologue, self.tstat, self.post = [], None, None
        self.kstack_key = self.kstack_link = None
        self.wi = next(i for i, st in enumerate(self.inner_body) if st["type"] == "AstStatWhile")
        w = self.inner_body[self.wi]
        self.dispatch = {id(w)}
        c = w["condition"]
        self.cond_decl = c["local"]["location"] if c["type"] == "AstExprLocal" else None
        self.pc_decl = None
        for st in w["body"]["body"]:
            if st["type"] == "AstStatAssign" and all(x["type"] == "AstExprConstantNil" for x in st["values"]):
                continue        # (`q=nil;` scratch reset at the top of each step)
            if st["type"] == "AstStatIf":
                c = st["condition"]
                if c["type"] == "AstExprBinary" and c["left"]["type"] == "AstExprLocal":
                    self.pc_decl = c["left"]["local"]["location"]
                break
            if st["type"] != "AstStatLocal" or st["values"]:
                break
        if self.pc_decl is None:
            raise Unsupported("LPH_JIT function without a state dispatch")
        self.assigned = set()       # locals the loop assigns
        for n in iter_nodes(w):
            if n.get("type") == "AstStatAssign":
                self.assigned |= {v["local"]["location"] for v in n["vars"] if v["type"] == "AstExprLocal"}
            elif n.get("type") == "AstStatCompoundAssign" and n["var"]["type"] == "AstExprLocal":
                self.assigned.add(n["var"]["local"]["location"])
        self.params = [a["location"] for a in inner["args"]]
        self.locals = [v["location"] for st in self.inner_body[:self.wi] if st["type"] == "AstStatLocal"
                       for v in st["vars"]]
        # the loop stack: a prologue local that table constructors link to
        # (`R = {nil, N, limit, start - step, step}; N = R`)
        self.jstack = None
        for n in iter_nodes(w):
            if n.get("type") == "AstExprTable":
                for it in n["items"]:
                    v = it["value"]
                    if v["type"] == "AstExprLocal" and v["local"]["location"] in self.locals:
                        self.jstack = v["local"]["location"]
        # locals every step writes before reading them (Luraph reuses
        # parameters and dead locals as scratch space) are values within one
        # step, not registers
        live = _jit_live_in(w, self.pc_decl, set(self.params + self.locals))
        self.special = {}
        if self.jstack is not None:
            self.special[self.jstack] = ("jstack",)
        for loc in self.params + self.locals:
            if loc not in (self.pc_decl, self.cond_decl) and loc not in self.special and loc in live:
                self.special[loc] = ("reg", len(self.special) + 1)


_PLAIN_MAKERS = {}      # tag -> vmmap.jit151_info entry of a maker whose function has no state loop


class Jit151Model(JitModel):
    # Round 41: an LPH_JIT function of the 15.1 layout (vmmap.jit151_info): maker -> mid ->
    # function. Lifted like a JitModel; like a 15.1 VM its maker-level values come from the
    # capture of its "proto" (the table the instrumented maker left with the mid function)
    # and its maker is the mid function, called with the upvalue list.

    def __init__(self, info, ctor):
        JitModel.__init__(self, info["maker"], ctor, None, info["vm"])
        self.info = dict(info)
        self.dispatch_nodes = []

    def instr_array_decls(self):
        return set()


class JitFrame(LTable):
    """One entry of an LPH_JIT function's loop stack (`N = {..., N, ...}`,
    the link slot varies per loop): its other slots are Pseudo variables of
    that depth, like the VM's loop stack K. JIT_BOTTOM is the empty stack."""
    __slots__ = ("link", "depth")

    def __init__(self, link, depth):
        LTable.__init__(self)
        self.link, self.depth = link, depth


JIT_BOTTOM = JitFrame(None, 0)


class JitProto(LTable):
    """The "proto" of a function an LPH_JIT function defines (a Lua closure,
    itself a state machine): where it was made (env) and which outer locals
    it uses as upvalues (upmap: declaration -> upvalue index)."""
    __slots__ = ("env", "upmap")

    def __init__(self, env, upmap):
        LTable.__init__(self)
        self.env, self.upmap = env, upmap


_JIT_NESTED = {}
_JIT_TAGGED = {}       # tag -> JitModel of a nested function (collect_requests)


def _jit_nested_model(node):
    if id(node) not in _JIT_NESTED:
        try:
            jm = JitModel(None, {}, None, node)
            jm.tag = "jit-nested@%s" % (node.get("location"),)
            _JIT_TAGGED[jm.tag] = jm
            _JIT_NESTED[id(node)] = (node, jm)
        except (Unsupported, StopIteration, KeyError):
            _JIT_NESTED[id(node)] = (node, None)
    return _JIT_NESTED[id(node)][1]


def _node_text(lines, location, subst=()):
    """Source text of a luau-ast location range, with [(location, text)]
    replacements (non-overlapping) applied."""
    def span(loc):
        m = re.fullmatch(r"(\d+),(\d+) - (\d+),(\d+)", loc)
        return tuple(int(x) for x in m.groups()) if m else None
    whole = span(location)
    if whole is None:
        return None
    l1, c1, l2, c2 = whole
    offs = [0]
    for ln in lines:
        offs.append(offs[-1] + len(ln) + 1)
    src = "\n".join(lines)
    start, end = offs[l1] + c1, offs[l2] + c2
    parts, pos = [], start
    for loc, text in sorted(((span(loc), t) for loc, t in subst), key=lambda x: x[0] or (0,)):
        if loc is None:
            return None
        a, b = offs[loc[0]] + loc[1], offs[loc[2]] + loc[3]
        if a < pos or b > end:
            return None
        parts += [src[pos:a], text]
        pos = b
    parts.append(src[pos:end])
    return "".join(parts)


def _declared_in(node):
    out = {a["location"] for a in node.get("args", [])}
    for n in iter_nodes(node):
        t = n.get("type")
        if t in ("AstStatLocal", "AstStatForIn"):
            out |= {v["location"] for v in n["vars"]}
        elif t == "AstStatFor":
            out.add(n["var"]["location"])
        elif t == "AstStatLocalFunction":
            out.add(n["name"]["location"])
        elif t == "AstExprFunction":
            out |= {a["location"] for a in n["args"]}
    return out


def _jit_live_in(w, pc_decl, cands):
    """Candidates (declarations) some step of the dispatch loop `w` reads
    before it assigns them, or that a function made inside reads. A step is
    the loop body's statements before the dispatch `if` plus one leaf of the
    `if pc <= K` tree."""
    live = set()

    def is_dispatch(st):
        c = st.get("condition") if st.get("type") == "AstStatIf" else None
        return c is not None and c["type"] == "AstExprBinary" and c["left"]["type"] == "AstExprLocal" \
            and c["left"]["local"]["location"] == pc_decl

    def expr(e, done):
        for n in iter_nodes(e):
            t = n.get("type")
            if t == "AstExprLocal" and n["local"]["location"] in cands and n["local"]["location"] not in done:
                live.add(n["local"]["location"])
            elif t == "AstExprFunction":
                live.update(x["local"]["location"] for x in iter_nodes(n)
                            if x.get("type") == "AstExprLocal" and x["local"]["location"] in cands)

    def block(stmts, done):
        done = set(done)
        for st in stmts:
            t = st["type"]
            if t == "AstStatLocal":
                for v in st["values"]:
                    expr(v, done)
            elif t == "AstStatAssign":
                for v in st["values"]:
                    expr(v, done)
                for v in st["vars"]:
                    if v["type"] != "AstExprLocal":
                        expr(v, done)
                for v in st["vars"]:
                    if v["type"] == "AstExprLocal":
                        done.add(v["local"]["location"])
            elif t == "AstStatCompoundAssign":
                expr(st["var"], done)
                expr(st["value"], done)
            elif t == "AstStatIf":
                expr(st["condition"], done)
                a = block(st["thenbody"]["body"], done)
                e = st.get("elsebody")
                if e is None:
                    b = done
                elif e["type"] == "AstStatIf":
                    b = block([e], done)
                else:
                    b = block(e["body"], done)
                done = a & b
            elif t in ("AstStatWhile", "AstStatRepeat"):
                expr(st["condition"], done)
                block(st["body"]["body"], done)
            elif t == "AstStatFor":
                for k in ("from", "to", "step"):
                    if st.get(k):
                        expr(st[k], done)
                block(st["body"]["body"], done)
            elif t == "AstStatForIn":
                for v in st["values"]:
                    expr(v, done)
                block(st["body"]["body"], done)
            elif t == "AstStatBlock":
                done = block(st["body"], done)
            else:
                expr(st, done)
        return done

    def leaves(stmts, done):
        # the dispatch tree: its branches are further dispatch or leaves
        if len(stmts) == 1 and is_dispatch(stmts[0]):
            st = stmts[0]
            leaves(st["thenbody"]["body"], done)
            e = st.get("elsebody")
            if e is not None:
                leaves([e] if e["type"] == "AstStatIf" else e["body"], done)
        else:
            block(stmts, done)

    body = w["body"]["body"]
    i = next((k for k, st in enumerate(body) if is_dispatch(st)), len(body))
    done = block(body[:i], set())
    leaves(body[i:i + 1], done)
    if i + 1 < len(body):
        block(body[i + 1:], set())
    expr(w["condition"], set())
    return live


def _fixed_value(v):
    """A prologue local's value that is the same on every entry (the
    environment, library functions, constants, dump tables): kept as a value."""
    if v is None or isinstance(v, (bool, int, float, bytes, EnvTable, Builtin, OpaqueFn, LuaFunc,
                                   UpList, BoxProxy, FrameProxy)):
        return True
    if isinstance(v, LTable):
        return v.tid is not None
    if isinstance(v, SymList):
        return not v.items and v.tail is None
    return False


class JitStepper(Stepper):
    """Stepper for a JitModel. The entry (pc JIT_ENTRY) runs the prologue
    and assigns the registers; every other step runs the prologue again
    only to rebuild the fixed values, then one pass of the loop body."""

    def __init__(self, vm, lifter):
        self.vm = vm
        self.lf = lifter
        self.cs = lifter.initial_state()
        self.loops = [(vm.wi, None, vm.inner_body[vm.wi])]
        self.mode_decl = None
        self.pc_decl = vm.pc_decl
        self.conds = {}
        self.first_inner = vm.wi
        self.gov = Overlay()
        lifter.special = dict(vm.special)
        lifter.nloop_ctx = None
        lifter.nloop_info = {}      # native loop key -> loop variable registers, iterator
        lifter.nloop_regs = {}      # (loop key, local) -> register of a loop-carried local
        lifter.nloop_owner = {}     # that register -> the local
        lifter.nloop_vregs = set()  # registers of loop variables
        if isinstance(lifter.proto, JitProto):
            for loc, k in lifter.proto.upmap.items():
                lifter.special[loc] = ("upval", k)
        lifter.out = []
        _, inner = self._fresh_scopes(None, S.Interp(lifter))
        for loc in vm.locals:
            if loc in lifter.special and loc not in vm.assigned and _fixed_value(inner.vars.get(loc)):
                del lifter.special[loc]
        lifter.out = []

    def _fresh_scopes(self, state, it, entry=False):
        vm, lf = self.vm, self.lf
        cs = Scope(self.cs.parent)
        cs.vars = dict(self.cs.vars)
        inner = Scope(cs)
        lf.in_prologue = not entry
        lf.jstack = JIT_BOTTOM
        for i, loc in enumerate(vm.params, 1):
            inner.vars[loc] = Vararg(i)
            if lf.special.get(loc):
                lf.special_set(lf.special[loc], Vararg(i), it)
        if vm.inner.get("vararg"):
            inner.vars["..."] = Multi([], VarargTail(len(vm.params) + 1))
        lf.cur_scope = inner
        it.exec_block(vm.inner_body[:vm.wi], inner)
        lf.in_prologue = False
        if state is not None and isinstance(state.kstack, JitFrame):
            lf.jstack = state.kstack
        if not entry and state is not None:
            inner.lookup(self.pc_decl).vars[self.pc_decl] = state.pc
        return cs, inner

    def initial(self):
        return State(0, JIT_ENTRY, JIT_BOTTOM)

    def step(self, state, tprefix):
        nl = state.nloop
        if nl and nl[-1][1] == "head":
            return self._loop_head(state, tprefix)
        self._dec0 = list(nl[-1][2]) if nl else None
        try:
            node = Stepper.step(self, state, tprefix)
        finally:
            self._dec0 = None
        _jit_forloop(node, self.lf)
        return node

    def _loop_head(self, state, tprefix):
        """`T = it(); if T[1] then vars = T[2..] (body) else (exit)`: the
        generic-for header loops.try_generic turns into `for vars in ...`."""
        lf = self.lf
        lkey, _, pre = state.nloop[-1]
        info = lf.nloop_info[lkey]
        lf.temp_prefix = tprefix
        lf.tcount = 0
        t = lf.new_temp()
        itv = info["its"][pre]
        outer = state.nloop[:-1]
        body = _loop_state(state, outer + ((lkey, "body", pre),))
        ext = _loop_state(state, outer + ((lkey, "exit", pre),))
        then = Node([Assign(r, TempVal(t, i + 2)) for i, r in enumerate(info["vars"])], outcome=Next(body))
        node = Node([CallStmt(t, itv, Multi([]))], cond=TempVal(t, 1), then=then,
                    els=Node([], outcome=Next(ext)))
        node.op = (0, state.pc)
        return node

    def run_once(self, state, decisions, tprefix):
        lf = self.lf
        vm = self.vm
        lf.out = []
        lf.nloop_ctx = state
        lf.loop_mark = None
        lf.loop_seen = {}
        lf.loop_dirs = {d[0]: d for d in state.nloop}
        lf.loop_last = state.nloop[-1][0] if state.nloop else None
        lf.pseudo_run = {}
        lf.tcount = 0
        lf.temp_prefix = tprefix
        lf.mutated = False
        lf.read_taint = False
        lf.jvals = dict(state.jregs)
        lf.jread = set()
        lf.ov_base = self.gov
        lf.ov = None
        lf.nil_crash = False
        lf.packs = dict(state.packs)
        lf.pack_copies = {}
        lf.pack_read = set()
        it = S.Interp(lf)
        it.decisions = list(decisions)
        lf.last_op = (0, state.pc)
        entry = state.pc == JIT_ENTRY
        try:
            cs, inner = self._fresh_scopes(state, it, entry)
            if not entry:
                lf.out = []         # (the prologue's statements belong to the entry)
                ended = False
                try:
                    it.exec_block(vm.inner_body[vm.wi]["body"]["body"], Scope(inner))
                except ContinueSig:
                    pass
                except BreakSig:
                    ended = True
                if not ended and vm.cond_decl is not None:
                    cv = inner.lookup(vm.cond_decl).vars[vm.cond_decl]
                    if is_sym(cv):
                        raise Unsupported("symbolic LPH_JIT loop condition")
                    ended = not S.truthy(cv)
                if ended:
                    it.exec_block(vm.inner_body[vm.wi + 1:], inner)
                    raise ReturnSig(Multi([]))
        except VMCrash:
            return it, Crash()
        except LoopJump as lj:
            return it, Next(lj.state)
        except ReturnSig as r:
            m = r.values if isinstance(r.values, Multi) else Multi([r.values])
            return it, Ret(Multi([lf.value_of(x) if not isinstance(x, SymList) else x for x in m.items], m.tail))
        pc = inner.lookup(self.pc_decl).vars[self.pc_decl]
        jr = tuple(sorted(((k, v) for k, v in lf.jvals.items() if k not in lf.jread or k in lf.state_regs or k in _keep_regs(lf)), key=_jkey))
        return it, Next(State(0, pc, lf.jstack, jr, None,
                              lf.state_packs()))


class LoopJump(Exception):
    """A native loop's prep / body end / break: the instruction continues in
    another loop state (JitStepper)."""

    def __init__(self, state):
        Exception.__init__(self)
        self.state = state


def _loop_state(state, nloop):
    return State(state.mode, state.pc, state.kstack, state.jregs, state.ov, state.packs, state.locs,
                 state.tops, nloop, state.shadow)


def _assigned_locals(stmts):
    """Locations of the locals a block assigns (directly, not in closures)."""
    out = set()
    todo = list(stmts)
    while todo:
        n = todo.pop()
        if isinstance(n, list):
            todo += n
            continue
        if not isinstance(n, dict):
            continue
        t = n.get("type")
        if t == "AstExprFunction":
            continue
        if t == "AstStatAssign":
            out |= {v["local"]["location"] for v in n["vars"] if v.get("type") == "AstExprLocal"}
        elif t == "AstStatCompoundAssign" and n["var"].get("type") == "AstExprLocal":
            out.add(n["var"]["local"]["location"])
        for v in n.values():
            if isinstance(v, (dict, list)):
                todo.append(v)
    return out


def _needs_copy(v):
    """A local's value that would read differently after the loop has run
    (a call result, a register, a memory read): kept in a variable."""
    if not isinstance(v, Expr):
        return False
    return any(isinstance(x, (TempVal, Reg, Index, Pseudo, S.TailCount)) or type(x).__name__ == "BoxPart"
               for x in walk_expr(v))


def _jit_forloop(node, lf):
    """An LPH_JIT numeric-for header (`c, s, l = N[..]; u = c + s; N[c] = u;
    if (s <= 0 and u >= l) or (s > 0 and u <= l) then var = u; body else
    exit`) in the shape of the VM's FORLOOP handler (loops.try_numeric):
    `c = c + s; if s <= 0 then (if c >= l ...) else (if c <= l ...)`."""
    c0 = node.cond
    if node.stmts or not (isinstance(c0, Bin) and c0.op == "CompareLe" and isinstance(c0.a, Pseudo)
                          and isinstance(c0.b, Const) and c0.b.v == 0):
        return
    step = c0.a
    found = None
    for side, op in ((node.then, "CompareGe"), (node.els, "CompareLe")):
        cc = getattr(side, "cond", None)
        if side is None or len(side.stmts) > 1 or not (isinstance(cc, Bin) and cc.op == op
                                                       and isinstance(cc.b, Pseudo)):
            return
        sm = cc.a
        if not (isinstance(sm, Bin) and sm.op == "Add" and isinstance(sm.a, Pseudo) and sm.b == step
                and sm.a.depth == step.depth and cc.b.depth == step.depth):
            return
        t, e = side.then, side.els
        if t is None or e is None or t.cond is not None or e.cond is not None:
            return
        f = fmt_expr(sm)
        # the counter store comes before the compare's fork, or in both
        # branches; the loop variable's store is missing when it is unused
        if side.stmts and len(t.stmts) <= 1 and not e.stmts:
            a1, a3 = side.stmts[0], side.stmts[0]
            a2 = t.stmts[0] if t.stmts else None
        elif not side.stmts and len(t.stmts) in (1, 2) and len(e.stmts) == 1:
            a1, a3 = t.stmts[0], e.stmts[0]
            a2 = t.stmts[1] if len(t.stmts) == 2 else None
        else:
            return
        if not all(isinstance(x, Assign) for x in (a1, a2 or a1, a3)):
            return
        if not (a1.target == sm.a and a3.target == sm.a and fmt_expr(a1.value) == f and fmt_expr(a3.value) == f
                and (a2 is None or (isinstance(a2.target, Reg) and fmt_expr(a2.value) == f))):
            return
        key = (sm.a, cc.b, a2.target.n if a2 is not None else None)
        if found is not None and found != key:
            return
        found = key
    cnt, lim, var = found
    if var is None:
        lf.tmp_regs = getattr(lf, "tmp_regs", 0) + 1
        var = JIT_TMP + lf.tmp_regs
    node.stmts = [Assign(cnt, Bin("Add", cnt, step))]
    for side in (node.then, node.els):
        side.stmts = []
        side.cond = Bin(side.cond.op, cnt, lim)
        side.then.stmts = [Assign(Reg(var), cnt)]
        side.els.stmts = []


def make_stepper(vm, lifter):
    return JitStepper(vm, lifter) if isinstance(vm, JitModel) else Stepper(vm, lifter)


def build_tree(paths, d, start):
    """paths share decisions[:d]; statements before `start` were emitted already."""
    if len(paths) == 1 and len(paths[0][0]) <= d:
        taken, dlog, out, oc = paths[0]
        return Node(out[start:], outcome=oc)
    # all paths make decision d at the same point
    p0 = paths[0]
    if len(p0[0]) <= d:
        # some path ends here while others continue: shouldn't happen (deterministic)
        taken, dlog, out, oc = p0
        return Node(out[start:], outcome=oc)
    if any(len(p[0]) <= d for p in paths):
        # Round 33: another path ended before this decision (samplesecond, round-2 dump: an
        # IndexError here stopped the whole lift): the instruction becomes an unlifted block
        raise Unsupported("paths of one instruction disagree on its decisions")
    _, cond, _ = p0[1][d][1], p0[1][d][2], None
    at = p0[1][d][1]
    stmts = p0[2][start:at]
    tp = [p for p in paths if p[0][d]]
    fp = [p for p in paths if not p[0][d]]
    then = build_tree(tp, d + 1, at) if tp else None
    els = build_tree(fp, d + 1, at) if fp else None
    return Node(stmts, cond=cond, then=then, els=els)


# --------------------------------------------------------------------------
# --------------------------------------------------------------------------
# driver

def chunk_key(src):
    """Same key as deob.chunk_key / srcKey() in envlog.luau (the __maker tag prefix)."""
    h = 0
    for b in src.encode("latin-1"):
        h = (h * 31 + b) % 2147483648
    return "%d_%d" % (len(src), h)


_SOURCE_CACHE = {}      # source text -> static analysis (the same in every constant round)


def analyze_source(path):
    """AST, VM models and constructor functions of one VM source file. Depends
    only on the text, so constant rounds reuse it."""
    with open(path, encoding="latin-1", newline="") as f:
        text = f.read()
    hit = _SOURCE_CACHE.get(text)
    if hit is not None:
        return hit
    root = vmmap.load_ast(path)
    key = chunk_key(text)
    disp = vmmap.find_dispatchers(root)
    ctor = find_ctor_funcs(root)
    vms = {}
    for info in vmmap.maker_info(root):
        # dispatch loops inside this VM closure
        ids = {id(n) for n in iter_nodes(info["vm"])}
        inside = [d["node"] for d in disp if id(d["node"]) in ids]
        tag = "%s@%d,%d" % ((key,) + tuple(info["at"]))
        vms[tag] = VMModel(info, inside, ctor)
        vms[tag].tag = tag
    # LPH_JIT functions: makers in the VM object returning plain Lua
    for k, node in ctor.items():
        parts = jit_maker_parts(node)
        if parts is not None:
            try:
                jm = JitModel(node, ctor, parts[0], parts[1])
            except Unsupported:
                continue
            jm.tag = "%s@jit:%s" % (key, k.decode("latin-1") if isinstance(k, bytes) else k)
            vms[jm.tag] = jm
    # Round 41: LPH_JIT functions of the 15.1 layout (maker -> mid -> function)
    for info in vmmap.jit151_info(root):
        try:
            jm = Jit151Model(info, ctor)
        except (Unsupported, StopIteration, KeyError):
            # Round 45 (SixSense): no state loop = an LPH_NO_VIRTUALIZE function, plain Lua
            # behind the same maker -> mid chain: its mid function is run as it is
            _PLAIN_MAKERS["%s@%d,%d" % ((key,) + tuple(info["at"]))] = info
            continue
        jm.tag = "%s@%d,%d" % ((key,) + tuple(info["at"]))
        vms[jm.tag] = jm
    # a closure op picks the child's interpreter through the VM object
    # (`g[C[C[4]]](g, upvals, C)`): it can be the maker of another VM
    siblings = {id(vm.maker): vm for vm in vms.values()}
    for vm in vms.values():
        vm.siblings = siblings
    hit = _SOURCE_CACHE[text] = (root, text.split("\n"), vms, ctor)
    return hit


_UPLIT_SEEN = {}
import atexit as _atexit
_atexit.register(lambda: _UPLIT_SEEN and print("[upval] by-value upvalue types: %s" % _UPLIT_SEEN, file=sys.stderr))


def _up_literal(e):
    """Lua text of an upvalue that holds a plain constant (a number, string or
    boolean captured by value); None for anything else. Without it such an
    upvalue came out as `nil` (DEVIRT_LOOPFIX / DEVIRT_CONST_UPVALS)."""
    import math
    if not (os.environ.get("DEVIRT_LOOPFIX") or os.environ.get("DEVIRT_CONST_UPVALS")):
        return None
    _UPLIT_SEEN["seen:" + type(e).__name__] = _UPLIT_SEEN.get("seen:" + type(e).__name__, 0) + 1
    if hasattr(e, "v") and type(e).__name__ == "Const":
        e = e.v
    if isinstance(e, bool):
        return "true" if e else "false"
    if isinstance(e, int):
        return str(e) if e >= 0 else "(%d)" % e
    if isinstance(e, float):
        if e != e:
            return "(0/0)"
        if e in (math.inf, -math.inf):
            return "math.huge" if e > 0 else "(-math.huge)"
        t = repr(e)
        if t.endswith(".0"):
            t = t[:-2]
        return t if e >= 0 else "(%s)" % t
    if isinstance(e, (bytes, str)):
        b = e.encode("latin-1", "replace") if isinstance(e, str) else e
        out = []
        for c in b:
            ch = chr(c)
            if ch in "\\\"":
                out.append("\\" + ch)
            elif 32 <= c < 127:
                out.append(ch)
            else:
                out.append(chr(92) + "%03d" % c)
        return '"' + "".join(out) + '"'
    _UPLIT_SEEN[type(e).__name__] = _UPLIT_SEEN.get(type(e).__name__, 0) + 1
    return None


class Program:
    def __init__(self, source_path, dump_path, chunk_paths=()):
        """source_path: the obfuscated script; chunk_paths: original sources of
        VM chunks it loadstring'd (their protos are tagged with their key)."""
        self.dump = Dump(dump_path)
        self.dump.prog = self
        try:
            self.src_id = (os.path.abspath(source_path), os.path.getsize(source_path))
        except (OSError, TypeError):
            self.src_id = None
        self.vms = {}
        self.ctors = {}
        for i, path in enumerate([source_path] + list(chunk_paths)):
            backend.check_budget()
            root, lines, vms, ctor = analyze_source(path)
            if i == 0:
                self.root = root
                self.lines = lines
            for tag, vm in vms.items():
                self.vms[tag] = vm
                self.ctors[id(vm)] = ctor
                vm.src_lines = lines
                vm.src_root = root
        self.dump.vm_names = {vm.vmobj_name() for vm in self.vms.values() if not isinstance(vm, Jit151Model)}
        self.dump.scope_on = any(vm.info.get("layout") == "v151" for vm in self.vms.values())
        # locals of functions enclosing the maker (captured by name): bound
        # in the maker's parent scope. The VM models are cached across
        # constant rounds (_SOURCE_CACHE): values from an earlier round's dump
        # (other table ids, stale closures) must not stay bound.
        for vm in self.vms.values():
            if getattr(vm, "outer_vals", None) is not None:
                vm.outer_vals = None
        for cap in self.dump.protos.values():
            try:
                ovm = self.vm_of(cap)
            except (Unsupported, AttributeError):
                continue
            if getattr(ovm, "outer_vals", None) is None and ovm.info.get("outer") and ovm.proto_index() is not None:
                ovm.outer_vals = {k: cap.get(nm) for k, nm in ovm.info["outer"] if cap.get(nm) is not None}
        self._bind_slot_functions()
        # bind Lua function values of the VM object to their AST
        for cap in self.dump.protos.values():
            try:
                e = cap.get(self.vm_of(cap).vmobj_name())
            except (KeyError, AttributeError, IndexError):
                continue
            ctor = self.ctors[id(self.vm_of(cap))]
            if isinstance(e, LTable):
                for k, v in e.h.items():
                    if isinstance(v, OpaqueFn) and v.node is None and k in ctor:
                        v.node = ctor[k]
        g = LTable()
        for lib in ("bit32", "string", "table", "math", "buffer"):
            t = LTable()
            for nm in list(S.CONCRETE) + ["table.pack", "table.unpack", "table.move", "table.create"]:
                if nm.startswith(lib + "."):
                    t.set(nm.split(".", 1)[1].encode(), Builtin(nm))
            g.set(lib.encode(), t)
        for nm in ("select", "unpack", "getfenv", "setfenv", "tonumber"):
            g.set(nm.encode(), Builtin(nm))
        self.globals = g

    def _bind_slot_functions(self):
        """Lua functions stored in a table passed to the maker from an
        enclosing function (outer_vals: `Y[0x3b]=function(...) ... Y[18]
        ... end`): bound to the only `X[k]=function` of their slot in the
        source, X (the table they were stored in) bound to that table."""
        # (per source: a loadstring'd chunk's VM gets the slots of its own
        # chunk, Luraph 14.9 two-stream files; DEVIRT_SLOTS_MAIN_ONLY=1: old)
        by_root = {}
        for vm in self.vms.values():
            vroot = self.root
            if not os.environ.get("DEVIRT_SLOTS_MAIN_ONLY"):
                vroot = getattr(vm, "src_root", None) or self.root
            slots = by_root.get(id(vroot))
            for t in (getattr(vm, "outer_vals", None) or {}).values():
                if not isinstance(t, LTable):
                    continue
                if slots is None:
                    slots = by_root[id(vroot)] = {}
                    for n in iter_nodes(vroot):
                        if n.get("type") != "AstStatAssign":
                            continue
                        for var, val in zip(n["vars"], n["values"]):
                            val = vmmap.ungroup(val)
                            var = vmmap.ungroup(var)
                            if var["type"] == "AstExprIndexExpr" and \
                                    vmmap.ungroup(var["expr"])["type"] == "AstExprLocal" and \
                                    var["index"]["type"] == "AstExprConstantNumber" and \
                                    val["type"] == "AstExprFunction":
                                k = S.fix_int(var["index"]["value"])
                                slots.setdefault(k, []).append((vmmap.ungroup(var["expr"])["local"], val))
                for k, v in list(t.h.items()):
                    if isinstance(v, OpaqueFn) and v.node is None and v.pf_tid is None \
                            and len(slots.get(k, ())) == 1:
                        loc, fnode = slots[k][0]
                        env = Scope()
                        env.vars[loc["location"]] = t
                        v.node, v.env = fnode, env

    def vm_of(self, cap):
        tag = cap.get("__maker").decode("latin-1")
        if tag not in self.vms:
            raise Unsupported("no source for VM %s (a loadstring'd chunk that was not saved?)" % tag)
        return self.vms[tag]

    def lift_raw(self, key, upvals=None, limit=200000):
        cap = self.dump.protos[key]
        vm = self.vm_of(cap)
        if upvals is None:
            upvals = UpList()
        proto = vm.proto_of(cap)
        return self.walk_raw(vm, vm.vmobj_of(cap), proto, upvals, limit)

    def walk_raw(self, vm, vmobj, proto, upvals, limit=200000):
        """The walk of one proto on its own (lift_raw; the live probe's nested closures)."""
        self.dump.set_patch_scope(id(proto))
        lf = ProtoLifter(vm, self.dump, vmobj, proto, upvals, self.globals)
        lf.arg_consts = arg_consts_for(self, proto)
        _note_arg_use(self, proto, lf.arg_consts)
        lf.upval_consts = upval_consts_for(self, proto)
        lf.upval_truthy = upval_truthy_for(self, proto)
        lf.upval_closures = (self.__dict__.get("upval_closures") or {}).get(id(proto))
        st = make_stepper(vm, lf)
        for _ in range(WALK_RESTARTS):
            s0, order, restart = self._walk(vm, lf, st, limit)
            if not restart:
                break
        alt = self.upval_alt_walk(
            vm, lambda: ProtoLifter(vm, self.dump, vmobj, proto, upvals, self.globals),
            lf, order, limit)
        if alt:
            lf, st, s0, order = alt
        lf.hint_ctx.final = True
        return s0, order, lf

    def upval_alt_walk(self, vm, make_lf, lf, order, limit):
        """UPVAL_ALTS: a function with unlifted blocks that reads an upvalue its parent
        keeps numbers in is walked again with each other number the parent's walk put in
        that register (the hint is the register's value where the closure is made; it may
        hold another one by the time the closure runs). A walk is kept when it has fewer
        unlifted blocks and reaches at least as many states. None: keep the first walk."""
        if not (UPVAL_CONSTS and UPVAL_ALTS):
            return None
        errl = [n.error for _, n in order if getattr(n, "error", None)]
        errs = len(errl)
        read = getattr(lf, "upval_read", None)
        if not errs or not read:
            return None
        if all("not decoded yet" in e_ or e_.startswith("storing a non-empty VM table") for e_ in errl):
            return None     # (constants the runtime has to decode: no key changes that)
        alts = upval_alternatives(self, lf.proto)
        cur = dict(getattr(lf, "upval_consts", None) or {})
        keylike = getattr(lf, "upval_keylike", None) or set()
        other = set()       # (upvalues some site knows to hold a string, a small number, ...)
        for s_ in _hint_sites(self.__dict__.get("upval_consts", {}).get(id(lf.proto)) or {}, every=True):
            for i_, f_ in s_[4].items():
                if f_[0] == "c" and not (type(f_[1]) is int and abs(f_[1]) >= ARG_CONST_MIN):
                    other.add(i_)
        solved = getattr(lf, "upval_solved", None) or {}
        cands = [(i, v) for i in sorted(solved) if i in read and i not in other
                 for v in sorted(solved[i]) if cur.get(i) != v]
        cands += [(i, v) for i in sorted(alts) if i in read and i in keylike and i not in other
                  for v in alts[i] if cur.get(i) != v and (i, v) not in cands]
        dbg = _D_SHADOW or os.environ.get("DEVIRT_UPALT_DEBUG")
        if dbg:
            print("[upval-alts] proto t%s: %d errors, %d states, hints %s, read %s, key-like %s, solved %s, alternatives %s"
                  % (lf.proto.tid, errs, len(order), cur, sorted(read), sorted(keylike),
                     {i_: sorted(v_) for i_, v_ in solved.items()},
                     {i_: v_ for i_, v_ in alts.items() if i_ in keylike and i_ not in other}), file=sys.stderr)
            for s_ in _hint_sites(self.__dict__.get("upval_consts", {}).get(id(lf.proto)) or {}, every=True):
                print("[upval-alts]   %s in t%s: upvalue -> register %s; facts there %s"
                      % (s_[5], s_[2].tid, {i_: r_ for i_, r_ in s_[1].items() if i_ in read},
                         {i_: f_ for i_, f_ in s_[4].items() if i_ in read}), file=sys.stderr)
        if not cands:
            return None
        best, best_key, scope = None, None, self.dump.patch_scope
        lf2 = None
        t_alt = time.monotonic()
        for i, v in cands[:UPVAL_ALT_MAX]:
            if time.monotonic() - t_alt > UPVAL_ALT_BUDGET:
                break
            try:
                # (what the walk before asked under its wrong words may be asked again; the
                # live harness gets this walk's in-place writes only)
                nul = getattr(self.dump, "fetch_null", None)
                if nul:
                    self.dump.refetch |= nul     # (dump.fetched stays whole: the driver compares against it)
                self.dump.set_patch_scope(("alt", id(lf.proto), i, v))
                lf2 = make_lf()
                lf2.arg_consts = getattr(lf, "arg_consts", None)
                lf2.upval_truthy = getattr(lf, "upval_truthy", None)
                lf2.upval_consts = dict(cur)
                lf2.upval_consts[i] = v
                st2 = make_stepper(vm, lf2)
                s0 = order2 = None
                restart = True
                for _ in range(WALK_RESTARTS):
                    s0, order2, restart = self._walk(vm, lf2, st2, limit)
                    if not restart:
                        break
                if restart or order2 is None:
                    continue
            except Unsupported:
                continue
            errs2 = sum(1 for _, n in order2 if getattr(n, "error", None))
            if dbg:
                print("[upval-alts]   up%s = %s: %d errors, %d states" % (i, v, errs2, len(order2)), file=sys.stderr)
            # a clean walk that reaches at least as much as the first one; without a clean one,
            # fewer unlifted blocks AND twice the states (a wrong key decodes garbage: a few
            # states, then an error or a stray return). The largest such walk wins.
            ok_ = (not errs2 and len(order2) >= len(order)) or (errs2 < errs and len(order2) >= 2 * len(order))
            key_ = (errs2 == 0, -errs2, len(order2))
            if ok_ and (best_key is None or key_ > best_key):
                best, best_key = (lf2, st2, s0, order2), key_
        if best is None or best[0] is not lf2:
            # (the last walk tried is not the one kept: its writes are not this function's)
            self.dump.set_patch_scope(scope)
        if best is not None:
            self.stats_upalt = getattr(self, "stats_upalt", 0) + 1
        return best

    def outer_sp_walk(self, vm, make_lf, st, order, limit):
        # (a try that failed for a proto is not repeated in later rounds)
        """A walk that ends in pop-and-jumps through a register (`symbolic
        next pc`) of a stack VM whose stack and stack pointer are declared in
        the proto's closure, not in the loop function: walk once more with
        the pointer carried (see _stack_pointer_candidates). The new walk is
        kept only if it has fewer unlifted blocks. None: keep the old one."""
        if not OUTER_SP or not getattr(st, "sp_outer_pending", None):
            return None
        lf_proto = getattr(st.lf, "proto", None)
        # (the proto's dump id: tids change when a later round re-reads the dump)
        pk = None if lf_proto is None else self.dump.pid_of_table.get(getattr(lf_proto, "tid", None))
        if pk is not None:
            pk = (pk, tuple(n.error for _, n in order if getattr(n, "error", None)))
        memo = _OUTER_SP_FAILED
        if pk is not None:
            pk = (self.src_id, pk) if self.src_id is not None else None
        if pk is not None and memo.get(pk) is False:
            return None
        errs = [n.error for _, n in order if getattr(n, "error", None)]
        if os.environ.get("DEVIRT_SP_LOG"):
            print("[outer-sp] try %s" % errs[:3], file=sys.stderr)
        if not any(e.startswith("symbolic next pc/mode") for e in errs):
            return None
        try:
            lf2 = make_lf()
            st2 = make_stepper(vm, lf2)
            pend = getattr(st2, "sp_outer_pending", None)
            if not pend:
                return None
            st2.sp_outer = set(pend)
            st2.stack_walk_max = OUTER_SP_WALK_MAX
            st2.outer_sp_try = True
            st2.sp_cands = set(st2.sp_cands) | st2.sp_outer
            st2.__dict__.pop("_empty_memo", None)
            s0 = order2 = None
            restart = True
            for _ in range(OUTER_SP_RESTARTS):
                s0, order2, restart = self._walk(vm, lf2, st2, limit)
                if not restart:
                    break
            if restart:
                # (a walk cut short by a restart has unexplored successors)
                return None
        except Unsupported:
            return None
        if order2 is None or getattr(st2, "outer_sp_abort", False):
            if pk is not None:
                memo[pk] = False
            return None
        errs2 = sum(1 for _, n in order2 if getattr(n, "error", None))
        if TRACE_KEY:
            print("[trace-alt] order2=%d errs2=%d" % (len(order2), errs2), file=sys.stderr)
        if os.environ.get("DEVIRT_SP_LOG"):
            print("[outer-sp] %d -> %d errors, %d -> %d states" % (len(errs), errs2, len(order), len(order2)),
                  file=sys.stderr)
        # fewer unlifted blocks, or (the usual case: a pop-and-jump ended the
        # old walk near the entry) much more of the function lifted, with a
        # few unlifted blocks deep inside
        if errs2 >= len(errs) and not (len(order2) >= 2 * len(order)
                                       and errs2 <= max(len(errs), len(order2) // 100)):
            if pk is not None:
                memo[pk] = False
            return None
        return lf2, st2, s0, order2

    SKIP_EMPTY = not os.environ.get("DEVIRT_NO_SKIP_EMPTY")

    def _skip_empty(self, st, s, node, link, prestepped, n):
        """A run of instructions that do nothing (no statements, one
        unconditional successor: Luraph's padding and jump-hub sleds) is
        followed right away: the node of `s` then goes straight to the first
        instruction that does something. Each sled used to be walked once
        per value of the hub's jump register (hundreds of thousands of empty
        states, gigabytes, and a main function cut off at the state limit).
        The first non-empty instruction stays a state of its own (shared by
        every path that reaches it); its node, already computed, is kept in
        `prestepped`."""
        if not self.SKIP_EMPTY:
            return node
        seen = {s.key(link)}
        cur, hops = node, 0
        while hops < 100000 and not cur.stmts and cur.cond is None and cur.then is None \
                and cur.els is None and isinstance(cur.outcome, Next) and not getattr(cur, "error", None):
            ns = cur.outcome.state
            if not isinstance(ns.pc, int) or not isinstance(ns.mode, int) or ns.locs:
                break
            nk = ns.key(link)
            if nk in seen:
                break
            seen.add(nk)
            # (an empty instruction of a sled reached again from another hub:
            # same state, no in-place writes since -> the same empty node)
            if STALE_UNDO:
                st.__dict__.setdefault("walk_reached", set()).add((ns.mode, ns.pc))
            memo = st.__dict__.setdefault("_empty_memo", {})
            epoch = getattr(st, "gov_epoch", 0)
            hit = memo.get(nk) if EMPTY_MEMO else None
            if hit is not None and hit[0] == epoch:
                nxt = hit[1]
            else:
                st.lf.fact_wanted = False
                try:
                    nxt = st.step(ns, "%d_%d_%d_" % (ns.pc, n, hops))
                except Unsupported:
                    break
                if PRESTEP_FACTS and getattr(st.lf, "fact_wanted", False):
                    # Round 33: this look-ahead step runs without the walk's facts. If it wrote
                    # a decryptor key from a register (a value only the facts know), its node
                    # must not be kept: the walk steps the state itself, with facts. Kept, every
                    # block entered through a jump sled left its key unknown (samplesecond: the
                    # chunk VM enters almost every block that way). DEVIRT_PRESTEP_FACTS=0 = old.
                    st.lf.fact_wanted = False
                    break
                if getattr(st, "new_carry", False) or getattr(st.lf, "walk_restart", False):
                    break
                if EMPTY_MEMO and getattr(st, "gov_epoch", 0) == epoch and not nxt.stmts \
                        and nxt.cond is None and nxt.then is None and nxt.els is None \
                        and isinstance(nxt.outcome, Next) and not getattr(nxt, "error", None):
                    memo[nk] = (epoch, nxt)
            if isinstance(nxt.outcome, Next):
                nxt.outcome.from_pc = ns.pc     # (Round 41: RUN_SUCC asks the run about this pc)
            hops += 1
            if nxt.stmts or nxt.cond is not None or nxt.then is not None or nxt.els is not None \
                    or not isinstance(nxt.outcome, Next) or getattr(nxt, "error", None):
                prestepped[nk] = nxt
                break
            cur = nxt
        if cur is node:
            return node
        return Node([], outcome=cur.outcome)

    def _walk(self, vm, lf, st, limit):
        """Round 29 wrapper: with DEVIRT_SHADOW_FACTS and DEVIRT_LIVE_PCS the
        function is first walked with the facts keys off; the slots that walk
        ran from their dumped words (lf.live_pcs) are then frozen and the walk
        repeated with the facts keys on, never re-decrypting those slots."""
        two = SHADOW_FACTS and LIVE_PCS
        if two and not getattr(lf, "live_frozen", False):
            lf.sf_off = True
        ctx_ = getattr(lf, "hint_ctx", None)
        if ctx_ is not None:
            ctx_.gen += 1
        r = self._walk_inner(vm, lf, st, limit)
        if getattr(lf, "walk_mem_cut", False):
            return r            # (Round 36: cut for memory: no second pass)
        if two and not r[2] and not getattr(lf, "live_frozen", False):
            lf.live_frozen = True
            lf.sf_off = False
            if _D_SHADOW:
                print("[live] %d slots frozen; walking with facts keys" % len(getattr(lf, "live_pcs", ())), file=sys.stderr)
            return r[0], r[1], True
        return r

    def _walk_inner(self, vm, lf, st, limit):
        """Sparse conditional constant propagation over the instruction graph.
        Each state (mode, pc, loop depth, jump registers, packs) is stepped
        once; register facts (constant / truthy / falsy) flow along edges and
        meet at merges. A branch whose condition the facts decide only enables
        one edge, so Luraph's opaque predicates never lead into junk code
        (which would also run bogus in-place decryptors).
        Returns (entry, [(key, node)], restart)."""
        if GOV_RESET and getattr(st, "gov", None) is not None and st.gov.d                 and (GOV_RESET == "all" or getattr(lf, "live_frozen", False)):
            # Round 34: the overlay of decrypted instruction words used to live as long as the
            # stepper, across every restart of the walk. A decryptor that ran in an early walk
            # with a key that walk did not know yet (facts keys off, a look-ahead step, a
            # register promoted later) left its wrong words and its "done" mark behind, and
            # the walk that knew the key could not redo it. The walk now starts from the
            # dump's words again. DEVIRT_GOV_RESET=0 = old, =all = also before the facts walk.
            st.gov = Overlay()
            st.__dict__.pop("writer_log", None)
            st.__dict__.pop("frozen", None)
            st.__dict__.pop("exec_slots", None)
            st.gov_epoch = getattr(st, "gov_epoch", 0) + 1
            st.__dict__.pop("_empty_memo", None)
        s0 = st.initial()
        st.walk_reached = set()             # (Round 51, STALE_UNDO: per walk)
        lf.__dict__.pop("ov_hist", None)    # (Round 34, UNDO_GUARD: per walk, like the overlay)
        link = vm.kstack_link
        nodes = {}          # key -> Node
        states = {}         # key -> State
        facts = {}          # key -> dict of incoming facts
        order = []
        self.pred = {}
        self.edges = {}     # key -> set of successor keys (feasible)
        work = [s0.key(link)]
        states[work[0]] = s0
        facts[work[0]] = {}
        inwork = {work[0]}
        pack_sets = {}      # key without packs -> packs of its first state
        pack_variants = {}  # key without packs -> pack tuples seen there
        pending = set()     # new jump registers of a stack VM (one restart for all)
        depth_at = {}       # stack VM: (mode, pc) -> carried locals (the stack depth)
        hubs = set()        # stack VM: (mode, pc) of pop-and-jump instructions
        facts_first = {}    # Round 29: key -> facts of its first arrival (DEVIRT_SHADOW_FACTS=first)
        nrestep = 0         # Round 29: states stepped again (fact_deps changed)
        shadow_core = {}    # Round 29: state key without shadow values -> shadow values (_shadow_meet)
        steps = 0
        nerr = 0
        prestepped = {}     # key -> node already stepped by _skip_empty
        mem0 = _rss_mb() if WALK_MEM_MB else 0
        mem_cut = False
        memn = 0            # (its own counter: `steps` stands still on the loop's `continue` paths)
        while work and len(order) < limit:
            backend.check_budget()
            memn += 1
            if mem0 and (memn & 4095) == 0 and _rss_mb() - mem0 > WALK_MEM_MB:
                # Round 36: this one walk has added WALK_MEM_MB to the process (see WALK_MEM_MB)
                mem_cut = True
                break
            if _D_DEBUG and len(order) % 500 == 0 and len(order):
                # Round 22: memory curve of the walk (where the 15.1 blow-up goes)
                print("[walk] states=%d work=%d rss=%d MB" % (len(order), len(work), _rss_mb()), file=sys.stderr)
            k = work.pop()
            inwork.discard(k)
            s = states[k]
            node = nodes.get(k)
            if node is not None and getattr(node, "fact_deps", None) and FACT_RESTEP and not SHADOW_FACTS_FIRST:
                fk = facts.get(k, {})
                if any(fk.get(r_) != v_ for r_, v_ in node.fact_deps.items()):
                    # Round 29: a decryptor key was read from facts that
                    # have changed at a merge since: step it again
                    del nodes[k]
                    # key k appears at most once in `order` (appended once per
                    # step at 9296, removed here before any re-step), so delete
                    # that single entry in place and stop — same resulting list
                    # as the old O(n) `order[:] = [...]` rebuild, without the
                    # throwaway allocation or scanning past the match.
                    for _oi in range(len(order)):
                        if order[_oi][0] == k:
                            del order[_oi]
                            break
                    node = None
                    nrestep += 1
            if node is None:
                if _D_DEBUG == "2":
                    # the state about to be stepped: the last line names the instruction a blow-up happened in
                    print("[step] %s:%s rss=%d MB" % (s.mode, s.pc, _rss_mb()), file=sys.stderr, flush=True)
                mtrace = _D_MEMKEY == "%s:%s" % (s.mode, s.pc)
                if mtrace:
                    # research: where the memory of one instruction step goes
                    import tracemalloc
                    tracemalloc.start(25)
                try:
                    try:
                        if STALE_UNDO:
                            st.walk_reached.add((s.mode, s.pc))
                        node = prestepped.pop(k, None)
                        if node is not None and getattr(node, "fact_deps", None) and SHADOW_FACTS:
                            fk = facts.get(k, {})
                            if any(fk.get(r_) != v_ for r_, v_ in node.fact_deps.items()):
                                node = None
                        if node is None:
                            lf.cur_facts = facts_first.get(k, facts.get(k, {})) if SHADOW_FACTS_FIRST else facts.get(k, {})
                            lf.fact_deps = {}
                            lf.cur_step_pc = s.pc
                            lf.self_wrote = False
                            lf.step_writes = [] if UNDO_GUARD else None
                            try:
                                # (a state stepped again (fact_deps) must not reuse a
                                # temp prefix: len(order) shrank when its old node left)
                                # `%s` (not `%d`): the entry state of a VM that
                                # sets its pc inside the matching mode branch
                                # arrives here with a non-int pc (None). For an
                                # int pc the label is identical to the old `%d`.
                                node = st.step(s, "%s_%d_" % (s.pc, len(order)) if not nrestep
                                               else "%s_%d_r%d_" % (s.pc, len(order), nrestep))
                            finally:
                                lf.cur_facts = None
                                lf.cur_step_pc = None
                                sw_ = lf.__dict__.pop("step_writes", None)
                                if sw_ and len(sw_) >= 8 and sw_[0] is not None and all(x == sw_[0] for x in sw_):
                                    # (Round 34, UNDO_GUARD: this instruction undid another one's range decryption)
                                    up_ = lf.__dict__.setdefault("undo_pairs", set())
                                    if (sw_[0], s.pc) not in up_ and (s.pc, sw_[0]) not in up_:
                                        up_.add((sw_[0], s.pc))
                                        lf.undo_new = True
                                        if _D_PATCH or _D_SHADOW:
                                            print("[undo] the decryptor at pc %s repeats the one at pc %s (%d slots): walking again without it"
                                                  % (s.pc, sw_[0], len(sw_)), file=sys.stderr)
                            if lf.fact_deps:
                                node.fact_deps = dict(lf.fact_deps)
                            if LIVE_PCS and not getattr(lf, "live_frozen", False) and isinstance(s.pc, int) and not _ov_has_pc(s.ov, s.pc)                                     and not getattr(node, "error", None) and not lf.self_wrote:
                                # get-or-create: setdefault(..., set()) built and
                                # discarded a fresh set every step (its default is
                                # evaluated eagerly). live_pcs is never reset, so
                                # the accumulated set is identical.
                                _lp = lf.__dict__.get("live_pcs")
                                if _lp is None:
                                    _lp = lf.live_pcs = set()
                                _lp.add(s.pc)
                    finally:
                        if mtrace:
                            snap = tracemalloc.take_snapshot()
                            tracemalloc.stop()
                            print("-- memory of step %s:%s (top allocation sites)" % (s.mode, s.pc), file=sys.stderr)
                            for stat in snap.statistics("traceback")[:6]:
                                print("   %.1f MB in %d blocks" % (stat.size / 1048576.0, stat.count), file=sys.stderr)
                                for line_ in stat.traceback.format()[-8:]:
                                    print("     " + line_, file=sys.stderr)
                    if not lf.stack_base and not getattr(st, "new_carry", False):
                        node = self._skip_empty(st, s, node, link, prestepped, len(order))
                except MemoryError:
                    if _D_DEBUG:
                        import traceback
                        print("-- MemoryError while stepping %s:%s (op %s)" % (s.mode, s.pc, lf.last_op), file=sys.stderr)
                        traceback.print_exc(limit=25)
                    raise
                except Unsupported as e:
                    if _D_TB:
                        import traceback
                        print("-- at %s:%s op %s" % (s.mode, s.pc, lf.last_op), file=sys.stderr)
                        for arr in [v_ for v_ in lf.proto.h.values() if isinstance(v_, LTable)]:
                            for pc_ in range(s.pc - 2, s.pc + 2):
                                base = arr.get(pc_)
                                print("   arr#%s[%d] = %s -> %s" % (arr.tid, pc_, base, st.gov.d.get((id(arr), pc_), base)), file=sys.stderr)
                        traceback.print_exc()
                    node = Node([], outcome=None)
                    node.error = str(e) + (" [op %s]" % (lf.last_op,) if _D_ERROP else "")
                    if _D_ERRSTEP:
                        print("[err] %s %s:%s %s" % (type(st).__name__, s.mode, s.pc, e), file=sys.stderr)
                    nerr += 1
                    # Round 71 (real-executor dump only): an instruction that crashes the stepper
                    # on a DECIDED path (a wrong/undecoded operand used as a register index, a nil
                    # callee, an entry-register the dump does not hold) would leave this node with
                    # no successor and end the walk at line ~5 of the root, so the 600+ sub-protos
                    # reached as closures past here never get lifted. If the run executed this pc
                    # and recorded where it went next, keep the node as a hole (node.error renders
                    # it) but let the walk continue along the real executed path. Gated to real
                    # dumps; offline / normal from-dump lifts keep aborting the function as before,
                    # so f953 stays byte-identical.
                    if RUN_SUCC and lf.dump._real_dump_gate() and isinstance(s.pc, int) and isinstance(s.mode, int) \
                            and s.pc in lf.dump.executed.get(getattr(lf.proto, "tid", None), ()):
                        nx_ = lf.dump.run_successor(lf.proto, s.pc)
                        if nx_ is not None and nx_ != s.pc:
                            node.outcome = Next(State(s.mode, nx_, s.kstack, s.jregs, None,
                                                      s.packs, s.locs, s.tops, s.nloop, s.shadow))
                            if _D_RUNSUCC or _D_ERRSTEP:
                                print("[err-cont] %s:%s crashed on a decided path; hole kept, walk continues to run_succ %s"
                                      % (s.mode, s.pc, nx_), file=sys.stderr)
                if getattr(st, "new_carry", False) or lf.walk_restart:
                    # a VM local turned out to carry state between
                    # instructions: walk again with it in the states
                    # (or emit demoted a state register, Round 22)
                    st.new_carry = False
                    lf.walk_restart = False
                    st.__dict__.pop("_empty_memo", None)
                    pend_ = lf.__dict__.pop("pending_key_regs", None)
                    if pend_:
                        lf.key_regs |= pend_      # (Round 26: decryptor-key source registers)
                    return s0, order, True
                nodes[k] = node
                order.append((k, node))
                if CFF_SITES:
                    # Round 21: a register compared with constants at many
                    # sites (15.1's state machine: `r7 = r42 <= 238; if r7`
                    # ladders) is a state register. Like a jump register its
                    # known value becomes part of the state key, so different
                    # states no longer merge at the ladder (where the merged
                    # facts decide nothing and every branch gets walked).
                    # Found while walking: restart with it (DEVIRT_CFF_SITES=0: off).
                    cmps = []
                    if isinstance(node.cond, Bin):
                        cmps.append(node.cond)
                    for st_ in node.stmts:
                        if isinstance(st_, Assign) and isinstance(st_.value, Bin):
                            cmps.append(st_.value)
                    for c_ in cmps:
                        if c_.op.startswith("Compare") and isinstance(c_.a, Reg) and isinstance(c_.b, Const) \
                                and c_.a.n not in lf.jump_regs and c_.a.n not in lf.cff_demoted:
                            sites = lf.__dict__.setdefault("cmp_sites", {}).setdefault(c_.a.n, set())
                            sites.add((s.mode, s.pc))
                            if isinstance(c_.b.v, (int, float)) and not isinstance(c_.b.v, bool):
                                lf.__dict__.setdefault("cmp_consts", {}).setdefault(c_.a.n, set()).add(c_.b.v)
                            if len(sites) >= CFF_SITES and len(lf.const_vals.get(c_.a.n, ())) >= CFF_CONSTS \
                                    and _cff_in_range(lf, c_.a.n):
                                if _D_DEBUG:
                                    cc = sorted(lf.__dict__.get("cmp_consts", {}).get(c_.a.n, ()))
                                    av = sorted(lf.const_vals.get(c_.a.n, ()))
                                    print("[cff]   r%d compared with %s; assigned %s" % (c_.a.n, cc[:24], av[:24]),
                                          file=sys.stderr)
                                # (Round 22: and assigned several distinct constants, one per
                                # state; a counter or a compare result checked at many sites
                                # multiplied the states by its values: 319 ladder passes)
                                lf.jump_regs.add(c_.a.n)
                                lf.state_regs.add(c_.a.n)
                                if _D_DEBUG:
                                    print("[cff] r%d compared with constants at %d sites, %d distinct constants assigned: state register, walking again"
                                          % (c_.a.n, len(sites), len(lf.const_vals.get(c_.a.n, ()))), file=sys.stderr)
                                return s0, order, True
                if lf.walk_only and nerr > WALK_MAX_ERRORS:
                    # a request walk that forked on a not yet decoded
                    # constant into junk code: keep what it asked for so far
                    break
            steps += 1
            if steps > limit * 20:
                break
            if lf.stack_base is not None and len(order) > getattr(st, "stack_walk_max", STACK_WALK_MAX) and getattr(st, "carry", None):
                # a stack VM function whose states multiply (subroutine calls
                # inlined per call site, counters on the stack): walk it the
                # old way (stack pointer not carried; pops read stale slots)
                if TRACE_KEY:
                    print("[trace-abort] order=%d try=%r" % (len(order), getattr(st, "outer_sp_try", False)), file=sys.stderr)
                if getattr(st, "outer_sp_try", False):
                    # Program.outer_sp_walk: this try is no better than the old walk
                    st.outer_sp_abort = True
                    return s0, order, False
                st.carry = set()
                st.no_carry = True
                lf.stack_base = None
                lf.jump_regs = set()
                return s0, order, True
            succ = []
            restart = propagate(node, dict(facts[k]), succ, lf)
            if restart:
                node.error = restart
            first_out = None
            if FIRST_CHAIN and SHADOW_FACTS_FIRST:
                ff_ = facts_first.get(k)
                if ff_ is not None and ff_ != facts[k]:
                    try:
                        first_out = first_facts_out(node, dict(ff_), lf)
                    except Exception:       # noqa: BLE001 (a facts guess must never stop the walk)
                        first_out = None
            if TRACE_KEY and "%s:%s" % (k[0], k[1]) == TRACE_KEY:
                print("[trace] id=%s dec=%r %r err=%r succ=%r" % (id(node), getattr(node, "decided", "?"), k, getattr(node, "error", None),
                                                     [ns.key(link) for ns, _, _ in succ]), file=sys.stderr)
                for line_ in fmt_node(node, "   "):
                    print(line_[:200], file=sys.stderr)
            for ns, nf, leaf_ in succ:
                hw_ = getattr(leaf_.outcome, "held", None) if HELD_WRITES else None
                if hw_ is not None:
                    leaf_.outcome.held = None
                    hw_, snap_ = hw_
                    keep_ = Overlay()
                    keep_.d = {k_: v_ for k_, v_ in hw_.d.items() if st.gov.d.get(k_, _NOSLOT) == snap_.get(k_, _NOSLOT)}
                    nskip_ = len(hw_.d) - len(keep_.d)
                    hw_ = keep_
                    if hw_.d:
                        st.commit_writes(hw_, k[1] if type(k[1]) is int else None, writer=(k[0], k[1]))
                    late_ = {k_[1] for k_ in hw_.d if isinstance(k_[1], int) and k_[0] in lf.proto_arrays}
                    stale_ = sum(1 for k2_ in nodes if k2_[1] in late_ and k2_ != k)
                    if stale_:
                        lf.held_restart = True      # (states already stepped from the old words)
                    if _D_PATCH or _D_SHADOW:
                        print("[held] %s:%s -> %s:%s: %d writes of a path the first facts ruled out, committed now "
                              "(slots %s..%s; %d states already stepped there; %d slots changed since, left alone)"
                              % (s.mode, s.pc, ns.mode, ns.pc, len(hw_.d), min(late_) if late_ else "-",
                                 max(late_) if late_ else "-", stale_, nskip_), file=sys.stderr)
                if not isinstance(ns.pc, int) or not isinstance(ns.mode, int):
                    tgt_ = None
                    kd_ = nf.get(KD_KEY) if TABLE_FACTS and nf is not None else None
                    if kd_ is not None and kd_[0] == "kd" and isinstance(ns.mode, int) and is_sym(ns.pc) \
                            and any(r.n in kd_[1] for r in expr_regs(ns.pc)):
                        # Round 41: a jump key that is a byte of a known table (VampGPO2's
                        # flattening): the facts' value, and the register stays an ordinary one
                        r_ = eval_fact(ns.pc, nf)
                        if r_ is not None and r_[0] == "c" and type(r_[1]) is int and r_[1] > 0:
                            tgt_ = r_[1]
                    regs = set() if tgt_ else {r.n for x in (ns.pc, ns.mode) if not isinstance(x, int)
                                               for r in expr_regs(x)} - lf.jump_regs \
                        - lf.__dict__.get("no_jump_regs", set())
                    if regs and lf.stack_base is not None:
                        # stack VM: finish the walk first, collecting every
                        # new return-address slot (one restart for all)
                        pending |= regs
                        continue
                    if regs:
                        # computed jump through a register: track its constant values
                        lf.jump_regs |= regs
                        lf.__dict__.setdefault("pc_regs", set()).update(regs)   # (Round 29c: return addresses)
                        return s0, order, True
                    if not tgt_ and TABLE_FACTS and isinstance(ns.mode, int) and nf is not None and is_sym(ns.pc):
                        # Round 41: a jump key the facts can compute (bytes of a normalised string
                        # kept in a table: VampGPO2's flattening)
                        r_ = eval_fact(ns.pc, nf)
                        if r_ is not None and r_[0] == "c" and type(r_[1]) is int and r_[1] > 0:
                            tgt_ = r_[1]
                            if _D_RUNSUCC:
                                pc0_ = getattr(leaf_.outcome, "from_pc", None)
                                print("[pc-facts] %s:%s -> %s (walk had %s; the run went to %s)" % (
                                    s.mode, s.pc, tgt_, fmt_any(ns.pc),
                                    lf.dump.run_successor(lf.proto, s.pc if pc0_ is None else pc0_)), file=sys.stderr)
                    if not tgt_ and RUN_SUCC and isinstance(ns.mode, int) and isinstance(s.pc, int) and not ns.nloop:
                        # (the instruction that computed the jump: the last one of a run of empty ones)
                        pc0_ = getattr(leaf_.outcome, "from_pc", None)
                        tgt_ = lf.dump.run_successor(lf.proto, s.pc if pc0_ is None else pc0_)
                    if not tgt_ and TABLE_SWITCH:
                        new_ = (lf.__dict__.get("vmtab_selects") or set()) - lf.__dict__.setdefault("switch_regs", set())
                        if new_ and len(lf.switch_regs) < 4:
                            lf.switch_regs |= new_
                            lf.jump_regs |= new_
                            lf.state_regs |= new_
                            if os.environ.get("DEVIRT_SWITCH_DEBUG"):
                                print("[switch] proto %s: jump at %s:%s not followed; switch registers %s" % (
                                    self.dump.pid_of_table.get(lf.proto.tid, "t%s" % lf.proto.tid), s.mode, s.pc,
                                    sorted(lf.switch_regs)), file=sys.stderr)
                            st.__dict__.pop("_empty_memo", None)
                            return s0, order, True
                    if not tgt_:
                        node.error = "symbolic next pc/mode: %s / %s" % (fmt_any(ns.pc), fmt_any(ns.mode))
                        continue
                    # Round 41: a jump computed from a value the walk does not have (a key
                    # taken from an engine function): the pc the run went to from here
                    if _D_RUNSUCC:
                        print("[run-succ] %s:%s -> %s (walk had %s; facts of its registers: %s; known tables: %s)" % (
                            s.mode, s.pc, tgt_, fmt_any(ns.pc),
                            {r_.n: (nf or {}).get(r_.n) for r_ in expr_regs(ns.pc)} if is_sym(ns.pc) else None,
                            sorted("r%s:%r" % (k_, v_[1]) for k_, v_ in (nf or {}).items()
                                   if type(k_) is int and v_[0] == "t" and len(v_) > 1 and isinstance(v_[1], KTab))), file=sys.stderr)
                    soft_ = ({r_.n for r_ in expr_regs(ns.pc)} if is_sym(ns.pc) else set()) & lf.jump_regs
                    soft_ -= getattr(lf, "state_regs", set())
                    if soft_ and lf.stack_base is None:
                        # Round 41: jump registers that resolved nothing (see patch_softjump.py)
                        lf.__dict__.setdefault("no_jump_regs", set()).update(soft_)
                        lf.jump_regs -= soft_
                        if lf.__dict__.get("pc_regs"):
                            lf.pc_regs -= soft_
                        if _D_RUNSUCC:
                            print("[soft-jump] %s:%s: r%s are ordinary registers again; walking again"
                                  % (s.mode, s.pc, sorted(soft_)), file=sys.stderr)
                        return s0, order, True
                    ns = State(ns.mode, tgt_, ns.kstack, ns.jregs, ns.ov, ns.packs, ns.locs, ns.tops, ns.nloop, ns.shadow)
                    leaf_.outcome = Next(ns)
                if RUN_SUCC and lf.dump._real_dump_gate() and isinstance(ns.pc, int) and isinstance(ns.mode, int) \
                        and ns.pc == s.pc and ns.mode == s.mode and not ns.nloop and not node.stmts:
                    # Round 70 (real-executor dump only): an empty node whose only successor is
                    # itself (a self-rewriting decoder the exec freeze left in place, or an
                    # opaque self-jump) is not a real loop when the run went on: follow the pc
                    # the execution trace recorded. Without this hub #9's 103:11225 was a dead
                    # `while true do end`. Empty node + run_succ advancing only, so real loops
                    # (which have a body, or whose run stayed on the pc) are untouched.
                    rs_ = lf.dump.run_successor(lf.proto, s.pc)
                    if rs_ is not None and rs_ != s.pc:
                        ns = State(ns.mode, rs_, ns.kstack, ns.jregs, ns.ov, ns.packs, ns.locs, ns.tops, ns.nloop, ns.shadow)
                        leaf_.outcome = Next(ns)
                        if _D_RUNSUCC:
                            print("[self-succ] %s:%s self-loop redirected to run_succ %s" % (s.mode, s.pc, rs_), file=sys.stderr)
                if ns.locs:
                    # compiled stack code has few stack depths per pc (one,
                    # except at a shared pop-and-jump, a "hub"); ever new ones
                    # are a path where the stack grows each round: cut it off
                    if ns.pc != s.pc + 1 and s.locs and ns.locs < s.locs:
                        hubs.add((s.mode, s.pc))
                    seen_locs = depth_at.setdefault((ns.mode, ns.pc), set())
                    if ns.locs not in seen_locs and len(seen_locs) >= MAX_STACK_DEPTHS \
                            and (ns.mode, ns.pc) not in hubs:
                        node.error = "stack depth %s at %s:%s (seen %s)" % (
                            ns.locs[0][1], ns.mode, ns.pc, sorted(x[0][1] for x in seen_locs))
                        continue
                    seen_locs.add(ns.locs)
                if SHADOW_MEET and (ns.shadow or (SHADOW_FILL and SHADOW_MEET_FIRST and getattr(lf, "shadow_keys", None))):
                    ns = _shadow_meet(lf, ns, link, shadow_core)
                    if ns is not leaf_.outcome.state:
                        leaf_.outcome = Next(ns)    # (the emitted graph follows the merged state)
                nk = ns.key(link)
                if KSTACK_MAX and isinstance(nk[2], int) and nk[2] > KSTACK_MAX:
                    # Round 23: the VM's linked frame stack (generic-for frames)
                    # deeper than any script nests loops: a cycle that pushes a
                    # frame per lap and never pops (a junk path; cf96f658 reached
                    # depth 999 and filled the state limit). DEVIRT_KSTACK_MAX=0: off.
                    node.error = "linked frame stack deeper than %d at %s:%s" % (KSTACK_MAX, ns.mode, ns.pc)
                    continue
                # a long-lived unread pack (the entry's `...`) killed inside a
                # loop gives the loop a second copy: leave such packs out of the
                # states (the register still holds the table.pack) and restart
                core = nk[:5]
                seen = pack_sets.setdefault(core, nk[5])
                if seen != nk[5]:
                    bad = (set(seen) ^ set(nk[5])) & lf.pack_killed
                    if bad - lf.pack_unstable:
                        lf.pack_unstable |= bad
                        return s0, order, True
                    # a pack made inside a loop gets a new temp on every trip:
                    # the same instruction keeps coming back with another
                    # pack and the walk unrolls the loop until the state
                    # limit. Its register is left out of the states.
                    variants = pack_variants.setdefault(core, set())
                    variants.add(nk[5])
                    if len(variants) >= 3:
                        regs = {r for r, _ in set(seen) ^ set(nk[5])} - lf.pack_unstable_regs
                        if regs:
                            lf.pack_unstable_regs |= regs
                            return s0, order, True
                self.edges.setdefault(k, set()).add(nk)
                if nk not in facts:
                    facts[nk] = nf
                    if SHADOW_FACTS_FIRST:
                        # Round 29: the facts of the first arrival (a loop's entry
                        # edge): in-place decryptors run on the first execution,
                        # so their keys come from the first iteration's values
                        ffo_ = first_out.get(id(leaf_)) if first_out is not None else None
                        facts_first[nk] = dict(ffo_ if ffo_ is not None else nf)
                    states[nk] = ns
                    self.pred[nk] = k
                    changed = True
                else:
                    old = facts[nk]
                    m = meet(old, nf)
                    changed = m != old
                    facts[nk] = m
                if changed and nk not in inwork:
                    work.append(nk)
                    inwork.add(nk)
        if mem_cut:
            pid_ = self.dump.pid_of_table.get(lf.proto.tid, "t%s" % lf.proto.tid)
            print("[!] the walk of function %s was cut at %d states: it had taken %d MB (limit %d MB, "
                  "DEVIRT_WALK_MEM_MB); the function is lifted as far as its first %d states go"
                  % (pid_, len(order), _rss_mb() - mem0, WALK_MEM_MB, min(len(order), WALK_MEM_KEEP)),
                  file=sys.stderr)
            # give the memory back: keep the first states only (their successors that were
            # dropped become "unexplored successor" blocks, like at the state limit)
            if len(order) > WALK_MEM_KEEP:
                del order[WALK_MEM_KEEP:]
            kept = {k_ for k_, _ in order}
            facts = {k_: v_ for k_, v_ in facts.items() if k_ in kept}
            self.pred = {k_: v_ for k_, v_ in self.pred.items() if k_ in kept}
            self.edges = {k_: v_ for k_, v_ in self.edges.items() if k_ in kept}
            self.facts = facts
            lf.walk_mem_cut = True
            st.__dict__.pop("_empty_memo", None)
            return s0, order, False
        self.facts = facts
        if TRACE_KEY:
            print("[trace-end] order=%d work=%d states=%d nodes=%d unvisited=%r" % (
                len(order), len(work), len(states), len(nodes),
                [k_ for k_ in states if k_ not in nodes][:5]), file=sys.stderr)
        if work and os.environ.get("DEVIRT_WALK_STATS"):
            import collections
            keys = [k_ for k_, _ in order]
            c = collections.Counter(k_[:2] for k_ in keys)
            print("[walk] proto %s cut at %d states: %d distinct pcs; most repeated %s" % (
                self.dump.pid_of_table.get(lf.proto.tid, "t%s" % lf.proto.tid), len(keys), len(c),
                c.most_common(5)), file=sys.stderr)
            print("[walk]   facts per state: avg %.1f, distinct dict objects %d; empty nodes %d" % (
                sum(len(v_) for v_ in facts.values()) / max(1, len(facts)), len({id(v_) for v_ in facts.values()}),
                sum(1 for _, n_ in order if not n_.stmts)), file=sys.stderr)
            top = c.most_common(1)[0][0]
            for k_ in [k_ for k_ in keys if k_[:2] == top][:5]:
                print("[walk]   %s" % (repr(k_)[:300],), file=sys.stderr)
        if pending:
            lf.jump_regs |= pending
            return s0, order, True
        if getattr(lf, "live_unfrozen", False):
            lf.live_unfrozen = False
            lf.live_vote_walks = getattr(lf, "live_vote_walks", 0) + 1
            if lf.live_vote_walks <= 6:
                st.__dict__.pop("_empty_memo", None)
                return s0, order, True
        if getattr(lf, "held_restart", False):
            lf.held_restart = False
            lf.held_walks = getattr(lf, "held_walks", 0) + 1
            if lf.held_walks <= 6:
                st.__dict__.pop("_empty_memo", None)
                return s0, order, True
        if getattr(lf, "undo_new", False):
            lf.undo_new = False
            lf.undo_walks = getattr(lf, "undo_walks", 0) + 1
            if lf.undo_walks <= 6:
                st.__dict__.pop("_empty_memo", None)
                return s0, order, True
        pend_ = lf.__dict__.get("pending_key_regs")
        if pend_ and KEYREG_DEFER:
            # (Round 34: every decryptor-key source register this walk found, in one restart)
            del lf.__dict__["pending_key_regs"]
            lf.key_regs |= pend_
            st.__dict__.pop("_empty_memo", None)
            return s0, order, True
        if getattr(lf, "shadow_meet_new", False):
            # Round 29: shadow merge points found in this walk: walk again
            # with all of them applied from the start (bounded)
            lf.shadow_meet_new = False
            lf.shadow_meet_walks = getattr(lf, "shadow_meet_walks", 0) + 1
            if lf.shadow_meet_walks <= SHADOW_MEET_RESTARTS:
                return s0, order, True
        back_ = lf.__dict__.pop("stale_back", None) if STALE_UNDO else None
        if back_ is not None:
            errs_ = sum(1 for _, n_ in order if getattr(n_, "error", None))
            if errs_ > back_[2] or (errs_ and len(order) < back_[3]):
                st.gov.d.clear()
                st.gov.d.update(back_[0])
                st.writer_log = back_[1]
                st.gov_epoch = getattr(st, "gov_epoch", 0) + 1
                st.__dict__.pop("_empty_memo", None)
                lf.stale_walks = 99
                if os.environ.get("DEVIRT_STALE_DEBUG"):
                    print("[stale] proto %s: worse after it (%d failed instructions, %d states; before %d, %d): put back" % (
                        self.dump.pid_of_table.get(lf.proto.tid, "t%s" % lf.proto.tid), errs_, len(order), back_[2], back_[3]),
                        file=sys.stderr)
                return s0, order, True
        if STALE_UNDO and not getattr(lf, "sf_off", False) and st.__dict__.get("writer_log")                 and getattr(lf, "stale_walks", 0) < 3 and not getattr(lf, "walk_mem_cut", False):
            reached_ = st.walk_reached | {(k_[0], k_[1]) for k_, _ in order}
            stale_ = [w_ for w_ in st.writer_log if w_ not in reached_]
            # (only when a slot of an instruction the walk did reach is involved)
            pcs_ = {pc_ for _, pc_ in reached_}
            n_ = 0
            snap_ = (dict(st.gov.d), {w_: list(l_) for w_, l_ in st.writer_log.items()},
                     sum(1 for _, n2_ in order if getattr(n2_, "error", None)), len(order))
            for w_ in stale_:
                if not any(k_[1] in pcs_ for k_, _ in st.writer_log[w_]):
                    continue
                for k_, x_ in st.writer_log.pop(w_):
                    cur_ = st.gov.d.get(k_)
                    if type(cur_) is int:
                        st.gov.d[k_] = cur_ ^ x_
                        n_ += 1
            if n_:
                lf.stale_back = snap_
                lf.stale_walks = getattr(lf, "stale_walks", 0) + 1
                st.gov_epoch = getattr(st, "gov_epoch", 0) + 1
                st.__dict__.pop("_empty_memo", None)
                if os.environ.get("DEVIRT_STALE_DEBUG"):
                    print("[stale] proto %s: %d slot writes of %d unreached instruction(s) taken out; walking again" % (
                        self.dump.pid_of_table.get(lf.proto.tid, "t%s" % lf.proto.tid), n_, len(stale_)), file=sys.stderr)
                return s0, order, True
        return s0, order, False

def show_op(prog, key, mode, pc, force_op=None):
    cap = prog.dump.protos[key]
    vm = prog.vm_of(cap)
    lf = ProtoLifter(vm, prog.dump, vm.vmobj_of(cap), vm.proto_of(cap),
                     LTable(), prog.globals)
    st = make_stepper(vm, lf)
    lines = getattr(vm, "src_lines", None) or prog.lines
    vroot = getattr(vm, "src_root", None) or prog.root
    for i, ifn, w in st.loops:
        c = st.conds.get(i)
        if c is None:
            if mode != 0:
                continue
        else:
            k = c["right"] if c["right"]["type"] == "AstExprConstantNumber" else c["left"]
            if S.fix_int(k["value"]) != mode:
                continue
        d = [x for x in vmmap.find_dispatchers(vroot) if x["node"] is w][0]
        arrs = {}
        for nm, keys in vm.maker_decls.items():
            if len(keys) == 1 and keys[0] in lf.maker_scope.vars:
                v = lf.maker_scope.vars[keys[0]]
                if isinstance(v, LTable) and id(v) in lf.proto_arrays:
                    arrs[nm] = v
        # the loop's opcode array is named in the dispatch statement; resolve via VM scope aliases
        opname = d["arr"]
        cs = st.cs
        it = S.Interp(lf)
        _, inner = st._fresh_scopes(None, it)
        stmt = w["body"]["body"][0]
        opv = it.eval(vmmap.ungroup(stmt["values"][0])["expr"], inner)
        op = opv.get(pc) if force_op is None else force_op
        print("mode %d pc %d: op %s (array %s)" % (mode, pc, op, opname))
        for nm, v in sorted(arrs.items()):
            print("   %s[%d] = %s" % (nm, pc, fmt_any(v.get(pc))))
        blk = vmmap.resolve(d["tree"], d["op"], op, d.get("aliases"))
        print(vmmap.text_of(lines, blk) if blk else "<no handler>")
        return
    print("no loop for mode", mode)


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("protos")
    ap.add_argument("--raw", help="print the raw listing of one proto key")
    ap.add_argument("--lift", help="lift one proto key (with its closures) to Luau")
    ap.add_argument("--op", nargs=2, metavar=("PROTO", "MODE:PC[:OP]"), help="show the handler of one instruction (OP: as decrypted)")
    ap.add_argument("--all", metavar="OUT", help="lift every VM root (what deob.py --devirt writes) into OUT")
    ap.add_argument("--chunk", action="append", default=[], metavar="FILE",
                    help="original source of a loadstring'd VM chunk (*.chunk_<key>.luau written by deob.py)")
    a = ap.parse_args()
    if a.all:
        text, stats, reqs, bufs = lift_program(a.source, a.protos, a.chunk)
        with open(a.all, "w", encoding="utf-8", newline="\n") as f:
            f.write(finish_text(text) + "\n")
        print("%d functions, %d unlifted blocks, %d unstructured jumps, %d constant requests"
              % (stats["functions"], stats["errors"], stats["fallbacks"], len(reqs)))
        print("missing constants:", LAST_DUMP[0].misses if LAST_DUMP else None)
        return
    prog = Program(a.source, a.protos, a.chunk)
    if a.op:
        show_op(prog, a.op[0], *[int(x) for x in a.op[1].split(":")])
        return
    if a.lift:
        prog.requests = set()
        cap = prog.dump.protos[a.lift]
        vm = prog.vm_of(cap)
        fl = FunctionLifter(prog)
        lines = fl.lift(vm, vm.vmobj_of(cap), vm.proto_of(cap), UpList(), {})
        import codegen
        print("\n".join(lines).replace(codegen.LONG_NL, "\n"))
        print("-- stats %s, %d constant requests" % (fl.stats, len(prog.requests)))
        return
    if a.raw:
        s0, order, lf = prog.lift_raw(a.raw)
        print("-- proto %s entry %s:%s" % (a.raw, s0.mode, s0.pc))
        for k, node in sorted(order, key=lambda kn: kn[0][1]):
            print("[%s:%d d%d]%s" % (k[0], k[1], k[2], " op %s" % (getattr(node, "op", None),) if _D_TB else ""))
            if getattr(node, "error", None):
                print("  !! " + node.error)
            for line in fmt_node(node, "  "):
                print(line)
        print("-- %d constant requests" % len(lf.requests))


# --------------------------------------------------------------------------
# whole functions -> Luau

REG_PREFIX = "rstuvwxyzabcdefghijklmnopq"
# Roblox library tables (dump {"g": NAME}) whose members lift as NAME.member
LIBRARY_TABLES = frozenset(("table", "math", "os", "task", "coroutine", "string", "bit32", "buffer",
                            "utf8", "debug", "vector"))
LUA_KEYWORDS = frozenset(w.encode() for w in (
    "and break do else elseif end false for function if in local nil not or repeat return then true "
    "until while continue").split())
REG_ARRAY = 1000000     # register-resident arrays: Reg(REG_ARRAY + base)
SINGLE_DEF = not os.environ.get("DEVIRT_NO_SINGLE_DEF")      # Round 48
SHADOW_BASE = 1500000   # shadow registers of the 15.1 second layout (Stepper._shadow_locals)


def _miss_log(lf, obj, key, path):
    """DEVIRT_MISS_LOG=<file> (Round 36, research): one line per undecoded read of a lazy table:
    the function and instruction, the table, the key, and which tables hold it under which key
    (a table that no proto reaches through integer keys has no request path)."""
    try:
        d = lf.dump
        holders = []
        for t in list(getattr(d, "tables", {}).values()):
            if not isinstance(t, LTable):
                continue
            for k_, v_ in t.h.items():
                if v_ is obj:
                    holders.append("t%s[%r] (path %s)" % (t.tid, k_, d.paths().get(t.tid)))
                    if len(holders) >= 6:
                        break
            if len(holders) >= 6:
                break
        with open(os.environ["DEVIRT_MISS_LOG"], "a", encoding="utf-8") as f:
            f.write("proto %s pc %s: table t%s (%d slots, lazy %s, path %s) key %r; held by: %s\n" % (
                d.pid_of_table.get(lf.proto.tid, "t%s" % lf.proto.tid), getattr(lf, "cur_step_pc", "?"),
                obj.tid, len(obj.h), obj.tid in d.lazy, path, key, "; ".join(holders) or "nothing in the dump"))
    except Exception as ex:  # noqa: BLE001 - research output only
        print("[miss-log] %s" % ex, file=sys.stderr)


class FunctionLifter:
    """Lifts one proto (and, recursively, the closures it creates) to Luau lines."""

    def __init__(self, prog):
        self.prog = prog
        self.stats = {"functions": 0, "errors": 0, "fallbacks": 0}
        self.lifted = set()

    def lift(self, vm, vmobj, proto, upvals, upnames, depth=0):
        self.stats["functions"] += 1
        self.lifted.add(id(proto))
        self.prog.dump.set_patch_scope(id(proto))
        lf = ProtoLifter(vm, self.prog.dump, vmobj, proto, upvals, self.prog.globals)
        lf.arg_consts = arg_consts_for(self.prog, proto)
        _note_arg_use(self.prog, proto, lf.arg_consts)
        lf.upval_consts = upval_consts_for(self.prog, proto)
        lf.upval_truthy = upval_truthy_for(self.prog, proto)
        lf.upval_closures = (self.prog.__dict__.get("upval_closures") or {}).get(id(proto))
        st = make_stepper(vm, lf)
        tw0 = time.monotonic()
        for _ in range(WALK_RESTARTS):
            s0, order, restart = self.prog._walk(vm, lf, st, WALK_LIMIT)
            if not restart:
                break
        cut = getattr(lf, "walk_mem_cut", False)    # (Round 36: no alternative walks of a cut function)
        alt = None if cut else self.prog.outer_sp_walk(
            vm, lambda: ProtoLifter(vm, self.prog.dump, vmobj, proto, upvals, self.prog.globals),
            st, order, WALK_LIMIT)
        if alt:
            lf, st, s0, order = alt
        alt = None if cut else self.prog.upval_alt_walk(
            vm, lambda: ProtoLifter(vm, self.prog.dump, vmobj, proto, upvals, self.prog.globals),
            lf, order, WALK_LIMIT)
        if alt:
            lf, st, s0, order = alt
        lf.hint_ctx.final = True        # (this lifter's creation sites are the ones that count)
        if os.environ.get("DEVIRT_NORETURN_DEBUG") and order:
            kinds_ = {}
            for _, n_ in order:
                stack_ = [n_]
                while stack_:
                    x_ = stack_.pop()
                    if x_ is None:
                        continue
                    if x_.cond is not None:
                        stack_ += [x_.then, x_.els]
                    else:
                        k_ = (type(x_.outcome).__name__, bool(getattr(x_, "error", None)))
                        kinds_[k_] = kinds_.get(k_, 0) + 1
            if not any(k_[0] == "Ret" for k_ in kinds_) and len(order) < 100:
                print("[noreturn?]   errors: %s" % [str(n_.error)[:90] for _, n_ in order if getattr(n_, "error", None)], file=sys.stderr)
            if not any(k_[0] == "Ret" for k_ in kinds_) or len(order) <= 6:
                print("[noreturn?] proto t%s (%s, id %x): %d states, leaves %s" % (
                    getattr(proto, "tid", None), type(vm).__name__, id(proto) & 0xffffff, len(order), kinds_), file=sys.stderr)
        if NORETURN and getattr(proto, "tid", None) is not None and lf.__dict__.get("def_clos"):
            seed_, DEFCLOS_SEED_ = DEFCLOS_SEED.pop(proto.tid, None), None
            try:
                got_ = {r_: _def_closure(lf, r_) for r_ in lf.def_clos}
            finally:
                if seed_ is not None:
                    DEFCLOS_SEED[proto.tid] = seed_
            got_ = {r_: t_ for r_, t_ in got_.items() if type(t_) is int}
            if got_:
                DEFCLOS_NOW[proto.tid] = got_
        if NORETURN and getattr(proto, "tid", None) is not None and _never_returns(order):
            NORETURN_TIDS.add(proto.tid)
            if os.environ.get("DEVIRT_NORETURN_DEBUG"):
                print("[noreturn] proto t%s (%d states) has no return path" % (proto.tid, len(order)), file=sys.stderr)
        backend.TIMES["walk"] = backend.TIMES.get("walk", 0.0) + time.monotonic() - tw0
        if os.environ.get("DEVIRT_WALK_DUMP") and (
                any(getattr(n_, "error", None) for _, n_ in order)
                or str(self.prog.dump.pid_of_table.get(proto.tid)) in os.environ.get("DEVIRT_WALK_DUMP_PIDS", "").split(",")):
            # (Round 39: DEVIRT_WALK_DUMP_PIDS=34,41: these protos also when they have no hole)
            # research: the walk of every proto that has an unlifted block
            with open(os.environ["DEVIRT_WALK_DUMP"], "a", encoding="utf-8") as wf:
                wf.write("== proto tid %s (pid %s) entry %s:%s\n" % (proto.tid, self.prog.dump.pid_of_table.get(proto.tid),
                                                                    s0.mode, s0.pc))
                wf.write("  path %s fields %s args %s\n" % (
                    self.prog.dump.paths().get(proto.tid),
                    {k_: (v_ if not isinstance(v_, LTable) else "t%s(%d)" % (v_.tid, len(v_.h))) for k_, v_ in proto.h.items()},
                    getattr(lf, "arg_consts", None)))
                wf.write("  lifter arrays at entry pc: %s; proto_arrays %d; outer %s%s" % (
                    {k_: (v_.tid, v_.get(s0.pc)) for k_, v_ in (self.prog.dump.cap_of_proto(proto) or {}).items()
                     if isinstance(v_, LTable) and id(v_) in lf.proto_arrays},
                    len(lf.proto_arrays), [nm_ for _, nm_ in vm.info.get("outer", ())][:40], chr(10)))
                if str(proto.tid) in os.environ.get("DEVIRT_WALK_DUMP_ARRAYS", "").split(","):
                    for k_, v_ in (self.prog.dump.cap_of_proto(proto) or {}).items():
                        if isinstance(v_, LTable) and id(v_) in lf.proto_arrays:
                            wf.write("  array %s t%s: %s%s" % (k_, v_.tid, [v_.get(i_) if not isinstance(v_.get(i_), LTable) else "T" for i_ in range(0, v_.length() + 4)], chr(10)))
                            wf.write("  gov   %s t%s: %s%s" % (k_, v_.tid, [st.gov.d.get((id(v_), i_), "-") for i_ in range(0, v_.length() + 4)], chr(10)))
                            fz__ = st.__dict__.get("frozen") or {}
                            wf.write("  froz  %s t%s: %s%s" % (k_, v_.tid, [fz__.get((id(v_), i_), "-") for i_ in range(0, v_.length() + 4)], chr(10)))
                for ck_, cv_ in self.prog.dump.protos.items():
                    if any(v_ is proto for v_ in cv_.values()):
                        wf.write("  capture %s: %s%s" % (ck_, {k_: ("t%s(%d)" % (v_.tid, len(v_.h)) if isinstance(v_, LTable) else repr(v_)[:40])
                                                              for k_, v_ in cv_.items()}, chr(10)))
                for arr_ in [v_ for v_ in proto.h.values() if isinstance(v_, LTable) and id(v_) in lf.proto_arrays]:
                    ch_ = ["%s:%s->%s" % (pc_, arr_.get(pc_), st.gov.d[(id(arr_), pc_)]) for pc_ in range(1, arr_.length() + 3)
                           if (id(arr_), pc_) in st.gov.d]
                    wf.write("  gov arr#%s: %s\n" % (arr_.tid, " ".join(ch_)))
                for k_, n_ in order:
                    wf.write("[%s:%s d%s] op %s locs %s\n" % (k_[0], k_[1], k_[2], getattr(n_, "op", None), k_[6]))
                    if getattr(n_, "error", None):
                        wf.write("  !! %s\n" % n_.error)
                    for line_ in fmt_node(n_, "  "):
                        wf.write(line_[:300] + "\n")
        if os.environ.get("DEVIRT_FN_LOG"):
            print("[fn] proto %s: %d states, walk %.1fs" % (
                self.prog.dump.pid_of_table.get(proto.tid, "t%s" % proto.tid), len(order),
                time.monotonic() - tw0), file=sys.stderr, flush=True)
        self.prog.requests |= lf.requests
        if lf.reg_arrays:
            k0 = s0.key(vm.kstack_link)
            for k, node in order:
                if k == k0:
                    node.stmts[0:0] = [Assign(Reg(REG_ARRAY + b), S.NewTable()) for b in sorted(lf.reg_arrays)]
                    break
        if getattr(lf, "shadow_init", None) and getattr(lf, "shadow_used", None):
            # shadow registers (15.1 second layout) start with the VM closure's
            # constants; declared where the function was entered
            used = {idx for k, (nm, idx, init) in getattr(st, "shadow", {}).items() if k in lf.shadow_used} \
                if isinstance(getattr(st, "shadow", None), dict) else {idx for idx, _ in lf.shadow_init}
            k0 = s0.key(vm.kstack_link)
            for k, node in order:
                if k == k0:
                    node.stmts[0:0] = [Assign(Reg(idx), Const(init)) for idx, init in lf.shadow_init if idx in used]
                    break
        frames = {}
        for c in lf.children:
            if any(isinstance(e, (RegFile, FrameProxy)) for e in c.upvals):
                if id(c.proto) not in frames:
                    frames[id(c.proto)] = self.frame_regs(vm, vmobj, c)
                c.frame_map = frames[id(c.proto)]
                c.frame_regs = sorted({r for i, e in enumerate(c.upvals, c.up_base) if isinstance(e, RegFile)
                                       for r in c.frame_map.get(i, ())})
        me = sys.modules[__name__]
        apply_frame_calls(order)
        drop_idle_closes(order, lf.captured_regs)
        prefix = REG_PREFIX[depth % len(REG_PREFIX)]
        lines, self.params, nerr, fallbacks = backend.lower(
            s0.key(vm.kstack_link), order, me, vm.kstack_link, prefix, upnames,
            lambda x, names: self.closure(vm, vmobj, x, names, depth))
        self.stats["fallbacks"] += fallbacks
        if _D_DEBUG:
            pid = self.prog.dump.pid_of_table.get(proto.tid)
            lines.insert(0, "-- proto %s" % (pid if pid is not None else "t%s" % proto.tid))
        self.stats["errors"] += nerr
        return lines

    def frame_regs(self, vm, vmobj, c, depth=0):
        """{upvalue index: registers} a closure reads or writes through the
        register frames it captured (`s[k] = s`), found by walking it (and
        its own closures that get the frame passed through)."""
        idx = [i for i, e in enumerate(c.upvals, getattr(c, "up_base", 1)) if isinstance(e, (RegFile, FrameProxy))]
        cvm = getattr(c, "vm", None) or vm
        memo = self.__dict__.setdefault("_frame_memo", {})
        mkey = (id(c.proto), id(cvm), tuple(idx))
        if mkey in memo:
            return memo[mkey]
        uses = memo[mkey] = {}
        try:
            lf = ProtoLifter(cvm, self.prog.dump, vmobj, c.proto, UpList(idx), self.prog.globals)
            lf.walk_only = True
            st = make_stepper(cvm, lf)
            for _ in range(WALK_RESTARTS):
                _, _, restart = self.prog._walk(cvm, lf, st, WALK_LIMIT)
                if not restart:
                    break
        except Unsupported:
            return uses
        for i, r in lf.frame_uses:
            uses.setdefault(i, set()).add(r)
        if depth < 8:
            for g in lf.children:
                if any(isinstance(e, FrameProxy) for e in g.upvals):
                    for gi, regs in self.frame_regs(cvm, vmobj, g, depth + 1).items():
                        e = g.upvals[gi - getattr(g, "up_base", 1)]
                        if isinstance(e, FrameProxy):
                            uses.setdefault(e.idx, set()).update(regs)
        return uses

    def closure(self, vm, vmobj, c, parent_names, depth):
        import codegen as CG
        proto = c.proto
        if id(proto) in self.lifted:
            return CG.FuncE(["function(...) --[[ recursive proto ]] end"])
        capnames = getattr(c, "capnames", {})
        if os.environ.get("DEVIRT_CAPNAME_DEBUG"):
            print("[capnames] proto t%s ups %s names %s base %s" % (getattr(proto, "tid", "?"), [
                (dict(e.h) if isinstance(e, LTable) else e) for e in c.upvals], capnames, getattr(c, "up_base", 1)), file=sys.stderr)
        upnames = {}
        fmap = getattr(c, "frame_map", {})
        if isinstance(c, PlainClosure):
            names = {}
            for i, e in enumerate(c.upvals, 1):
                if isinstance(e, MaybeBox):
                    names[i] = capnames.get(e.reg, "nil")
                elif isinstance(e, LTable):
                    ints = [v for v in e.h.values() if isinstance(v, int)]
                    names[i] = capnames.get(ints[0], "nil") if ints else "nil"
                elif isinstance(e, BoxProxy):
                    names[i] = parent_names.get(("up", e.idx), "upv%d" % e.idx)
                else:
                    names[i] = _up_literal(e) or "nil"
            text = re.sub("\x01LPHBOX(\\d+)\x01", lambda m: names.get(int(m.group(1)), "nil"), c.text)
            f = CG.FuncE(text.split("\n"))
            f.captures = set(names.values())
            return f
        for i, e in enumerate(c.upvals, getattr(c, "up_base", 1)):
            if isinstance(e, RegFile):
                # the parent's frame: upv[i][r] is the parent's local r
                for r in fmap.get(i, ()):
                    upnames[(i, r)] = capnames.get(r, "nil")
            elif isinstance(e, FrameProxy):
                # a frame the parent got as its own upvalue
                for r in fmap.get(i, ()):
                    upnames[(i, r)] = parent_names.get(("up", (e.idx, r)), "upv%d_%d" % (e.idx, r))
            elif isinstance(e, LTable):
                vals = list(e.h.values())
                ints = [v for v in vals if isinstance(v, int)]
                if any(isinstance(v, RegFile) for v in vals) and ints:
                    upnames[i] = capnames.get(ints[0], "nil")
                else:
                    # a box of the parent's own upvalue list
                    ups = [v for v in vals if isinstance(v, UpContainer)]
                    upnames[i] = parent_names.get(("up", ups[0].idx), "upv%d" % ups[0].idx) if ups else "nil"
            elif isinstance(e, Reg):
                upnames[i] = capnames.get(e.n, "nil")
            elif isinstance(e, MaybeBox):
                upnames[i] = capnames.get(e.reg, "nil")
            elif isinstance(e, (BoxProxy, Upval)):
                upnames[i] = parent_names.get(("up", e.idx), "upv%d" % e.idx)
            else:
                upnames[i] = _up_literal(e) or "nil"
        params = ["..."]
        fidx = [i for i, e in enumerate(c.upvals, getattr(c, "up_base", 1)) if isinstance(e, (RegFile, FrameProxy))]
        cvm = getattr(c, "vm", None) or vm
        # the same proto closed over at several sites (the walk visits a
        # closure op once per state, tail duplication copies code): lift once
        ckey = (id(proto), id(cvm), tuple(fidx), depth, tuple(sorted(upnames.items(), key=repr)))
        memo = self.__dict__.setdefault("_closure_memo", {})
        e0 = None
        if ckey in memo:
            lines, params = memo[ckey]
        else:
            e0 = self.stats.get("errors", 0)
            try:
                lines = self.lift(cvm, vmobj, proto, UpList(fidx), upnames, depth + 1)
                params = self.params
            except Unsupported as ex:
                lines = ["error(\"devirt: could not lift closure: %s\")" % str(ex).replace("\"", "'")]
            memo[ckey] = (lines, params)
        self.lifted.discard(id(proto))
        fb = getattr(c, "fallback_text", None)
        if fb is not None and any("error(\"devirt:" in l or _PSEUDO_CALL.search(l) for l in lines):
            # an LPH_JIT state machine lifted with gaps: its source text is exact
            if e0 is not None:
                self.stats["errors"] = e0       # (its gaps are not in the output)
            f = CG.FuncE(fb.split("\n"))
            f.captures = set()
            return f
        f = CG.FuncE(["function(%s)" % ", ".join(params)] + ["\t" + l for l in lines] + ["end"])
        f.captures = set(upnames.values())
        return f


_PSEUDO_CALL = re.compile(r"\b(?:nfi\d+_\d+|[A-Za-z_]{1,3}_\d+)\(\)")      # leftover loop state (`nfi1_0()`)


def stmt_exprs(st):
    import codegen as CG
    out = []
    if isinstance(st, CG.AssignS):
        out += [t for t in st.targets]
        out += list(st.values.items)
    elif isinstance(st, (CG.CallS, CG.TempDef)):
        out.append(st.call)
    elif isinstance(st, CG.SetListS):
        out.append(st.tbl)
        out += list(st.values.items)
    return out


def collect_regs(body):
    import codegen as CG
    import structure as ST
    regs = set()

    def ex(e):
        if e is None:
            return
        for x in CG.walk(e):
            if isinstance(x, Reg):
                regs.add(x.n)

    def multi(m):
        if m is None:
            return
        for x in m.items:
            ex(x)
        if m.tail is not None:
            ex(CG.TailRef(m.tail))

    def blk(stmts):
        for s_ in stmts:
            if isinstance(s_, CG.AssignS):
                for t in s_.targets:
                    ex(t)
                multi(s_.values)
            elif isinstance(s_, (CG.CallS, CG.TempDef)):
                ex(s_.call)
            elif isinstance(s_, CG.SetListS):
                ex(s_.tbl)
                multi(s_.values)
            elif isinstance(s_, ST.SIf):
                ex(s_.cond)
                blk(s_.then)
                blk(s_.els)
            elif isinstance(s_, ST.SLoop):
                blk(s_.body)
                ex(s_.cond)
                if s_.kind == "for":
                    regs.add(s_.forinfo[0])
                    for x in s_.forinfo[1]:
                        ex(x)
                elif s_.kind == "forin":
                    regs.update(s_.forinfo[0])
                    for x in s_.forinfo[1]:
                        ex(x)
            elif isinstance(s_, ST.SReturn):
                multi(s_.values)
    blk(body)
    return regs


def refine_loops(body):
    """Placeholder: loop shapes (for / while cond) are recognized later."""
    return body


def _vm_roots(prog):
    """[(maker tag, [(seq, pid, cap), ...] sorted)] with the payload VM last, and its tag."""
    by_vm = {}
    for key, cap in prog.dump.protos.items():
        if cap.get("__maker") is None:
            continue
        # the root of a VM is the first proto it made a closure of
        by_vm.setdefault(cap["__maker"], []).append((cap.get("__seq") or 0, key, cap))
    # the payload is the VM created last (Luraph's loader VM makes its
    # closures first; a payload that stopped early may have fewer protos):
    # it comes last and the file ends by running it
    vms = sorted(by_vm.items(), key=lambda kv: min(x[0] for x in kv[1]))
    payload = vms[-1][0] if vms else None
    vms.sort(key=lambda kv: kv[0] == payload)
    # Round 68: from a real executor dump the runtime records no root callee and
    # the "last-made VM" pick can land on a 1-proto decoy VM whose seq sits
    # inside the real payload VM's seq range. When root_callee is unknown and we
    # have an execution trace, prefer the VM whose protos ran the most pcs, but
    # only when the current pick is suspect: it has <2 protos, or its seq range
    # interleaves another VM's (a normal loader+payload pair does not overlap).
    if (rc := prog.dump.root_callee) is None and getattr(prog.dump, "executed", None) and len(vms) > 1:
        def _exec_pcs(lst):
            n = 0
            for _, _, cap in lst:
                self = cap.get("self")
                if isinstance(self, LTable):
                    n += len(prog.dump.executed.get(self.tid, ()))
            return n
        cur = dict(vms).get(payload, [])
        cur_seqs = sorted(x[0] for x in cur)
        interleaved = any(
            tag != payload and cur_seqs
            and min(x[0] for x in lst) <= cur_seqs[-1]
            and max(x[0] for x in lst) >= cur_seqs[0]
            for tag, lst in vms)
        if len(cur) < 2 or interleaved:
            best_tag, best_lst = max(vms, key=lambda kv: _exec_pcs(kv[1]))
            if best_tag != payload and _exec_pcs(best_lst) > _exec_pcs(cur):
                payload = best_tag
                vms.sort(key=lambda kv: kv[0] == payload)
                print("[*] VM select: root callee unknown; picking VM with the most "
                      "executed pcs (%d protos) over the default (%d)" % (
                          len(best_lst), len(cur)), file=sys.stderr)
    for _, lst in vms:
        lst.sort(key=lambda x: (x[0], x[1]))
    # The script's main function is the proto Luraph's bootstrap root (pid 1)
    # called last; the runtime records it. Usually it is the root of the VM
    # made last, but each proto picks its interpreter, so the bootstrap and
    # the script can share one VM implementation (the root of that VM is
    # then the bootstrap) and later VMs may belong to script functions.
    rc = prog.dump.root_callee
    # DEVIRT_ROOT_SEQ=<n> / DEVIRT_ROOT_PID=<pid> (Round 21): lift the proto
    # created n-th (or with that dump pid) as the script root. A decrypted 15.1
    # payload runs on the SAME VM maker as the anti-tamper shell, and when the
    # run finishes the runtime records no root callee, so the default pick
    # (the first proto of the last VM) is the shell. tools: output/*.protos.json
    # lists each proto's __seq; the payload is usually the one created last.
    want_seq = os.environ.get("DEVIRT_ROOT_SEQ")
    want_pid = os.environ.get("DEVIRT_ROOT_PID")
    if want_seq or want_pid:
        for tag, lst in vms:
            hit = [x for x in lst if (want_seq and str(x[0]) == want_seq) or (want_pid and str(x[1]) == want_pid)]
            if hit:
                lst.remove(hit[0])
                lst.insert(0, hit[0])
                payload = tag
                vms.sort(key=lambda kv: kv[0] == payload)
                print("[*] DEVIRT_ROOT_%s: proto seq %s pid %s lifted as the script root" % (
                    "SEQ" if want_seq else "PID", hit[0][0], hit[0][1]), file=sys.stderr)
                return vms, payload
        print("[!] DEVIRT_ROOT_SEQ/PID: no dumped proto matches; using the default root", file=sys.stderr)
    for tag, lst in vms:
        hit = [x for x in lst if rc is not None and str(x[1]) == str(rc)]
        if hit:
            lst.remove(hit[0])
            lst.insert(0, hit[0])
            payload = tag
            vms.sort(key=lambda kv: kv[0] == payload)
            break
    # Some builds keep the script as a second static root: a proto no other
    # proto table refers to and that the bootstrap (pid 1 and the proto it
    # calls) cannot reach. Then that proto, not the bootstrap, is the script.
    for tag, lst in vms:
        if tag != payload or len(lst) < 2:
            continue
        alt = _static_payload_root(lst, rc)
        if alt is not None:
            lst.remove(alt)
            lst.insert(0, alt)
    return vms, payload


def _static_proto_graph(lst):
    """proto key -> keys of the protos its table refers to (directly, or
    through non-proto tables), from the dumped tables."""
    ptab = {}
    for x in lst:
        t = x[2].get("self")
        if isinstance(t, LTable):
            ptab[t.tid] = x[1]
    graph = {}
    for x in lst:
        t0 = x[2].get("self")
        found = set()
        if isinstance(t0, LTable):
            seen, todo = {t0.tid}, [t0]
            while todo:
                t = todo.pop()
                vals = list(t.h.values()) + [k for k in t.h if isinstance(k, LTable)]
                for v in vals:
                    if not isinstance(v, LTable):
                        continue
                    if v.tid in ptab:
                        if v.tid != t0.tid:
                            found.add(ptab[v.tid])
                    elif v.tid not in seen:
                        seen.add(v.tid)
                        todo.append(v)
        graph[x[1]] = found
    return graph


def _static_payload_root(lst, rc):
    """The (seq, key, cap) entry of a static root proto the bootstrap root
    cannot reach (the largest one), or None."""
    if os.environ.get("DEVIRT_NO_STATIC_ROOT"):
        return None
    graph = _static_proto_graph(lst)

    def closure(keys):
        out, todo = set(keys), list(keys)
        while todo:
            for c in graph.get(todo.pop(), ()):
                if c not in out:
                    out.add(c)
                    todo.append(c)
        return out
    first = min(lst, key=lambda x: (x[0], str(x[1])))
    boot = closure([first[1]] + [x[1] for x in lst if rc is not None and str(x[1]) == str(rc)])
    referenced = set().union(*graph.values()) if graph else set()
    cands = [x for x in lst if x[1] not in boot and x[1] not in referenced]
    if not cands:
        return None
    sizes = {x[1]: len(closure([x[1]])) for x in cands}
    best = max(cands, key=lambda x: (sizes[x[1]], -x[0]))
    # only a real script: it must reach more than a stray helper
    return best if sizes[best[1]] >= 2 else None


def program_roots(prog):
    """[(tag, pid, cap)] of the root protos lift_program lifts, in order."""
    vms, payload = _vm_roots(prog)
    loaders = bool(os.environ.get("DEVIRT_LOADERS"))
    return [(tag, lst[0][1], lst[0][2]) for tag, lst in vms if tag == payload or loaders]


LAST_REQUESTS = []


def lift_program(source, protos_path, chunk_paths=(), fetch=None):
    """The root proto of every VM -> Luau text (plus stats and constant requests).
    Round 39d: a second pass when functions were walked before their key argument was known
    (see ARG_RELIFT)."""
    ARG_SEED.clear()
    NORETURN_TIDS.clear()
    NORETURN_SEED.clear()
    DEFCLOS_NOW.clear()
    DEFCLOS_SEED.clear()
    NORETURN_USED[0] = 0
    t0 = time.monotonic()
    first = _lift_program_pass(source, protos_path, chunk_paths, fetch)
    prog = LAST_DUMP[0].prog if LAST_DUMP and getattr(LAST_DUMP[0], "prog", None) is not None else None
    if not ARG_RELIFT or prog is None or not first[1].get("errors"):
        return first
    seed, stale = _stale_arg_consts(prog)
    left = backend.time_left()
    took = time.monotonic() - t0
    nr_ = set(NORETURN_TIDS) if NORETURN else set()
    if not (stale or nr_) or (left is not None and left < took * 1.5):
        return first
    if stale:
        print("[*]   %d function(s) were walked before their key argument was known (%d unlifted blocks): "
              "lifting again with the arguments found" % (stale, first[1]["errors"]), file=sys.stderr)
    else:
        print("[*]   %d function(s) never return (%d unlifted blocks): lifting again, their calls end the path"
              % (len(nr_), first[1]["errors"]), file=sys.stderr)
    keep = (list(LAST_DUMP), list(LAST_REQUESTS))
    ARG_SEED.update(seed)
    NORETURN_SEED.update(nr_)
    DEFCLOS_SEED.update(DEFCLOS_NOW)
    DEFCLOS_NOW.clear()
    NORETURN_TIDS.clear()
    NORETURN_USED[0] = 0
    # Cap the second pass. A legitimate re-lift takes about as long as the first pass (it
    # walks the same protos with the key arguments now seeded). If it runs far longer it is
    # pathological and, measured, often reproduces the first pass's result byte-for-byte
    # (99ba879f: a 516s second pass that kept 509 fn / 65 blocks, identical to the first).
    # Give it a deadline of SECOND_PASS_MULT x the first pass; on TimeoutError keep the first
    # pass. Never alters a completed second pass. DEVIRT_NO_SECOND_CAP=1 restores no cap.
    _saved_deadline = getattr(backend._budget, "deadline", None)
    _cap_mult = float(os.environ.get("DEVIRT_SECOND_PASS_MULT", "3.0"))
    _capped = False
    if not os.environ.get("DEVIRT_NO_SECOND_CAP") and _cap_mult > 0:
        _cap_at = time.monotonic() + max(60.0, took * _cap_mult)
        if _saved_deadline is None or _cap_at < _saved_deadline:
            backend._budget.deadline = _cap_at
            _capped = True
    try:
        second = _lift_program_pass(source, protos_path, chunk_paths, fetch)
    except TimeoutError:
        if _capped:
            print("[*]   second pass ran past %.0fx the first pass (%.0fs cap) without finishing; "
                  "keeping the first pass" % (_cap_mult, max(60.0, took * _cap_mult)), file=sys.stderr)
        LAST_DUMP[:], LAST_REQUESTS[:] = keep
        return first
    finally:
        ARG_SEED.clear()
        if _capped:
            backend._budget.deadline = _saved_deadline
    if os.environ.get("DEVIRT_NORETURN_DEBUG"):
        print("[noreturn] seed %s, calls by callee fact: %s" % (sorted(NORETURN_SEED), NORETURN_STATS), file=sys.stderr)
    if NORETURN_USED[0]:
        print("[*]   %d call(s) of functions that never return end their path" % NORETURN_USED[0], file=sys.stderr)
    if second[1].get("errors", 0) < first[1].get("errors", 0) and NORETURN_USED[0]:
        # (junk behind such calls is gone: fewer functions is expected)
        print("[*]   second pass: %d functions, %d unlifted blocks (first: %d, %d): kept"
              % (second[1].get("functions", 0), second[1].get("errors", 0), first[1].get("functions", 0),
                 first[1].get("errors", 0)), file=sys.stderr)
        return second
    if second[1].get("errors", 0) <= first[1].get("errors", 0) and second[1].get("functions", 0) >= first[1].get("functions", 0):
        print("[*]   second pass: %d functions, %d unlifted blocks (first: %d, %d): kept"
              % (second[1].get("functions", 0), second[1].get("errors", 0), first[1].get("functions", 0),
                 first[1].get("errors", 0)), file=sys.stderr)
        return second
    print("[*]   second pass: %d functions, %d unlifted blocks: not better, the first pass is kept"
          % (second[1].get("functions", 0), second[1].get("errors", 0)), file=sys.stderr)
    LAST_DUMP[:], LAST_REQUESTS[:] = keep
    return first


def _lift_program_pass(source, protos_path, chunk_paths=(), fetch=None):
    prog = Program(source, protos_path, chunk_paths)
    prog.dump.fetcher = fetch
    LAST_DUMP[:] = [prog.dump]
    prog.requests = set()
    fl = FunctionLifter(prog)
    out = []
    vms, payload = _vm_roots(prog)
    payload_pid = None
    # Luraph's loader VMs are not part of the script (never called): lifted
    # only on request (DEVIRT_LOADERS=1, as local functions). The payload is
    # the chunk's own code: written at top level unless loaders are shown.
    loaders = bool(os.environ.get("DEVIRT_LOADERS"))
    for tag, lst in vms:
        _, pid, cap = lst[0]          # pid: the proto key (a number, or t<table id>)
        where = tag.decode("latin-1")
        if tag != payload and not loaders:
            if _D_DEBUG:
                out.append("-- (Luraph loader VM %s, %d protos: not part of the script, not lifted)"
                           % (where, len(lst)))
            continue
        try:
            vm = prog.vm_of(cap)
        except Unsupported as ex:
            out.append("-- VM %s: root proto #%s not lifted: %s" % (where, pid, ex))
            out.append("")
            continue
        proto = vm.proto_of(cap)
        vmobj = vm.vmobj_of(cap)
        role = "the script" if tag == payload else "Luraph loader, not called"
        if loaders or _D_DEBUG:
            out.append("-- VM %s: root proto #%s (%d protos captured; %s)" % (where, pid, len(lst), role))
        if tag == payload:
            payload_pid = pid
        lines = fl.lift(vm, vmobj, proto, UpList(), {}, 0)
        if tag == payload and not os.environ.get("DEVIRT_NO_V149_ROOT"):
            # Luraph 14.9: the script's functions are methods of one table the
            # bootstrap (the VM's first proto) builds and passes to the main
            # function (`args[523](args, ...)` lines only): lift the bootstrap,
            # which holds the table and the call
            boot = min(lst, key=lambda x: (x[0], str(x[1])))
            named = [x for x in fl.params if x != "..."]
            if boot[1] != pid and named and len(re.findall(
                    r"\b%s\[\d+\]\(%s\b" % (re.escape(named[0]), re.escape(named[0])), "\n".join(lines))) >= 3:
                try:
                    bvm = prog.vm_of(boot[2])
                    blines = fl.lift(bvm, bvm.vmobj_of(boot[2]), bvm.proto_of(boot[2]), UpList(), {}, 0)
                    lines, pid = blines, boot[1]
                except Unsupported:
                    pass
        if tag == payload and not loaders:
            out.append("")
            named = [x for x in fl.params if x != "..."]
            if named:
                out.append("local %s = ..." % ", ".join(named))
            out += lines
            payload_pid = None
            continue
        out.append("local function vm_root_%s(%s)" % (pid, ", ".join(fl.params)))
        out += ["\t" + l for l in lines]
        out.append("end")
        out.append("")
    if payload_pid is not None:
        out.append("return vm_root_%s(...)" % payload_pid)
    # Luraph runtime functions the script calls (SharedFn): stubs up front
    shared = []
    for n in sorted(prog.dump.shared.values()):
        shared += runtime_stub(n)
    vt = getattr(prog.dump, "vm_tables", None)
    if vt:
        shared = vm_tables_decl(vt) + shared
    if getattr(prog.dump, "uses_vmobj", False):
        shared = ["-- Luraph's VM object (its interpreter internals; not part of the script)",
                  "local LPH_VM = setmetatable({}, { __index = function() return function() end end })", ""] + shared
    if shared:
        at = next((i for i, l in enumerate(out) if l and not l.startswith("--")), len(out))
        out[at:at] = shared
    LAST_REQUESTS[:] = sorted(prog.requests)
    tp = time.monotonic()
    pre = "\n".join(out)
    if os.environ.get("DEVIRT_PREPOLISH"):
        # Round 36 (research): the program text before the whole-program text passes
        with open(os.environ["DEVIRT_PREPOLISH"], "w", encoding="utf-8", newline="\n") as f:
            f.write(pre)
    text = backend.polish(pre)
    backend.TIMES["polish"] = backend.TIMES.get("polish", 0.0) + time.monotonic() - tp
    if os.environ.get("DEVIRT_TIMING"):
        backend.print_times()
    return text, fl.stats, prog.requests, buffer_patches(prog.dump)


# one statement of a constant helper body: locals rN, if/else/end over them;
# group 1 = the expression part (checked with _CONST_SAFE, rN names removed)
_CONST_STMT = re.compile(r"^(?:else|end)()$|^(?:local r\d+ = |r\d+ = |return |if |elseif )?(.*?)(?: then)?$")
def _const_stmt_ok(line):
    m = _CONST_STMT.match(line)
    if not m:
        return False
    e = re.sub(r"\br\d+\b", "0", m.group(1) if m.group(1) is not None else (m.group(2) or ""))
    return bool(_CONST_SAFE.match(e)) if e.strip() else True


_CONST_SAFE = re.compile(r"^(?:[\s()+\-*/%^<>=~,.]|\d|0x[0-9a-fA-F]+|and|or|not|true|false|nil|"
                         r"bit32\.(?:band|bor|bxor|bnot|lshift|rshift|arshift|lrotate|rrotate|countlz|countrz|"
                         r"btest|extract|replace)|math\.(?:floor|abs|max|min))+$")


def _cc_dbg(fn, where):
    if _D_DEBUG:
        print("[constcall] lf%s: no value (line %d)" % (getattr(fn, "lfid", "?"), where), file=sys.stderr)


def const_vm_closure(dump, fn, args):
    """A call of a Luraph runtime closure (a VM closure made by the bootstrap,
    kept in a helper table; its arguments are not read: Luraph passes junk
    ones), whose body is a constant
    expression of its closed upvalues (Luraph v15's opaque-predicate helpers:
    `return -42273 + upv0 + upv0 - upv1`): its value, else None. The closure
    is lifted with the upvalue list its proto was made with (from the dump)
    and the expression evaluated by Luau."""
    if os.environ.get("DEVIRT_NO_CONSTCALL"):
        _cc_dbg(fn, 9)
        return None
    if args is not None and any(isinstance(x, (ClosureExpr, SymList)) for x in args.items):
        _cc_dbg(fn, 11)
        return None
    cache = dump.__dict__.setdefault("const_calls", {})
    if fn.lfid in cache:
        return cache[fn.lfid]
    cache[fn.lfid] = None
    prog = getattr(dump, "prog", None)
    if prog is None:
        _cc_dbg(fn, 18)
        return None
    cap = next((c for c in dump.protos.values() if isinstance(c.get("self"), LTable)
                and c["self"].tid == fn.pf_tid), None)
    if cap is None:
        if _D_DEBUG:
            t = dump.tables.get(fn.pf_tid)
            print("[constcall] lf%d pf t%s: in tables %s, pid %s, protos %d, same obj %s" % (
                fn.lfid, fn.pf_tid, t is not None, dump.pid_of_table.get(fn.pf_tid), len(dump.protos),
                any(c.get("self") is t for c in dump.protos.values())), file=sys.stderr)
        _cc_dbg(fn, 22)
        return None
    try:
        vm = prog.vm_of(cap)
        ups = cap.get(vm.maker["args"][vm.upvals_index()]["name"]) if len(vm.maker["args"]) > vm.upvals_index() else None
        if ups is None:
            ups = cap.get("z")
        if not isinstance(ups, LTable):
            _cc_dbg(fn, 29)
            return None
        fl = FunctionLifter(prog)
        saved = prog.__dict__.get("requests")
        prog.requests = set()
        try:
            lines = fl.lift(vm, vm.vmobj_of(cap), vm.proto_of(cap), ups, {})
        finally:
            prog.requests = saved if saved is not None else set()
    except (Unsupported, RecursionError, KeyError, AttributeError) as ex:
        if _D_DEBUG:
            print("[constcall] lf%d: lift failed: %s" % (fn.lfid, ex), file=sys.stderr)
        _cc_dbg(fn, 40)
        return None
    if fl.stats["errors"] or fl.params:
        if _D_DEBUG:
            print("[constcall] lf%d: %d errors, params %s: %s" % (fn.lfid, fl.stats["errors"], fl.params, lines[:3]), file=sys.stderr)
        _cc_dbg(fn, 44)
        return None
    body = [l.strip() for l in lines if l.strip() and not l.strip().startswith("--")]
    chunk = None
    if len(body) != 1 or not body[0].startswith("return "):
        # v14.8 helpers: a few locals and ifs over constants before the return
        # (`local r3 = 4 == 6381; if r3 then r3 = 7754 end; return -27159 + (r3 or 27255)`)
        if body and body[-1].startswith("return ") and len(body) <= 24 and \
                not os.environ.get("DEVIRT_NO_CONSTCALL_BLOCK") and \
                all(_const_stmt_ok(l) for l in body):
            chunk = "\n".join(body)
        else:
            if _D_DEBUG:
                print("[constcall] lf%d body: %s" % (fn.lfid, " | ".join(body)[:600]), file=sys.stderr)
            _cc_dbg(fn, 47)
            return None
    expr = body[-1][len("return "):]
    if chunk is None and not _CONST_SAFE.match(expr):
        _cc_dbg(fn, 50)
        return None
    import subprocess
    import tempfile
    luau = os.path.join(vmmap.ROOT, "bin", "luau.exe" if os.name == "nt" else "luau")
    with tempfile.NamedTemporaryFile("w", suffix=".luau", delete=False) as tf:
        if chunk is not None:
            tf.write('local v = (function()\n%s\nend)()\nif type(v) == "number" then print(string.format("%%.17g", v)) '
                     'else print(tostring(v)) end\n' % chunk)
        else:
            tf.write('local v = (%s)\nif type(v) == "number" then print(string.format("%%.17g", v)) '
                     'else print(tostring(v)) end\n' % expr)
    try:
        out = subprocess.run([luau, tf.name], capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        _cc_dbg(fn, 60)
        return None
    finally:
        os.unlink(tf.name)
    val = {"true": True, "false": False}.get(out)
    if val is None:
        try:
            x = float(out)
        except ValueError:
            _cc_dbg(fn, 68)
            return None
        val = S.fix_int(int(x)) if x == int(x) and abs(x) < 2 ** 53 else x
    if _D_DEBUG:
        print("[constcall] lf%d (proto t%s): %s = %r" % (fn.lfid, fn.pf_tid, expr, val), file=sys.stderr)
    cache[fn.lfid] = val
    return val


def vm_tables_decl(tables):
    """`local LPH_TABLES = {}` plus the contents of each runtime data table
    the lifted code uses (as they were when the dump was made)."""
    out = ["-- Luraph's runtime data tables (contents as dumped)", "local LPH_TABLES = {}"]
    for tid in sorted(tables):
        out.append("LPH_TABLES[%d] = {}" % tid)
    for tid in sorted(tables):
        t = tables[tid]
        arr, rec = [], []
        n = 1
        while n in t.h:
            arr.append(n)
            n += 1
        def lit(v):
            if isinstance(v, LTable):
                return "LPH_TABLES[%d]" % v.tid
            return fmt_const(v)
        items = [lit(t.h[i]) for i in arr]
        if any(isinstance(t.h[i], LTable) for i in arr):
            for i in arr:
                rec.append("LPH_TABLES[%d][%d] = %s" % (tid, i, lit(t.h[i])))
            items = []
        for k, v in t.h.items():
            if isinstance(k, int) and not isinstance(k, bool) and 1 <= k < n:
                continue
            rec.append("LPH_TABLES[%d][%s] = %s" % (tid, lit(k), lit(v)))
        if items:
            for i in range(0, len(items), 64):
                out.append("table.move({%s}, 1, %d, %d, LPH_TABLES[%d])" % (
                    ", ".join(items[i:i + 64]), len(items[i:i + 64]), i + 1, tid))
        out.extend(rec)
    out.append("")
    return out


def runtime_stub(n):
    """Preserve ENCFUNC's function-return shape when its private runtime is opaque."""
    return ["-- Luraph runtime function from the VM object; encrypted payload is not captured.",
            "-- When used by LPH_ENCFUNC, the plaintext function body remains opaque.",
            "local function luraph_runtime%d(...)" % n,
            "\treturn function(...)",
            "\t\terror(\"LPH_ENCFUNC payload is encrypted and was not captured\", 0)",
            "\tend",
            "end", ""]


finish_text = backend.finish_text


LAST_DUMP = []


def buffer_patches(dump):
    """The lifter's in-place string decryption as a request for the runtime:
    "path,to,holder,key/offset:hexbytes/...;..." (only bytes that differ)."""
    return format_patches(*stable_patches(dump))


def stable_patches(dump):
    """dump.buf_patch / tab_patch keyed by table path instead of object id
    (table ids differ between runs): ({(holder path, offset): byte},
    {(table path, key): number}), only values that differ from the dump."""
    if _D_DEBUG:
        print("[patches] buf_patch=%d tab_patch=%d rss=%d MB" % (len(dump.buf_patch), len(dump.tab_patch), _rss_mb()), file=sys.stderr, flush=True)
    paths = dump.paths()
    if _D_DEBUG:
        print("[patches] paths=%d rss=%d MB" % (len(paths), _rss_mb()), file=sys.stderr, flush=True)
    bw = {}
    for (bid, off), v in dump.buf_patch.items():
        buf, tid, key = dump.buf_loc[bid]
        if not isinstance(v, int) or buf.data[off] == v or tid not in paths:
            continue
        bw[(",".join(str(x) for x in paths[tid]), key, off)] = v
    tw = {}
    for (tid, key), v in dump.tab_patch.items():
        base = dump.tables[tid].h.get(key)
        if tid in paths and not (isinstance(base, (int, float)) and base == v):
            tw[(",".join(str(x) for x in paths[tid]), key)] = v
    return bw, tw


def format_patches(bw, tw):
    per = {}
    for (path, key, off), v in bw.items():
        per.setdefault("%s,%s" % (path, key), {})[off] = v
    out = []
    for holder, bs in per.items():
        runs = []
        for off in sorted(bs):
            if runs and runs[-1][0] + len(runs[-1][1]) == off:
                runs[-1][1].append(bs[off])
            else:
                runs.append((off, [bs[off]]))
        out.append(holder + "".join("/%d:%s" % (off, bytes(b).hex()) for off, b in runs))
    out.sort()      # (table ids differ between runs: compare by path)
    # table entries: "path/=key:number/..."
    tabs = {}
    for (path, key), v in tw.items():
        tabs.setdefault(path, []).append((key, v))
    tab_out = [path + "".join("/=%d:%s" % (k, S.fmt_num(v)) for k, v in sorted(kv))
               for path, kv in tabs.items()]
    return ";".join(out + sorted(tab_out))


def same_patches(old, new):
    """Whether `old` (the patches of an earlier round, paths of that run's
    dump) are the patches `new` of the last lift (LAST_DUMP). The shortest
    path to a table changes between runs on ties, so the old paths are
    resolved in the new dump and written with its paths first."""
    if old == new:
        return True
    if not LAST_DUMP:
        return False
    dump = LAST_DUMP[0]
    res = PathResolver(dump)
    pkey = {tid: ",".join(str(x) for x in p) for tid, p in dump.paths().items()}

    def cur(path):
        t = res.get(path)
        return pkey.get(t.tid, path) if t is not None else path
    out, tabs = [], []
    for spec in old.split(";") if old else []:
        head, sep, rest = spec.partition("/")
        if rest.startswith("="):
            tabs.append(cur(head) + sep + rest)
        else:
            path, _, key = head.rpartition(",")
            out.append("%s,%s" % (cur(path), key) + sep + rest)
    return ";".join(sorted(out) + sorted(tabs)) == new


class WalkCache:
    """Results of walking single protos (collect_requests), kept across
    constant rounds by the proto's table path. A walk that asked for no
    constant (and missed none) sees the same data next round, so it is not
    repeated. Table ids differ between runs and so can the shortest path to a
    table (ties), so stored paths are resolved by walking them (PathResolver)."""

    def __init__(self):
        self.entries = {}       # (path of the proto, id(vm)) -> entry


class PathResolver:
    """A table path as written by Dump.paths() ("seq,name,key,..." with
    "slot@value" steps) -> the table it names in this dump, or None."""

    def __init__(self, dump):
        self.dump = dump
        self.caps = {}
        for cap in dump.protos.values():
            if cap.get("__seq") is not None:
                self.caps[str(cap["__seq"])] = cap
        self.memo = {}

    def get(self, path):
        if path in self.memo:
            return self.memo[path]
        t = self.dump.overrides.get(path)
        if not isinstance(t, LTable):
            parts = path.split(",")
            t = None
            if len(parts) == 2:
                cap = self.caps.get(parts[0])
                t = cap.get(parts[1]) if cap is not None else None
            elif len(parts) > 2 and "@" not in parts[-1]:
                parent = self.get(",".join(parts[:-1]))
                try:
                    k = int(parts[-1])
                except ValueError:
                    k = None
                if isinstance(parent, LTable) and k is not None:
                    t = parent.h.get(k)
            if not isinstance(t, LTable):
                t = None
        self.memo[path] = t
        return t


def _count_missing(obj, seen, depth=0):
    """Missing values (constants not decoded) anywhere under an IR object."""
    if depth > 40 or obj is None or isinstance(obj, (int, float, str, bytes, bool, LTable, Buf)):
        return 0
    if isinstance(obj, Missing):
        return 1
    if id(obj) in seen:
        return 0
    seen.add(id(obj))
    if isinstance(obj, (list, tuple)):
        return sum(_count_missing(x, seen, depth + 1) for x in obj)
    if isinstance(obj, dict):
        return sum(_count_missing(x, seen, depth + 1) for x in obj.values())
    n = 0
    for nm in list(getattr(obj, "__dict__", ())) + list(getattr(type(obj), "__slots__", ())):
        if nm in ("vm", "dump", "lf", "prog", "node"):
            continue
        n += _count_missing(getattr(obj, nm, None), seen, depth + 1)
    return n


def live_probe(source, protos_path, chunk_paths=(), fetch=None):
    """Research (Round 34, driver DEVIRT_LIVE_PROBE=<pid,pid,lo-hi,...>): walk some protos on
    their own with the live harness answering their constant requests, and print per proto
    its unlifted blocks, the constants left undecoded and why (Dump.misses)."""
    prog = Program(source, protos_path, chunk_paths)
    prog.dump.fetcher = fetch
    LAST_DUMP[:] = [prog.dump]
    prog.requests = set()
    keys = []
    for part in os.environ.get("DEVIRT_LIVE_PROBE", "").split(","):
        lo, _, hi = part.partition("-")
        if hi and lo.isdigit() and hi.isdigit():
            keys += [str(k) for k in range(int(lo), int(hi) + 1) if str(k) in prog.dump.protos]
        elif part in prog.dump.protos:
            keys.append(part)
        elif part[:1] == "s" and part[1:].isdigit():
            # (s<N>: the capture made N-th; table ids change from run to run, this does not)
            keys += [k_ for k_, c_ in prog.dump.protos.items() if c_.get("__seq") == int(part[1:])]
    seqs_ = [c_.get("__seq") for c_ in prog.dump.protos.values() if isinstance(c_.get("__seq"), int)]
    print("[probe] %d protos, live harness: %s (the dump has %d captures, %d of them numbered, last number %s)"
          % (len(keys), fetch is not None, len(prog.dump.protos),
             sum(1 for k_ in prog.dump.protos if str(k_).isdigit()), max(seqs_) if seqs_ else None),
          file=sys.stderr, flush=True)
    if os.environ.get("DEVIRT_PROBE_FACT"):
        # research: every change of one register's fact, and its fact on every edge -> <file>
        reg_, path_ = os.environ["DEVIRT_PROBE_FACT"].split(":", 1)
        reg_ = int(reg_)
        flog_ = open(path_, "w", encoding="utf-8")
        g_ = globals()
        orig_a, orig_p = g_["apply_stmt_facts"], g_["propagate"]

        def traced_a(st, facts, lf):
            before = facts.get(reg_)
            orig_a(st, facts, lf)
            after = facts.get(reg_)
            if before != after:
                flog_.write("pc %s: %s | %r -> %r%s" % (getattr(lf, "cur_step_pc", None), fmt_stmt(st)[:90], before, after, chr(10)))

        def traced_p(node, facts, succ, lf):
            f0 = facts.get(reg_)
            n0 = len(succ)
            r = orig_p(node, facts, succ, lf)
            for ns, nf, leaf in succ[n0:]:
                flog_.write("   edge -> %s:%s in=%r out=%r%s" % (ns.mode, ns.pc, f0, nf.get(reg_), chr(10)))
            flog_.flush()
            return r
        g_["apply_stmt_facts"], g_["propagate"] = traced_a, traced_p
    depth_max = int(os.environ.get("DEVIRT_PROBE_CHILDREN", "0") or 0)
    only = set(x for x in os.environ.get("DEVIRT_PROBE_ONLY", "").split(",") if x)     # (print / dump these labels only)
    done_protos = set()
    todo = [(key, None, 0) for key in reversed(keys)]
    while todo:
        key, job, depth = todo.pop()
        m0, f0, t0, p0 = dict(prog.dump.misses), len(prog.dump.fetched), time.time(), len(prog.dump.protos)
        try:
            if job is None:
                vm_ = prog.vm_of(prog.dump.protos[key])
                vmobj_ = vm_.vmobj_of(prog.dump.protos[key])
                s0, order, lf = prog.lift_raw(key, limit=60000)
            else:
                vm_, vmobj_, proto_, ups_ = job
                s0, order, lf = prog.walk_raw(vm_, vmobj_, proto_, ups_, limit=60000)
        except Exception as ex:  # noqa: BLE001
            print("[probe] %s EXC %s: %s" % (key, type(ex).__name__, str(ex)[:200]), file=sys.stderr, flush=True)
            continue
        done_protos.add(id(lf.proto))
        if depth < depth_max:
            kids = []
            for c in lf.children:
                if isinstance(c.proto, LTable) and id(c.proto) not in done_protos and not isinstance(c, PlainClosure):
                    done_protos.add(id(c.proto))
                    fidx = [i for i, e in enumerate(c.upvals, getattr(c, "up_base", 1)) if isinstance(e, (RegFile, FrameProxy))]
                    kids.append(("%s/%s" % (key, ("p%s" % prog.dump.pid_of_table[c.proto.tid]) if c.proto.tid in prog.dump.pid_of_table else ("t%s" % c.proto.tid)),
                                 (getattr(c, "vm", None) or vm_, vmobj_, c.proto, UpList(fidx)), depth + 1))
            todo.extend(reversed(kids))
        errs = [(k, n.error) for k, n in order if getattr(n, "error", None)]
        if only and key not in only and key.split("/")[-1] not in only and not errs:
            continue
        seen = set()
        miss = sum(_count_missing(n, seen) for _, n in order)
        dm = {k: v - m0.get(k, 0) for k, v in prog.dump.misses.items() if v != m0.get(k, 0)}
        print("[probe] %s: %d blocks, %d errors, %d missing, %d requests, %d fetched, +%d protos, misses %s (%.1fs)" % (
            key, len(order), len(errs), miss, len(lf.requests), len(prog.dump.fetched) - f0,
            len(prog.dump.protos) - p0, dm, time.time() - t0), file=sys.stderr, flush=True)
        for k, e in errs[:6]:
            print("[probe]    %s:%s %s" % (k[0], k[1], e[:160]), file=sys.stderr, flush=True)
        if os.environ.get("DEVIRT_PROBE_DUMP"):
            with open("%s.%s.txt" % (os.environ["DEVIRT_PROBE_DUMP"], key.replace("/", "_")), "w", encoding="utf-8") as wf:
                for k_, n_ in order:
                    wf.write("-- %s:%s jregs=%s shadow=%s%s" % (k_[0], k_[1], dict(k_[3]) if len(k_) > 3 and isinstance(k_[3], tuple) else "?",
                                                            k_[-1] if len(k_) > 6 else "", chr(10)))
                    if getattr(n_, "error", None):
                        wf.write("  !! %s%s" % (n_.error, chr(10)))
                    for line_ in fmt_node(n_, "  "):
                        wf.write(line_[:400] + chr(10))
    return len(keys)


def collect_requests(source, protos_path, chunk_paths=(), cache=None, fetch=None):
    """What an intermediate constant round needs from lift_program, without
    the structuring/codegen/naming: every proto lift_program would lift is
    walked (SCCP, which is where requests and in-place decryption happen),
    its closures followed. -> (stats, requests, buffer patches)."""
    prog = Program(source, protos_path, chunk_paths)
    LAST_DUMP[:] = [prog.dump]
    dump = prog.dump
    if cache is None:
        cache = WalkCache()
    paths = dump.paths()
    pkey = {tid: ",".join(str(x) for x in p) for tid, p in paths.items()}
    res = PathResolver(dump)
    live = {}
    for (path, vmid), ent in cache.entries.items():
        t = res.get(path)
        if t is not None:
            live[(t.tid, vmid)] = (path, ent)
    kept = {}
    stats = {"functions": 0, "errors": 0, "fallbacks": 0, "walked": 0}
    requests = set()
    bw, tw = PatchLog(), PatchLog()
    dump.fetcher = fetch
    dump.extra_patches = (bw, tw)
    todo = []
    for tag, pid, cap in reversed(program_roots(prog)):
        try:
            vm = prog.vm_of(cap)
        except Unsupported:
            continue
        todo.append((vm, vm.vmobj_of(cap), vm.proto_of(cap)))
    seen = set()
    while todo:
        backend.check_budget()
        vm, vmobj, proto = todo.pop()
        if id(proto) in seen:
            continue
        seen.add(id(proto))
        found = live.get((proto.tid, id(vm)))
        use = found and _translate(found[1], res, pkey)
        if use:
            kept[(found[0], id(vm))] = found[1]
            ent = found[1]
            kids, ebw, etw = use
        else:
            ent = _walk_one(prog, vm, vmobj, proto, pkey)
            stats["walked"] += 1
            key = pkey.get(proto.tid)
            if key is not None and ent["clean"]:
                kept[(key, id(vm))] = ent
            kids = [res.get(c) if isinstance(c, str) else c for c in ent["children"]]
            ebw, etw = ent["bw"], ent["tw"]
        stats["functions"] += 1
        stats["errors"] += ent["errors"]
        requests |= ent["requests"]
        bw.update(ebw)
        tw.update(etw)
        kvms = [prog.vms.get(t) or _JIT_TAGGED.get(t) or vm for t in ent.get("child_vms") or [None] * len(kids)]
        todo += [(kvm, vmobj, c) for c, kvm in reversed(list(zip(kids, kvms))) if c is not None]
    cache.entries = kept
    stats["fetched"] = len(dump.fetched)
    if os.environ.get("DEVIRT_TIMING") and dump.fetched:
        print("[*]   live requests: %d, patches %.1fs, round trips %.1fs (harness %.1fs), %d KB of patches sent"
              % ((len(dump.fetched),) + tuple(dump.fetch_time[:3]) + (dump.fetch_time[3] // 1024,)),
              file=sys.stderr)
    prog.requests = requests
    return stats, requests, format_patches(bw, tw)


def _walk_one(prog, vm, vmobj, proto, pkey):
    dump = prog.dump
    saved = dump.buf_patch, dump.tab_patch
    dump.buf_patch, dump.tab_patch = PatchLog(), PatchLog()
    dump.set_patch_scope(id(proto))
    nmiss = sum(dump.misses.values())
    ent = {"requests": set(), "children": [], "errors": 0, "clean": False, "bw": {}, "tw": {}}
    tw1_ = time.monotonic()
    if os.environ.get("DEVIRT_FN_LOG"):
        print("[rq] proto %s ..." % pkey.get(proto.tid, proto.tid), file=sys.stderr, flush=True)
    try:
        lf = ProtoLifter(vm, dump, vmobj, proto, UpList(), prog.globals)
        lf.walk_only = True
        st = make_stepper(vm, lf)
        for _ in range(WALK_RESTARTS):
            s0, order, restart = prog._walk(vm, lf, st, WALK_LIMIT)
            if not restart:
                break

        def _mk():
            lf_ = ProtoLifter(vm, dump, vmobj, proto, UpList(), prog.globals)
            lf_.walk_only = True
            return lf_
        alt = prog.outer_sp_walk(vm, _mk, st, order, WALK_LIMIT) if OUTER_SP_REQUESTS else None
        if alt:
            lf, st, s0, order = alt
    except Unsupported:
        ent["errors"] = 1
        return ent
    finally:
        ent["bw"], ent["tw"] = stable_patches(dump)
        dump.buf_patch, dump.tab_patch = saved
    ent["requests"] = lf.requests
    if os.environ.get("DEVIRT_FN_LOG"):
        print("[rq] proto %s: %d states, %.1fs" % (pkey.get(proto.tid, proto.tid), len(order), time.monotonic() - tw1_), file=sys.stderr, flush=True)
    ent["errors"] = sum(1 for _, n in order if getattr(n, "error", None))
    if os.environ.get("DEVIRT_ERRS"):
        for s, n in order:
            if getattr(n, "error", None):
                print("[walk] %s %s %s" % (pkey.get(proto.tid, proto.tid), s[:2], n.error),
                      file=sys.stderr)
    kids = [c for c in lf.children if isinstance(c.proto, LTable)]
    ent["children"] = [pkey.get(c.proto.tid, c.proto) for c in kids]
    ent["child_vms"] = [getattr(getattr(c, "vm", None), "tag", None) for c in kids]
    ent["clean"] = not lf.requests and sum(dump.misses.values()) == nmiss and \
        all(isinstance(c, str) for c in ent["children"])
    return ent


def _translate(ent, res, pkey):
    """A cached entry's paths -> this dump: (child tables, buffer patches,
    table patches), patches keyed by the current shortest path (the one the
    runtime looks up); None if a path no longer resolves."""
    kids = []
    for c in ent["children"]:
        t = res.get(c)
        if t is None:
            return None
        kids.append(t)
    out = []
    for d in (ent["bw"], ent["tw"]):
        nd = {}
        for k, v in d.items():
            t = res.get(k[0])
            if t is None or t.tid not in pkey:
                return None
            nd[(pkey[t.tid],) + k[1:]] = v
        out.append(nd)
    return kids, out[0], out[1]


run_big_stack = backend.run_big_stack


if __name__ == "__main__":
    run_big_stack(main)
