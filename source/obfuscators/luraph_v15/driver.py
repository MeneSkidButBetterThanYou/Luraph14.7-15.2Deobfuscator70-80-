"""
Luraph v15 pipeline (see LURAPH.md).

The protected script runs in the fake environment with every VM closure
instrumented (patch_entries). Checks that cannot be emulated exactly end in
a trap that corrupts the bytecode; the runtime reports which function made
that call and the script runs again with that function turned into a no-op.
Loadstring'd VM chunks are instrumented the same way and passed back.
Then the captured protos are lifted (devirt.py), with constant rounds for
code that never ran.
"""
import os
import fsutil
import json
import re
import sys
import time

import harness
import traceout as trace

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_RERUNS = 12
SPIN_CHECKS = int(os.environ.get("DEOB_SPIN_CHECKS") or 24)    # watchdog checks (2^20 VM steps each) without environment access = endless loop


def take_buffer_records(body, marker_name):
    """Strip and decode bounded hex records emitted by the runtime hook."""
    captures = []
    marker = re.compile(r"\x00%s ([^\n]*)\n" % re.escape(marker_name))
    for match in marker.finditer(body):
        fields = match.group(1).split("\t")
        if len(fields) != 6:
            continue
        call, kind, truncated, input_bytes, data_hex, stack_hex = fields
        if not re.fullmatch(r"\d+", call) or not re.fullmatch(r"\d+", input_bytes):
            continue
        if not re.fullmatch(r"[0-9a-fA-F]*", data_hex) or len(data_hex) % 2:
            continue
        if not re.fullmatch(r"[0-9a-fA-F]*", stack_hex) or len(stack_hex) % 2:
            continue
        raw = bytes.fromhex(data_hex)
        stack = bytes.fromhex(stack_hex).decode("utf-8", "replace")
        capture = {
            "call": int(call),
            "argument_type": kind,
            "input_bytes": int(input_bytes),
            "captured_bytes": len(raw),
            "truncated": truncated == "1",
            "bytes_hex": raw.hex(),
            "stack": stack,
        }
        if kind == "string" and len(raw) <= 128 and not capture["truncated"]:
            capture["small_string_candidate"] = True
            capture["utf8_preview"] = raw.decode("utf-8", "replace")
        captures.append(capture)
    return captures, marker.sub("", body)


def take_buffer_fromstring(body):
    """Strip final buffer.fromstring records and their run summary."""
    captures, body = take_buffer_records(body, "FROMSTRING")
    summary_text, body = trace.take_line(body, "FROMSTRING-SUMMARY")
    summary = {}
    if summary_text:
        for item in summary_text.split():
            key, sep, value = item.partition("=")
            if sep and key in {"calls", "saved", "omitted", "bytes", "max_calls",
                               "max_value_bytes", "max_total_bytes"} and value.isdigit():
                summary[key] = int(value)
    if summary or captures:
        return {"summary": summary, "captures": captures}, body
    return None, body


def save_timed_out_buffer_trace(job, partial_outputs, error):
    """Persist records already streamed before a harness timeout."""
    runs = []
    for attempt, phase, raw_output in partial_outputs:
        captures, _ = take_buffer_records(raw_output, "FROMSTRING-LIVE")
        runs.append({"run": attempt, "phase": phase,
                     "summary": {"calls": len(captures), "saved": len(captures)},
                     "captures": captures})
    captures_count = sum(len(run["captures"]) for run in runs)
    sidecar = job.write(job.path(".buffer-fromstring.json"), json.dumps({
        "format": "deob-buffer-fromstring-trace-v1",
        "source": os.path.basename(job.input),
        "status": "timed_out_partial_capture",
        "captures_are_runtime_observations": True,
        "protected_payload_executed": True,
        "capture_transport": "live_stdout_before_timeout",
        "runs": runs,
    }, indent=2, ensure_ascii=False) + "\n")
    job.register_artifact(sidecar)
    report = {
        "runtime_status": error,
        "source_equivalence_verified": False,
        "recovery_status": "partial",
        "incomplete_reasons": ["runtime timed out before the full trace completed"],
        "buffer_fromstring_trace": {
            "enabled": True,
            "runs_with_capture": sum(bool(run["captures"]) for run in runs),
            "calls_observed": captures_count,
            "capture_count": captures_count,
            "artifact": os.path.basename(sidecar),
            "capture_transport": "live_stdout_before_timeout",
        },
    }
    report_path = job.write(job.path(".v15-report.json"), json.dumps(report, indent=2) + "\n")
    job.register_artifact(report_path)
    trace_text = (trace.header(job.input, ["partial capture: the local harness stopped before the full trace"],
                               tag=header_tag(job) if tool_header(job) else None)
                  + "-- run status: " + error.replace("\n", " ") + "\n")
    job.write(job.trace_path, trace_text)
    print("[+] wrote " + sidecar, file=sys.stderr)
    return job.trace_path


def write_failure_output(job, error, attempt):
    """Never lose output: no run gave a trace. Write a result file anyway
    (status, and the tail of whatever the runtime printed before it was
    stopped) plus a report, instead of exiting with nothing."""
    raw = harness.LAST_RAW[0] or ""
    raw = re.sub(r"\x00HB[^\n]*\n?", "", raw).replace("\x00", "\\0")
    tail = raw[-4000:]
    report = {
        "runtime_status": error,
        "source_equivalence_verified": False,
        "recovery_status": "failed",
        "incomplete_reasons": ["no run of the script produced a trace (run %d: %s)" % (attempt, error.split(";")[0])],
    }
    report_path = job.write(job.path(".v15-report.json"), json.dumps(report, indent=2) + "\n")
    job.register_artifact(report_path)
    text = (trace.header(job.input, ["FAILED: no trace; this file only records why"],
                         tag=header_tag(job) if tool_header(job) else None)
            + "-- run %d status: %s\n" % (attempt, error.replace("\n", " ")[:2000])
            + "-- last runtime output (tail):\n--[==[\n" + tail.replace("]==]", "]= =]") + "\n]==]\n")
    job.write(job.trace_path, text)
    print("[!] %s; wrote a failure note instead of a trace" % error.split(";")[0], file=sys.stderr)
    return job.trace_path


def patch_spin(src):
    """Spin watchdog (envlog's --cfg spin): every VM dispatch loop head counts
    steps in __SPIN.n and calls __SPIN.f() every __SPIN.step of them. Table
    operations only, plus that rare call (no locals: see patch_entries)."""
    return re.sub(r"\bwhile\s*(?:true\b|\(\s*true\s*\))\s*do\b\s*(?:local\s+)?[A-Za-z_]+(?:,[A-Za-z_]+)*=[A-Za-z_]+\[[A-Za-z_]+\];",
                  lambda m: m.group(0) + "__SPIN.n=__SPIN.n+1;if __SPIN.n>=__SPIN.step then __SPIN.f()end;", src)


def patch_exec(src):
    """Round 21: every dispatch loop head also records the pc it executes, per
    opcode array (`__EX[ARR][PC]=true`, table operations only, no locals).
    The dump lists them ("executed"): the lifter then knows which instruction
    words the run already decoded in place and must not XOR them again
    (15.1's decryptors run once and the post-run arrays are final).
    DEOB_NO_EXEC_PCS=1: old behaviour (no record)."""
    if os.environ.get("DEOB_NO_EXEC_PCS"):
        return src
    # Round 22: DEOB_REG_WATCH=REGTABLE:LO:HI:r1,r2,... records those registers at
    # every dispatch iteration LO..HI (first-divergence search against the
    # static stepper, which records the same with STATIC_REG_WATCH)
    watch = ""
    rw = os.environ.get("DEOB_REG_WATCH")
    if rw:
        rt, lo, hi, regs = rw.split(":")
        nreg = len(regs.split(","))
        # an entry "=EXPR" is a raw Lua expression (e.g. =getmetatable(x[28][6][x[28][5]]))
        cells = "".join(("," + r[1:]) if r.startswith("=") else ",%s[%s]" % (rt, r) for r in regs.split(","))
        watch = ("if __EX.n>=%s and __EX.n<=%s then __EX.rw[#__EX.rw+1]={__EX.n,%%s%s,n=%d};end;"
                 % (lo, hi, cells, nreg + 2))
    # DEOB_WORD_WATCH=ARR1,ARR2,...:LO:HI records those operand arrays' words at
    # the executing pc for iterations LO..HI (the dump's words can be re-encrypted)
    wwatch = ""
    ww = os.environ.get("DEOB_WORD_WATCH")
    if ww:
        arrs, lo, hi = ww.split(":")
        wwatch = ("if __EX.n>=%s and __EX.n<=%s then __EX.ww[#__EX.ww+1]={__EX.n,%%s%s,n=%d};end;"
                  % (lo, hi, "".join(",%s[%%s]" % a for a in arrs.split(",")), len(arrs.split(",")) + 2))
    return re.sub(r"\bwhile\s*(?:true\b|\(\s*true\s*\))\s*do\b\s*(?:local\s+)?([A-Za-z_]+)(?:,[A-Za-z_]+)*=([A-Za-z_]+)\[([A-Za-z_]+)\];",
                  lambda m: m.group(0) + "if __EX[%s]==nil then __EX[%s]={}end;__EX[%s][%s]=true;__EX.n=__EX.n+1;"
                  # Round 33: --cfg exec_resync_at/exec_resync_to (continue the count from another value)
                  "if __EX.n==__EX.rsA then __EX.n=__EX.rsB;__EX.rsA=-1;__EX.xh=0;for q=#__EX.xs,__EX.rsK+1,-1 do __EX.xs[q]=nil;end;end;"
                  # Round 24: block hashes of (pc, array length) (--cfg exec_hash_block=N; tools/exec_divergence.py)
                  "if __EX.xb>0 then __EX.xh=(__EX.xh*31+%s*7+#%s)%%2147483648;"
                  "if __EX.n%%__EX.xb==0 then __EX.xs[#__EX.xs+1]=__EX.xh;__EX.xh=0;end;end;"
                  # the ordered record keeps only arrays of >= __EX.ml slots (DEOB_EXEC_SEQ_MINLEN;
                  # Round 23: cf96f658's payload proto runs after the first 400k instructions)
                  "if __EX.big[%s]==nil then __EX.big[%s]=(#%s>=__EX.ml and #%s<=__EX.mx) end;"
                  "if __EX.big[%s] and __EX.n>=__EX.from and __EX.m<__EX.N then __EX.m=__EX.m+1;"
                  "__EX.sa[__EX.m]=%s;__EX.sp[__EX.m]=%s;__EX.so[__EX.m]=%s;__EX.si[__EX.m]=__EX.n;end;"
                  % (m.group(2), m.group(2), m.group(2), m.group(3),
                     m.group(3), m.group(2),
                     m.group(2), m.group(2), m.group(2), m.group(2),
                     m.group(2), m.group(2), m.group(3), m.group(1))
                  # Round 41: the pc that directly followed each pc (the next VM step, same array)
                  + ("" if os.environ.get("DEOB_NO_RUN_SUCC") else
                     ("if __EX.pa==ARR and __EX.pp~=PC then if __EX.sx[ARR]==nil then __EX.sx[ARR]={}end;"
                      "if __EX.sx[ARR][__EX.pp]==nil then __EX.sx[ARR][__EX.pp]=PC "
                      "elseif __EX.sx[ARR][__EX.pp]~=PC then __EX.sx[ARR][__EX.pp]=0 end;end;"
                      "__EX.pa=ARR;__EX.pp=PC;").replace("ARR", m.group(2)).replace("PC", m.group(3)))
                  + (watch % m.group(3) if watch else "")
                  + (wwatch.replace("%s", m.group(3)) if wwatch else ""), src)


