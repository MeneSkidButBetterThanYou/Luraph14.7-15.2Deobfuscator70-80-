"""Luraph v15 plugin: devirtualizer + behaviour trace (notes: LURAPH.md)."""
import json
import os
import re
import sys

import fsutil
from obfuscators.base import Obfuscator

HEADER = re.compile(r"This file was protected using Luraph Obfuscator v(\d+)(?:\.(\d+))?")
HEADER_LINE = re.compile(r"\s*--[ \t]*This file was protected using Luraph Obfuscator v[\d.]+[ \t]*"
                         r"\[https?://lura\.ph/?\]")


def headerless_v14(source):
    """Round 43: a Luraph 14.x file without its header comment: "VM object" (`return({...})`
    with the method table's marks) or "loadstring stage" (the base85 unpacker that loadstrings
    the VM chunk); None for anything else."""
    head = source.lstrip()[:6000]
    if re.match(r"return\s*\(\s*\{", head):
        marks = 0
        marks += bool(re.search(r"=function\((\w+),\1[,)]", head))          # repeated parameter names
        marks += bool(re.search(r"[,{]\w+=(bit32|buffer|string|table|coroutine)\b", head))
        marks += bool(re.search(r"\b0[bBxX][0-9a-fA-F]*_[0-9a-fA-F_]*", head))  # 0B1001100_0__
        marks += bool(re.search(r'"[^"\n]*\\(z|u\{|x[0-9a-fA-F]{2})[^"\n]*"', head))  # "\x72ead\u{75}3\z2"
        if marks >= 3:
            return "VM object"
    if re.match(r"return\s*\(\s*function\s*\(\s*\)\s*local [\w,]+=", head) and "loadstring" in head[:400] \
            and "string.pack" in head[:400] and re.search(r"\[=*\[", head) and "52200625" in head:
        return "loadstring stage"
    return None


