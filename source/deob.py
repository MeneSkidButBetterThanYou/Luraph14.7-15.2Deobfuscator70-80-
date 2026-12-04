"""
deobf: dynamic deobfuscator for Roblox Luau scripts.

Usage:
    python deob.py <input>                one input -> one output file:
                                          <input folder>/output/<input name>
    python deob.py <input> --no-devirt    faster: only the behaviour trace
    python deob.py <input> --debug        every intermediate file in output/
    python deob.py <input> --detect       only print which obfuscator it is

The input's obfuscator is detected (obfuscators/: one plugin per
obfuscator; --obfuscator NAME forces one) and its plugin runs the pipeline.
Unrecognized inputs get the generic behaviour trace: the script runs in the
real Luau VM against a fake Roblox/executor environment (envlog.luau) and
everything it does is rendered back as Luau. Nothing touches the network or
Roblox (--studio optionally runs the harness inside Roblox Studio).

Exit status: 0 with a result file, 1 on failure, 2 on bad usage.
"""
import argparse
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import obfuscators  # noqa: E402
from obfuscators.base import Job  # noqa: E402

# Lifting is pure Python (luasym's symbolic interpreter): PyPy runs it ~2x
# faster once its JIT has warmed up, which costs a few seconds. Worth it only
# for big scripts; the obfuscated file's size is a good proxy (Luraph's VM
# alone is ~230 KB).
PYPY_MIN_SIZE = 350_000


def find_pypy():
    import glob
    import shutil
    # a PyPy shipped next to the exe (the build workflow puts one in pypy\)
    for base in (os.environ.get("DEOBF_APP_DIR"), os.path.dirname(HERE), HERE):
        if base:
            for exe in ("pypy3.exe", "pypy.exe", "pypy3", "bin/pypy3"):
                cand = os.path.join(base, "pypy", exe)
                if os.path.isfile(cand):
                    return cand
    p = shutil.which("pypy3")
    if p:
        return p
    # winget installs it here; PATH may not be refreshed yet
    pat = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages",
                       "PyPy.PyPy.3*", "*", "pypy3.exe")
    found = sorted(glob.glob(pat))
    return found[-1] if found else None


def maybe_reexec_pypy(args):
    """Run this whole command under PyPy instead (see PYPY_MIN_SIZE)."""
    import platform
    if platform.python_implementation() == "PyPy" or args.no_pypy or args.no_devirt or args.detect \
            or args.dump_only:      # (no lift in a dump-only run: nothing PyPy would speed up)
        return
    if not args.pypy and os.path.getsize(args.input) < PYPY_MIN_SIZE:
        return
    pypy = find_pypy()
    if not pypy:
        if args.pypy:
            print("[!] --pypy: PyPy not found (winget install PyPy.PyPy.3.11); using this Python",
                  file=sys.stderr)
        return
    print("[*] big script: running under PyPy (%s; --no-pypy to turn off)" % pypy, file=sys.stderr)
    sys.stderr.flush()
    env = dict(os.environ)
    # Round 36: PyPy's default lets the heap grow to 1.82x the live data before a major
    # collection; 1.3 took samplesecond's peak from about 2.3 GB to 1.5 GB at no measurable
    # cost in time. (Read by PyPy at start; set it yourself to choose another factor.)
    env.setdefault("PYPY_GC_MAJOR_COLLECT", "1.3")
    sys.exit(subprocess.call([pypy, os.path.abspath(__file__)] + sys.argv[1:], env=env))