_NAMED_REQ = re.compile(r"\d+,[A-Za-z_]\w*,(?!\d+(?:@|$))")     # `<pid>,<field>,<name>` (not a slot number)


def patch_chunk(src, tmpdir):
    """Instrument a loadstring'd VM chunk like the main script."""
    path = os.path.join(tmpdir, "_chunk_%s.luau" % harness.chunk_key(src))
    # Round 26 (debug): DEOB_CHUNK_SUB=JSON list of [old, new] literal replacements
    # applied once each to the chunk text before instrumentation (first-divergence
    # probes inside VM helpers; read the stashed values back with DEOB_REG_WATCH =EXPR)
    subs = os.environ.get("DEOB_CHUNK_SUB")
    if subs:
        import json as _json
        for old, new in _json.loads(subs):
            if old not in src:
                print("[!] DEOB_CHUNK_SUB: %r not in chunk" % old[:60], file=sys.stderr)
            src = src.replace(old, new, 1)
    with open(path, "w", encoding="latin-1", newline="") as f:
        f.write(src)
    try:
        # Round 22: a loadstring'd VM chunk (compressed layout) records its executed pcs too
        return patch_exec(patch_entries(src, path))
    except Exception as e:  # not parseable by luau-ast: run it as is
        print("[!] could not instrument chunk (%s)" % e, file=sys.stderr)
        return src
    finally:
        os.remove(path)


def patch_entries(source, path):
    """Give every VM closure an entry hook. It only uses table operations (no
    calls, no locals), so the stack looks exactly as it would without it: it numbers
    protos in first-entry order, logs recent entries and returns early for the
    protos listed in __SKIPP."""
    from obfuscators.luraph_v15 import vmmap
    root = vmmap.load_ast(path)
    lines = source.split("\n")
    edits = []
    for l1, c1, pv in vmmap.closure_entries(root):
        # no locals: they would enlarge every VM frame, and Luraph mixes the
        # depth its stack-overflow probe reaches into its decryption keys.
        # __PLAST[pid] = entry number of the latest entry of that proto (it
        # tells invocations apart when statements are attributed to protos)
        k = "(%s or __PID)" % pv
        edits.append((l1, c1, ("if not __PID[{k}] then __PID.n=__PID.n+1;__PID[{k}]=__PID.n;end;"
                               "__ENT.n=__ENT.n+1;__ENT[__ENT.n%64]=__PID[{k}];__PLAST[__PID[{k}]]=__ENT.n;"
                               # Round 69: the ROOT VM proto's entry varargs (the `...` the main
                               # chunk is called with). The lifter models these symbolically, so a
                               # real-executor dump's root registers (r0/r5) stay symbolic; captured
                               # here (a table constructor, no call) they seed the walk. Captured
                               # once, for pid 1 only; additive ("entry" field). Upvalues are already
                               # in the proto capture, so only the varargs are missing.
                               "if __PID[{k}]==1 and __ENT.e==nil then __ENT.e={{...}};end;"
                               # research (DEOB_ENT_ARGS=1, Round 39): the arguments of the last 64 entries
                               # too (a table constructor, still no call; --cfg spin_chain prints them)
                               + ("if __ENT.a then __ENT.a[__ENT.n%64]={{...}};end;" if os.environ.get("DEOB_ENT_ARGS") else "") +
                               "if __SKIPP[__PID[{k}]] then return end;").format(k=k)))
    # closure -> proto, recorded where the closure is made (not per call), so
    # the runtime can map the functions on the Lua stack back to protos
    tag = harness.chunk_key(source)
    if not os.environ.get("DEOB_NO_JIT151"):
        for info in vmmap.jit151_info(root):
            edits += _jit151_edits(info, lines, tag)
    for info in vmmap.maker_info(root):
        if info.get("layout") == "v151":
            edits += _v151_edits(info, lines, tag)
            continue
        (l2, c2), var, pv = info["at"], info["var"], info["proto"]
        code = " __PF[%s]=%s " % (var, info.get("pf_key", pv))
        # devirtualizer capture: once per proto, the maker-level values the VM
        # closure uses (operand arrays, constants, helpers). Table operations
        # only, like the entry hook; runs where the closure is made, not per call.
        cap = "".join("__PA[%s].%s=%s;" % (pv, nm, nm) for nm in info["captures"])
        # __PK: one closure per proto, for calls the devirtualizer asks the
        # runtime to evaluate (LPH_ENCSTR-style string decryptors)
        code += ("if __PA and not __PA[%s] then __PA[%s]={};__PA.n=__PA.n+1;__PA[%s].__seq=__PA.n;"
                 "__PA[%s].__maker=\"%s@%d,%d\";__PK[%s]=%s;%s end "
                 % (pv, pv, pv, pv, tag, l2, c2, info.get("pf_key", pv), var, cap))
        edits.append((l2, c2, code))
    for e in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        l, c, code = e[:3]
        drop = e[3] if len(e) > 3 else 0
        lines[l] = lines[l][:c] + code + lines[l][c + drop:]
    return "\n".join(lines)


def _v151_edits(info, lines, tag):
    """Luraph 15.1: `maker(U, <proto fields>)` returns `function(H,H,H,..)`
    (called once per CLOSURE with the upvalue list), which returns the VM
    closure. The maker's capture runs once per proto, before it returns the
    middle function; __PM maps that function to its proto (CLOSURE reads it
    from an operand array) and __PF the VM closures it makes. The returns
    become `local __PMC=function ... end; ...; return __PMC` (no calls)."""
    pv = info["pf_key"]
    l1, c1, l2, c2 = info["ret_mid"]
    v1, w1, v2, w2 = info["ret_vm"]
    for l, c in ((l1, c1), (v1, w1)):
        if lines[l][c:c + 6] != "return":
            raise ValueError("unexpected 15.1 maker return at %d,%d" % (l, c))
    cap = "".join("__PA[%s].%s=%s;" % (pv, nm, nm) for nm in info["captures"])
    pre = ("if __PA and not __PA[%s] then __PA[%s]={};__PA.n=__PA.n+1;__PA[%s].__seq=__PA.n;"
           "__PA[%s].__maker=\"%s@%d,%d\";%s end local __PMC=" % (pv, pv, pv, pv, tag, l1, c1, cap))
    def sep(l, c):      # the statement's range may include its `;`
        return " " if lines[l][c - 1] == ";" else ";"
    midcap = ""
    if info.get("mid_keys"):
        # Round 43 (Luraph 15.2): the mid function's number arguments (per-closure keys), once
        # per proto: the first closure made of it
        names = [a["name"] for a in info["maker"]["args"]]
        midcap = ("if __PA and __PA[%s] and __PA[%s].__mid==nil then __PA[%s].__mid={%s} end "
                  % (pv, pv, pv, ",".join("type(%s)==\"number\" and %s" % (nm, nm) for nm in names)))
    return [(l1, c1, pre, 6),
            (l2, c2, sep(l2, c2) + "if __PM then __PM[__PMC]=%s end return __PMC " % pv),
            (v1, w1, "local __PFC=", 6),
            (v2, w2, sep(v2, w2) + "__PF[__PFC]=%s;if __PK and not __PK[%s] then __PK[%s]=__PFC end %sreturn __PFC "
             % (pv, pv, pv, midcap))]


def _jit151_edits(info, lines, tag):
    # Round 41: an LPH_JIT maker of the 15.1 layout (vmmap.jit151_info) maps the mid function
    # it returns to a capture table (__PM): its visible parameters by name, __jit, its own
    # __seq (from 1000000) and the maker's position. One local, one table, nothing before the
    # mid function exists (writing to __PA here made VampGPO2 fail other self-checks).
    l1, c1, l2, c2 = info["ret_mid"]
    if lines[l1][c1:c1 + 6] != "return":
        raise ValueError("unexpected 15.1 LPH_JIT maker return at %d,%d" % (l1, c1))
    fields = "".join(",%s=%s" % (nm, nm) for nm in info["captures"])
    sep = " " if lines[l2][c2 - 1] == ";" else ";"
    q = chr(34)
    return [(l1, c1, "local __PMC=", 6),
            (l2, c2, sep + "if __PM then __PM.j=(__PM.j or 0)+1;__PM[__PMC]={__jit=true,__seq=1000000+__PM.j,"
                           "__maker=" + q + "%s@%d,%d" % (tag, l1, c1) + q + fields + "} end return __PMC ")]


def _fetched_live(devirt):
    """Constant requests the last walk/lift got answered by the live harness."""
    d = devirt.LAST_DUMP[0] if devirt.LAST_DUMP else None
    return set(getattr(d, "fetched", ()) or ())


