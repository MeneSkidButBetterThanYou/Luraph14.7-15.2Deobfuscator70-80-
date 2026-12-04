import re
"""
Lifter back end, shared by every devirtualizer front end.

A front end walks one VM function and produces its instruction graph as
`order`: [(state key, ir.Node)], where a state key is a tuple starting
(mode, pc, ...) and ir.Next(state).state.key(link) names the successor.
lower() turns that into Luau lines: CFG (structure.build_cfg), loops,
simplification, variables, structuring (goto elimination), idioms, render.
The text passes (polish, finish) run once on the whole program.
"""
import os
import sys
import threading
import time


_budget = threading.local()

if os.environ.get("DEVIRT_STACKS"):
    # `kill -USR1 <pid>`: print every thread's stack (where a slow lift is).
    # Round 22: DEVIRT_STACKS=<seconds> (any platform) dumps every thread's
    # stack that often instead: where the silent minutes before a MemoryError
    # go (a tracemalloc snapshot cannot be taken at the memory cap).
    import faulthandler
    _every = os.environ.get("DEVIRT_STACKS")
    if _every.isdigit() and int(_every) > 0:
        faulthandler.dump_traceback_later(int(_every), repeat=True)
    elif hasattr(__import__("signal"), "SIGUSR1"):
        import signal
        faulthandler.register(signal.SIGUSR1, all_threads=True)


def check_budget():
    """Cooperative cancellation; never abandons a still-running worker thread."""
    deadline = getattr(_budget, "deadline", None)
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError("devirtualization stage exceeded its time budget; captured artifacts are retained")


def time_left():
    """Seconds until this stage's deadline (None: no deadline)."""
    deadline = getattr(_budget, "deadline", None)
    return None if deadline is None else deadline - time.monotonic()


def fast_mode():
    """Past the soft deadline (the last quarter of the budget): lowering skips
    the expensive goto elimination and emits dispatch loops, so the stage
    still finishes with complete output instead of running out of time."""
    soft = getattr(_budget, "soft", None)
    return soft is not None and time.monotonic() >= soft


def structure_cap(nblocks):
    """Seconds goto elimination may spend on one function before it falls
    back to the dispatch loop (DEVIRT_STRUCTURE_SECONDS, default 20)."""
    cap = float(os.environ.get("DEVIRT_STRUCTURE_SECONDS", "20"))
    left = time_left()
    if left is not None:
        cap = max(1.0, min(cap, left * 0.25))
    return cap


TIMES = {}


class _Timer:
    """DEVIRT_TIMING=1: time per lowering pass (child closures excluded),
    summed over every function and printed by print_times()."""

    def __init__(self):
        self.on = bool(os.environ.get("DEVIRT_TIMING"))
        self.t = time.monotonic()
        self.paused = 0.0

    def __call__(self, name):
        if self.on:
            now = time.monotonic()
            TIMES[name] = TIMES.get(name, 0.0) + now - self.t
            self.t = now

    def pause(self):
        self.p0 = time.monotonic()

    def resume(self):
        self.t += time.monotonic() - self.p0


def print_times():
    if TIMES:
        print("[*]   lowering time by pass: " + ", ".join("%s %.1fs" % kv for kv in
                                                         sorted(TIMES.items(), key=lambda kv: -kv[1])),
              file=sys.stderr)


_DL_N = 0


def _dumps_loose(obj):
    """pickle that replaces live closures (VM evaluation helpers) by a string marker"""
    import io
    import pickle
    import types

    class P(pickle.Pickler):
        def reducer_override(self, o):
            if isinstance(o, (types.FunctionType, types.BuiltinFunctionType, types.MethodType)):
                try:
                    pickle.dumps(o)
                except Exception:  # noqa
                    return (str, ("<closure>",))
            return NotImplemented
    f = io.BytesIO()
    P(f, protocol=4).dump(obj)
    return f.getvalue()


def _leaks(blocks, Pseudo):
    """names of VM loop-state pseudo values still read after loop recognition"""
    out = set()
    for b in blocks.values():
        todo = [b.cond, getattr(b, "values", None)]
        for st in b.stmts:
            todo += [x for x in st.__dict__.values() if not isinstance(x, Pseudo)]
        while todo:
            x = todo.pop()
            if isinstance(x, Pseudo):
                if not x.name.startswith("JIT"):
                    out.add((x.name, x.depth))
            elif isinstance(x, (list, tuple)):
                todo += list(x)
            elif hasattr(x, "__dict__") and not isinstance(x, type):
                todo += list(x.__dict__.values())
    return out