class LuraphV15(Obfuscator):
    name = "luraph_v15"
    label = "Luraph v15"
    doc = "LURAPH.md"

    def detect(self, source):
        self.label = "Luraph v15"
        from obfuscators.luraph_v14 import find_header
        m = find_header(source, HEADER)
        if m:
            major = m.group(1)
            if major != "15":
                self.label = "Luraph v%s (v15 lifter, unverified)" % major
            if major == "14" and re.search(r"v14\.8\b", m.group(0)) and not os.environ.get("DEOB_V14_STATIC"):
                return 0.9      # v14.8: same VM family, lifted here (NOTES-14.x Round 4)
            if (major == "14" and re.search(r"v14\.9\b", m.group(0))
                    and not (os.environ.get("DEOB_V14_STATIC") or os.environ.get("DEOB_V149_STATIC"))):
                return 0.9      # v14.9 too (NOTES-14.x Round 5)
            if (major == "14" and re.search(r"v14\.7\b", m.group(0))
                    and not (os.environ.get("DEOB_V14_STATIC") or os.environ.get("DEOB_V147_STATIC"))):
                return 0.9      # v14.7 as well (Round 43: f8879394 lifts 205 functions here)
            return 1.0 if major == "15" else 0.3
        # header stripped: v15's shape is `return setmetatable({...VM object...}, ...)`
        # with numeric-keyed library slots (`[75]=bit32.rrotate`) and `LPH` markers
        head = source.lstrip()[:4000]
        # (Round 57: a file saved by a hook may carry comment lines of its own in front)
        while head.startswith("--") and not head.startswith("--[") and "\n" in head:
            head = head.split("\n", 1)[1].lstrip()
        head = head[:2000]
        if head.startswith("return setmetatable({") and (
                re.search(r"\[\d+\]=(bit32|buffer|string|table|math)\.\w+", head) or "LPH" in source[:200000]):
            return 0.8
        if not os.environ.get("DEOB_NO_HEADERLESS_V14"):
            kind = headerless_v14(source)
            if kind:
                self.label = "Luraph v14.x without its header (%s; v15 lifter)" % kind
                return 0.7
        return 0.0

    def add_arguments(self, ap):
        g = ap.add_argument_group("Luraph v15")
        g.add_argument("--no-hooks", action="store_true",
                       help="do not instrument VM functions (no anti-tamper trap attribution, no lifting)")
        g.add_argument("--max-runs", type=int, default=12, help="maximum number of trace runs (trap reruns)")
        g.add_argument("--devirt-budget", type=float, default=900,
                       help="cooperative time budget in seconds per lifting stage (default 900; the final lift switches to fast lowering at 75%% and stops at 3x)")
        g.add_argument("--devirt-rounds", type=int, default=200,
                       help="max lift + constant-request rounds (default 200; stops early when no new "
                            "constants turn up)")

    @staticmethod
    def _v14_plain_retry(job, driver, result):
        """v14.x: the repeat-until dispatch loops get instrumented for the
        lifter (vmmap). Some builds then fail (40001c: garbage table.create
        sizes); when that run gives no usable lift, run once more without
        the v14 dispatch support (plain trace) and keep the longer trace.
        DEOB_NO_V14_PLAIN_RETRY=1 disables this."""
        if job.args.no_devirt or os.environ.get("DEOB_NO_V14_PLAIN_RETRY") \
                or os.environ.get("DEVIRT_NO_REPEAT_DISPATCH") \
                or not re.search(r"Luraph Obfuscator v14\.", job.source[:2000]):
            return result
        q = driver.lift_quality(job, result)
        if q[0] and q[1] > 0:
            return result
        first_n = _trace_stmts(result)
        keep = {}
        for pth in {result, job.trace_path, job.path(".v15-report.json"), job.path(".protos.json")}:
            if pth and os.path.isfile(pth) and fsutil.try_replace(pth, pth + ".v14first"):
                keep[pth] = pth + ".v14first"
        print("[*] v14: no usable lift; re-running without v14 dispatch instrumentation", file=sys.stderr)
        os.environ["DEVIRT_NO_REPEAT_DISPATCH"] = "1"
        try:
            result2 = driver.run(job)
        finally:
            del os.environ["DEVIRT_NO_REPEAT_DISPATCH"]
        if _trace_stmts(result2) > first_n:
            print("[*] v14: the plain run recorded more (%d > %d statements); keeping it"
                  % (_trace_stmts(result2), first_n), file=sys.stderr)
            for saved in keep.values():
                try:
                    os.remove(saved)
                except OSError:
                    pass
            return result2
        for pth, saved in keep.items():
            fsutil.try_replace(saved, pth)
        return result

    def deobfuscate(self, job):
        from obfuscators.luraph_v15 import driver
        fixed = restore_header_newline(job.source)
        if fixed != job.source:
            # the copy keeps the input's name (Path2D cache, messages use job.input)
            print("[*] header comment ran into the code (lost newline): split it", file=sys.stderr)
            job.source = fixed
            job.source_path = job.write(job.path(".src.lua"), fixed, encoding="latin-1")
        try:
            # Round 61 (maru.txt): a 15.0 compressed file is unpacked offline first
            from obfuscators.luraph_v15 import unwrap150
            if unwrap150.is_compressed_wrapper(job.source):
                import tempfile
                import harness
                wd = tempfile.mkdtemp(prefix="deobf_unwrap_")
                unpacked = unwrap150.unwrap(job.source, harness.find_luau(), wd)
                try:
                    os.rmdir(wd)
                except OSError:
                    pass
                if unpacked:
                    job.source = unpacked
                    job.source_path = job.write(job.path(".unpacked.lua"), unpacked, encoding="latin-1")
        except ImportError:
            pass
        if re.search(r"Luraph Obfuscator v14\.7", job.source[:2000]) and not os.environ.get("DEVIRT_NO_STICKY_VARARG"):
            # Round 50: 14.7 packs the varargs once at function entry into scratch locals that
            # VARARG reads many instructions later (without this f953a063 lifts 4 functions of 85)
            try:
                from obfuscators.luraph_v15 import devirt as _dv
                _dv.STICKY_VARARG = True
            except ImportError:
                pass            # (the dump-only exe has no lifter inside: nothing to set)
        result = driver.run(job)
        if getattr(job.args, "dump_only", False):
            return result       # (Round 35: the dump is the result; no lift to judge or retry)
        result = self._v14_plain_retry(job, driver, result)
        early = getattr(job, "_v15_early_stmts", None)
        v14 = re.search(r"Luraph Obfuscator v14\.", job.source[:2000]) is not None
        if v14 and not os.environ.get("DEOB_V14_EARLY_RETRY"):
            # v14.x virtualizes its own loader: a dump taken early holds only
            # that bootstrap (more clean functions, none of the script)
            return result
        if job.args.no_devirt or not early or os.environ.get("DEOB_NO_EARLY_RETRY") \
                or any(c.startswith("max_stmts=") for c in job.args.cfg):
            return result
        first = driver.lift_quality(job, result)
        if first[0] and first[-1] == 0 and not _trap_partial(job):
            return result
        if first[0] and getattr(job, "_v151", False) and not os.environ.get("DEOB_EARLY_RETRY"):
            # Round 34: Luraph 15.1 rewrites its instruction arrays while it runs and the dump
            # records which slots (runtime_decoded, executed): an early dump has less of the
            # script decoded, never more. On samplesecond the retry took 71 of 107 minutes
            # and was discarded (1109 functions / 650 unlifted against 1262 / 275).
            print("[*] Luraph 15.1: skipping the early-dump retry (set DEOB_EARLY_RETRY=1 to force it)",
                  file=sys.stderr)
            return result
        if first[0] and not os.environ.get("DEOB_EARLY_RETRY") and driver.lifter_limits_only(job):
            # every gap is a lifter limitation (boxed upvalue proxies, a
            # computed jump): a second dump has the same code and only costs
            # a full extra run. DEOB_EARLY_RETRY=1 forces the retry.
            print("[*] remaining gaps are lifter limits, not damaged data; skipping the early-dump retry "
                  "(set DEOB_EARLY_RETRY=1 to force it)", file=sys.stderr)
            return result
        # a bad lift from a long run: the script's progress may have
        # decrypted proto data in place; dump again from a run stopped
        # shortly after the main function started (keep the better result)
        print("[*] lift incomplete; re-running with the dump taken early (max_stmts=%d)" % early,
              file=sys.stderr)
        keep = {}
        for pth in [job.path(ext) for ext in (".devirt.luau", ".protos.json", ".v15-report.json")] + [job.trace_path]:
            if os.path.isfile(pth):
                if not fsutil.try_replace(pth, pth + ".first"):
                    # another program has the output open (antivirus, editor,
                    # the GUI): put back what was moved and keep the first result
                    print("[!] skipping the early-dump retry: the first result's files are in use",
                          file=sys.stderr)
                    for orig, saved in keep.items():
                        fsutil.try_replace(saved, orig)
                    return result
                keep[pth] = pth + ".first"
        job.args.cfg.append("max_stmts=%d" % early)
        try:
            result2 = driver.run(job)
        finally:
            job.args.cfg.pop()
        if driver.lift_quality(job, result2) > first:
            for saved in keep.values():
                if os.path.isfile(saved):
                    try:
                        os.remove(saved)
                    except OSError:
                        pass
            return result2
        print("[*] the early dump was not better; keeping the first result", file=sys.stderr)
        for pth, saved in keep.items():
            fsutil.try_replace(saved, pth)
        return result