def parser():
    ap = argparse.ArgumentParser(description="Deobfuscate a protected Roblox Luau script.")
    ap.add_argument("input")
    ap.add_argument("-o", "--output", help="result file (default: <input folder>/output/<input name>)")
    ap.add_argument("--obfuscator", metavar="NAME",
                    help="skip detection and use this plugin (%s)" % ", ".join(p.name for p in obfuscators.PLUGINS))
    ap.add_argument("--detect", action="store_true",
                    help="only print the detected obfuscator (NAME<tab>confidence<tab>label) and exit")
    ap.add_argument("--timeout", type=int, default=90, help="hard timeout per run in seconds")
    ap.add_argument("--max-mem", type=int, metavar="MB", default=None,
                    help="hard memory cap for this run and everything it starts (PyPy, luau.exe); "
                         "default: DEOB_MAX_MEM_MB, else 60%% of the installed RAM; 0 = no cap. "
                         "A lift that grows past it dies with a MemoryError instead of the PC")
    ap.add_argument("--stall-timeout", type=int, default=20,
                    help="stop a run with no stdout progress after this many seconds")
    ap.add_argument("--budget", type=int, default=30, help="soft time budget for the traced script")
    ap.add_argument("--executor", default="Wave", help="name returned by identifyexecutor()")
    ap.add_argument("--keep-harness", action="store_true", help="keep the generated harness file")
    ap.add_argument("--input-text", help="text that TextBoxes contain when event handlers are traced "
                                         "(exercises e.g. key-check branches)")
    ap.add_argument("--cfg", action="append", default=[], metavar="KEY=VALUE",
                    help="extra runtime option for envlog.luau, e.g. --cfg prelude=...")
    ap.add_argument("--strings", action="store_true", help="also dump every string the script builds")
    ap.add_argument("--no-tidy", action="store_true",
                    help="write the raw trace (skip the readability pass in tidy.py)")
    ap.add_argument("--no-fold", action="store_true",
                    help="do not fold repeated helper calls and unrolled loops back into functions/loops")
    ap.add_argument("--keep-preamble", action="store_true",
                    help="keep the obfuscator's own environment/anti-tamper probes at the top of the trace")
    ap.add_argument("--raw", help="also save the complete raw runtime output of the last run here")
    ap.add_argument("--studio", action="store_true",
                    help="optional: run inside Roblox Studio so engine objects (Path2D, UDim2, ...) are real; "
                         "serves the harness on 127.0.0.1 and waits for the loader written next to the output")
    ap.add_argument("--port", type=int, default=34889, help="local port for --studio")
    ap.add_argument("--studio-wait", type=int, default=600, help="seconds to wait for Studio per run")
    ap.add_argument("--no-devirt", action="store_true",
                    help="fast: skip lifting VM bytecode; the output is the behaviour trace only")
    ap.add_argument("--devirt", action="store_true", help=argparse.SUPPRESS)   # the default now
    ap.add_argument("--debug", action="store_true",
                    help="write every intermediate file to the output folder (trace *.deobf.luau, "
                         "*.devirt.luau, ...) instead of one result file")
    ap.add_argument("--pypy", action="store_true",
                    help="run under PyPy even for a small script (default: only above %d bytes)" % PYPY_MIN_SIZE)
    ap.add_argument("--no-pypy", action="store_true", help="never switch to PyPy")
    ap.add_argument("--make-dumper", action="store_true",
                    help="Luraph v15: write <input>.dumper.lua, a build of the script that dumps its VM protos "
                         "when run in real Roblox (executor or Studio); see tools/make_dumper.py")
    ap.add_argument("--prev-dump", help="with --make-dumper: an earlier dump (its chunks and missing constants)")
    ap.add_argument("--from-dump", metavar="PROTOS_JSON",
                    help="Luraph v15: lift a saved dump instead of tracing first: a dump of --dump-only (lifted "
                         "like a normal run, with a live harness for the constants) or one from a real Roblox "
                         "run of the dumper build (no offline run at all)")
    ap.add_argument("--dump-only", action="store_true",
                    help="Luraph v15: run the script offline and stop when the dump is written "
                         "(<name>.protos.json + <name>.dump-state.json in the output folder); "
                         "lift it later with --from-dump")
    for p in obfuscators.PLUGINS:
        p.add_arguments(ap)
    return ap


_JOB_HANDLE = []    # keeps the Windows job object alive for the process lifetime


def physical_ram_mb():
    """Installed RAM in MB (0 when unknown)."""
    try:
        if os.name == "nt":
            import ctypes
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return int(st.ullTotalPhys >> 20)
        else:
            return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") >> 20)
    except Exception:
        pass
    return 0


def apply_memory_cap(mb):
    """Round 21: a hard cap on the memory of this process tree. Windows: a job
    object with JOB_OBJECT_LIMIT_JOB_MEMORY that this process joins (children,
    the PyPy re-exec and luau.exe included, inherit it); an allocation past
    the cap fails (MemoryError / Luau "not enough memory") instead of the
    machine swapping itself to death. POSIX: RLIMIT_AS. -> True when set."""
    if not mb or mb <= 0:
        return False
    try:
        if os.name == "nt":
            import ctypes
            # Round 35: plain ctypes types, not ctypes.wintypes: the exe's bundled Python has
            # no wintypes module, so every run through the exe went uncapped ("job object refused")
            DWORD, HANDLE = ctypes.c_ulong, ctypes.c_void_p
            k32 = ctypes.windll.kernel32

            class IO_COUNTERS(ctypes.Structure):
                _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount",
                            "OtherOperationCount", "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

            class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                            ("LimitFlags", DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", DWORD),
                            ("SchedulingClass", DWORD)]

            class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
            JOB_OBJECT_LIMIT_JOB_MEMORY = 0x200
            JobObjectExtendedLimitInformation = 9
            k32.CreateJobObjectW.restype = HANDLE
            k32.GetCurrentProcess.restype = HANDLE      # the pseudo handle is -1: never truncate it
            k32.SetInformationJobObject.argtypes = [HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD]
            k32.AssignProcessToJobObject.argtypes = [HANDLE, HANDLE]
            h = k32.CreateJobObjectW(None, None)
            if not h:
                return False
            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_JOB_MEMORY
            info.JobMemoryLimit = int(mb) << 20
            if not k32.SetInformationJobObject(HANDLE(h), JobObjectExtendedLimitInformation,
                                               ctypes.byref(info), ctypes.sizeof(info)):
                return False
            if not k32.AssignProcessToJobObject(HANDLE(h), k32.GetCurrentProcess()):
                return False
            _JOB_HANDLE.append(h)
            return True
        import resource
        lim = int(mb) << 20
        resource.setrlimit(resource.RLIMIT_AS, (lim, lim))
        return True
    except Exception:
        return False


