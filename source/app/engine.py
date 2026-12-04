"""Adaptive deobfuscation engine.

Runs deob.py, reads what went wrong (log + output), and retries with the fix
that worked for that failure in earlier sessions, keeping the best result:

  symptom (how it is detected)                     -> retry with
  ------------------------------------------------------------------------------
  path explosion ("too many paths in one instr.")  -> DEVIRT_FUSE_MAX 256 / 64, opcode-fetch fallback
  devirt time budget exceeded / devirt timeout     -> --devirt-budget x2 (max 3600), fuse cap
  unlifted blocks                                  -> bigger walk limit + budget, fusion fallbacks
  state-machine (`local state =`) functions,       -> longer structuring (STRUCTURE_SECONDS,
    unstructured jumps                                SPLIT_LIMIT, ROUNDS), old join/split rules
  compile error / validation failed / broken lift  -> new loop passes off, structure passes off,
                                                      --no-fold, --no-tidy, block merging off
  devirt crash (Python exception)                  -> same as compile error + CFF deflatten off
  harness / runtime failure, stall, timeout        -> longer --timeout/--stall-timeout/--budget,
                                                      long-lived harness off
  nothing lifted at all                            -> behaviour trace (--no-devirt) as last resort

Every attempt runs in its own folder; the best one (compiles > 0 unlifted >
more functions > fewer state machines > fewer exitTo/table.pack > shorter)
is copied to the output folder together with a JSON report of all attempts.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "frozen", False):     # PyInstaller build: the tool tree is bundled as data in deobf/
    TOOL = os.environ.get("DEOBF_TOOL") or os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)), "deobf")
else:
    TOOL = os.path.dirname(HERE)      # the deobf folder (deob.py, bin/, obfuscators/)
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def python_cmd(script):
    """Command that runs a tool script: python deob.py, or Deobfuscator.exe --worker deob.py when frozen."""
    path = os.path.join(TOOL, script)
    forced = os.environ.get("DEOBF_PYTHON")
    if forced:
        # Round 35b: the Luraph151-*.exe tools name their interpreter themselves (a JSON list:
        # ["...\\pypy3.exe"] or ["...\\Luraph151-Dump.exe", "--worker"])
        return json.loads(forced) + [path]
    if getattr(sys, "frozen", False):
        # console twin next to the GUI exe (keeps stdout/stderr pipes working)
        cli = os.path.join(os.path.dirname(sys.executable), "deobf-cli.exe" if os.name == "nt" else "deobf-cli")
        return [cli if os.path.isfile(cli) else sys.executable, "--worker", path]
    return [sys.executable, path]


def luau_exe():
    return os.path.join(TOOL, "bin", "luau.exe" if os.name == "nt" else "luau")


# --------------------------------------------------------------------------- analysis

def compile_check(path, timeout=180):
    """'COMPILE OK' or 'COMPILE ERROR: ...' using the real Luau compiler (loadstring, no run)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            src = fh.read()
    except OSError as e:
        return "COMPILE ERROR: %s" % e
    eq = "=" * 8
    while ("]" + eq + "]") in src:
        eq += "="
    prog = ("local f, e = loadstring([%s[%s]%s])\n"
            "print(f and 'COMPILE OK' or ('COMPILE ERROR: ' .. tostring(e)))\n") % (eq, src, eq)
    with tempfile.TemporaryDirectory(prefix="deob-compile-") as d:
        tmp = os.path.join(d, "check.luau")
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(prog)
        try:
            out = subprocess.run([luau_exe(), tmp], capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as e:
            return "COMPILE ERROR: checker failed (%s)" % e
    text = (out.stdout + out.stderr).decode("utf-8", "replace").strip()
    return text.splitlines()[-1] if text else "COMPILE ERROR: no output"


def _last(pattern, text, default=None, cast=int):
    m = re.findall(pattern, text)
    if not m:
        return default
    v = m[-1]
    return tuple(cast(x) for x in v) if isinstance(v, tuple) else cast(v)


LIFTER_LIMIT_RE = re.compile(r"(len of boxproxy|could not lift closure: upvalue index boxproxy"
                             r"|symbolic next pc/mode|symbolic generic for|(?:^|devirt: )unm \(at"
                             r"|storing a non-empty VM table into a register"
                             r"|numeric for with symbolic bounds)")


def analyse(log, attempt_dir, base, rc, timed_out, cancelled):
    """Metrics + symptom list for one finished attempt."""
    r = {"rc": rc, "timed_out": timed_out, "cancelled": cancelled}
    fu = _last(r"(\d+) functions, (\d+) unlifted blocks", log)
    r["functions"], r["unlifted"] = fu if fu else (0, None)
    r["unstructured"] = _last(r"(\d+) unstructured jumps", log, 0)
    r["obfuscator"] = _last(r"\[\*\] obfuscator: ([^\n(]+)", log, "", str).strip()
    devirt = os.path.join(attempt_dir, base + ".devirt.luau")
    trace = os.path.join(attempt_dir, base)
    rep = os.path.join(attempt_dir, base + ".v15-report.json")
    r["devirt"] = devirt if os.path.isfile(devirt) and os.path.getsize(devirt) > 0 else None
    r["trace"] = trace if os.path.isfile(trace) and os.path.getsize(trace) > 0 else None
    r["report"] = None
    if os.path.isfile(rep):
        try:
            with open(rep, encoding="utf-8") as fh:
                r["report"] = json.load(fh)
        except ValueError:
            pass
    main = r["devirt"] or r["trace"]
    r["compile"] = compile_check(main) if main else "no output"
    r["compile_ok"] = r["compile"] == "COMPILE OK"
    text = ""
    if main:
        with open(main, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    r["lines"] = text.count("\n")
    r["state_machines"] = len(re.findall(r"^\s*local state = \d+\s*$", text, re.M))
    r["exit_selectors"] = len(re.findall(r"\bexitTo\b", text))
    r["pack_loops"] = len(re.findall(r"table\.pack\(f_\d+\(\)\)", text))
    r["gotos"] = len(re.findall(r"^\s*goto\s", text, re.M))
    opaque = (r["report"] or {}).get("opaque_runtime_functions", 0) or 0
    r["opaque"] = opaque if isinstance(opaque, int) else 0

    s = set()
    # lift errors are reported in the output (error("devirt: ...")) and the report, not only the log
    diags = list((r["report"] or {}).get("lift_diagnostics") or [])
    diags += re.findall(r'error\("devirt: ([^"\n]{0,160})', text)
    r["diagnostics"] = sorted(set(d[:200] for d in diags))[:30]
    low = (log + "\n" + "\n".join(r["diagnostics"])).lower()
    if any(k in low for k in ("too many paths", "micro-op chain does not end",
                              "carried between instructions", "re-decoding itself")):
        s.add("paths")
    if "not decoded yet" in low or (r["report"] or {}).get("pending_constant_requests"):
        s.add("constants")
    if "exceeded its time budget" in low or "devirt" in low and "timeout" in low:
        s.add("devirt_timeout")
    if r["unlifted"]:
        # gaps the lifter cannot express in any configuration (a generic for
        # over a runtime table inside a native closure, ...): retrying with a
        # bigger walk limit / other fusion settings only repeats the same lift
        lifted_diags = [d for d in r["diagnostics"] if d.strip()]
        if lifted_diags and all(LIFTER_LIMIT_RE.search(d) for d in lifted_diags) \
                and not os.environ.get("DEOB_RETRY_LIFTER_LIMITS"):
            s.add("lifter_limit")
        else:
            s.add("unlifted")
    if r["state_machines"] or r["unstructured"] or r["gotos"]:
        s.add("structure")
    if main and not r["compile_ok"]:
        s.add("compile")
    if "failed output validation" in low or "devirtualized output is broken" in low:
        s.add("compile")
    if "devirtualization failed:" in low or "traceback (most recent call last)" in low:
        s.add("crash")
    if "harness" in low and "failed" in low or "proto capture failed" in low \
            or "constant request run failed" in low:
        s.add("runtime")
    if timed_out:
        s.add("devirt_timeout" if "devirt round" in low else "runtime")
    if not r["devirt"] and r["obfuscator"].lower().startswith("luraph"):
        s.add("no_lift")
    if not main:
        s.add("no_output")
    if "uncaptured runtime functions" in json.dumps(r["report"] or {}):
        s.add("uncaptured")
    if "file is damaged" in low:
        s.add("damaged")        # nothing to retry
    r["symptoms"] = sorted(s)
    r["perfect"] = bool(r["devirt"] and r["compile_ok"] and r["unlifted"] == 0 and
                        not (s & {"structure", "paths", "crash", "compile", "constants"}))
    return r


def score(r):
    if not r or r.get("cancelled"):
        return (-1,)
    return (1 if r["devirt"] else 0,
            1 if r["compile_ok"] else 0,
            -(r["unlifted"] if r["unlifted"] is not None else 10 ** 6),
            r["functions"],
            -r["state_machines"] - r["unstructured"] - r["gotos"],
            -r["exit_selectors"] - r["pack_loops"],
            -r["opaque"],
            -r["lines"])


# --------------------------------------------------------------------------- strategies

# each fix: (name, env overrides, extra args); later fixes are tried only if earlier ones did not help
FIXES = {
    "paths": [
        ("cap micro-op fusion at 256", {"DEVIRT_FUSE_MAX": "256"}, {}),
        ("cap micro-op fusion at 64", {"DEVIRT_FUSE_MAX": "64"}, {}),
        ("flip opcode-fetch detection", {"DEVIRT_NO_ASSIGN_OPCODE": "toggle"}, {}),
    ],
    "devirt_timeout": [
        ("double devirt budget", {}, {"devirt_budget": "x2"}),
        ("double budget + fusion cap 256", {"DEVIRT_FUSE_MAX": "256"}, {"devirt_budget": "x2"}),
        ("max devirt budget", {}, {"devirt_budget": 3600}),
    ],
    "unlifted": [
        ("bigger walk limit + budget", {"DEVIRT_WALK_LIMIT": "12000000"}, {"devirt_budget": "x2"}),
        ("flip opcode-fetch detection", {"DEVIRT_NO_ASSIGN_OPCODE": "toggle"}, {}),
        ("cap micro-op fusion at 256", {"DEVIRT_FUSE_MAX": "256"}, {}),
        ("full constant rounds", {"DEVIRT_FULL_ROUNDS": "1"}, {}),
    ],
    "structure": [
        ("longer structuring", {"DEVIRT_STRUCTURE_SECONDS": "90", "DEVIRT_SPLIT_LIMIT": "12000",
                                "DEVIRT_STRUCTURE_ROUNDS": "200"}, {}),
        ("old exit-join rule", {"DEVIRT_NO_EXIT_JOIN": "1"}, {}),
        ("old split rule", {"DEVIRT_NO_SPLIT_REFRESH": "1"}, {}),
        ("no CFF clone budget limit", {"DEVIRT_CFF_BUDGET": "2", "DEVIRT_CFF_DEPTH": "8"}, {}),
    ],
    "compile": [
        ("new loop passes off", {"DEVIRT_NO_MERGE_PREP": "1", "DEVIRT_NO_UNPEEL": "1",
                                 "DEVIRT_NO_HEADER_COPIES": "1"}, {}),
        ("new structure passes off", {"DEVIRT_NO_EXIT_JOIN": "1", "DEVIRT_NO_SPLIT_REFRESH": "1"}, {}),
        ("no folding", {}, {"no_fold": True}),
        ("no readability pass", {}, {"no_tidy": True}),
        ("block merging off", {"DEVIRT_NO_MERGE": "1"}, {}),
    ],
    "crash": [
        ("new loop passes off", {"DEVIRT_NO_MERGE_PREP": "1", "DEVIRT_NO_UNPEEL": "1",
                                 "DEVIRT_NO_HEADER_COPIES": "1"}, {}),
        ("new structure passes off", {"DEVIRT_NO_EXIT_JOIN": "1", "DEVIRT_NO_SPLIT_REFRESH": "1"}, {}),
        ("deflatten off", {"DEVIRT_NO_DEFLATTEN": "1"}, {}),
        ("flip opcode-fetch detection", {"DEVIRT_NO_ASSIGN_OPCODE": "toggle"}, {}),
        ("no folding / tidy", {}, {"no_fold": True, "no_tidy": True}),
    ],
    "runtime": [
        ("longer runtime limits", {}, {"timeout": 300, "stall_timeout": 90, "budget": 120}),
        ("one run per round (no long-lived harness)", {"DEOB_NO_SERVE": "1"}, {}),
        ("no executor hooks", {}, {"no_hooks": True}),
    ],
    "no_lift": [
        ("longer runtime limits", {}, {"timeout": 300, "stall_timeout": 90, "budget": 120}),
        ("double devirt budget", {}, {"devirt_budget": "x2"}),
        ("one run per round (no long-lived harness)", {"DEOB_NO_SERVE": "1"}, {}),
    ],
    "constants": [
        ("full constant rounds", {"DEVIRT_FULL_ROUNDS": "1"}, {}),
        ("double devirt budget", {}, {"devirt_budget": "x2"}),
    ],
    "uncaptured": [
        ("longer runtime limits", {}, {"timeout": 300, "stall_timeout": 90, "budget": 120}),
    ],
}
# which symptom to work on first
PRIORITY = ["no_output", "no_lift", "crash", "paths", "devirt_timeout", "constants", "compile", "unlifted",
            "runtime", "structure", "uncaptured"]


class Config:
    def __init__(self, env=None, args=None, label="default"):
        self.env = dict(env or {})
        self.args = dict(args or {})
        self.label = label

    def key(self):
        return json.dumps([sorted(self.env.items()), sorted((k, str(v)) for k, v in self.args.items())])

    def plus(self, name, env, args):
        a = dict(self.args)
        for k, v in args.items():
            if v == "x2":
                v = min(3600, int(a.get(k, 900)) * 2)
            a[k] = v
        e = dict(self.env)
        for k, v in env.items():
            e[k] = ("" if e.get(k) else "1") if v == "toggle" else v
        lab = name if self.label == "default" else self.label + " + " + name
        return Config(e, a, lab)


def build_argv(input_path, out_file, cfg, opts):
    a = dict(opts.get("base_args", {}))
    a.update(cfg.args)
    argv = python_cmd("deob.py") + [input_path, "-o", out_file, "--debug",
                                    "--devirt-budget", str(a.get("devirt_budget", 900))]
    for flag in ("timeout", "stall_timeout", "budget", "devirt_rounds", "max_runs"):
        if a.get(flag):
            argv += ["--" + flag.replace("_", "-"), str(a[flag])]
    for flag in ("no_fold", "no_tidy", "no_devirt", "strings", "no_hooks", "no_pypy"):
        if a.get(flag):
            argv.append("--" + flag.replace("_", "-"))
    if a.get("obfuscator"):
        argv += ["--obfuscator", a["obfuscator"]]
    if a.get("executor"):
        argv += ["--executor", a["executor"]]
    if a.get("input_text"):
        argv += ["--input-text", a["input_text"]]
    return argv


def _kill_tree(proc):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                           creationflags=NO_WINDOW)
        else:
            os.killpg(proc.pid, 9)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_attempt(input_path, attempt_dir, cfg, opts, log, cancel):
    os.makedirs(attempt_dir, exist_ok=True)
    base = os.path.basename(input_path)
    if not base.lower().endswith((".lua", ".luau")):
        base += ".lua"
    out_file = os.path.join(attempt_dir, base)
    argv = build_argv(input_path, out_file, cfg, opts)
    # stale DEVIRT_*/DEOB_* switches from the user's shell would make every attempt fail the same way
    env = {k: v for k, v in os.environ.items()
           if opts.get("inherit_env") or not k.startswith(("DEVIRT_", "DEOB_"))}
    env.update(cfg.env)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    limit = opts.get("attempt_timeout") or (int(cfg.args.get("devirt_budget", 900)) * 2 + 900)
    log("$ %s" % " ".join(("%s=%s" % kv) for kv in sorted(cfg.env.items())) + " deob.py " +
        " ".join(argv[len(python_cmd("deob.py")):]))
    kw = {"start_new_session": True} if os.name != "nt" else {"creationflags": NO_WINDOW}
    t0 = time.time()
    proc = subprocess.Popen(argv, cwd=TOOL, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, **kw)
    lines = []

    def pump():
        for raw in iter(proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            lines.append(line)
            log(line)
    th = threading.Thread(target=pump, daemon=True)
    th.start()
    timed_out = cancelled = False
    while proc.poll() is None:
        if cancel.is_set():
            cancelled = True
            _kill_tree(proc)
            break
        if time.time() - t0 > limit:
            timed_out = True
            log("[!] attempt exceeded %ds; stopped" % limit)
            _kill_tree(proc)
            break
        time.sleep(0.3)
    proc.wait()
    th.join(5)
    r = analyse("\n".join(lines), attempt_dir, base, proc.returncode, timed_out, cancelled)
    r["seconds"] = round(time.time() - t0, 1)
    r["label"] = cfg.label
    r["env"] = cfg.env
    r["args"] = cfg.args
    return r


def summary(r):
    if r.get("cancelled"):
        return "cancelled"
    parts = ["%s fn" % r["functions"], "%s unlifted" % r["unlifted"],
             "compile ok" if r["compile_ok"] else r["compile"][:80]]
    if r["state_machines"]:
        parts.append("%d state machines" % r["state_machines"])
    if r["symptoms"]:
        parts.append("issues: " + ",".join(r["symptoms"]))
    return "; ".join(parts) + " (%ss)" % r["seconds"]


def _ram_gb():
    """Total physical memory in GB (a big lift can take a few GB per attempt);
    unknown -> 16."""
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return m.ullTotalPhys / 2 ** 30
        else:
            with open("/proc/meminfo") as f:
                for ln in f:
                    if ln.startswith("MemTotal:"):
                        return int(ln.split()[1]) / 2 ** 20
    except Exception:
        pass
    return 16


def deobfuscate(input_path, out_dir, opts=None, log=print, cancel=None, progress=None):
    """Adaptive run. Returns dict(result=path, report=path, best=metrics, attempts=[...])."""
    opts = dict(opts or {})
    cancel = cancel or threading.Event()
    progress = progress or (lambda **k: None)
    max_attempts = int(opts.get("max_attempts", 6))
    deadline = time.time() + float(opts.get("time_limit", 3 * 3600))
    adaptive = opts.get("adaptive", True)
    stem = re.sub(r"\.(luau?|txt)$", "", os.path.basename(input_path), flags=re.I)
    work = opts.get("work_dir") or os.path.join(out_dir, ".work", stem + "-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(work, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)

    tried, attempts = set(), []
    root = Config(env=opts.get("base_env"),
                  args={"devirt_budget": int(opts.get("base_args", {}).get("devirt_budget") or 900)})
    best, best_cfg = None, root
    queue = [root]
    if opts.get("base_args", {}).get("no_devirt"):
        adaptive = False
    fix_pos = {}
    stale, patience = 0, int(opts.get("patience", 2))
    # retries side by side on machines with the cores (and memory) for it:
    # opts["parallel_retries"] or DEOBF_PARALLEL; default 2 with >= 4 cores and 8 GB
    par = opts.get("parallel_retries") or os.environ.get("DEOBF_PARALLEL") or \
        (2 if (os.cpu_count() or 1) >= 4 and _ram_gb() >= 8 else 1)
    par = max(1, int(par))

    def next_fixes(r, k):
        out = []
        syms = [s for s in PRIORITY if s in (best or r)["symptoms"]]
        syms += [s for s in PRIORITY if s in r["symptoms"] and s not in syms]
        keys = {c.key() for c in queue}
        for s in syms:
            fixes = FIXES.get(s, [])
            while len(out) < k and fix_pos.get(s, 0) < len(fixes):
                name, env, args = fixes[fix_pos.get(s, 0)]
                fix_pos[s] = fix_pos.get(s, 0) + 1
                c = best_cfg.plus(name, env, args)
                if c.key() not in tried and c.key() not in keys:
                    out.append(c)
                    keys.add(c.key())
            if len(out) >= k:
                break
        return out, syms

    stop = False
    while queue and len(attempts) < max_attempts and not cancel.is_set() and not stop:
        if time.time() > deadline:
            log("[!] time limit reached; keeping the best result")
            break
        batch = []
        width = par if attempts else 1
        while queue and len(batch) < width and len(attempts) + len(batch) < max_attempts:
            cfg = queue.pop(0)
            if cfg.key() in tried:
                continue
            tried.add(cfg.key())
            batch.append((len(attempts) + len(batch) + 1, cfg))
        if not batch:
            break
        for n, cfg in batch:
            log("")
            log("=== attempt %d/%d: %s ===" % (n, max_attempts, cfg.label))
            progress(attempt=n, max_attempts=max_attempts, label=cfg.label, phase="running")
        if len(batch) == 1:
            n, cfg = batch[0]
            results = [run_attempt(input_path, os.path.join(work, "attempt%d" % n), cfg, opts, log, cancel)]
        else:
            results = [None] * len(batch)

            def go(i, n, cfg):
                results[i] = run_attempt(input_path, os.path.join(work, "attempt%d" % n), cfg, opts,
                                         lambda line, n=n: log("[%d] %s" % (n, line)), cancel)
            ths = [threading.Thread(target=go, args=(i, n, cfg), daemon=True) for i, (n, cfg) in enumerate(batch)]
            for th in ths:
                th.start()
            for th in ths:
                th.join()
        last = None
        for (n, cfg), r in zip(batch, results):
            r["n"] = n
            attempts.append(r)
            last = r
            log("=== attempt %d result: %s ===" % (n, summary(r)))
            if score(r) > score(best):
                best, best_cfg = r, cfg
                stale = 0
            elif n > 1:
                stale += 1
            progress(attempt=n, max_attempts=max_attempts, label=cfg.label, phase="done", result=summary(r),
                     best=summary(best) if best else "")
            if best and best["perfect"]:
                log("[+] clean result: no retry needed" if n == 1 else "[+] clean result after %d attempts" % n)
                stop = True
                break
            if "damaged" in r["symptoms"] or not adaptive or r.get("cancelled"):
                stop = True
                break
        if stop:
            break
        if best and best.get("compile_ok") and best.get("devirt") and stale >= patience * len(batch):
            # retries stopped helping: keep the best result instead of
            # spending the remaining attempts on the same gaps
            log("[*] %d retries without improvement; keeping the best result" % stale)
            break
        # next: fixes for the most important symptom of the best result so far
        nxt, syms = next_fixes(last, par)
        if nxt:
            log("[*] adapting: %s -> retry with %s" % (",".join(syms[:3]) or "-",
                                                      " | ".join(c.label for c in nxt)))
            queue.extend(nxt)

    # last resort: behaviour trace only
    if (not best or not (best["devirt"] or best["trace"])) and not cancel.is_set() \
            and len(attempts) < max_attempts + 1 and adaptive:
        cfg = Config(args={"no_devirt": True}, label="behaviour trace only (--no-devirt)")
        n = len(attempts) + 1
        log("=== attempt %d: %s ===" % (n, cfg.label))
        r = run_attempt(input_path, os.path.join(work, "attempt%d" % n), cfg, opts, log, cancel)
        r["n"] = n
        attempts.append(r)
        log("=== attempt %d result: %s ===" % (n, summary(r)))
        if score(r) > score(best):
            best, best_cfg = r, cfg

    result = None
    if best and (best["devirt"] or best["trace"]):
        result = os.path.join(out_dir, stem + ".deobf.luau")
        shutil.copyfile(best["devirt"] or best["trace"], result)
        if best["devirt"] and best["trace"]:
            shutil.copyfile(best["trace"], os.path.join(out_dir, stem + ".trace.luau"))
        log("[+] result: %s (attempt %d: %s)" % (result, best["n"], best["label"]))
    else:
        log("[!] no usable output")
    rep = os.path.join(out_dir, stem + ".deobf-report.json")
    slim = [{k: v for k, v in a.items() if k not in ("report",)} for a in attempts]
    with open(rep, "w", encoding="utf-8") as f:
        json.dump({"input": input_path, "result": result, "best_attempt": best and best["n"],
                   "best": best and {k: v for k, v in best.items()}, "attempts": slim}, f, indent=2)
    if not opts.get("keep_work"):
        shutil.rmtree(work, ignore_errors=True)
    return {"result": result, "report": rep, "best": best, "attempts": attempts}


# --------------------------------------------------------------------------- separate steps (Round 35)

STEPS = {
    "dump": "Step 1: run the script offline and save what the lifter needs (<name>.protos.json + "
            "<name>.dump-state.json). No lift.",
    "trace": "Behaviour trace only: what the script does when it runs offline (<name>.trace.luau). No lift.",
    "lift": "Step 2: lift the script to <name>.deobf.luau. Uses the dump of `dump` when the output folder "
            "has one (or --dump FILE); without a dump it traces and lifts in one run.",
    "dumper": "Write <name>.dumper.lua: a build of the script that saves the same dump when it is run "
              "inside real Roblox (for scripts the offline run cannot finish). Lift its dump with "
              "`lift --dump <name>.protos.json`.",
}


def step_stem(input_path):
    """The name deob.py gives a file's sidecars (<stem>.protos.json, ...)."""
    return re.sub(r"(\.luau?|\.txt)?$", "", os.path.basename(input_path), count=1)


def step_paths(input_path, out_dir):
    stem = os.path.join(out_dir, step_stem(input_path))
    return {"dump": stem + ".protos.json", "state": stem + ".dump-state.json", "info": stem + ".dump-info.txt",
            "trace": stem + ".trace.luau", "lift": stem + ".deobf.luau", "report": stem + ".v15-report.json",
            "dumper": stem + ".dumper.lua"}


def free_mb():
    """Physical memory available right now, in MB (None when unknown)."""
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return int(m.ullAvailPhys >> 20)
        else:
            with open("/proc/meminfo") as f:
                for ln in f:
                    if ln.startswith("MemAvailable:"):
                        return int(ln.split()[1]) >> 10
    except Exception:  # noqa: BLE001
        pass
    return None


# Round 36: a step is stopped when the PC's free memory stays under this many MB (a lift of a
# big script takes 2-3 GB; on a PC that is in use the alternative is the whole machine
# freezing). DEOBF_MIN_FREE_MB / opts["min_free_mb"]; 0 = never stop for memory.
MIN_FREE_MB = int(os.environ.get("DEOBF_MIN_FREE_MB") or 400)


def _run_logged(argv, env, log, cancel, limit, min_free=None):
    """Run a tool command, passing its output on line by line.
    -> (rc, lines, cancelled, timed_out); timed_out is "memory" when the step was stopped
    because the PC ran out of free memory."""
    kw = {"start_new_session": True} if os.name != "nt" else {"creationflags": NO_WINDOW}
    t0 = time.time()
    proc = subprocess.Popen(argv, cwd=TOOL, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, **kw)
    lines = []

    def pump():
        for raw in iter(proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            lines.append(line)
            log(line)
    th = threading.Thread(target=pump, daemon=True)
    th.start()
    timed_out = cancelled = False
    min_free = MIN_FREE_MB if min_free is None else min_free
    low, next_check, warned = 0, t0 + 5, False
    while proc.poll() is None:
        if cancel.is_set():
            cancelled = True
            _kill_tree(proc)
            break
        if limit and time.time() - t0 > limit:
            timed_out = True
            log("[!] step exceeded %ds; stopped" % limit)
            _kill_tree(proc)
            break
        if min_free and time.time() >= next_check:
            next_check = time.time() + 3
            free = free_mb()
            if free is not None and free < min_free * 2 and not warned:
                warned = True
                log("[!] the PC is low on memory (%d MB free): the step is stopped if it falls under %d MB"
                    % (free, min_free))
            # three checks in a row (about 9 s): a short dip is not a reason to lose the work
            low = low + 1 if free is not None and free < min_free else 0
            if low >= 3:
                timed_out = "memory"
                log("[!] stopped: the PC has only %d MB of memory free (limit %d MB). Close other programs "
                    "and run it again; DEOBF_MIN_FREE_MB=0 turns this stop off." % (free, min_free))
                _kill_tree(proc)
                break
        time.sleep(0.3)
    proc.wait()
    th.join(5)
    return proc.returncode, lines, cancelled, timed_out


def _lift_metrics(log_text, result):
    """What a finished lift looks like: counts from the log and the result file."""
    fu = _last(r"(\d+) functions, (\d+) unlifted blocks", log_text)
    if "writing the behaviour trace instead" in log_text or "no lift could be made" in log_text:
        fu = None       # (the lift was rejected: the result file is the trace)
    m = {"functions": fu[0] if fu else 0, "unlifted": fu[1] if fu else None,
         "obfuscator": _last(r"\[\*\] obfuscator: ([^\n(]+)", log_text, "", str).strip(),
         "n": 1, "symptoms": []}
    with open(result, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    m["lines"] = text.count("\n")
    m["holes"] = len(re.findall(r'error\("devirt: ', text))
    m["undecoded"] = text.count("constant not decoded")
    # Round 38: dispatch loops, counted by their shape (`while true do` + `if stateN == K then`).
    # The Round 37 count (every local named `state`) was wrong: 209 of its 241 on samplesecond
    # were ordinary variables of the script (`local state = arg.State`); the real figure was 17.
    m["state_machines"] = len(re.findall(r"^\s*while true do\s*\n\s*if state\d* (?:<|==) \d+ then", text, re.M))
    m["state_tests"] = len(re.findall(r"^\s*(?:else)?if state\d* == \d+ then", text, re.M))
    m["flags"] = len(re.findall(r"^\s*local (?:done|path)\d*\b", text, re.M))
    m["exit_selectors"] = len(re.findall(r"\bexitTo\b", text))
    m["compile"] = compile_check(result)
    m["compile_ok"] = m["compile"] == "COMPILE OK"
    return m


def run_step(kind, input_path, out_dir, opts=None, log=print, cancel=None):
    """One stage on its own (see STEPS). opts: max_mem (MB), cfg ([KEY=VALUE]), env ({DEVIRT_*/DEOB_*}),
    obfuscator, executor, input_text, time_limit (s); lift: dump (file), no_dump, devirt_budget (3600),
    devirt_rounds (4); dumper: prev_dump.
    -> dict(ok, kind, result, report, files, summary, metrics, seconds, cancelled)"""
    opts = dict(opts or {})
    cancel = cancel or threading.Event()
    input_path = os.path.abspath(input_path)
    out_dir = os.path.abspath(out_dir)      # (deob.py runs with the tool folder as its cwd)
    os.makedirs(out_dir, exist_ok=True)
    p = step_paths(input_path, out_dir)
    argv = python_cmd("deob.py") + [input_path]
    label = kind
    if kind == "dump":
        argv += ["--dump-only", "-o", p["dump"]]
        # a dump left by an earlier run must not pass for this run's
        for old in (p["dump"], p["state"], p["info"]):
            if os.path.isfile(old):
                os.remove(old)
    elif kind == "trace":
        argv += ["--no-devirt", "-o", p["trace"]]
    elif kind == "dumper":
        argv += ["--make-dumper", "-o", p["dumper"]]
        if opts.get("prev_dump"):
            argv += ["--prev-dump", os.path.abspath(opts["prev_dump"])]
    elif kind == "lift":
        dump = opts.get("dump")
        if not dump and not opts.get("no_dump") and os.path.isfile(p["dump"]) and os.path.isfile(p["state"]):
            dump = p["dump"]
        argv += ["-o", p["lift"], "--devirt-budget", str(int(opts.get("devirt_budget") or 3600)),
                 "--devirt-rounds", str(int(opts.get("devirt_rounds") or 4))]
        if dump:
            dump = os.path.abspath(dump)
            if not os.path.isfile(dump):
                log("[!] no such dump: " + dump)
                return {"ok": False, "kind": kind, "result": None, "report": None, "files": [], "metrics": None,
                        "summary": "dump not found", "seconds": 0, "cancelled": False}
            argv += ["--from-dump", dump]
            label = "lift from " + os.path.basename(dump)
        else:
            label = "trace + lift (no saved dump)"
        if os.path.isfile(p["lift"]):
            os.remove(p["lift"])
    else:
        raise ValueError("unknown step %r" % kind)
    if opts.get("max_mem") is not None:
        argv += ["--max-mem", str(int(opts["max_mem"]))]
    # Round 61: deob.py's own --timeout defaults to 90s, which killed the harness runs of big
    # scripts (14.8 1.6 MB: the constant-collection run alone takes ~90s, so it never finished
    # and the lift fell back to a trace). The stall-timeout (no stdout progress) is the real
    # hang guard; give the hard timeout room, scaled by the input size.
    if kind in ("dump", "trace", "lift"):
        try:
            big = os.path.getsize(input_path) > 500_000
        except OSError:
            big = False
        hard = int(opts.get("timeout") or (1800 if big else 300))
        stall = int(opts.get("stall_timeout") or 240)
        argv += ["--timeout", str(hard), "--stall-timeout", str(stall)]
    for kv in opts.get("cfg") or []:
        argv += ["--cfg", kv]
    for flag in ("obfuscator", "executor", "input_text"):
        if opts.get(flag) and kind != "dumper":
            argv += ["--" + flag.replace("_", "-"), opts[flag]]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DEVIRT_", "DEOB_"))}
    env.update(opts.get("env") or {})
    env.setdefault("PYPY_GC_MAJOR_COLLECT", "1.3")      # (see deob.maybe_reexec_pypy: lower peak memory)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    log("=== %s: %s ===" % (label, os.path.basename(input_path)))
    log("$ deob.py " + " ".join(argv[len(python_cmd("deob.py")):]))
    t0 = time.time()
    rc, lines, cancelled, timed_out = _run_logged(argv, env, log, cancel, opts.get("time_limit") or 3 * 3600,
                                                  opts.get("min_free_mb"))
    text = "\n".join(lines)
    res = {"ok": False, "kind": kind, "result": None, "report": None, "files": [], "metrics": None,
           "summary": "cancelled" if cancelled else "failed (exit %s)" % rc, "cancelled": cancelled, "label": label}
    if kind == "dump" and os.path.isfile(p["dump"]) and not cancelled:
        try:
            with open(p["dump"], encoding="utf-8") as fh:
                d = json.load(fh)
            what = "%d VM functions, %d tables" % (len(d.get("protos") or {}), len(d.get("tables") or {}))
        except (OSError, ValueError) as ex:
            what = "unreadable dump (%s)" % ex
        chunks = sorted(f for f in os.listdir(out_dir)
                        if f.startswith(step_stem(input_path) + ".chunk_") and f.endswith(".luau"))
        files = [p["dump"]] + ([p["state"]] if os.path.isfile(p["state"]) else []) + \
            [os.path.join(out_dir, c) for c in chunks]
        res["summary"] = "dump: %s, %.1f MB" % (what, os.path.getsize(p["dump"]) / 1e6)
        with open(p["info"], "w", encoding="utf-8") as fh:
            fh.write("Dump of %s\n%s\n\nFiles (keep them together):\n%s\n\nNext step:\n"
                     "  deobf-cli.exe lift \"%s\" -o \"%s\"\n(or the app's mode \"Lift from dump\")\n\n"
                     "The dump is the script's virtual-machine code as it was in memory when the offline run\n"
                     "ended. It is not readable code yet: the lift step turns it into Luau.\n"
                     % (input_path, res["summary"], "\n".join("  " + f for f in files), input_path, out_dir))
        res.update(ok=os.path.isfile(p["state"]), result=p["info"], files=files + [p["info"]])
    elif kind == "trace" and os.path.isfile(p["trace"]) and not cancelled:
        with open(p["trace"], encoding="utf-8", errors="replace") as fh:
            n = fh.read().count("\n")
        res.update(ok=True, result=p["trace"], files=[p["trace"]], summary="behaviour trace: %d lines" % n)
    elif kind == "dumper" and os.path.isfile(p["dumper"]) and rc == 0:
        res.update(ok=True, result=p["dumper"], files=[p["dumper"]],
                   summary="dumper build: %.1f MB (run it inside Roblox)" % (os.path.getsize(p["dumper"]) / 1e6))
    elif kind == "lift" and os.path.isfile(p["lift"]):
        m = _lift_metrics(text, p["lift"])
        m["label"] = label
        if m["functions"]:
            res["summary"] = "%d functions, %s unlifted blocks, %d holes, %d undecoded constants, %d lines, %s" % (
                m["functions"], m["unlifted"], m["holes"], m["undecoded"], m["lines"],
                "compiles" if m["compile_ok"] else m["compile"][:80])
        else:
            res["summary"] = "no lift: the result is the behaviour trace (%d lines)" % m["lines"]
        res.update(ok=bool(m["functions"]), result=p["lift"], metrics=m,
                   report=p["report"] if os.path.isfile(p["report"]) else None,
                   files=[f for f in (p["lift"], p["report"]) if os.path.isfile(f)])
    if timed_out == "memory":
        res["summary"] = "stopped: the PC ran out of free memory"
        res["ok"] = False
        res["low_memory"] = True
    elif timed_out:
        res["summary"] += " (stopped at the time limit)"
    res["seconds"] = round(time.time() - t0, 1)
    log("=== %s: %s (%ss) ===" % (kind, res["summary"], res["seconds"]))
    for f in res["files"]:
        log("[+] " + f)
    return res


def step_main(argv):
    import argparse
    kind = argv[0]
    ap = argparse.ArgumentParser(prog="deobf-cli %s" % kind, description=STEPS[kind])
    ap.add_argument("inputs", nargs="+", help="obfuscated script(s)")
    ap.add_argument("-o", "--out", help="output folder (default: <input folder>/deobfuscated)")
    ap.add_argument("--max-mem", type=int, metavar="MB", help="hard memory cap for the step (default: 60%% of the RAM)")
    ap.add_argument("--cfg", action="append", default=[], metavar="KEY=VALUE", help="runtime option (deob.py --cfg)")
    ap.add_argument("--env", action="append", default=[], metavar="KEY=VALUE", help="DEVIRT_*/DEOB_* switch")
    ap.add_argument("--obfuscator")
    if kind == "lift":
        ap.add_argument("--dump", metavar="PROTOS_JSON",
                        help="the dump to lift (default: <output folder>/<name>.protos.json when it is there)")
        ap.add_argument("--no-dump", action="store_true", help="ignore a saved dump: trace and lift in one run")
        ap.add_argument("--budget", type=int, default=3600, help="seconds per lifting stage (default 3600)")
        ap.add_argument("--rounds", type=int, default=4, help="lift + constant rounds (default 4)")
    if kind == "dumper":
        ap.add_argument("--prev-dump", help="an earlier dump of the dumper build (its chunks and missing constants)")
    a = ap.parse_args(argv[1:])
    bad = 0
    for inp in a.inputs:
        if not os.path.isfile(inp):
            print("[!] no such file: " + inp, flush=True)
            bad += 1
            continue
        out = a.out or os.path.join(os.path.dirname(os.path.abspath(inp)), "deobfuscated")
        opts = {"max_mem": a.max_mem, "cfg": a.cfg, "env": dict(e.split("=", 1) for e in a.env),
                "obfuscator": a.obfuscator}
        if kind == "lift":
            opts.update(dump=a.dump, no_dump=a.no_dump, devirt_budget=a.budget, devirt_rounds=a.rounds)
        if kind == "dumper":
            opts["prev_dump"] = a.prev_dump
        res = run_step(kind, inp, out, opts, log=lambda s: print(s, flush=True))
        bad += not res["ok"]
    return 1 if bad else 0


def main(argv=None):
    import argparse
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] in STEPS:
        return step_main(argv)
    ap = argparse.ArgumentParser(
        description="Adaptive Luau deobfuscator (retries with known fixes)",
        epilog="One stage at a time: deobf-cli dump FILE | trace FILE | lift FILE | dumper FILE "
               "(add -h after the step name for its options).")
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("-o", "--out", help="output folder (default: <input folder>/deobfuscated)")
    ap.add_argument("--max-attempts", type=int, default=6)
    ap.add_argument("--time-limit", type=float, default=3 * 3600, help="seconds per file")
    ap.add_argument("--devirt-budget", type=int, default=900)
    ap.add_argument("--single", action="store_true", help="one run, no adaptive retries")
    ap.add_argument("--keep-work", action="store_true", help="keep every attempt's files")
    ap.add_argument("--obfuscator")
    ap.add_argument("--no-devirt", action="store_true")
    ap.add_argument("--env", action="append", default=[], metavar="KEY=VALUE",
                    help="start with this DEVIRT_*/DEOB_* switch (the adaptive retries may change it)")
    a = ap.parse_args(argv)
    bad = 0
    for p in a.inputs:
        out = os.path.abspath(a.out or os.path.join(os.path.dirname(os.path.abspath(p)), "deobfuscated"))
        res = deobfuscate(os.path.abspath(p), out, {
            "max_attempts": a.max_attempts, "time_limit": a.time_limit, "adaptive": not a.single,
            "keep_work": a.keep_work, "base_env": dict(e.split("=", 1) for e in a.env),
            "base_args": {"devirt_budget": a.devirt_budget, "obfuscator": a.obfuscator, "no_devirt": a.no_devirt}},
            log=lambda s: print(s, flush=True))
        bad += not res["result"]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