def lower(entry_key, order, D, link, prefix, upnames, closure):
    """Luau lines of one function.

    D        the IR module (ir.py, or a front end that re-exports it)
    link     passed to state.key() for successor keys (the front end's loop-stack link)
    prefix   register name prefix for this nesting depth
    upnames  {upvalue index: name} of the function's upvalues
    closure  closure(ClosureExpr, names) -> codegen.FuncE: lifts a child
             function once its captured variables have names

    Returns (lines, params, unlifted block count, unstructured jump count)."""
    import structure as ST
    import codegen as CG
    import loops as LP
    import variables as VR
    import idioms as IDI
    from luasym import ClosureExpr, Pseudo
    _t = _Timer()
    entry, blocks = ST.build_cfg(entry_key, order, D, link)
    entry, _ = ST.prune_junk_arms(entry, blocks, D)     # (Round 43)
    _t("cfg")
    if not os.environ.get("DEVIRT_NO_MERGE"):
        entry, _ = ST.merge_equivalent(entry, blocks, D)
    _t("merge")
    entry = ST.thread_empty(entry, blocks)
    _dl = os.environ.get("DEVIRT_DUMP_LOOPS")
    if _dl:
        import pickle
        try:
            _pre = _dumps_loose((entry, blocks))
        except Exception as e:  # noqa
            _pre = None
            print("[dump-loops] %s" % e, file=sys.stderr)
    LP.recognize(entry, blocks, D)
    if _dl and _pre is not None:
        _leak = _leaks(blocks, Pseudo)
        if _leak:
            global _DL_N
            _DL_N += 1
            os.makedirs(_dl, exist_ok=True)
            with open(os.path.join(_dl, "f%04d_%s_%d.pkl" % (_DL_N, prefix, len(blocks))), "wb") as f:
                f.write(_pre)
            with open(os.path.join(_dl, "index.txt"), "a") as f:
                f.write("f%04d_%s_%d %s" % (_DL_N, prefix, len(blocks), sorted(_leak)) + chr(10))
    # dropping the VM's loop bookkeeping leaves empty hops (e.g. `break` paths)
    entry = ST.thread_empty(entry, blocks)
    _t("loops")
    CG.simplify_blocks(blocks, D)
    _t("simplify")
    own = set(VR.rename(entry, blocks, prefix, set()).values())
    _t("rename")
    _t.pause()
    names = {("up", i): nm for i, nm in (upnames or {}).items()}

    # child closures, now that the captured variables have names
    converted_closures = {}
    def conv(x):
        if not isinstance(x, ClosureExpr):
            return None
        key = id(x)
        if key not in converted_closures:
            converted_closures[key] = closure(x, names)
        return converted_closures[key]
    for b in blocks.values():
        for i, s_ in enumerate(b.stmts):
            if isinstance(s_, CG.AssignS):
                s_.values = CG.map_multi_reuse(s_.values, conv)
                s_.targets = [t if isinstance(t, (CG.LocalName, Pseudo)) else CG.map_expr_reuse(t, conv)
                              for t in s_.targets]
            elif isinstance(s_, (CG.CallS, CG.TempDef, CG.SetListS, CG.ForPrepS)):
                b.stmts[i] = CG.map_stmt(s_, lambda e: CG.map_expr_reuse(e, conv),
                                         lambda m: CG.map_multi_reuse(m, conv))
        if b.kind == "cond":
            b.cond = CG.map_expr_reuse(b.cond, conv)
        elif b.kind == "ret" and b.values is not None:
            b.values = CG.map_multi_reuse(b.values, conv)

    nerr = sum(1 for b in blocks.values() if b.kind == "error")
    _t.resume()
    import cff
    entry, _ = cff.deflatten(entry, blocks, own)
    _t("deflatten")
    if os.environ.get("DEVIRT_DUMP_STRUCT") and len(blocks) >= 20:
        import pickle
        try:
            d = os.environ["DEVIRT_DUMP_STRUCT"]
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "%s_%d.pkl" % (prefix, len(blocks))), "wb") as f:
                pickle.dump((entry, blocks, set(own)), f)
        except Exception as e:  # noqa
            print("[dump] %s" % e, file=sys.stderr)
    entry, body, sr = ST.structure(entry, blocks, own)
    _t("structure")
    body = ST.cleanup(body)
    body = IDI.drop_blank_branches(body)
    body = IDI.and_or(body)
    body = IDI.fold_single_use(body)
    body = IDI.while_cond(body)
    body = IDI.strip_trailing_continue(body)
    body = IDI.conditions(body)
    body = IDI.while_cond(body)     # (again: `conditions` joins nested ifs into one `and` test)
    body = IDI.strip_trailing_continue(body)
    body = IDI.loop_vars(body)
    body = IDI.strip_trailing_return(body)
    if getattr(D, "INLINE_CONST_LOCALS", False):
        body = IDI.inline_const_locals(body)
        body = IDI.fold_single_use(body)    # (literals no longer stand between a temp and its use)
    _t("idioms")
    body = VR.declare(body, (), own)
    body = VR.limit_locals(body)
    params = VR.extract_params(body)
    _t("declare")
    rend = CG.Renderer(names)
    return rend.block(body, ""), params, nerr, sr.fallbacks