def _oracle(ppath, fetch):
    """Research (DEOB_ORACLE=<file>): call the original closures of some protos
    with constant arguments in the live harness and write their return values
    (JSON) to <file>.out. <file>: lines `<pid> <arg>/<arg>...` with args
    s<hex string> n<number> t f z (nil). Used by research/oracle_check.py to
    compare a lifted function with the obfuscated one."""
    from obfuscators.luraph_v15 import devirt
    out = []
    try:
        with open(os.environ["DEOB_ORACLE"], encoding="utf-8") as f:
            lines = [ln.split(None, 1) for ln in f.read().splitlines() if ln.strip()]
        dump = devirt.Dump(ppath)
        pid_tid = {str(v): k for k, v in dump.pid_of_table.items()}
        paths = dump.paths()
        for ln in lines:
            pid, spec = ln[0], (ln[1] if len(ln) > 1 else "")
            tid = pid_tid.get(pid)
            path = paths.get(int(tid)) if tid is not None else None
            if path is None or fetch is None:
                out.append({"pid": pid, "args": spec, "error": "no path / no live harness"})
                continue
            rq = "!%s!%s" % ("~".join(str(x) for x in path), "/".join(["R"] + [a for a in spec.split("/") if a]))
            got = json.loads(fetch([rq], "="))
            vals = got.get("values") or []
            v = vals[0][1] if vals else None
            if isinstance(v, dict) and "t" in v:
                v = (got.get("tables") or {}).get(str(v["t"]), v)
            out.append({"pid": pid, "args": spec, "result": v})
    except Exception as ex:  # noqa: BLE001
        out.append({"error": "%s: %s" % (type(ex).__name__, ex)})
    with open(os.environ["DEOB_ORACLE"] + ".out", "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)


def devirtualize(job, ppath, dpath, cfg, rerun, chunk_paths=(), live=None):
    """Lift the captured protos; constants that only Luraph's lazy decoder can
    produce (code that never ran) are requested from further runs. With a
    live harness (`live()` -> fetch function, while the long-lived harness
    made the current dump) the walks ask for them right away (a chain of
    constants, each needed to find the next, then takes one round instead
    of one round per link)."""
    from obfuscators.luraph_v15 import devirt
    args = job.args
    budget = getattr(args, "devirt_budget", 180)
    if not 0 < budget <= 3600:
        raise ValueError("devirt-budget must be greater than 0 and at most 3600 seconds")
    requested = set()
    last_bufs = ""
    text = None
    rounds = args.devirt_rounds
    # Intermediate rounds only need the constant requests and decrypted
    # strings, which come from walking each function: they skip the
    # structuring/codegen/naming and reuse the walks of functions that asked
    # for nothing (devirt.collect_requests). The text comes from one full lift
    # at the fixed point; if that lift still asks for something new, the
    # remaining rounds are full lifts (the old way).
    quick = not os.environ.get("DEVIRT_FULL_ROUNDS")
    cache = devirt.WalkCache()
    dropped = set()     # requests whose decode broke the run (not asked again)
    asked_names = set() # "<field>,<name>" of by-name requests already made (any proto id)
    t0 = time.time()
    if os.environ.get("DEVIRT_LIVE_PROBE"):
        # research (Round 34): a dump from the long-lived harness (so it can answer live
        # requests), then devirt.live_probe on the listed protos instead of the rounds
        c = dict(cfg)
        c["force_req"] = os.environ.get("DEVIRT_PROBE_REQ", "")
        c["force_buf"] = ""
        body, err = rerun(c)
        m = re.search(r"\x00PROTOS ([^\n]*)\n", body or "")
        if not m or m.group(1).startswith("error:"):
            raise RuntimeError("probe: no dump from the harness (%s)" % (err or "")[-200:])
        with open(ppath, "w", encoding="utf-8", newline="\n") as f:
            f.write(m.group(1))
        print("[probe] dump written, live harness: %s" % bool(live and live()), file=sys.stderr)
        for ln_ in (body or "").split(chr(10)):
            if "FORCEDBG" in ln_:
                print("[probe] " + ln_[:300], file=sys.stderr)
            if ln_.startswith("LFDBG") and os.environ.get("DEVIRT_PROBE_LF"):
                if ln_.split(chr(9))[1:2] and ln_.split(chr(9))[1] in os.environ["DEVIRT_PROBE_LF"].split(","):
                    print("[probe] " + ln_[:300], file=sys.stderr)
        if c["force_req"]:
            try:
                for path_, val_ in json.loads(m.group(1)).get("overrides", []):
                    print("[probe] override %s = %s" % (path_, json.dumps(val_)[:120]), file=sys.stderr)
            except ValueError:
                pass
        devirt.run_big_stack(devirt.live_probe, job.source_path, ppath, chunk_paths, live and live(),
                             budget=budget)
        raise RuntimeError("probe done")
    # Round 34 (Luraph 15.1): with the long-lived harness in step, the lift that writes the
    # result asks for every constant while it walks, so the request-collecting walk of round 1
    # (11 of 35 minutes on samplesecond) only repeats work. The harness is brought in step
    # with an empty request run first; if it is not (it failed or traced differently) the
    # rounds run as before.
    direct_first = False
    # (measured on samplesecond when it was written: 15 minutes instead of 35, but 380 unlifted
    # blocks against 275, 5064 undecoded constants against 3153 and 6.9 GB of memory against
    # 2.6: half of the 4908 live requests were answered with nothing. So it was opt-in.)
    # Round 36: on by default. With the fixes of Round 34 (requests sent with the asking step's
    # writes, late captures) the direct lift asks 5675 constants and gets all but one (a field
    # of _G that is nil at run time); its text is the two-round lift's (output/round36/ss21
    # against ss18: 0.4% of the lines differ, by naming), in 12 minutes instead of 17 and with
    # a 1.5 GB peak instead of 2.2-2.5. DEVIRT_DIRECT_FIRST=0 = the request-collecting round first.
    if (live is not None and quick and rounds > 1 and getattr(job, "_v151", False)
            and os.environ.get("DEVIRT_DIRECT_FIRST", "1") not in ("0", "")
            and not os.environ.get("DEVIRT_CONFIRM_ROUND")):
        c = dict(cfg)
        c["force_req"] = ""
        c["force_buf"] = ""
        t1 = time.time()
        body, err = rerun(c)
        m = re.search(r"\x00PROTOS ([^\n]*)\n", body or "")
        if m and not m.group(1).startswith("error:") and live():
            with open(ppath, "w", encoding="utf-8", newline="\n") as f:
                f.write(m.group(1))
            direct_first = True
            print("[*] live harness in step (%.1fs): lifting directly, constants decoded on request"
                  % (time.time() - t1), file=sys.stderr)
    for rnd in range(1, rounds + 1):
        t1 = time.time()
        full = not quick
        # with a live harness every constant a walk needs is decoded during
        # the walk, so once the first (bootstrap) round is done the lift that
        # writes the result can go straight on: one walk instead of a quick
        # round + the full lift. Not converged -> the rounds go on as before.
        # (Round 34: only while the harness really answers: live() is None once it was dropped,
        # and a "direct" lift without it turned every later round into a full lift)
        direct = bool(quick and live and (rnd >= 2 or direct_first) and live()
                      and not os.environ.get("DEVIRT_CONFIRM_ROUND"))
        if direct:
            full = True
        if quick and not direct:
            stats, reqs, bufs = devirt.run_big_stack(devirt.collect_requests, job.source_path, ppath, chunk_paths, cache,
                                                     live and live(), budget=budget)
            new = reqs - requested - dropped
            print("[*] devirt round %d: %d functions (%d walked), %d unlifted blocks, %d new constant requests%s "
                  "(%.1fs)" % (rnd, stats["functions"], stats["walked"], stats["errors"], len(new),
                               " (%d decoded live)" % stats["fetched"] if stats.get("fetched") else "",
                               time.time() - t1), file=sys.stderr)
            if os.environ.get("DEVIRT_REQS"):
                for rq in sorted(new):
                    print("[*]     request %s" % rq, file=sys.stderr)
            if (not new and devirt.same_patches(last_bufs, bufs)) or rnd == rounds:
                full = True
            elif (live and new and not os.environ.get("DEVIRT_CONFIRM_ROUND")
                  and new <= _fetched_live(devirt)):
                # every new constant was decoded live during this very walk,
                # the lift below repeats this walk: another constant
                # run + walk would only confirm the fixed point. Lift now;
                # if the lift still asks for something new, the rounds go on.
                print("[*]   all %d new constants were decoded live: lifting now "
                      "(DEVIRT_CONFIRM_ROUND=1: confirm with another round first)" % len(new),
                      file=sys.stderr)
                requested |= new
                # the lift redoes the in-place decryption of this walk: its
                # patches must match this round's, or the rounds go on
                last_bufs = bufs
                full = True
        if full:
            print("[*] devirtualizing (round %d)..." % rnd, file=sys.stderr)
            t1 = time.time()
            # the lift that writes the result: past 2x the budget (Round 40; was 75%: on a
            # slow PC a 58 min lift of loadstring14 came out as 1,646 dispatch loops; Round 40b:
            # 80 min with a game running beside it) it switches to fast lowering (dispatch
            # loops) and it only gives up at 3x the budget, so a slow file still gets complete
            # output. DEOB_SOFT_SHARE=0.75 = old. (The 15.1 tools stop a step after 3 hours.)
            share = float(os.environ.get("DEOB_SOFT_SHARE", "2"))

            def lift_result(*a_):
                # Round 40: this runs in the lift thread, after run_big_stack set its clocks
                if share != 0.75:
                    devirt.backend._budget.soft = time.monotonic() + budget * min(share, 2.5)
                res_ = devirt.lift_program(*a_)
                lift_result.fast = devirt.backend.fast_mode()
                return res_
            lift_result.fast = False
            lift_result.__name__ = "lift_program"      # (progress lines name the function)
            text, stats, reqs, bufs = devirt.run_big_stack(lift_result, job.source_path, ppath, chunk_paths,
                                                           live and live(), budget=budget, hard=budget * 3)
            if lift_result.fast:
                print("[!] the lift ran past its time budget (%d min): the last functions were written "
                      "as `state` loops. Close other programs and run it again for a cleaner result."
                      % (budget * min(share, 2.5) / 60), file=sys.stderr)
            job._v15_last_bufs = bufs
            # Round 34: why constants stayed undecoded in this lift (Dump.misses) and how many
            # live requests the harness answered with nothing
            d_ = devirt.LAST_DUMP[0] if devirt.LAST_DUMP else None
            if d_ is not None and (d_.misses or getattr(d_, "fetch_null", None)):
                print("[*]   undecoded constant reads by reason: %s; live requests: %d asked, %d answered nothing"
                      % (", ".join("%s=%d" % kv for kv in sorted(d_.misses.items())) or "none",
                         len(d_.fetched), len(getattr(d_, "fetch_null", ()))), file=sys.stderr)
                nulls_ = getattr(d_, "fetch_null", None)
                out_ = getattr(args, "output", None)
                if nulls_ and out_:
                    with open(os.path.splitext(out_)[0] + ".unanswered.txt", "w", encoding="utf-8") as f_:
                        f_.write(chr(10).join(sorted(nulls_)) + chr(10))
            # Round 33: every full lift is saved as it is made (<output>.roundN.lua): a big
            # script's rounds take tens of minutes each and a stopped run kept nothing
            try:
                out_ = getattr(args, "output", None)
                if out_ and text:
                    with open(os.path.splitext(out_)[0] + ".round%d.lua" % rnd, "w", encoding="utf-8", newline=chr(10)) as f_:
                        f_.write("-- intermediate lift (round %d): %d functions, %d unlifted blocks" % (
                            rnd, stats["functions"], stats["errors"]) + chr(10) + devirt.finish_text(text))
            except Exception as e_:     # noqa: BLE001 (a debug copy must never stop the lift)
                print("[!] could not save the round %d lift: %s" % (rnd, e_), file=sys.stderr)
            new = reqs - requested - dropped
            # Round 33: a lazily filled table indexed by a name the runtime has no value for
            # (`<proto>,w,<name>`) is asked again every round under the proto's new id (ids
            # are per run): the same name a second time is not a new request
            named = {rq for rq in new if _NAMED_REQ.match(rq)}
            stale = {rq for rq in named if rq.split(",", 1)[1] in asked_names}
            asked_names.update(rq.split(",", 1)[1] for rq in named)
            if stale:
                requested |= stale
                new -= stale
            if direct and new <= _fetched_live(devirt):
                # decoded live by this lift (its text already uses them), and
                # its own walk did the in-place decryption the patches describe
                if new:
                    print("[*]   (%d constants decoded live during the lift)" % len(new), file=sys.stderr)
                requested |= new
                new = set()
                last_bufs = bufs
            print("[*]   %d functions, %d unlifted blocks, %d unstructured jumps, %d new constant requests (%.1fs)"
                  % (stats["functions"], stats["errors"], stats["fallbacks"], len(new), time.time() - t1),
                  file=sys.stderr)
            if os.environ.get("DEVIRT_REQ_LOG") and new:
                print("[*]   new requests: %s" % " ".join(sorted(new))[:600], file=sys.stderr)
            if (not new and devirt.same_patches(last_bufs, bufs)) or rnd == rounds:
                break
            if quick:
                print("[*]   the full lift needs more constants: continuing with full lifts", file=sys.stderr)
                quick = False
        fresh = reqs - requested - dropped
        requested |= reqs
        requested -= dropped
        last_bufs = bufs
        c = dict(cfg)
        c["force_req"] = ";".join(sorted(requested))
        # strings decrypted in place by lifted code the runtime never ran
        c["force_buf"] = bufs
        t1 = time.time()
        body, err = rerun(c)
        if os.environ.get("DEVIRT_TIMING"):
            print("[*]   constant run %.1fs (total %.0fs)" % (time.time() - t1, time.time() - t0), file=sys.stderr)
        guessed = {rq for rq in fresh if "@" in rq}
        if (body is None or not re.search(r"\x00PROTOS \{", body)) and guessed:
            # a slot decoded at an operand the lifter guessed can run Luraph's
            # decoder on garbage (unbounded allocation): retry without them
            print("[!] constant request run failed; retrying without %d guessed-operand requests"
                  % len(guessed), file=sys.stderr)
            dropped |= guessed
            requested -= dropped
            c["force_req"] = ";".join(sorted(requested))
            body, err = rerun(c)
        if body is None:
            print("[!] constant request run failed: " + err[-500:], file=sys.stderr)
            break
        m = re.search(r"\x00PROTOS ([^\n]*)\n", body)
        if not m or m.group(1).startswith("error:"):
            print("[!] constant request run gave no protos%s" % (
                (": " + m.group(1)[:300]) if m else ""), file=sys.stderr)
            if os.environ.get("DEOB_SERVE_LOG"):
                with open(os.environ["DEOB_SERVE_LOG"] + ".body", "w", encoding="utf-8") as f:
                    f.write(body)
            break
        dump = m.group(1)
        with open(ppath, "w", encoding="utf-8", newline="\n") as f:
            f.write(dump)
        if os.environ.get("DEVIRT_KEEP_ROUNDS"):
            with open("%s.round%d" % (ppath, rnd + 1), "w", encoding="utf-8", newline="\n") as f:
                f.write(dump)
    if os.environ.get("DEOB_ORACLE") and live:
        _oracle(ppath, live())
    header = (job.credit_header() +
              "-- Local names are inferred from use (the original names are not in the bytecode)\n")
    if tool_header(job):
        header = header_tag(job) + "\n"         # Round 38: one line for a 15.1 result
    if text is None:
        raise RuntimeError("no lift was produced; check the prototype capture and constant rounds")
    body = devirt.finish_text(text)
    raw_body = body
    if not args.no_tidy:
        try:
            from tidy import tidy
            body = tidy(body, preamble=False, fold_code=False)
            # `local x = nil` is `local x`
            body = re.sub(r"(?m)^(\s*local [A-Za-z_]\w*(?:, [A-Za-z_]\w*)*) = nil$", r"\1", body)
        except Exception as exc:
            print("[warn] readability pass skipped (%s: %s)" % (type(exc).__name__, exc),
                  file=sys.stderr)
    # Keep the pre-readability lift until final validation. If formatting
    # breaks syntax, use this copy instead of losing the entire lifted program.
    raw_path = job.path(".untidied-lift.luau")
    if body != raw_body:
        job.write(raw_path, header + raw_body + "\n")
    elif os.path.isfile(raw_path):
        fsutil.remove(raw_path)
    job.write(dpath, header + body + "\n")
    report = dict(stats)
    if report.get("errors") and not os.environ.get("DEVIRT_NO_OPAQUE"):
        # Round 43: the text passes removed junk branches with their unlifted blocks
        # (opaque.py): what counts is what is left in the result
        left = body.count('error("devirt: ')
        if left < report["errors"]:
            print("[*]   %d unlifted blocks left in the result (%d were junk behind key tests)"
                  % (left, report["errors"] - left), file=sys.stderr)
            report["errors"] = left
    code_lines = "\n".join(line for line in body.splitlines() if line.strip() and not line.lstrip().startswith("--"))
    report["error_only_output"] = bool(re.fullmatch(r'\s*error\("devirt: (?:[^"\\]|\\.)*"\)\s*', code_lines))
    report["lift_diagnostics"] = [line.strip()[:600] for line in body.splitlines()
                                  if 'error("devirt:' in line][:10]
    report.update({"pending_constant_requests": len(new), "rounds": rnd,
                   "source_equivalence_verified": False,
                   "opaque_runtime_functions": len(re.findall(r"local function luraph_runtime\d+\(", body))})
    job._v15_lift_report = report


def _compile_lift(path):
    """Compile-check generated Luau without executing the recovered program."""
    try:
        from research.compile_check import check
        return check(path)
    except Exception as exc:
        return "COMPILE CHECK FAILED: %s: %s" % (type(exc).__name__, exc)


def _render_with_budget(text, args):
    """trace.render within DEOB_TRACE_RENDER_BUDGET seconds (default 120; 0 =
    no limit). Round 22: the formatter recurses exponentially on 15.1 traces
    (an open problem); a run of cf96f658 whose lift was rejected spent half an
    hour in it, then died at the memory cap and lost every output. The render
    runs in a daemon thread; past the budget the raw trace is written instead
    and the thread is left to die with the process."""
    budget = float(os.environ.get("DEOB_TRACE_RENDER_BUDGET", "120"))
    if budget <= 0:
        return trace.render(text, args, preamble=False)
    import threading
    box = {}

    def work():
        try:
            box["v"] = trace.render(text, args, preamble=False)
        except BaseException as exc:  # noqa: BLE001
            box["e"] = exc
    th = threading.Thread(target=work, daemon=True)
    th.start()
    th.join(budget)
    if th.is_alive():
        print("[!] trace formatting took more than %ds; preserving the raw trace "
              "(DEOB_TRACE_RENDER_BUDGET=0 waits)" % budget, file=sys.stderr)
        return None
    if "e" in box:
        raise box["e"]
    return box["v"]


def _spill_locals(path, compile_fn):
    """A function over Luau's 200-register limit: move some of its locals
    into a table (spill.py). Returns the new check result, or None."""
    try:
        import spill
        with open(path, encoding="latin-1") as f:
            text = f.read()

        def check(t):
            with open(path, "w", encoding="latin-1", newline="\n") as f:
                f.write(t)
            return compile_fn(path)
        new, res = spill.fix_register_limit(text, check)
        if res.strip() != "COMPILE OK":
            check(text)
            return None
        print("[*] a function had more than 200 locals: moved some into a table (`spilled.x`)", file=sys.stderr)
        return res
    except Exception as exc:  # noqa: BLE001
        print("[!] local spilling failed: %s" % exc, file=sys.stderr)
        return None


def _early_stop(body, protos_json, margin=40):
    """A statement limit just past where the script's main function (the
    dump's root_callee) started emitting, or None. Luraph decrypts proto data
    in place as the script runs: a run that goes far past the main function's
    start (a whitelist check, a kick) can leave data the constant rounds then
    decode to garbage, while a run stopped early dumps it intact."""
    if not body or not protos_json:
        return None
    m = re.match(r'\{"root_callee":(\d+)', protos_json)
    if not m:
        return None
    rc = m.group(1)
    n = 0
    for line in body.split("\n"):
        if line.startswith("--@"):
            n += 1
            if re.search(r"(^|[ ,])%s:" % rc, line[3:]):
                return n + margin
    return None


# gaps that come from the lifter, not from damaged proto data: a second
# (early) dump has the same code and lifts the same way
LIFTER_LIMIT_RE = re.compile(r"devirt: (len of boxproxy|could not lift closure: upvalue index boxproxy"
                             r"|symbolic next pc/mode|symbolic generic for|unm \(at"
                             r"|storing a non-empty VM table into a register"
                             r"|numeric for with symbolic bounds"
                             # a stack VM lifted with its closure-level stack
                             # pointer carried (devirt OUTER_SP): infeasible
                             # paths deep inside a lifted function
                             r"|read below the stack VM's frame|store below the stack VM's frame"
                             r"|symbolic register index|unexplored successor"
                             r"|bit32\.\w+ failed: .*NoneType)")
# share of a lift's functions that may have gaps of the stack-VM kind
STACK_LIMIT_SHARE = 4


def lifter_limits_only(job):
    """True when the finished lift's report lists only gaps the lifter itself
    cannot handle (they are the same in any dump), and at most a few."""
    try:
        with open(job.path(".v15-report.json"), encoding="utf-8") as f:
            rep = json.load(f)
    except (OSError, ValueError):
        return False
    diags = rep.get("lift_diagnostics") or []
    nfun, nerr = int(rep.get("functions") or 0), int(rep.get("errors") or 0)
    try:
        # the report keeps only the first 10: check every gap of the output
        with open(job.path(".devirt.luau"), encoding="utf-8", errors="replace") as f:
            diags = [line.strip() for line in f if 'error("devirt:' in line] or diags
    except OSError:
        pass
    if not diags or not all(LIFTER_LIMIT_RE.search(d) for d in diags):
        return False
    if nerr <= max(3, nfun // 10):
        return True
    # more gaps: fine when they are a stack VM's infeasible paths
    return nerr <= max(3, nfun // STACK_LIMIT_SHARE) and \
        any(re.search(r"below the stack VM's frame", d) for d in diags)


def lift_quality(job, result):
    """(valid lift, -unlifted blocks) of a finished run: higher is better."""
    dpath = job.path(".devirt.luau")
    if result != dpath or not os.path.isfile(dpath):
        return (0, 0, 0)
    with open(dpath, encoding="utf-8", errors="replace") as f:
        head = f.read(300)
    m = re.search(r"unlifted blocks: (\d+)", head)
    nerr = int(m.group(1)) if m else 0
    # a dump taken early can lift only the bootstrap: few functions, few
    # errors. Rank by the functions lifted cleanly (more is better), then errors.
    nfun = None
    try:
        with open(job.path(".v15-report.json"), encoding="utf-8") as f:
            rep = json.load(f)
        nfun = int(rep.get("functions") or 0)
        nerr = int(rep.get("errors") or nerr)
    except (OSError, ValueError, TypeError):
        pass
    if nfun is None:
        return (1, 0, -nerr)
    return (1, nfun - nerr, -nerr)


def select_valid_lift(job, dpath, write_trace, compile_fn=None):
    """Return a syntax-valid lift, or fall back to the behavior trace."""
    error_only = getattr(job, "_v15_lift_report", {}).get("error_only_output", False)
    result = ("INCOMPLETE LIFT: only an unsupported-instruction error was generated" if error_only
              else (compile_fn or _compile_lift)(dpath))
    if not error_only and ("Out of local registers" in result or "Out of registers when trying to allocate" in result):
        result = _spill_locals(dpath, compile_fn or _compile_lift) or result
    if result.strip() == "COMPILE OK":
        return dpath

    raw_path = job.path(".untidied-lift.luau")
    if not error_only and os.path.isfile(raw_path) and os.path.getsize(raw_path) > 0 \
            and (compile_fn or _compile_lift)(raw_path).strip() == "COMPILE OK":
        rejected = job.path(".rejected-formatting.luau")
        fsutil.replace(dpath, rejected)
        job.register_artifact(rejected)
        fsutil.replace(raw_path, dpath)
        print("[!] readability pass produced invalid syntax; restored the valid unformatted lift", file=sys.stderr)
        return dpath

    detail = " ".join(result.replace("\r", "\n").split())[:1000]
    print("[!] devirtualized output failed output validation (%s); "
          "using the behavior trace" % (detail or "no compiler diagnostic"), file=sys.stderr)
    if os.path.exists(dpath):
        rejected = job.path(".rejected-lift.luau")
        fsutil.replace(dpath, rejected)
        job.register_artifact(rejected)
        diagnostic = job.write(job.path(".lift-error.txt" if error_only else ".syntax-error.txt"), result + "\n")
        job.register_artifact(diagnostic)
    write_trace()
    return job.trace_path


DUMP_STATE_FORMAT = "deob-dump-state-v1"


HEADER_151 = "-- @unique.bobo tool https://discord.gg/jNwmQKfzPT"


def is_151(job):
    """A 15.1 script: the layout was seen (job._v151), or a 15.1 tool says so (the lift of a
    dump made inside Roblox never looks at the layout): DEOB_V151_HEADER=1."""
    return bool(getattr(job, "_v151", False) or os.environ.get("DEOB_V151_HEADER"))


def header_tag(job):
    """The result's first line: the fixed tool credit."""
    return HEADER_151


def _headerless_v14(job):
    try:
        from obfuscators.luraph_v15 import headerless_v14
        return bool(headerless_v14(getattr(job, "source", "") or ""))
    except Exception:  # noqa: BLE001
        return False


def tool_header(job):
    """The one-line header (Round 38 for 15.1; Round 43: every Luraph version lifted here)."""
    if is_151(job):
        return True
    if os.environ.get("DEOB_OLD_V14_HEADER"):
        return False
    src = (getattr(job, "source", "") or "")[:65536]
    return bool(re.search(r"Luraph Obfuscator v(14\.[789]|15\.[1-9])", src)) or _headerless_v14(job)


def _print_run_status(body):
    """Round 38: how the script's own run ended, when it did not simply finish (the 15.1
    tools explain it to the user: tool151.explain_stop)."""
    m = re.search(r"^-- run status: ([^\r\n]*)", body or "", re.MULTILINE)
    if m and m.group(1).strip() != "finished":
        print("[*] script run status: " + m.group(1).strip(), file=sys.stderr)


def dump_state_path(dump_path):
    """<name>.dump-state.json next to <name>.protos.json"""
    return re.sub(r"\.protos\.json$|\.json$", "", dump_path) + ".dump-state.json"


def _source_sha1(job):
    import hashlib
    return hashlib.sha1(job.source.encode("latin-1", "replace")).hexdigest()


def save_dump_state(job, ppath, body, cfg, skip, auto_settings, spin, v151_cfg, raw_chunks, lost_run_note):
    """Round 35 (deob.py --dump-only): what the traced runs found out, so that a later
    `--from-dump` lifts this dump with a live harness without tracing again: the runtime
    config of the run that made the dump, the disabled trap functions, the settings
    tables the script indexes, and that run's output (without the dump itself)."""
    st = {"format": DUMP_STATE_FORMAT, "input": os.path.basename(job.input), "input_sha1": _source_sha1(job),
          "cfg": cfg, "skip": list(skip), "auto_settings": list(auto_settings), "spin": bool(spin),
          "v151_cfg": v151_cfg, "chunks": sorted(raw_chunks), "lost_run_note": lost_run_note,
          "body": trace.take_line(body, "PROTOS")[1]}
    return job.register_artifact(job.write(dump_state_path(ppath), json.dumps(st)))


def load_dump_state(job, dump_path):
    """The state save_dump_state() wrote next to `dump_path`, plus "_protos" (the dump's
    text) and "_chunks" ([(key, source)] of the VM chunks saved next to it)."""
    import glob
    with open(dump_state_path(dump_path), encoding="utf-8") as f:
        st = json.load(f)
    if st.get("format") != DUMP_STATE_FORMAT:
        sys.exit("[!] %s: unknown dump state format %r" % (dump_state_path(dump_path), st.get("format")))
    if st.get("input_sha1") != _source_sha1(job) and not os.environ.get("DEOB_DUMP_ANY_INPUT"):
        sys.exit("[!] %s was made from another file (%s): dump this input again, or pass the file it "
                 "belongs to" % (os.path.basename(dump_path), st.get("input")))
    with open(dump_path, encoding="utf-8") as f:
        st["_protos"] = f.read().strip()
    stem = dump_path[:-len(".protos.json")] if dump_path.endswith(".protos.json") else os.path.splitext(dump_path)[0]
    st["_chunks"] = []
    for key in st.get("chunks") or []:
        cands = glob.glob(glob.escape(stem) + ".chunk_%s.luau" % key)
        if not cands:
            sys.exit("[!] the dump needs %s.chunk_%s.luau next to it (written by the dump step)"
                     % (os.path.basename(stem), key))
        with open(cands[0], encoding="latin-1", newline="") as f:
            st["_chunks"].append((key, f.read()))
    return st


def run(job):
    """The whole Luraph pipeline; returns the result file's path."""
    args = job.args
    devirt_on = not args.no_devirt
    source = job.source
    job._v15_lift_report = {}
    # Round 35: `--from-dump` on a dump of the offline run (`--dump-only`): the traced runs
    # are skipped, their outcome comes from <dump>.dump-state.json; the lift itself is the
    # normal one (live harness for the constants)
    resume = job.__dict__.pop("_resume_dump", None)
    state = load_dump_state(job, resume) if resume else None
    # Prevent a previous run's raw lift from being used as this run's fallback.
    old_raw = job.path(".untidied-lift.luau")
    if os.path.isfile(old_raw):
        fsutil.remove(old_raw)
    # Luraph 15.1 (v151 maker layout) checks things the older builds did not:
    # its C-stack probe needs the main chunk one C level shallower (main_direct)
    # and its integrity thread needs waits that really yield (wait_yields).
    # --cfg main_direct=0 / wait_yields=0 turn them off again.
    v151_cfg = {}

    def v151_settings(path, where):
        """{"main_direct", "wait_yields"} when `path` uses the 15.1 maker layout, else {}."""
        from obfuscators.luraph_v15 import vmmap
        if not any(i.get("layout") == "v151" for i in vmmap.maker_info(vmmap.load_ast(path))):
            return {}
        feats = harness.runtime_features()
        md = not feats.get("cstack")
        forced = os.environ.get("DEOB_V151_MAIN_DIRECT")
        if forced is not None:
            md = forced not in ("0", "false", "")
        print("[*] Luraph 15.1 layout%s: running with %s + wait_yields (runtime: %s)" % (
            where, "main_direct" if md else "main chunk one level deep",
            "C-stack patch" if feats.get("cstack") else "stock C-stack accounting"), file=sys.stderr)
        # Round 33: exec_env = the Real executor's globals chain (15.1 payloads walk and hash it;
        # --cfg exec_env=false turns it off)
        return {"main_direct": md, "wait_yields": True, "exec_env": True}
    try:
        from obfuscators.luraph_v15 import vmmap
        if any(i.get("layout") == "v151" for i in vmmap.maker_info(vmmap.load_ast(job.source_path))):
            # Round 21: with the C-stack-patched runtime (build_luau.py, harness
            # frames exempt from the ceiling) the main chunk must run one C level
            # DEEPER (main_direct off) for 15.1's key to come out right; the
            # stock-accounting build needs main_direct. DEOB_V151_MAIN_DIRECT=0/1 forces.
            feats = harness.runtime_features()
            md = not feats.get("cstack")
            forced = os.environ.get("DEOB_V151_MAIN_DIRECT")
            if forced is not None:
                md = forced not in ("0", "false", "")
            v151_cfg = {"main_direct": md, "wait_yields": True, "exec_env": True}
            job._v151 = True
            print("[*] Luraph 15.1 layout: running with %s + wait_yields (runtime: %s)" % (
                "main_direct" if md else "main chunk one level deep",
                "C-stack patch" if feats.get("cstack") else "stock C-stack accounting"), file=sys.stderr)
            if not feats.get("cstack"):
                print("[!] bin/luau lacks the C-stack patch: 15.1 payload keys come out wrong offline; "
                      "rebuild with python build_luau.py", file=sys.stderr)
    except Exception:
        pass
    try:
        patched = source if args.no_hooks else patch_entries(source, job.source_path)
    except SyntaxError as e:
        sys.exit("[!] the input is %s: the file is damaged (truncated, or mangled by a paste/upload); "
                 "nothing to run" % e)
    cache_path = harness.load_p2d_cache(job.input, args.studio)
    runner = harness.Runner(job)
    bridge = runner.bridge

    skip = []
    if os.environ.get("DEOB_SKIP_PROTOS"):
        # research (Round 40b): VM functions (capture numbers) that return at once when entered,
        # like the trap functions the reruns below find by themselves
        skip = [int(x) for x in os.environ["DEOB_SKIP_PROTOS"].split(",") if x.strip()]
    # spin watchdog from the first run: a script ending in a pure-VM endless
    # loop (tamper response, wait for remote code) then stops after a few
    # seconds instead of running into the timeout. DEOB_SPIN_LATE=1: only
    # after a timeout (the old way)
    spin = not os.environ.get("DEOB_SPIN_LATE")
    if state is not None:
        spin = bool(state.get("spin", spin))
    if spin:
        patched = patch_spin(patched)
    if devirt_on and not args.no_hooks:
        patched = patch_exec(patched)
    chunks = {}
    raw_chunks = {}     # key -> original source of a loadstring'd VM chunk (for devirt)
    body = None
    trapped = None      # (body, raw output) of the run that hit the last trap
    cfg = None
    lenient_create_retry = False
    fromstring_runs = []
    last_good = None    # (attempt, body, raw) of the last run that gave a trace
    lost_run_note = None
    auto_settings = []  # getgenv()/_G keys the script indexes as its user settings table
    if state is not None:
        skip = list(state.get("skip") or [])
        auto_settings = list(state.get("auto_settings") or [])
        lost_run_note = state.get("lost_run_note")
        cfg = dict(state["cfg"])
        cfg["skip_protos"] = skip
        harness.user_cfg(args, cfg)         # (this command's --cfg on top of the dump run's)
        if state.get("v151_cfg"):
            v151_cfg = state["v151_cfg"]
            job._v151 = True
        for key, src in state["_chunks"]:
            raw_chunks[key] = src
            chunks[key] = patch_chunk(src, job.outdir)
            if spin:
                chunks[key] = patch_spin(chunks[key])
        body = harness.LAST_RAW[0] = state["body"]
        print("[*] lifting the saved dump %s: no traced runs (%d VM chunk(s), %d trap function(s) disabled)"
              % (os.path.basename(resume), len(chunks), len(skip)), file=sys.stderr)
    for attempt in (range(1, args.max_runs + 1) if state is None else ()):
        # (same keys as harness.base_cfg, in the order the harness always had)
        cfg = {"time_budget": args.budget, "dump_strings": args.strings, "executor": args.executor,
               "skip_protos": skip}
        if args.input_text is not None:
            cfg["input_text"] = args.input_text
        if args.no_fold:
            cfg["fold"] = False
        if devirt_on:
            cfg["devirt"] = True
        cfg.update(v151_cfg)
        harness.user_cfg(args, cfg)
        if lenient_create_retry:
            # Recovery-only retry: invalid create sizes are replaced with empty
            # values by envlog. The initial strict run is always preserved first.
            cfg["lenient_create"] = True
        if auto_settings:
            cfg["auto_settings"] = "\x1f".join(auto_settings)
        if spin:
            cfg["spin"] = SPIN_CHECKS
            if os.environ.get("DEOB_NO_SPIN_TRAP"):
                cfg["spin_trap"] = False        # (Round 40b: see envlog's spin watchdog)
        partial_outputs = []
        print("[*] tracing %s (run %d)..." % (job.input, attempt), file=sys.stderr)
        body, err = runner.run(patched, cfg, chunks)
        if os.environ.get("DEOB_RAW_RUNS"):
            # research: keep every run's raw output (DEOB_RAW_RUNS=<dir>)
            with open(os.path.join(os.environ["DEOB_RAW_RUNS"], "run%d.txt" % attempt), "w",
                      encoding="utf-8", errors="replace") as fh:
                fh.write(harness.LAST_RAW[0] or "")
        if body is None and not spin and err.startswith("timed out") and not bridge:
            partial_outputs.append((attempt, "initial", harness.LAST_RAW[0]))
            # stuck in the script's own code (no environment access, so the
            # runtime never regains control): rerun with a spin watchdog
            print("[*] the script never finished; re-running with a spin watchdog", file=sys.stderr)
            spin = True
            patched = patch_spin(patched)
            chunks = {k: patch_spin(v) for k, v in chunks.items()}
            cfg["spin"] = SPIN_CHECKS
            if os.environ.get("DEOB_NO_SPIN_TRAP"):
                cfg["spin_trap"] = False        # (Round 40b: see envlog's spin watchdog)
            body, err = runner.run(patched, cfg, chunks)
        if body is None and last_good is not None and not cfg.get("buffer_fromstring_trace") \
                and not os.environ.get("DEOB_NO_LAST_GOOD"):
            # never lose output: this run was lost (stall / timeout even after
            # the shorter-budget retry), but an earlier run of this job gave a
            # trace (e.g. before a loadstring'd VM chunk was instrumented):
            # keep that one instead of stopping with nothing (9b539b)
            print("[!] run %d gave no trace (%s); keeping run %d instead (partial)"
                  % (attempt, err.split(";")[0].split(" (")[0], last_good[0]), file=sys.stderr)
            body, harness.LAST_RAW[0] = last_good[1], last_good[2]
            lost_run_note = "run %d was lost (%s); this is the trace of run %d" % (
                attempt, err.split(";")[0].split(" (")[0], last_good[0])
            break
        if body is None:
            harness.save_raw(args.raw)
            runner.finish()
            if cfg.get("buffer_fromstring_trace"):
                phase = "spin_retry" if partial_outputs else "initial"
                partial_outputs.append((attempt, phase, harness.LAST_RAW[0]))
                return save_timed_out_buffer_trace(job, partial_outputs, err)
            if os.environ.get("DEOB_NO_FAILURE_OUTPUT"):
                sys.exit("[!] " + err)
            return write_failure_output(job, err, attempt)
        last_good = (attempt, body, harness.LAST_RAW[0])
        if cfg.get("buffer_fromstring_trace"):
            captured, body = take_buffer_fromstring(body)
            if captured is not None:
                captured["run"] = attempt
                fromstring_runs.append(captured)
        body = harness.take_p2d(body, cache_path, bridge is not None)
        found, body = harness.take_chunks(body)
        added = 0
        for key, src in found:
            if key not in chunks and args.no_hooks:
                chunks[key] = src
            elif key not in chunks:
                raw_chunks[key] = src
                chunks[key] = patch_chunk(src, job.outdir)
                if not v151_cfg:
                    # Round 30c: the 15.1 VM can live in a loadstring'd chunk
                    # (loader layout); same runtime settings as a main-file VM
                    try:
                        import tempfile
                        tdir = tempfile.mkdtemp(prefix="deob_v151chunk_")
                        tpath = os.path.join(tdir, "chunk.luau")
                        with open(tpath, "w", encoding="latin-1", newline="") as f:
                            f.write(src)
                        try:
                            v151_cfg = v151_settings(tpath, " (in a loadstring'd chunk)")
                            if v151_cfg:
                                job._v151 = True
                        finally:
                            fsutil.remove(tpath)
                            os.rmdir(tdir)
                    except Exception as e:
                        print("[!] 15.1 layout check on the loadstring'd chunk failed: %s" % e, file=sys.stderr)
                if spin:
                    chunks[key] = patch_spin(chunks[key])
                added += 1
        if added:
            print("[*] script loadstring'd %d new VM chunk(s); instrumenting and re-running" % added, file=sys.stderr)
            continue
        trig = re.search(r"\x00TRIGGER (\d+)", body)
        if trapped is not None and trace.stmt_count(body) < trace.stmt_count(trapped[0]):
            # disabling that function made the script stop earlier: the trap
            # is the script's own check (e.g. LPH_CRASH() after a failed
            # license check), not an environment divergence. Keep that run.
            print("[*] disabling function #%d made the script stop earlier: it is the script's own "
                  "crash check; keeping run %d" % (skip[-1], attempt - 1), file=sys.stderr)
            body, harness.LAST_RAW[0] = trapped
            skip.pop()
            break
        miss = re.search(r"\x00GENVMISS ([^\n]*)\n?", body)
        body = re.sub(r"\x00GENVMISS [^\n]*\n?", "", body)
        if (not trig and miss and attempt < args.max_runs and miss.group(1) not in auto_settings
                and len(auto_settings) < 16):
            auto_settings.append(miss.group(1))
            print("[*] the script indexes a missing user settings table (%s); re-running with a stand-in"
                  % miss.group(1), file=sys.stderr)
            continue
        if not trig:
            if (not lenient_create_retry and attempt < args.max_runs
                    and "size out of range" in body.lower()
                    and "script error:" in body.lower()):
                print("[*] invalid table/buffer create size; retrying once with empty-allocation recovery",
                      file=sys.stderr)
                lenient_create_retry = True
                continue
            break
        trapped = (body, harness.LAST_RAW[0])
        pid = int(trig.group(1))
        if pid in skip:
            print("[!] anti-tamper trigger %d fired again; giving up on reruns" % pid, file=sys.stderr)
            break
        print("[*] anti-tamper trap reached through function #%d; disabling it and re-running" % pid,
              file=sys.stderr)
        skip.append(pid)

    loop_body = body                        # (what --dump-only keeps for the lift step)
    run_text = harness.trace_text(body)     # the run the constant rounds must repeat
    body = harness.p2d_miss(body, cache_path)
    body = harness.stock_luau(body)
    if not devirt_on:
        runner.finish()
    harness.save_raw(args.raw)
    body = re.sub(r"\x00TRIGGER \d+\n?", "", body)
    protos_json, body = trace.take_line(body, "PROTOS")
    if state is not None:
        protos_json = state["_protos"]
    force, body = trace.take_line(body, "FORCE")
    if force is not None and devirt_on:
        print("[*] constants decoded on request: " + force, file=sys.stderr)
    unscrambled, body = trace.take_line(body, "UNSCRAMBLED")
    if unscrambled is not None and devirt_on:
        print("[*] %s function(s) scrambled by the script's LPH_CRASH(): dumped as they were "
              "when first created" % unscrambled, file=sys.stderr)
    body, strings = trace.take_strings(body)

    notes = ["anti-tamper trap functions disabled: %s" % ", ".join("#%d" % p for p in skip)] if skip else []
    if lost_run_note:
        notes.append(lost_run_note)
    create_recovery = re.search(
        r"^-- \[create_recovery\] substituted (\d+) invalid create request\(s\) with empty values; "
        r"last ([\w.]+) size ([^\r\n]+) at call (\d+)$", body, re.MULTILINE)
    if create_recovery:
        notes.append("invalid create sizes were replaced with empty allocations; output may be partial")
    text = trace.header(job.input, notes, tag=header_tag(job) if tool_header(job) else None) + body

    def write_trace():
        rendered = None
        try:
            # PRECHECK can contribute bytecode decryption keys. Its observed
            # environment operations must not be stripped as cosmetic probes.
            rendered = _render_with_budget(text, args)
        except RecursionError:
            # a deeply nested trace (15.1 payloads: 1500+ statements of nested
            # handlers) overflows the default limit. DEOB_BIG_STACK_TRACE=1 tries
            # once more with a big stack; off by default: on cf96f658 that retry
            # ran for 10+ minutes (the formatter recurses exponentially somewhere,
            # open problem), the raw trace is written at once instead.
            if os.environ.get("DEOB_BIG_STACK_TRACE"):
                try:
                    import backend
                    rendered = backend.run_big_stack(lambda: trace.render(text, args, preamble=False))
                except Exception as exc:
                    print("[!] trace formatting failed again with a big stack (%s: %s); preserving the raw trace"
                          % (type(exc).__name__, exc), file=sys.stderr)
            else:
                print("[!] trace formatting failed (RecursionError); preserving the raw trace", file=sys.stderr)
        except Exception as exc:
            print("[!] trace formatting failed (%s: %s); preserving the raw trace" %
                  (type(exc).__name__, exc), file=sys.stderr)
        if rendered is None:
            rendered = text
        job.write(job.trace_path, rendered)

    # the trace is the result only without devirtualization or when lifting
    # fails: otherwise skip its readability pass (minutes on a 250k-statement trace)
    if not (devirt_on and not job.debug):
        write_trace()
    if strings is not None:
        job.write(job.path(".strings.txt"), strings)
    dpath = job.path(".devirt.luau")
    # Debug output directories are reused. A failed current lift must never
    # select a successful file left behind by a previous run.
    if os.path.isfile(dpath):
        fsutil.replace(dpath, job.path(".previous-devirt.luau"))
    job._v15_early_stmts = _early_stop(body, protos_json)
    if protos_json is not None:
        ppath = job.path(".protos.json")
        if protos_json.startswith("error:"):
            print("[!] proto capture failed: " + protos_json, file=sys.stderr)
        else:
            job.write(ppath, protos_json)
            job.register_artifact(ppath)
            if devirt_on:
                # the lifter needs the original source of every VM chunk
                chunk_paths = [job.write(job.path(".chunk_%s.luau" % key), src, encoding="latin-1")
                               for key, src in raw_chunks.items()]
                for chunk_path in chunk_paths:
                    job.register_artifact(chunk_path)
                dump_only = getattr(args, "dump_only", False)
                if state is None and (dump_only or os.environ.get("DEOB_DUMP_STATE")):
                    save_dump_state(job, ppath, loop_body, cfg, skip, auto_settings, spin, v151_cfg,
                                    raw_chunks, lost_run_note)
                if dump_only:
                    # Round 35: the dump is the result; `--from-dump <it>` lifts it later
                    runner.finish()
                    trace.status_line(body)
                    _print_run_status(body)
                    try:
                        d = json.loads(protos_json)
                        print("[+] dump: %d protos, %d tables, %d VM chunk(s), %.1f MB" % (
                            len(d.get("protos") or {}), len(d.get("tables") or {}), len(raw_chunks),
                            len(protos_json) / 1e6), file=sys.stderr)
                    except ValueError:
                        pass
                    return ppath
                lift(job, runner, patched, cfg, chunks, run_text, ppath, dpath, chunk_paths)
    runner.finish()
    trace.status_line(body)
    status = re.search(r"^-- run status: ([^\r\n]*)", body, re.MULTILINE)
    runtime_status = status.group(1) if status else "unknown"
    _print_run_status(body)
    report = dict(job._v15_lift_report)
    report.update({"runtime_status": runtime_status, "disabled_trap_functions": skip,
                   "generated_chunks": len(raw_chunks), "source_equivalence_verified": False})
    if create_recovery:
        report["lenient_create_recovery"] = {
            "enabled": True,
            "replacements": int(create_recovery.group(1)),
            "last_function": create_recovery.group(2),
            "last_size": create_recovery.group(3),
            "last_call": int(create_recovery.group(4)),
            "semantics_preserved": False,
        }
    if cfg.get("buffer_fromstring_trace"):
        effective_limits = {}
        if fromstring_runs:
            summary = fromstring_runs[-1].get("summary", {})
            effective_limits = {
                "calls": summary.get("max_calls"),
                "per_value_bytes": summary.get("max_value_bytes"),
                "total_bytes": summary.get("max_total_bytes"),
            }
        artifact = job.write(job.path(".buffer-fromstring.json"), json.dumps({
            "format": "deob-buffer-fromstring-trace-v1",
            "source": os.path.basename(job.input),
            "captures_are_runtime_observations": True,
            "protected_payload_executed": True,
            "runs": fromstring_runs,
        }, indent=2, ensure_ascii=False) + "\n")
        job.register_artifact(artifact)
        report["buffer_fromstring_trace"] = {
            "enabled": True,
            "runs_with_capture": len(fromstring_runs),
            "calls_observed": sum(r.get("summary", {}).get("calls", 0) for r in fromstring_runs),
            "capture_count": sum(len(r.get("captures", [])) for r in fromstring_runs),
            "artifact": os.path.basename(artifact),
            "limits_per_run": effective_limits,
        }
        print("[+] wrote " + artifact, file=sys.stderr)
    reasons = []
    if create_recovery:
        reasons.append("invalid create sizes replaced with empty allocations")
    if report.get("lift_error"):
        reasons.append(report["lift_error"])
    if runtime_status != "finished":
        reasons.append("runtime did not finish")
    for field, label in (("errors", "unlifted blocks"), ("fallbacks", "unstructured jumps"),
                         ("pending_constant_requests", "unresolved constants"),
                         ("opaque_runtime_functions", "uncaptured runtime functions")):
        if report.get(field):
            reasons.append("%s: %s" % (label, report[field]))
    if devirt_on and not report.get("functions"):
        reasons.append("no functions lifted")
    if skip:
        reasons.append("trap functions disabled")
    report["incomplete_reasons"] = reasons
    report["recovery_status"] = "partial" if reasons else "unverified"
    # Round 40 (user request): a 15.1 result carries no "-- PARTIAL RECOVERY" line; what is
    # left over is in NAME.v15-report.json (incomplete_reasons) and in what the tool prints
    if reasons and os.path.isfile(dpath) and not tool_header(job):
        with open(dpath, encoding="utf-8") as f:
            lifted_body = f.read()
        job.write(dpath, "-- PARTIAL RECOVERY: " + "; ".join(reasons) + "\n" + lifted_body)
        raw_path = job.path(".untidied-lift.luau")
        if os.path.isfile(raw_path):
            with open(raw_path, encoding="utf-8") as f:
                raw_body = f.read()
            job.write(raw_path, "-- PARTIAL RECOVERY: " + "; ".join(reasons) + "\n" + raw_body)
    report_path = job.write(job.path(".v15-report.json"), json.dumps(report, indent=2) + "\n")
    job.register_artifact(report_path)
    if report.get("opaque_runtime_functions"):
        print("[!] %d encrypted runtime function(s) remain uncaptured; output is partial" %
              report["opaque_runtime_functions"], file=sys.stderr)
    if (devirt_on and os.path.exists(dpath)
            and (report.get("functions") or 0) <= (report.get("errors") or 0)
            and not os.environ.get("DEOB_KEEP_EMPTY_LIFT")):
        # nothing usable was lifted (no functions, or all unlifted; e.g. a v14 VM the v15 map does not recognise):
        # an empty lift would hide the behaviour trace, so the trace is the result
        print("[!] devirtualization lifted no usable functions; writing the behaviour trace instead",
              file=sys.stderr)
        write_trace()
        return job.trace_path
    if devirt_on and os.path.exists(dpath):
        # a lift full of calls to nil misread the VM: the trace is the better result
        with open(dpath, encoding="utf-8", errors="replace") as f:
            lifted = f.read()
        nil_calls = lifted.count("(nil)(")
        if nil_calls < 50 or nil_calls * 100 < lifted.count("\n"):
            return select_valid_lift(job, dpath, write_trace)
        print("[!] the devirtualized output is broken (%d calls of nil); writing the behaviour trace "
              "instead" % nil_calls, file=sys.stderr)
        rejected = job.path(".rejected-lift.luau")
        fsutil.replace(dpath, rejected)
        job.register_artifact(rejected)
        write_trace()
        return job.trace_path
    if devirt_on:
        print("[!] devirtualization produced no output; writing the behaviour trace instead", file=sys.stderr)
        if not os.path.exists(job.trace_path):
            write_trace()
    return job.trace_path


def _same_capture(body, ppath):
    """Did the long-lived harness's own run (its output `body`) capture the same protos, in
    the same order, as the run that wrote the dump at ppath? (capture number -> maker and
    size of the proto's arrays)"""
    m = re.search(r"\x00PROTOS ([^\n]*)\n", body)
    if not m or m.group(1).startswith("error:"):
        return False

    def shape(d):
        out = {}
        tabs = d.get("tables") or {}
        for cap in (d.get("protos") or {}).values():
            seq = cap.get("__seq")
            if seq is None:
                continue
            sizes = []
            for nm in sorted(cap):
                v = cap[nm]
                if isinstance(v, dict) and "t" in v:
                    t = tabs.get(str(v["t"]))
                    sizes.append((nm, len(t["arr"]) if t else -1))
            out[seq] = (json.dumps(cap.get("__maker")), tuple(sizes))
        return out
    try:
        a = shape(json.loads(m.group(1)))
        with open(ppath, encoding="utf-8") as f:
            b = shape(json.load(f))
    except (ValueError, OSError, KeyError, TypeError):
        return False
    return bool(a) and a == b


def lift(job, runner, patched, cfg, chunks, run_text, ppath, dpath, chunk_paths):
    """devirtualize() with its constant rounds answered by one long-lived
    harness (started now, so the script runs while round 1 walks); a fresh
    run per round if it fails or behaves differently."""
    args = job.args
    bridge = runner.bridge
    server = [None]
    synced = [False]    # the long-lived harness made the current dump
    if not bridge and not os.environ.get("DEOB_NO_SERVE"):
        server[0] = harness.HarnessServer(runner.luau, patched, cfg, chunks)
        server.append(False)    # its first run not checked yet

    def live():
        hs = server[0]
        if hs is None or not synced[0] or os.environ.get("DEOB_NO_FETCH"):
            return None
        return lambda paths, bufs: hs.fetch(paths, bufs, args.timeout)

    def rerun(c):
        synced[0] = False
        if bridge:
            return runner.run(patched, c, chunks)
        hs = server[0]
        if hs is not None and not server[1]:
            server[1] = True
            first, err = hs.reply(args.timeout)
            if os.environ.get("DEOB_SERVE_DIFF") and first is not None:
                for nm, tx in (("run", run_text), ("served", harness.trace_text(first))):
                    with open(job.path(".serve_%s.txt" % nm), "w", encoding="utf-8") as f:
                        f.write(tx)
            same = first is not None and harness.same_trace(harness.trace_text(first), run_text)
            if first is not None and not same and getattr(job, "_v151", False)                     and not os.environ.get("DEOB_SERVE_STRICT") and _same_capture(first, ppath):
                # Round 34: a 15.1 hub's trace differs from run to run (timers, waits), which
                # dropped the long-lived harness in about every second run of samplesecond;
                # each round then re-ran the script, and a request run of thousands of
                # constants hit the no-progress watchdog ("retrying without 4176
                # guessed-operand requests"). What the rounds need is that both runs captured
                # the same protos in the same order (request paths are capture numbers).
                print("[*] the long-lived harness traced differently but captured the same protos: "
                      "kept (DEOB_SERVE_STRICT=1 = old)", file=sys.stderr)
                same = True
            if first is None or not same:
                print("[!] the long-lived harness %s; running the script once per round instead"
                      % ("failed: " + err[-300:] if first is None else "traced differently"),
                      file=sys.stderr)
                hs.close()
                hs = server[0] = None
        if hs is not None:
            res = hs.request(c, args.timeout)
            if res[0] is not None:
                synced[0] = True
                return res
            print("[!] the long-lived harness failed: %s; running the script once per round "
                  "instead" % res[1][-300:], file=sys.stderr)
            hs.close()
            server[0] = None
        return runner.run(patched, c, chunks)
    try:
        devirtualize(job, ppath, dpath, cfg, rerun, chunk_paths, live)
    except Exception as e:
        # never lose the run over a lifter bug: the trace is still a result
        job._v15_lift_report["lift_error"] = "%s: %s" % (type(e).__name__, e)
        print("[!] devirtualization failed: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        if not isinstance(e, (TimeoutError, MemoryError)):
            import traceback    # (Round 33: a lifter bug is useless to report without its place)
            print("[!]   " + " | ".join(l.strip() for l in traceback.format_exc().splitlines()[-9:-1]), file=sys.stderr)
        if os.environ.get("DEVIRT_TRACEBACK"):
            import traceback
            traceback.print_exc()
        if os.environ.get("DEVIRT_TRACEBACK") or getattr(job, "debug", False):
            import traceback
            traceback.print_exc()
        if os.environ.get("DEVIRT_TB"):
            import traceback
            traceback.print_exc()
    finally:
        if server[0] is not None:
            server[0].close()


def run_from_dump(job, dump_path):
    """deob.py --from-dump: lift a proto dump made by a real Roblox run of the
    dumper build (tools/make_dumper.py) instead of tracing offline. No live
    harness: lazy constants come from the dump (requests, oracle); what is
    still missing is written to <dump>.requests.json for the next dumper
    build (--make-dumper --prev-dump <dump>)."""
    args = job.args
    dpath = job.path(".devirt.luau")
    job._v15_lift_report = {}
    with open(dump_path, encoding="utf-8") as f:
        d = json.load(f)
    meta = d.get("dumper") or {}
    if d.get("error"):
        err = bytes.fromhex(d["error"]["s"]).decode("utf-8", "replace")
        print("[!] the dumper reported an error in Roblox: " + err[:500], file=sys.stderr)
        return write_failure_output(job, "dumper error in Roblox: " + err, 1)
    print("[*] dump from %s: %s protos, %s tables, oracle %s values" % (
        meta.get("build", "?"), len(d.get("protos", {})), len(d.get("tables", {})), meta.get("oracle_values", 0)),
        file=sys.stderr)
    chunk_paths = []
    for key, hx in (d.get("chunks") or {}).items():
        src = bytes.fromhex(hx).decode("latin-1")
        if harness.chunk_key(src) != key:
            # (dumper builds before Round 14c stored "instrumented" instead of the source)
            known = [p for p in (dump_path[:-len(".protos.json")] + ".chunk_%s.luau" % key,
                                 os.path.join(os.path.dirname(job.input), os.path.splitext(os.path.basename(job.input))[0] + ".chunk_%s.luau" % key))
                     if os.path.isfile(p)]
            if not known:
                print("[!] the dump lacks the source of chunk %s; put it next to the input as %s"
                      % (key, os.path.basename(job.input).rsplit(".", 1)[0] + ".chunk_%s.luau" % key), file=sys.stderr)
                continue
            with open(known[0], "rb") as f:
                hx = f.read().hex()
        chunk_paths.append(job.write(job.path(".chunk_%s.luau" % key), bytes.fromhex(hx).decode("latin-1"),
                                     encoding="latin-1"))
    if not (d.get("chunks") or {}):
        # Round 33: a dump of the offline harness has no chunk sources inside; its chunks are
        # the <dump name>.chunk_<key>.luau files next to it (the run's artifacts)
        import glob
        for cp_ in sorted(glob.glob(glob.escape(dump_path[:-len(".protos.json")]) + ".chunk_*.luau")):
            with open(cp_, encoding="latin-1", newline="") as f:
                chunk_paths.append(job.write(job.path(os.path.basename(cp_)[len(os.path.basename(dump_path)) - len(".protos.json"):]),
                                             f.read(), encoding="latin-1"))
    def rerun(c):
        return None, "from-dump: no live run"
    args.devirt_rounds = 1
    try:
        devirtualize(job, dump_path, dpath, {}, rerun, chunk_paths, None)
    except Exception as e:  # never lose output
        job._v15_lift_report["lift_error"] = "%s: %s" % (type(e).__name__, e)
        print("[!] devirtualization failed: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        if not isinstance(e, (TimeoutError, MemoryError)):
            import traceback    # (Round 33: a lifter bug is useless to report without its place)
            print("[!]   " + " | ".join(l.strip() for l in traceback.format_exc().splitlines()[-9:-1]), file=sys.stderr)
        if os.environ.get("DEVIRT_TRACEBACK"):
            import traceback
            traceback.print_exc()
    from obfuscators.luraph_v15 import devirt
    dmp = devirt.LAST_DUMP[0] if devirt.LAST_DUMP else None
    reqs = set()
    for x in (getattr(dmp, "prog_requests", None) or ()):
        reqs.add(x)
    # requests of the last lift (devirt keeps them on the Program)
    last = getattr(devirt, "LAST_REQUESTS", None)
    if last:
        reqs |= set(last)
    prev = meta.get("force_req") or ""
    if isinstance(prev, dict):
        prev = bytes.fromhex(prev.get("s", "")).decode("latin-1")
    allreq = sorted(set(filter(None, prev.split(";"))) | reqs)
    rq_path = re.sub(r"\.protos\.json$|\.json$", "", dump_path) + ".requests.json"
    with open(rq_path, "w", encoding="utf-8") as f:
        json.dump({"force_req": ";".join(allreq), "force_buf": getattr(job, "_v15_last_bufs", "") or "",
                   "new": len(reqs)}, f)
    rep = dict(job._v15_lift_report, from_dump=os.path.basename(dump_path), dumper=meta,
               missing_constants=len(reqs))
    job.write(job.path(".v15-report.json"), json.dumps(rep, indent=2) + "\n")
    if reqs:
        print("[!] %d constants were not in the dump; for a more complete result run a new dump build:\n"
              "    python deob.py %s --make-dumper --prev-dump %s" % (len(reqs), job.input, dump_path),
              file=sys.stderr)
    def write_trace():
        job.write(job.trace_path, "-- no lift could be made from the dump (see the .v15-report.json)\n")
    if not os.path.exists(dpath):
        write_trace()
        return job.trace_path
    return select_valid_lift(job, dpath, write_trace)