def memory_cap_mb(args):
    """The cap to apply: --max-mem, else DEOB_MAX_MEM_MB, else 60% of the RAM."""
    if args.max_mem is not None:
        return args.max_mem
    env = os.environ.get("DEOB_MAX_MEM_MB")
    if env:
        try:
            return int(env)
        except ValueError:
            pass
    ram = physical_ram_mb()
    return int(ram * 0.6) if ram else 0


def _find_sidecar_dump(input_path):
    """Fast path: a proto dump sitting next to the input (from an injection / dumper run)
    lets the lift skip the slow offline self-decrypt harness. Returns the dump path or None."""
    base = os.path.splitext(os.path.abspath(input_path))[0]
    for cand in (base + ".protos.json", os.path.abspath(input_path) + ".protos.json"):
        if os.path.isfile(cand):
            return cand
    return None


def main():
    ap = parser()
    args = ap.parse_args()
    if not 1 <= args.stall_timeout <= 3600:
        ap.error("--stall-timeout must be between 1 and 3600 seconds")
    cap = memory_cap_mb(args)
    if cap and not os.environ.get("DEOB_MEM_CAPPED"):
        if apply_memory_cap(cap):
            os.environ["DEOB_MEM_CAPPED"] = str(cap)   # the PyPy re-exec is inside the same job already
            print("[*] memory cap: %d MB for this run (--max-mem 0 turns it off)" % cap, file=sys.stderr)
        else:
            print("[!] could not set the %d MB memory cap (job object refused); running uncapped" % cap, file=sys.stderr)
    if args.make_dumper:
        sys.path.insert(0, os.path.join(HERE, "tools"))
        import json
        import harness
        import make_dumper
        cfg = {}
        for kv in args.cfg:
            k, _, v = kv.partition("=")
            cfg[k] = harness.parse_cfg_value(v)
        info = make_dumper.make(args.input, args.output, cfg, args.prev_dump)
        print("[+] dumper build: %s (%d bytes, %d constant requests answered in Roblox)"
              % (info["path"], info["bytes"], info["force_req"]), file=sys.stderr)
        print("[*] run it in Roblox; it writes %s (executor) or prints DEOBDUMP lines (Studio: "
              "python tools/join_dump.py output.txt)" % info["out_name"], file=sys.stderr)
        return
    with open(args.input, "rb") as f:
        source = f.read().decode("latin-1")
    if args.obfuscator:
        try:
            plugin, conf = obfuscators.by_name(args.obfuscator), None
        except KeyError as e:
            sys.exit("[!] %s" % e.args[0])
    else:
        plugin, conf = obfuscators.detect(source)
    if args.detect:
        print("%s\t%s\t%s" % (plugin.name, "forced" if conf is None else "%.2f" % conf, plugin.label))
        return
    maybe_reexec_pypy(args)
    print("[*] obfuscator: %s%s" % (plugin.label, "" if conf is None else " (detected, %.2f)" % conf),
          file=sys.stderr)

    outdir = os.path.join(os.path.dirname(os.path.abspath(args.input)), "output")
    tracename = re.sub(r"(\.luau?|\.txt)?$", ".deobf.luau", os.path.basename(args.input), count=1)
    workdir = None
    if args.debug:
        # every file: <input folder>/output/<name>.deobf.luau, .devirt.luau, ...
        trace_path = args.output or os.path.join(outdir, tracename)
        final = None
    else:
        # one input -> one output file (<input folder>/output/<input file name>);
        # intermediate files live in a temporary folder
        import tempfile
        workdir = tempfile.mkdtemp(prefix="deobf_")
        trace_path = os.path.join(workdir, tracename)
        final = args.output or os.path.join(outdir, os.path.basename(args.input))
    os.makedirs(os.path.dirname(os.path.abspath(final or trace_path)), exist_ok=True)
    try:
        job = Job(args.input, source, args, trace_path, args.debug, plugin.label)
        if args.dump_only and (plugin.name != "luraph_v15" or args.no_devirt or args.from_dump):
            sys.exit("[!] --dump-only is for Luraph v15 scripts (detected: %s) and goes without "
                     "--no-devirt / --from-dump" % plugin.label)
        dump = os.path.abspath(args.from_dump) if args.from_dump else None
        if (dump is None and plugin.name == "luraph_v15" and not args.no_devirt
                and not args.dump_only and not os.environ.get("DEOB_NO_AUTO_DUMP")):
            # Fast path: a dump already sits next to the input (from an injection / dumper run),
            # so lift from it directly instead of the slow offline self-decrypt harness. This is
            # the speed route; DEOB_NO_AUTO_DUMP=1 forces the offline harness.
            cand = _find_sidecar_dump(args.input)
            if cand:
                dump = cand
                print("[*] fast path: lifting from the dump next to the input (%s); "
                      "DEOB_NO_AUTO_DUMP=1 forces the offline harness" % os.path.basename(cand),
                      file=sys.stderr)
        if dump:
            from obfuscators.luraph_v15 import driver as v15driver
            if os.path.isfile(v15driver.dump_state_path(dump)) and not os.environ.get("DEOB_FROM_DUMP_STATIC"):
                # Round 35: a dump of --dump-only: the normal lift, minus the traced runs
                job._resume_dump = dump
                result = plugin.deobfuscate(job)
            else:
                result = v15driver.run_from_dump(job, dump)
        else:
            result = plugin.deobfuscate(job)
        if args.dump_only:
            # the dump files are the result (artifacts); there is no script to copy
            import shutil
            target = os.path.dirname(os.path.abspath(final or trace_path))
            done = []
            for artifact_path, artifact_name in job.artifacts:
                if not os.path.isfile(artifact_path):
                    continue
                dst = os.path.join(target, artifact_name)
                if os.path.abspath(artifact_path) != os.path.abspath(dst):
                    shutil.copyfile(artifact_path, dst)
                done.append(dst)
                print("[+] dump file: " + dst, file=sys.stderr)
            if not any(p.endswith(".protos.json") for p in done):
                sys.exit("[!] no dump: the run captured no VM functions (see the messages above)")
            return
        if final:
            if not result or not os.path.exists(result):
                sys.exit("[!] no result")
            import shutil
            shutil.copyfile(result, final)
            print("[+] result: " + final, file=sys.stderr)
            for artifact_path, artifact_name in job.artifacts:
                if not os.path.isfile(artifact_path):
                    continue
                artifact_target = os.path.join(os.path.dirname(os.path.abspath(final)), artifact_name)
                if os.path.abspath(artifact_path) != os.path.abspath(artifact_target):
                    shutil.copyfile(artifact_path, artifact_target)
                print("[+] artifact: " + artifact_target, file=sys.stderr)
    finally:
        if workdir:
            import shutil
            shutil.rmtree(workdir, ignore_errors=True)


