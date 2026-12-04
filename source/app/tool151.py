"""Luraph 15.1 tools (Round 35b): the program behind the two single-file exes

  Luraph151-Dump.exe   runs a Luraph 15.1 script offline and packs its dump into ONE file,
                       NAME.dump151.zip (the script, NAME.protos.json, NAME.dump-state.json,
                       VM chunks). No lifter inside this exe.
  Luraph151-Lift.exe   lifts a Luraph 15.1 script to NAME.deobf.luau: from the script itself
                       (dump + lift in one go) or from a NAME.dump151.zip of the dump tool.

Both are thin front ends of app/engine.run_step(), i.e. of the same deob.py commands the 15.1
samples are run with (lift: --devirt-budget 3600 --devirt-rounds 4, default memory cap). They
are 15.1 only: a script without the 15.1 layout is refused with what it is instead
(--any-version lifts / dumps it anyway).

Start one by double click (a file dialog opens), by dropping a file on it, or from a terminal:
  Luraph151-Dump.exe  script.lua [-o FOLDER] [--roblox]
  Luraph151-Lift.exe  script.lua | script.dump151.zip [-o FOLDER] [--trace]

Nothing is sent anywhere: the script runs in the bundled offline Luau runtime, whose network
functions are stand-ins.
"""
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import zipfile

BUILD = "r64"
DUMP_EXT = ".dump151.zip"
MANIFEST = "dump151.json"
NAMES = {"dump": "Luraph 15.1 Dump", "lift": "Luraph 15.1 Lift", "all": "Luraph 15.1 (dump + trace + lift)"}
_KEEP = []          # handles that must stay open for the life of the process


def frozen():
    return bool(getattr(sys, "frozen", False))


def tool_dir():
    from app import engine
    return engine.TOOL


def tool_version():
    try:
        with open(os.path.join(tool_dir(), "VERSION"), encoding="utf-8") as f:
            v = f.read().strip()
    except OSError:
        v = "?"
    return "%s-%s" % (v, BUILD)


# Round 35d: the window (app/server151.py) runs each job in its own thread and sets, for that
# thread, where the text goes (sink), the job's stop flag (cancel) and a dict for what the job
# produced (info). On the command line none is set: text is printed, nothing else changes.
_TLS = threading.local()


def out(msg=""):
    sink = getattr(_TLS, "sink", None)
    if sink is not None:
        for line in str(msg).split("\n"):
            sink(line)
        return
    try:
        print(msg, flush=True)
    except (OSError, ValueError, UnicodeError, AttributeError):
        pass


def job_cancel():
    """The running job's stop flag (a fresh one on the command line)."""
    return getattr(_TLS, "cancel", None) or threading.Event()


def note(**kw):
    """Remember what the job produced (result file, folder, counts) for the window."""
    info = getattr(_TLS, "info", None)
    if info is not None:
        info.update(kw)


# --------------------------------------------------------------------------- Windows bits (plain ctypes:
# the frozen Python has no ctypes.wintypes)