def polish(text):
    """Whole-program text passes: local names from use (names.py, unless
    DEVIRT_NO_NAMES), `local function` (localfuncs.py). Each is skipped
    with a warning if it fails."""
    import codegen
    text = text.replace(codegen.LONG_NL, "\n")     # long strings' newlines, kept out of re-indenting
    if not os.environ.get("DEVIRT_NO_PACKS"):
        import packs
        try:
            text, _ = packs.rewrite(text)
        except Exception as ex:  # noqa: BLE001 - keep the packs
            print("[!] table.pack pass failed: %s" % ex, file=sys.stderr)
    if not os.environ.get("DEVIRT_NO_CLEANUP"):
        import cleanup
        try:
            text, _ = cleanup.rewrite(text)
        except Exception as ex:  # noqa: BLE001 - keep the text as lifted
            print("[!] cleanup pass failed: %s" % ex, file=sys.stderr)
    if not os.environ.get("DEVIRT_NO_NAMES"):
        import names
        try:
            text = names.rename_text(text)
        except Exception as ex:  # noqa: BLE001 - keep the register names
            print("[!] naming pass failed: %s" % ex, file=sys.stderr)
    import localfuncs
    try:
        text = localfuncs.rewrite(text)
    except Exception as ex:  # noqa: BLE001
        print("[!] local function pass failed: %s" % ex, file=sys.stderr)
    if not os.environ.get("DEOB_NO_CONST_CALL_FIX"):
        # a call of a constant (`nil()`: Luraph's junk path that crashes on
        # purpose, Luraph 14.9) is not valid syntax unparenthesized
        text = re.sub(r"(?m)(^[ \t]*)(nil|true|false)\(", r"\1(\2)(", text)
    return text


def finish_text(text):
    """Blank lines between blocks (only for the final output, not every round)."""
    import spacing
    return spacing.space(text)


def run_big_stack(fn, *a, budget=None, hard=None):
    """Deeply nested scripts need deep recursion: run in a thread with a big stack."""
    sys.setrecursionlimit(200000)
    threading.stack_size(256 * 1024 * 1024 - 4096)
    res = {}

    def target():
        try:
            now = time.monotonic()
            limit = hard if hard is not None else budget
            _budget.deadline = now + limit if limit is not None else None
            _budget.soft = now + budget * 0.75 if budget is not None else None
            prof_dir = os.environ.get("DEVIRT_PROFILE")
            if prof_dir:
                # DEVIRT_PROFILE=dir: cProfile of each stage (the lift runs in this thread)
                import cProfile
                pr = cProfile.Profile()
                try:
                    res["v"] = pr.runcall(fn, *a)
                finally:
                    os.makedirs(prof_dir, exist_ok=True)
                    pr.dump_stats(os.path.join(prof_dir, "%s-%d.prof" % (fn.__name__, int(time.time() * 1000))))
            else:
                res["v"] = fn(*a)
        except BaseException as ex:  # noqa: BLE001
            res["e"] = ex
            if os.environ.get("DEVIRT_DEBUG") and isinstance(ex, MemoryError):
                import traceback
                print("-- MemoryError in the lift thread:", file=sys.stderr)
                traceback.print_exc(limit=30)
        finally:
            _budget.deadline = None
            _budget.soft = None
    t = threading.Thread(target=target)
    t.start()
    started = time.monotonic()
    samp = os.environ.get("DEVIRT_SAMPLE")
    if samp:
        # Round 34 (research): stack samples of the lift thread every 20 ms (cProfile is
        # useless under PyPy): self and cumulative sample counts per function -> <file>
        own, cum, lines_, ns = {}, {}, {}, 0
        nxt = started + 15
        while t.is_alive():
            t.join(0.02)
            fr = sys._current_frames().get(t.ident)
            seen, top = set(), True
            while fr is not None:
                co = fr.f_code
                key = "%s:%s" % (os.path.basename(co.co_filename), co.co_name)
                if top:
                    own[key] = own.get(key, 0) + 1
                    lk = "%s:%d" % (key, fr.f_lineno)
                    lines_[lk] = lines_.get(lk, 0) + 1
                    top = False
                if key not in seen:
                    seen.add(key)
                    cum[key] = cum.get(key, 0) + 1
                fr = fr.f_back
            ns += 1
            if time.monotonic() > nxt:
                nxt += 15
                print("[*] %s still working (%.0fs elapsed)" % (fn.__name__, time.monotonic() - started),
                      file=sys.stderr, flush=True)
        with open(samp, "a", encoding="utf-8") as f:
            f.write("== %s: %d samples, %.1fs" % (fn.__name__, ns, time.monotonic() - started) + chr(10))
            for title, d_ in (("self", own), ("cumulative", cum), ("self by line", lines_)):
                f.write("-- %s" % title + chr(10))
                for k_, v_ in sorted(d_.items(), key=lambda kv: -kv[1])[:45]:
                    f.write("%7d %5.1f%%  %s" % (v_, 100.0 * v_ / max(ns, 1), k_) + chr(10))
    while t.is_alive():
        t.join(15)
        if t.is_alive():
            print("[*] %s still working (%.0fs elapsed)" %
                  (fn.__name__, time.monotonic() - started), file=sys.stderr, flush=True)
            if os.environ.get("DEVIRT_TIMING"):
                print_times()
    if "e" in res:
        raise res["e"]
    return res.get("v")