def _trap_partial(job):
    """the lift is clean but comes from a run that ended in Luraph's
    anti-tamper trap (KaitunLeviBanana: 2 functions, the trap's own code):
    the early dump may hold the real script. DEOB_NO_TRAP_RETRY=1 = off."""
    if os.environ.get("DEOB_NO_TRAP_RETRY"):
        return False
    try:
        with open(job.path(".v15-report.json"), encoding="utf-8") as f:
            rep = json.load(f)
    except (OSError, ValueError):
        return False
    return "anti-tamper" in str(rep.get("runtime_status", "")) and rep.get("recovery_status") == "partial"


def _trace_stmts(path):
    """Statements recorded, from a behaviour trace's header (-1 if none)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = f.read(4000)
    except OSError:
        return -1
    m = re.search(r"^-- (\d+) statements recorded", head, re.M)
    return int(m.group(1)) if m else -1


def restore_header_newline(source):
    """Pasted copies (e.g. Discord's message.txt) can lose the newline after
    the `-- This file was protected ... [https://lura.ph/]` line, which turns
    the whole script into that comment. Put it back."""
    m = HEADER_LINE.match(source)
    if m and source[m.end():m.end() + 1] not in ("", "\n", "\r"):
        return source[:m.end()] + "\n" + source[m.end():].lstrip(" \t")
    return source