def own_console():
    """True when the console window was opened for this program (double click, drag and drop):
    it would close with the last line, so the program waits for Enter."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        buf = (ctypes.c_uint32 * 8)()
        n = ctypes.windll.kernel32.GetConsoleProcessList(buf, 8)
        # this process, plus the exe's unpacking parent in a one-file build
        return 0 < n <= (2 if frozen() else 1)
    except Exception:  # noqa: BLE001
        return False


def pause():
    if own_console():
        try:
            input("\nPress Enter to close.")
        except (EOFError, KeyboardInterrupt):
            pass


def kill_children_on_exit():
    """Windows: everything this program starts (the offline Luau runtime, PyPy) ends with it,
    also when the console window is closed mid-run (the children have no console of their own
    to receive the close)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        HANDLE = ctypes.c_void_p

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in "abcdef"]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                        ("LimitFlags", ctypes.c_ulong), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_ulong),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_ulong),
                        ("SchedulingClass", ctypes.c_ulong)]

        class EXT(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
        k32.CreateJobObjectW.restype = HANDLE
        k32.GetCurrentProcess.restype = HANDLE
        k32.SetInformationJobObject.argtypes = [HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
        k32.AssignProcessToJobObject.argtypes = [HANDLE, HANDLE]
        h = k32.CreateJobObjectW(None, None)
        if not h:
            return
        info = EXT()
        info.BasicLimitInformation.LimitFlags = 0x2000      # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if k32.SetInformationJobObject(HANDLE(h), 9, ctypes.byref(info), ctypes.sizeof(info)) \
                and k32.AssignProcessToJobObject(HANDLE(h), k32.GetCurrentProcess()):
            _KEEP.append(h)
    except Exception:  # noqa: BLE001 - a convenience, never a reason to stop
        pass


def pick_file(title, lift):
    """The standard Open dialog. -> path or None"""
    if os.name != "nt":
        return None
    try:
        import ctypes

        class OFN(ctypes.Structure):
            _fields_ = [("lStructSize", ctypes.c_uint32), ("hwndOwner", ctypes.c_void_p),
                        ("hInstance", ctypes.c_void_p), ("lpstrFilter", ctypes.c_void_p),
                        ("lpstrCustomFilter", ctypes.c_void_p), ("nMaxCustFilter", ctypes.c_uint32),
                        ("nFilterIndex", ctypes.c_uint32), ("lpstrFile", ctypes.c_void_p),
                        ("nMaxFile", ctypes.c_uint32), ("lpstrFileTitle", ctypes.c_void_p),
                        ("nMaxFileTitle", ctypes.c_uint32), ("lpstrInitialDir", ctypes.c_void_p),
                        ("lpstrTitle", ctypes.c_wchar_p), ("Flags", ctypes.c_uint32),
                        ("nFileOffset", ctypes.c_uint16), ("nFileExtension", ctypes.c_uint16),
                        ("lpstrDefExt", ctypes.c_void_p), ("lCustData", ctypes.c_void_p),
                        ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", ctypes.c_void_p),
                        ("pvReserved", ctypes.c_void_p), ("dwReserved", ctypes.c_uint32),
                        ("FlagsEx", ctypes.c_uint32)]
        z = chr(0)
        kinds = "Luraph 15.1 script (*.lua;*.luau;*.txt)" + z + "*.lua;*.luau;*.txt" + z
        if lift:
            kinds = ("Script or dump (*.lua;*.luau;*.txt;*%s)" % DUMP_EXT) + z + "*.lua;*.luau;*.txt;*.zip" + z
        kinds += "All files" + z + "*.*" + z
        flt = ctypes.create_unicode_buffer(kinds, len(kinds) + 2)
        buf = ctypes.create_unicode_buffer(4096)
        o = OFN()
        o.lStructSize = ctypes.sizeof(OFN)
        o.lpstrFilter = ctypes.cast(flt, ctypes.c_void_p)
        o.lpstrFile = ctypes.cast(buf, ctypes.c_void_p)
        o.nMaxFile = 4096
        o.lpstrTitle = title
        o.Flags = 0x1000 | 0x800 | 0x80000 | 0x8 | 0x4      # must exist, explorer style, keep cwd
        if ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(o)):
            return buf.value or None
    except Exception as ex:  # noqa: BLE001
        out("[!] no file dialog here (%s): pass the file on the command line" % ex)
    return None


def show_in_folder(path):
    if os.name == "nt" and own_console():
        try:
            import subprocess
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        except OSError:
            pass


# --------------------------------------------------------------------------- interpreter for the steps

def _pypy_home():
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return os.path.join(base, "Luraph151")


def ensure_pypy():
    """pypy3.exe for the lift: the copy packed into the exe (unpacked once per version to
    %LOCALAPPDATA%\\Luraph151), else one next to the tool (a source checkout). -> path or None"""
    meipass = getattr(sys, "_MEIPASS", None)
    packed = meipass and os.path.join(meipass, "pypy.zip")
    if packed and os.path.isfile(packed):
        try:
            with open(os.path.join(meipass, "pypy.id"), encoding="ascii") as f:
                pid = f.read().strip()
        except OSError:
            pid = "%d" % os.path.getsize(packed)
        home = os.path.join(_pypy_home(), "pypy-" + pid)
        exe = os.path.join(home, "pypy3.exe")
        if os.path.isfile(exe) and os.path.isfile(os.path.join(home, ".ok")):
            return exe
        out("First start: unpacking the bundled PyPy (one time, about %d MB) ..."
            % (sum(i.file_size for i in zipfile.ZipFile(packed).infolist()) >> 20))
        tmp = home + ".tmp%d" % os.getpid()
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        with zipfile.ZipFile(packed) as z:
            z.extractall(tmp)
        shutil.rmtree(home, ignore_errors=True)
        try:
            os.replace(tmp, home)
        except OSError:
            home = tmp          # (another copy of the tool is unpacking too: use ours)
            exe = os.path.join(home, "pypy3.exe")
        with open(os.path.join(home, ".ok"), "w") as f:
            f.write("ok")
        return exe
    for base in (os.environ.get("DEOBF_APP_DIR"), os.path.dirname(tool_dir()), tool_dir()):
        if base:
            cand = os.path.join(base, "pypy", "pypy3.exe")
            if os.path.isfile(cand):
                return cand
    return shutil.which("pypy3")


def set_interpreter(kind):
    """Which Python runs deob.py for this tool (engine.python_cmd reads DEOBF_PYTHON)."""
    if kind == "lift":
        pypy = ensure_pypy()
        if pypy:
            os.environ["DEOBF_PYTHON"] = json.dumps([pypy])
            return "PyPy"
        out("[!] no PyPy found: lifting with the slow built-in Python (several times longer)")
    if frozen():
        os.environ["DEOBF_PYTHON"] = json.dumps([sys.executable, "--worker"])
    return "Python"


# --------------------------------------------------------------------------- what a script is

def header_version(path):
    try:
        with open(path, "rb") as f:
            head = f.read(600).decode("latin-1")
    except OSError:
        return None
    m = re.search(r"Luraph Obfuscator v(\d+(?:\.\d+)*)", head)
    return m.group(1) if m else None


def detect(path):
    """(plugin name, label) from deob.py --detect; (None, error text) when it fails."""
    import subprocess
    from app import engine
    try:
        r = subprocess.run(engine.python_cmd("deob.py") + [path, "--detect", "--max-mem", "0"],
                           cwd=engine.TOOL, capture_output=True, timeout=300, stdin=subprocess.DEVNULL,
                           creationflags=engine.NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as ex:
        return None, str(ex)
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            return parts[0], parts[2]
    return None, (r.stderr or r.stdout).decode("utf-8", "replace").strip()[-400:]


class Watch:
    """The step's log as it comes: shows it, and answers whether the script is Luraph 15.1.
    The driver prints "Luraph 15.1 layout" when the script (or a VM chunk it loads) has the
    15.1 layout; when the lift starts without that line the script is an older Luraph."""

    def __init__(self, cancel, any_version, stop_before_lift):
        self.cancel, self.any_version, self.stop_before_lift = cancel, any_version, stop_before_lift
        self.is151 = False
        self.refused = False
        self.lines = []
        self.quiet = 0
        self.hide = None        # lines naming this (temporary) folder are not shown
        # (the lines arrive on the step's reader thread: keep the sink of the thread that
        # started the step)
        self.sink = getattr(_TLS, "sink", None)

    def __call__(self, line):
        self.lines.append(line)
        if "Luraph 15.1 layout" in line or ("obfuscator: Luraph v14" in line and "v15 lifter" in line):
            # (r53: 15.2 has the 15.1 layout; 14.7 / 14.8 / 14.9, with or without their header
            # line, go through the same engine)
            self.is151 = True
        if "Luraph 15.x compressed file" in line:
            # Round 61: a 15.0 compressed file (unwrap150) is lifted by this engine too
            self.is151 = True
        if (self.stop_before_lift and not self.is151 and not self.any_version and not self.refused
                and re.search(r"\[\*\] (constants decoded on request|devirt round 1|devirtualizing)", line)):
            # ("constants decoded on request" is the first line after the traced runs: the
            # layout line, if any, has been printed by then; no need to sit through round 1)
            self.refused = True
            self.cancel.set()
        if "lift_program still working" in line:
            self.quiet += 1
            if self.quiet % 4:
                return          # (one progress line a minute is enough)
            m = re.search(r"\((\d+)s elapsed", line)
            line = "[*] still lifting (%d min)" % (int(m.group(1)) // 60) if m else line
        if line.startswith("$ deob.py") or line.startswith("=== ") or (self.hide and self.hide in line):
            return
        if self.sink is not None:
            self.sink("   " + line)
        else:
            out("   " + line)


LOW_MEMORY = ("Stopped: the PC ran out of free memory while this ran. Close other programs (a game, a "
              "browser with many tabs) and run it again.")


def not_151_message(path, label):
    hv = header_version(path)
    return ("This script is %s%s, but it is not one of the layouts these tools take.\n"
            "They take Luraph 14.7, 14.8, 14.9, 15.0, 15.1 and 15.2, so nothing was written. For other versions\n"
            "use the general Deobfuscator. (--any-version runs it here anyway, with the same settings.)"
            % (label or "Luraph", " (its header says v%s)" % hv if hv else ""))


_LITERAL = re.compile(rb"--\[(=*)\[.*?\]\1\]|--[^\n]*|\[(=*)\[.*?\]\2\]|\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'",
                      re.S)


def longest_literal(path):
    """Bytes of the script's longest string literal (None: cannot read it). A Luraph script
    carries its program as one long string: 0.5 MB and more in every full sample; 44 bytes in
    OrderHubPixelLineage3, which is only the VM that OrderHubPixelLineage2 loads."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    best = 0
    for m in _LITERAL.finditer(data):
        if not m.group(0).startswith(b"--"):
            best = max(best, len(m.group(0)))
    return best


def explain_stop(script, lines):
    """Round 38: why a run gave no code, in plain words: from the file itself and from the
    "script run status" line of the step's log. -> text, or None when there is nothing to add"""
    n = longest_literal(script)
    if n is not None and n < 2000:
        return ("Why: this file is only the Luraph VM. The program it runs is not inside it (a full script\n"
                "carries its program as one long text; the longest text here is %d bytes). The script that\n"
                "loads this file passes the program in: give the tool that outer file instead." % n)
    status = None
    for line in lines or ():
        m = re.search(r"\[\*\] script run status: (.*)", line)
        if m:
            status = m.group(1).strip()
    if status and status.startswith("aborted: endless loop in the script's own code"):
        return ("Why: right after its start-up checks, before any of its real code ran, the script went into\n"
                "an endless loop of its own. A protected script does that on purpose when one of its checks\n"
                "fails; the offline run did not pass that check, so there is nothing to lift from it.")
    if status and status.startswith("script error"):
        err = re.sub(r"^\S+:\d+:\s*", "", status.split(":", 1)[1].strip())
        return ("Why: the script stopped with an error of its own before its main code ran (%s).\n"
                "A script that is normally started by a loader can depend on things only that loader sets\n"
                "up; this tool runs only what is in the file." % err)
    return None


# --------------------------------------------------------------------------- dump

def pack_dump(script, protos, files, zpath, is151):
    """NAME.dump151.zip: the script, the dump step's files and a manifest. -> the manifest"""
    with open(protos, encoding="utf-8") as f:
        d = json.load(f)
    with open(script, "rb") as f:
        sha = hashlib.sha1(f.read()).hexdigest()
    files = [f for f in files if not f.endswith(".dump-info.txt")]
    man = {"format": "luraph151-dump-v1", "tool": tool_version(), "script": os.path.basename(script),
           "script_sha1": sha, "luraph_151": bool(is151), "header_version": header_version(script),
           "protos": len(d.get("protos") or {}), "tables": len(d.get("tables") or {}),
           "created": time.strftime("%Y-%m-%d %H:%M:%S"), "files": [os.path.basename(f) for f in files]}
    tmpz = zpath + ".part"
    with zipfile.ZipFile(tmpz, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr(MANIFEST, json.dumps(man, indent=1))
        z.write(script, "script/" + os.path.basename(script))
        for f in files:
            z.write(f, os.path.basename(f))
    os.replace(tmpz, zpath)
    return man


def sweep_stale_temp(hours=24):
    """Round 38: a step that was killed (window closed, PC switched off) leaves its work files in
    the temp folder: the dump step's dump151_* folder, the parser's tmp*.luau copies of the
    code. Removes the ones older than a day (never anything a running step can still use)."""
    try:
        root = tempfile.gettempdir()
        now = time.time()
        for name in os.listdir(root):
            folder = name.startswith("dump151_")
            if not folder and not (name.startswith("tmp") and name.endswith(".luau")):
                continue
            q = os.path.join(root, name)
            try:
                if now - os.path.getmtime(q) < hours * 3600:
                    continue
                if folder and os.path.isdir(q):
                    shutil.rmtree(q, ignore_errors=True)
                elif not folder and os.path.isfile(q):
                    os.remove(q)
            except OSError:
                pass
    except OSError:
        pass


EMPTY_DUMP = "No dump: the script ran, but no VM function was captured. Nothing was written."


def dump_protos(path):
    """Number of VM functions in a NAME.protos.json (0 when it cannot be read)."""
    try:
        with open(path, encoding="utf-8") as f:
            return len(json.load(f).get("protos") or {})
    except (OSError, ValueError):
        return 0


# Round 40: settings the tool finds by itself ------------------------------------------------
PATIENCE_CFG = ("loop_patience=4000", "wait_clock=true")
PROFILE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "profiles151")
KEY_WORDS = re.compile(r"(?i)whitelist|key is required|invalid key|valid [a-z ]{0,20}key|key system|script_key|"
                       r"wrong key|enter (?:your|the) key|get key")


def has_cfg(cfg, key):
    return any(c.split("=", 1)[0] == key for c in cfg)


def run_status(lines):
    """The script's own run status from a step's log (None: it finished)."""
    status = None
    for line in lines or ():
        m = re.search(r"\[\*\] script run status: (.*)", line)
        if m:
            status = m.group(1).strip()
    return status


def waits_in_a_loop(lines):
    st = run_status(lines)
    return bool(st and st.startswith("stopped in an endless loop"))


def game_profile(game_id):
    """--cfg entries of app/profiles151/<GameId>.json (what is known about that game's state),
    and the game's name. -> ([cfg...], name or None)"""
    try:
        with open(os.path.join(PROFILE_DIR, "%s.json" % game_id), encoding="utf-8") as f:
            prof = json.load(f)
    except (OSError, ValueError):
        return [], None
    cfg = list(prof.get("cfg") or [])
    if prof.get("prelude"):
        try:
            with open(os.path.join(PROFILE_DIR, prof["prelude"]), encoding="utf-8") as f:
                cfg.append("prelude=" + f.read())
        except OSError:
            pass
    return cfg, prof.get("game")


def with_profile(cfg):
    """cfg plus the profile of its game_id (keys the user set stay), plus patient waits."""
    cfg = list(cfg)
    gid = next((c.split("=", 1)[1] for c in cfg if c.split("=", 1)[0] == "game_id"), None)
    name = None
    if gid:
        extra, name = game_profile(gid)
        cfg += [c for c in extra if not has_cfg(cfg, c.split("=", 1)[0])]
        cfg += [c for c in PATIENCE_CFG if not has_cfg(cfg, c.split("=", 1)[0])]
    return cfg, name


def find_game_check(paths):
    """A game lock in a (partial) lift: the game the script is for. Covers the shapes Luraph
    hubs use -- `if game.GameId ~= N then`, `assert(game.PlaceId == N, ...)`, a number on
    either side, and the id read through a one-line local alias
    (`local p = game.PlaceId ... if p ~= N`).
    -> ("game_id" | "place_id", number text) or None"""
    direct = re.compile(r"\bgame\.(GameId|PlaceId)\s*[=~]=\s*(\d{4,})"
                        r"|(\d{4,})\s*[=~]=\s*game\.(GameId|PlaceId)")
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read(8000000)       # whole lift: the check can be past 400 KB
        except OSError:
            continue
        m = direct.search(text)
        if m:
            which = m.group(1) or m.group(4)
            num = m.group(2) or m.group(3)
            return ("game_id" if which == "GameId" else "place_id"), num
        # id read into a local first: `local <v> = game.PlaceId` then `<v> ~= N` / `== N`
        for am in re.finditer(r"\blocal\s+(\w+)\s*=\s*game\.(GameId|PlaceId)\b", text):
            v, which = am.group(1), am.group(2)
            cm = re.search(r"\b%s\s*[=~]=\s*(\d{4,})|(\d{4,})\s*[=~]=\s*%s\b"
                           % (re.escape(v), re.escape(v)), text)
            if cm:
                return ("game_id" if which == "GameId" else "place_id"), (cm.group(1) or cm.group(2))
    return None


def find_game_check_dump(dump_path, max_protos=120):
    """The game a script checked for in a run that ended early: among the constants the run
    decoded, the name `GameId` / `PlaceId` and, at the same or one of the next three
    instructions of that function, a number. Only for a small dump (a script that went on has
    hundreds of functions and may compare place ids for other reasons).
    -> ("game_id" | "place_id", number text) or None"""
    try:
        with open(dump_path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    protos, tables = d.get("protos") or {}, d.get("tables") or {}
    if len(protos) > max_protos:
        return None
    names = {"47616d654964": "game_id", "506c6163654964": "place_id"}      # hex of the two names
    for proto in protos.values():
        by_pc = {}
        for v in proto.values():
            if isinstance(v, dict) and "t" in v:
                t = tables.get(str(v["t"])) or {}
                if t.get("mt") and isinstance(t.get("kv"), list):
                    for k, val in t["kv"]:
                        if isinstance(k, int) and k > 0:
                            by_pc.setdefault(k, []).append(val)
        for pc in sorted(by_pc):
            for val in by_pc[pc]:
                key = names.get(val.get("s")) if isinstance(val, dict) else None
                if key:
                    for q in range(pc, pc + 4):
                        for w in by_pc.get(q, ()):
                            if isinstance(w, int) and not isinstance(w, bool) and w >= 1000:
                                return key, str(w)
    return None


def as_game(cfg, chk):
    """cfg for another run as the game the script asks for -> (cfg, text for the user)"""
    cfg, gname = with_profile(list(cfg) + ["%s=%s" % chk])
    cfg += [c for c in PATIENCE_CFG if not has_cfg(cfg, c.split("=", 1)[0])]
    return cfg, ("The script checks which game it is in (%s %s) and stops anywhere else.\n"
                 "      Running it again as that game%s ..."
                 % ("GameId" if chk[0] == "game_id" else "PlaceId", chk[1],
                    " (%s: settings from app/profiles151 applied)" % gname if gname else ""))


def key_prompt(trace_path):
    """The line of the trace's end that shows the script asking for a key / whitelist, or None."""
    try:
        with open(trace_path, encoding="utf-8", errors="replace") as f:
            tail = f.read().split("\n")[-40:]
    except (OSError, TypeError):
        return None
    for line in reversed(tail):
        if KEY_WORDS.search(line) and not line.lstrip().startswith("--"):
            return line.strip()[:110]
    return None


def step_env(a):
    """The switches a lift step runs with: the user's --env, and the 15.1 header line (a
    result of these tools is 15.1 also where the lifter does not look at the layout: a dump
    made inside Roblox). The dump is 15.1 unless --any-version let another one through."""
    env = {} if a.any_version else {"DEOB_V151_HEADER": "1"}
    env.update(dict(e.split("=", 1) for e in a.env))
    return env


def do_dump(script, out_dir, a):
    from app import engine
    script = os.path.abspath(script)
    stem = engine.step_stem(script)
    out_dir = os.path.abspath(out_dir or os.path.dirname(script))
    out("Script:  %s (%.1f MB)" % (script, os.path.getsize(script) / 1e6))
    name, label = detect(script)
    if name != "luraph_v15" and not a.any_version:
        out("\n[!] Not a Luraph v15 script (detected: %s). Nothing was written." % (label or name or "unknown"))
        return 2
    out("Detected: %s%s" % (label, " (header: v%s)" % header_version(script) if header_version(script) else ""))
    if a.roblox:
        os.makedirs(out_dir, exist_ok=True)
        out("\nBuilding the Roblox dumper script ...")
        res = engine.run_step("dumper", script, out_dir, {"max_mem": a.max_mem}, log=Watch(job_cancel(), True, False),
                              cancel=job_cancel())
        if not res["ok"]:
            out("\n[!] No dumper script was built (see the lines above).")
            return 1
        note(result=res["result"], folder=out_dir)
        out("\nDone: %s\nRun that file inside Roblox; it writes %s.protos.json into the executor's workspace\n"
            "folder. Send that .protos.json together with the script to whoever lifts it:\n"
            "  Luraph151-Lift.exe %s --dump %s.protos.json"
            % (res["result"], stem, os.path.basename(script), stem))
        show_in_folder(res["result"])
        return 0
    work = tempfile.mkdtemp(prefix="dump151_")
    try:
        out("\nRunning the script offline (no Roblox needed) ...")
        cancel = job_cancel()
        cfg, gname = with_profile(a.cfg)
        if gname:
            out("   (settings for %s applied)" % gname)
        w = Watch(cancel, a.any_version, False)
        w.hide = work
        res = engine.run_step("dump", script, work, {"max_mem": a.max_mem, "cfg": cfg}, log=w, cancel=cancel)
        if res["ok"] and waits_in_a_loop(w.lines) and not has_cfg(cfg, "loop_patience") and not cancel.is_set():
            out("\n   The script is waiting in a loop. Running it again and letting its waits run out ...")
            cfg = cfg + list(PATIENCE_CFG)
            w = Watch(cancel, a.any_version, False)
            w.hide = work
            res = engine.run_step("dump", script, work, {"max_mem": a.max_mem, "cfg": cfg}, log=w, cancel=cancel)
        if (res["ok"] and not has_cfg(cfg, "game_id") and not has_cfg(cfg, "place_id")
                and run_status(w.lines) is None and not cancel.is_set()):
            chk = find_game_check_dump(engine.step_paths(script, work)["dump"])
            if chk:
                cfg, text = as_game(cfg, chk)
                out("\n   " + text.replace("\n      ", "\n   "))
                w = Watch(cancel, a.any_version, False)
                w.hide = work
                res = engine.run_step("dump", script, work, {"max_mem": a.max_mem, "cfg": cfg}, log=w, cancel=cancel)
        if not res["ok"]:
            out("\n[!] " + (LOW_MEMORY if res.get("low_memory") else
                            "No dump: the offline run captured no VM functions (see the lines above)."))
            why = None if res.get("low_memory") else explain_stop(script, w.lines)
            if why:
                out("    " + why.replace("\n", "\n    "))
            return 1
        if not w.is151 and not a.any_version:
            out("\n[!] " + not_151_message(script, label))
            return 2
        p = engine.step_paths(script, work)
        if not dump_protos(p["dump"]):
            out("\n[!] " + EMPTY_DUMP)
            why = explain_stop(script, w.lines)
            if why:
                out("    " + why.replace("\n", "\n    "))
            return 1
        os.makedirs(out_dir, exist_ok=True)
        zpath = os.path.join(out_dir, stem + DUMP_EXT)
        man = pack_dump(script, p["dump"], res["files"], zpath, w.is151)
        note(result=zpath, dump=zpath, folder=out_dir, protos=man["protos"], tables=man["tables"])
        out("\nDone: %s (%.1f MB)" % (zpath, os.path.getsize(zpath) / 1e6))
        out("      %d VM functions, %d tables, Luraph 15.1 layout: %s" % (
            man["protos"], man["tables"], "yes" if w.is151 else "NO (--any-version)"))
        out("Send this one file to whoever lifts it; Luraph151-Lift.exe opens it directly.")
        show_in_folder(zpath)
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------- lift

def is_dump_zip(path):
    if not path.lower().endswith(".zip"):
        return False
    try:
        with zipfile.ZipFile(path) as z:
            return MANIFEST in z.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def unpack_dump(zpath, folder):
    """-> (script path, protos path, manifest); files land flat in `folder`."""
    os.makedirs(folder, exist_ok=True)
    with zipfile.ZipFile(zpath) as z:
        man = json.loads(z.read(MANIFEST).decode("utf-8"))
        script = None
        for info in z.infolist():
            name = info.filename
            if name.endswith("/") or name == MANIFEST:
                continue
            base = os.path.basename(name)
            if not base or base in (".", ".."):
                continue        # (never a path outside the folder)
            dst = os.path.join(folder, base)
            with z.open(info) as src, open(dst, "wb") as f:
                shutil.copyfileobj(src, f)
            if name.startswith("script/"):
                script = dst
    if not script:
        raise ValueError("the dump file has no script inside")
    from app import engine
    protos = engine.step_paths(script, folder)["dump"]
    if not os.path.isfile(protos):
        raise ValueError("the dump file has no %s inside" % os.path.basename(protos))
    return script, protos, man


def do_lift(inp, out_dir, a):
    from app import engine
    inp = os.path.abspath(inp)
    from_zip = is_dump_zip(inp)
    if inp.lower().endswith(".zip") and not from_zip:
        out("[!] %s is not a dump of Luraph151-Dump.exe (no %s inside)." % (inp, MANIFEST))
        return 2
    stem = os.path.basename(inp)[:-len(DUMP_EXT)] if inp.lower().endswith(DUMP_EXT) else \
        os.path.splitext(os.path.basename(inp))[0] if from_zip else engine.step_stem(inp)
    out_dir = os.path.abspath(out_dir or os.path.join(os.path.dirname(inp), stem + "-lift151"))
    made_dir = not os.path.isdir(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    opts = {"max_mem": a.max_mem, "cfg": with_profile(a.cfg)[0], "devirt_budget": a.budget,
            "devirt_rounds": a.rounds, "env": step_env(a)}
    any_version = a.any_version
    if from_zip:
        try:
            script, protos, man = unpack_dump(inp, os.path.join(out_dir, "dump"))
        except (ValueError, OSError, zipfile.BadZipFile, KeyError) as ex:
            out("[!] cannot open the dump: %s" % ex)
            return 2
        out("Dump:    %s" % inp)
        out("         of %s, made %s with tool %s: %s VM functions, %s tables" % (
            man.get("script"), man.get("created"), man.get("tool"), man.get("protos"), man.get("tables")))
        if man.get("tool") != tool_version():
            out("[!] the dump was made with another tool version (this one: %s). If the lift reports that the\n"
                "    script ran differently, dump again with the matching Luraph151-Dump.exe." % tool_version())
        if not man.get("luraph_151") and not any_version:
            out("\n[!] This dump is marked as not Luraph 15.1 (made with --any-version). Add --any-version to lift it.")
            return 2
        opts["dump"] = protos
        label = "Luraph v15"
    else:
        script = inp
        out("Script:  %s (%.1f MB)" % (script, os.path.getsize(script) / 1e6))
        name, label = detect(script)
        if name != "luraph_v15" and not any_version:
            if made_dir:
                shutil.rmtree(out_dir, ignore_errors=True)
            out("\n[!] Not a Luraph v15 script (detected: %s). Nothing was written." % (label or name or "unknown"))
            return 2
        out("Detected: %s%s" % (label, " (header: v%s)" % header_version(script) if header_version(script) else ""))
        if a.dump:
            # a dump written inside Roblox by the dumper build (Luraph151-Dump.exe --roblox):
            # lifted as it is, no offline run (deob.py --from-dump without a state file)
            if not os.path.isfile(a.dump):
                out("\n[!] no such dump: " + a.dump)
                return 2
            opts["dump"] = os.path.abspath(a.dump)
            out("Dump:    %s (from a Roblox run of the dumper build)" % opts["dump"])
        else:
            opts["no_dump"] = True
    cancel = job_cancel()
    if a.trace:
        out("\nTracing (what the script does when it runs offline) ...")
        res = engine.run_step("trace", script, out_dir, opts, log=Watch(cancel, True, False), cancel=cancel)
        if res["ok"]:
            note(result=res["result"], trace=res["result"], folder=out_dir)
            out("\nDone: %s\n      %s" % (res["result"], res["summary"]))
            show_in_folder(res["result"])
        return 0 if res["ok"] else 1
    out("\nLifting (15.1 settings: budget %ds, %d rounds). A big script takes from minutes to an hour ..."
        % (a.budget, a.rounds))
    # (a dump is 15.1 by its manifest: for a loader-layout script the lift from a dump does not
    # print the layout line again)
    # (the same goes for a Roblox dump: its lift never runs the driver's layout check)
    w = Watch(cancel, any_version or from_zip or bool(a.dump), True)
    res = engine.run_step("lift", script, out_dir, opts, log=w, cancel=cancel)
    if w.refused:
        if made_dir:
            shutil.rmtree(out_dir, ignore_errors=True)      # ("nothing was written")
        else:
            f = engine.step_paths(script, out_dir)["lift"]
            if os.path.isfile(f):
                os.remove(f)
        out("\n[!] " + not_151_message(script, label))
        return 2
    return finish_lift(res, script=script, lines=w.lines)


def finish_lift(res, show=True, script=None, lines=None, trace=None):
    """Prints what a finished lift step gave. -> exit code"""
    if res.get("low_memory"):
        out("\n[!] " + LOW_MEMORY)
        return 1
    if not res["result"]:
        out("\n[!] No output (see the lines above).")
        return 1
    m = res.get("metrics") or {}
    note(result=res["result"], folder=os.path.dirname(res["result"]), lifted=bool(res["ok"]), metrics=m,
         report=res.get("report"))
    out("\nDone: %s" % res["result"])
    if res["ok"]:
        out("      %d functions, %d lines, %s" % (m.get("functions", 0), m.get("lines", 0),
                                                 "compiles" if m.get("compile_ok") else "DOES NOT COMPILE"))
        left = []
        # (Round 40: the lift's own count; the markers in the text count a copied block per copy)
        blocks = m.get("unlifted") if m.get("unlifted") is not None else m.get("holes")
        if blocks:
            left.append("%d block(s) not lifted (marked error(\"devirt: ...\") in the file)" % blocks)
        if m.get("undecoded"):
            left.append("%d constant(s) not decoded" % m["undecoded"])
        if m.get("state_machines"):
            left.append("%d part(s) of the code left as a `state` loop" % m["state_machines"])
        out("      " + ("Left over: " + "; ".join(left) if left else "Nothing left over: no unlifted blocks, "
                                                                        "no undecoded constants."))
        kp = key_prompt(trace) if trace and (m.get("functions") or 0) <= 80 else None
        if kp:
            out("      Note: the script asks for a key / whitelist and stops there (%s).\n"
                "      What was lifted is the part that runs before that; the tool does not supply keys." % kp)
        st = run_status(lines) or ""
        if st.startswith("aborted: endless loop in the script's own code") and not kp:
            # Round 40b: something lifted, but the run never reached the script's real code
            out("      Note: the script stopped right after its start-up checks: it went into an endless loop\n"
                "      of its own, which a protected script does on purpose when one of its checks fails.\n"
                "      What was lifted is the code up to there; the script's main part was not reached.")
    else:
        out("      The lift failed; this file is the behaviour trace (what the script did), not its code.")
        kp = key_prompt(trace) if trace else None
        if kp:
            out("      Why: the script asks for a key / whitelist and stops there (%s).\n"
                "      The tool runs only what is in the file and does not supply keys." % kp)
        why = explain_stop(script, lines) if script and not kp else None
        if why:
            out("      " + why.replace("\n", "\n      "))
    if show:
        show_in_folder(res["result"])
    return 0 if res["ok"] else 1


# --------------------------------------------------------------------------- everything in one go

def tidy_details(lifted, out_dir, details, stem):
    """The lifter's side files go to details\\ (the folder's top level is what the user came
    for): the dump as the lift left it, every NAME.deobf.roundN.lua (the lift of round N as it
    was made; round 1 since the direct lift of Round 36), NAME.deobf.unanswered.txt."""
    base = os.path.basename(lifted["lift"])[:-len(".luau")]
    moves = [(lifted["dump"], stem + ".after-lift.protos.json")]
    try:
        names = os.listdir(out_dir)
    except OSError:
        names = []
    for f in names:
        if (f == base + ".unanswered.txt" or re.fullmatch(re.escape(base) + r"\.round\d+\.lua", f)
                or re.fullmatch(re.escape(stem) + r"\.chunk_\w+\.luau", f)):
            # (the last: the source of a VM chunk the script loads, kept by the lift)
            moves.append((os.path.join(out_dir, f), f))
    for src, name in moves:
        if os.path.isfile(src):
            try:
                os.makedirs(details, exist_ok=True)
                os.replace(src, os.path.join(details, name))
            except OSError:
                pass


def do_all(inp, out_dir, a):
    """Luraph151.exe FILE: dump, trace and lift one after the other into one NAME-151 folder:
         NAME.deobf.luau      the lifted code
         NAME.trace.luau      what the script did when it ran offline
         NAME.dump151.zip     the dump (script + VM dump), liftable again later
         NAME.v15-report.json counts of the lift
         details\\             what the steps left besides (the lifter's own side files)
    The lift is the lift-from-dump of the separate tools, so the result is the same file."""
    from app import engine
    inp = os.path.abspath(inp)
    if inp.lower().endswith(".zip"):
        return do_lift(inp, out_dir, a)         # a dump file: only the lift is left to do
    script = inp
    stem = engine.step_stem(script)
    out_dir = os.path.abspath(out_dir or os.path.join(os.path.dirname(script), stem + "-151"))
    made_dir = not os.path.isdir(out_dir)

    def give_up():
        if made_dir:
            shutil.rmtree(out_dir, ignore_errors=True)

    out("Script:  %s (%.1f MB)" % (script, os.path.getsize(script) / 1e6))
    name, label = detect(script)
    if name != "luraph_v15" and not a.any_version:
        out("\n[!] Not a Luraph v15 script (detected: %s). Nothing was written." % (label or name or "unknown"))
        return 2
    out("Detected: %s%s" % (label, " (header: v%s)" % header_version(script) if header_version(script) else ""))
    os.makedirs(out_dir, exist_ok=True)
    details = os.path.join(out_dir, "details")
    cancel = job_cancel()
    cfg, gname = with_profile(a.cfg)
    if gname:
        out("Settings for %s applied (app/profiles151)." % gname)
    tried_game = False
    while True:
        base = {"max_mem": a.max_mem, "cfg": cfg}
        out("\n[1/3] Dump: running the script offline (no Roblox needed) ...")
        w = Watch(cancel, a.any_version, False)
        res = engine.run_step("dump", script, details, base, log=w, cancel=cancel)
        if res["ok"] and waits_in_a_loop(w.lines) and not has_cfg(cfg, "loop_patience") and not cancel.is_set():
            # Round 40: a bounded wait (a poll with a deadline) ends by itself when it is let run
            out("\n      The script is waiting in a loop. Running it again and letting its waits run out ...")
            cfg = cfg + list(PATIENCE_CFG)
            continue
        if not res["ok"]:
            give_up()
            out("\n[!] " + (LOW_MEMORY if res.get("low_memory") else
                            "No dump: the offline run captured no VM functions (see the lines above)."))
            why = None if res.get("low_memory") else explain_stop(script, w.lines)
            if why:
                out("    " + why.replace("\n", "\n    "))
            return 1
        if not w.is151 and not a.any_version:
            give_up()
            out("\n[!] " + not_151_message(script, label))
            return 2
        p = engine.step_paths(script, details)
        if not dump_protos(p["dump"]):
            give_up()
            out("\n[!] " + EMPTY_DUMP)
            why = explain_stop(script, w.lines)
            if why:
                out("    " + why.replace("\n", "\n    "))
            return 1
        if (not tried_game and not has_cfg(cfg, "game_id") and not has_cfg(cfg, "place_id")
                and run_status(w.lines) is None and not cancel.is_set()):
            chk = find_game_check_dump(p["dump"])
            if chk:
                tried_game = True
                cfg, text = as_game(cfg, chk)
                out("\n      " + text)
                continue
        zpath = os.path.join(out_dir, stem + DUMP_EXT)
        man = pack_dump(script, p["dump"], res["files"], zpath, w.is151)
        note(folder=out_dir, dump=zpath, protos=man["protos"], tables=man["tables"])
        if os.path.isfile(p["info"]):
            os.remove(p["info"])        # (its "next step" text is about the separate tools)
        out("      -> %s (%d VM functions, %d tables)" % (os.path.basename(zpath), man["protos"], man["tables"]))

        trace_path = None
        if not a.no_trace:
            out("\n[2/3] Trace: what the script does when it runs ...")
            tr = engine.run_step("trace", script, out_dir, base, log=Watch(cancel, True, False), cancel=cancel)
            if tr["ok"]:
                note(trace=tr["result"])
                trace_path = tr["result"]
            out("      -> %s" % (os.path.basename(tr["result"]) + " (" + tr["summary"] + ")" if tr["ok"]
                                  else "no trace this time (the lift goes on)"))
        else:
            out("\n[2/3] Trace: skipped (--no-trace)")

        out("\n[3/3] Lift (15.1 settings: budget %ds, %d rounds). A big script takes from minutes to an hour ..."
            % (a.budget, a.rounds))
        opts = dict(base, devirt_budget=a.budget, devirt_rounds=a.rounds, dump=p["dump"],
                    env=step_env(a))
        if cancel.is_set():
            out("\n[!] stopped")
            return 1
        wl = Watch(cancel, True, True)
        res = engine.run_step("lift", script, out_dir, opts, log=wl, cancel=cancel)
        # the lifter's side files go to details\ (the folder's top level is what the user came for)
        tidy_details(engine.step_paths(script, out_dir), out_dir, details, stem)
        # Round 40: a script that only checked which game it is in and stopped: once more, as
        # the game it asks for (with what app/profiles151 knows about that game).
        # Round 64: fire not only for a tiny lift (<=3 fn) but whenever the run DIED on a check
        # -- a hub runs its anti-tamper/GUI setup (many functions) before a `game.PlaceId` lock,
        # so the id lives in a lazy constant the trace never reached; a full lift as that game
        # decodes what sat behind the lock. tried_game caps it at one extra pass.
        small = ((res.get("metrics") or {}).get("functions") or 0) <= 3
        lift_stop = run_status(wl.lines)
        errored = bool(lift_stop) and not lift_stop.startswith("stopped in an endless loop")
        if ((small or errored) and not tried_game and not has_cfg(cfg, "game_id")
                and not has_cfg(cfg, "place_id") and not cancel.is_set()):
            try:
                parts = [os.path.join(details, f) for f in sorted(os.listdir(details)) if ".round" in f]
            except OSError:
                parts = []
            chk = find_game_check(([res["result"]] if res.get("result") else []) + parts)
            if chk:
                tried_game = True
                cfg, text = as_game(cfg, chk)
                out("\n" + text.replace("\n      ", "\n"))
                continue
        break
    rc = finish_lift(res, show=False, script=script, lines=w.lines + wl.lines, trace=trace_path)
    out("\nFolder:  %s" % out_dir)
    for f in sorted(os.listdir(out_dir)):
        q = os.path.join(out_dir, f)
        out("   %-34s %s" % (f + ("\\" if os.path.isdir(q) else ""),
                             "" if os.path.isdir(q) else "%.1f MB" % (os.path.getsize(q) / 1e6)))
    show_in_folder(res["result"] or zpath)
    return rc


# --------------------------------------------------------------------------- entry

SUBCOMMANDS = ("dump", "trace", "lift", "dumper")


def main(kind, argv=None, exe=None, pypy=False):
    import argparse
    argv = list(sys.argv[1:] if argv is None else argv)
    if kind == "all" and argv and argv[0] in SUBCOMMANDS:
        # Luraph151.exe dump|trace|lift|dumper FILE: one stage, as with deobf-cli.exe
        sub, rest = argv[0], argv[1:]
        name = "Luraph151.exe " + sub
        if sub == "dump":
            return main("dump", rest, name, True)
        if sub == "dumper":
            return main("dump", ["--roblox"] + rest, name, True)
        if sub == "trace":
            return main("lift", ["--trace"] + rest, name, True)
        return main("lift", rest, name, True)
    exe = exe or ("Luraph151.exe" if kind == "all" else "Luraph151-%s.exe" % kind.capitalize())
    ap = argparse.ArgumentParser(prog=exe, epilog="Double click: a file dialog opens. Or drop a file on the exe.")
    if kind == "all":
        ap.description = ("Luraph 15.1, everything in one go: dumps, traces and lifts the script into a NAME-151 "
                          "folder next to it (NAME.deobf.luau = the code, NAME.trace.luau, NAME%s). "
                          "One stage only: %s dump|trace|lift|dumper FILE (add -h for its options)."
                          % (DUMP_EXT, exe))
        ap.add_argument("inputs", nargs="*", help="Luraph 15.1 script(s), or dump file(s) to lift")
        ap.add_argument("--no-trace", action="store_true", help="skip the behaviour trace")
        ap.add_argument("--budget", type=int, default=3600, help="seconds per lifting stage (default 3600)")
        ap.add_argument("--rounds", type=int, default=4, help="lift + constant rounds (default 4)")
        ap.add_argument("--env", action="append", default=[], metavar="KEY=VALUE", help="DEVIRT_*/DEOB_* switch")
        ap.set_defaults(trace=False, dump=None)
    elif kind == "dump":
        ap.description = ("Runs a Luraph 15.1 script offline and writes NAME%s next to it: one file with "
                          "everything Luraph151-Lift.exe needs." % DUMP_EXT)
        ap.add_argument("inputs", nargs="*", help="Luraph 15.1 script(s)")
        ap.add_argument("--roblox", action="store_true",
                        help="instead: write NAME.dumper.lua, a build of the script that dumps itself when it "
                             "is run inside Roblox (for scripts the offline run cannot finish)")
    else:
        ap.description = ("Lifts a Luraph 15.1 script to NAME.deobf.luau (in a NAME-lift151 folder next to "
                          "the input). The input is the script, or a NAME%s of Luraph151-Dump.exe." % DUMP_EXT)
        ap.add_argument("inputs", nargs="*", help="script(s) or dump file(s)")
        ap.add_argument("--trace", action="store_true", help="behaviour trace only (fast, no lift)")
        ap.add_argument("--dump", metavar="PROTOS_JSON",
                        help="with a script: lift this NAME.protos.json, written inside Roblox by the dumper "
                             "build (Luraph151-Dump.exe --roblox), instead of running the script offline")
        ap.add_argument("--budget", type=int, default=3600, help="seconds per lifting stage (default 3600)")
        ap.add_argument("--rounds", type=int, default=4, help="lift + constant rounds (default 4)")
        ap.add_argument("--env", action="append", default=[], metavar="KEY=VALUE", help="DEVIRT_*/DEOB_* switch")
    ap.add_argument("-o", "--out", help="output folder")
    ap.add_argument("--any-version", action="store_true", help="do not refuse a script without the 15.1 layout")
    ap.add_argument("--max-mem", type=int, metavar="MB", help="memory cap (default: 60%% of the RAM)")
    ap.add_argument("--cfg", action="append", default=[], metavar="KEY=VALUE", help="runtime option (deob.py --cfg)")
    ap.add_argument("--no-pause", action="store_true", help="never wait for Enter at the end")
    a = ap.parse_args(argv)
    kill_children_on_exit()
    sweep_stale_temp()
    out("%s  (tool %s)  -  offline, nothing is sent anywhere" % (NAMES[kind], tool_version()))
    out("-" * 72)
    inputs = list(a.inputs)
    if not inputs:
        picked = pick_file("%s: choose the Luraph 15.1 script%s" % (NAMES[kind], "" if kind == "dump" else " or a dump"),
                           kind != "dump")
        if not picked:
            out("No file chosen. Drop a script on %s, or run: %s FILE" % (exe, exe))
            if not a.no_pause:
                pause()
            return 1
        inputs = [picked]
    interp = set_interpreter("lift" if pypy or kind == "all" else kind)
    rc = 0
    for n, inp in enumerate(inputs):
        if n:
            out("")
            out("-" * 72)
        if not os.path.isfile(inp):
            out("[!] no such file: " + inp)
            rc = rc or 1
            continue
        t0 = time.time()
        try:
            r = do_dump(inp, a.out, a) if kind == "dump" else do_all(inp, a.out, a) if kind == "all" \
                else do_lift(inp, a.out, a)
        except KeyboardInterrupt:
            out("\n[!] stopped")
            r = 1
        except Exception as ex:  # noqa: BLE001 - show it and keep the window open
            import traceback
            out("\n[!] internal error: %s: %s" % (type(ex).__name__, ex))
            out(traceback.format_exc())
            r = 1
        out("(%s, %s)" % (time.strftime("%M min %S s", time.gmtime(time.time() - t0)) if time.time() - t0 < 3600
                           else "%.1f h" % ((time.time() - t0) / 3600), interp))
        rc = rc or r
    if not a.no_pause:
        pause()
    return rc