def peak_memory_mb():
    """Peak working set of this process in MB (Windows), else 0."""
    try:
        if os.name == "nt":
            import ctypes
            DWORD, HANDLE = ctypes.c_ulong, ctypes.c_void_p    # (see apply_memory_cap)

            class PMC(ctypes.Structure):
                _fields_ = [("cb", DWORD), ("PageFaultCount", DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = HANDLE
            ctypes.windll.psapi.GetProcessMemoryInfo.argtypes = [HANDLE, ctypes.c_void_p, DWORD]
            psapi = ctypes.windll.psapi
            if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                return int(pmc.PeakWorkingSetSize >> 20)
    except Exception:
        pass
    return 0


class _Stamped:
    """DEOB_TIMESTAMPS=1: every stderr line starts with the seconds since the
    start (Round 22: where a 34-minute run spent its time was unknowable)."""

    def __init__(self, raw):
        import time
        self.raw, self.t0, self.bol = raw, time.monotonic(), True

    def write(self, s):
        import time
        out = []
        for part in s.splitlines(True):
            if self.bol and part.strip():
                out.append("[%7.1fs] " % (time.monotonic() - self.t0))
            out.append(part)
            self.bol = part.endswith(chr(10))
        self.raw.write("".join(out))

    def __getattr__(self, name):
        return getattr(self.raw, name)


if __name__ == "__main__":
    if os.environ.get("DEOB_TIMESTAMPS"):
        sys.stderr = _Stamped(sys.stderr)
    try:
        main()
    finally:
        # Round 22: how much RAM the run needed (the --max-mem cap is a job limit)
        pk = peak_memory_mb()
        if pk:
            print("[*] peak memory of this process: %d MB" % pk, file=sys.stderr)
