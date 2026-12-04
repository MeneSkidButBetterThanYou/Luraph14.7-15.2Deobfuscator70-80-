"""Builds the two one-file Luraph 15.1 exes from this tree (Round 35b):

    python packaging151/build151.py [--out FOLDER] [--pypy FOLDER] [--work FOLDER]

  Luraph151-Dump.exe   app/tool151.py "dump": offline dump -> NAME.dump151.zip
  Luraph151-Lift.exe   app/tool151.py "lift": script or NAME.dump151.zip -> NAME.deobf.luau

Needs PyInstaller in the Python that runs this (python -m pip install pyinstaller) and a PyPy
folder (default: ..\\pypy next to this tree, the one the Deobfuscator app ships with). PyPy goes
into the lift exe as one zip without its tests, IDLE, tkinter and pip; the exe unpacks it once
to %LOCALAPPDATA%\\Luraph151.

Default --out: ..\\Luraph151 next to this tree. Default --work: output/build151 (scratch).
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

PYPY_SKIP_DIRS = {"__pycache__", "test", "tests", "idlelib", "ensurepip", "_tkinter", "tkinter", "turtledemo",
                  "site-packages", "include", "libs", "tcl", "lib2to3"}
PYPY_KEEP_TOP = {"pypy3.exe", "libpypy3.11-c.dll", "libffi-8.dll", "license", "readme.rst"}

README_HEAD = """%(title)s (tool version %(ver)s)
%(line)s

ONE file: nothing to install, nothing else to copy. It works offline. The script is run in a
built-in Luau runtime with a stand-in Roblox; its network calls go nowhere.
"""

README_DUMP = """
Luraph151-Dump.exe makes a dump of a Luraph 15.1 script.

  Double click it and pick the script, or drop the script on the exe.
  It writes NAME.dump151.zip next to the script: ONE file holding the script and its dump.
  Takes seconds. Send that file to whoever has Luraph151-Lift.exe.

From a terminal:
  Luraph151-Dump.exe script.lua [-o FOLDER]
  Luraph151-Dump.exe script.lua --roblox     instead: write NAME.dumper.lua to run inside Roblox
                                             (for scripts the offline run cannot finish). That run
                                             writes NAME.protos.json; send it with the script.
"""

README_LIFT = """
Luraph151-Lift.exe turns a Luraph 15.1 script into readable Luau.

  Double click it and pick the script itself, or a NAME.dump151.zip made by Luraph151-Dump.exe
  (or drop either on the exe). It writes a NAME-lift151 folder next to the input with
  NAME.deobf.luau inside. Takes minutes; a big hub script can take an hour.
  The first start unpacks its PyPy once to %%LOCALAPPDATA%%\\Luraph151 (about %(pypy)d MB).

From a terminal:
  Luraph151-Lift.exe script.lua [-o FOLDER]
  Luraph151-Lift.exe script.dump151.zip
  Luraph151-Lift.exe script.lua --dump script.protos.json    a dump written inside Roblox
  Luraph151-Lift.exe script.lua --trace                      fast: only what the script does

What it could not lift is marked in the output: error("devirt: ...") where a block is missing,
"constant not decoded" where a value is missing.
"""

README_ALL = """
Luraph151.exe turns a Luraph 15.1 script into readable Luau, everything in one go.

  Double click it and pick the script (or drop the script on the exe). It makes a NAME-151
  folder next to the script and does three things in a row:
    1. Dump   runs the script offline          -> NAME.dump151.zip (the script and its dump)
    2. Trace  records what the script does     -> NAME.trace.luau
    3. Lift   turns the dump into Luau code    -> NAME.deobf.luau   <- the result
  The dump and the trace take seconds; the lift takes minutes, a big hub script up to an hour.
  The first start unpacks its PyPy once to %%LOCALAPPDATA%%\\Luraph151 (about %(pypy)d MB).

From a terminal:
  Luraph151.exe script.lua [-o FOLDER] [--no-trace]
  Luraph151.exe script.dump151.zip           lift a dump made earlier (here or by Luraph151-Dump.exe)
One stage only, as with deobf-cli.exe:
  Luraph151.exe dump   script.lua            only NAME.dump151.zip
  Luraph151.exe trace  script.lua            only the trace
  Luraph151.exe lift   script.lua            only the lift (no trace, no dump file)
  Luraph151.exe dumper script.lua            write NAME.dumper.lua to run inside Roblox

A script made for one game ("if game.GameId ~= ... then return") is run again as that game by
itself; the tool says so. To set the game yourself: --cfg game_id=NUMBER (or place_id=NUMBER).
A script that asks for a key or a whitelist stops there: the tool says so and lifts what ran.

What it could not lift is marked in the output: error("devirt: ...") where a block is missing,
"constant not decoded" where a value is missing. The tool prints the counts when it is done.
A lift that takes very long (a busy PC) writes its last functions as `state` loops and says
so: close other programs and run it again.
"""

README_APP = """
Luraph151-App.exe is the Luraph 15.1 tool with a window.

  Double click it. A window opens: drop a Luraph 15.1 script on it (or Browse / Paste).
  With "Everything" selected it dumps, traces and lifts the script, shows the progress, and
  lets you read, copy and download the code when it is done. "Dump", "Trace" and "Lift" run
  one stage only. A NAME.dump151.zip can be dropped instead of a script (it is lifted).
  One script runs at a time; the others wait in the queue. Closing the window stops the work.
  Files go to Documents\\Luraph151\\output (changeable under Settings).
  The window is shown by Microsoft Edge or Google Chrome in app mode; without either, the
  page opens in your default browser. It talks only to this PC (127.0.0.1).
  The first start unpacks its PyPy once to %%LOCALAPPDATA%%\\Luraph151 (about %(pypy)d MB).

What it could not lift is marked in the code: error("devirt: ...") where a block is missing,
"constant not decoded" where a value is missing.
"""

README_TAIL = """
Luraph 14.7, 14.8, 14.9, 15.1 and 15.2 (since r53). A script that is not Luraph, or another Luraph version,
is refused with a message saying what it is (--any-version runs it anyway). A dump must be
lifted with the lift tool of the same tool version.

Windows may warn about an unknown publisher (the file is not signed), and an antivirus may
want to scan it on first start, which makes that start slow.

Third-party parts inside: Luau (MIT, Roblox Corporation), %(third)sPython (PSF licence).
"""


def write_readmes(out, ver, pypy_mb):
    for name, title, body, third in (("README-Dump.txt", "Luraph 15.1 Dump", README_DUMP, ""),
                                     ("README-Lift.txt", "Luraph 15.1 Lift", README_LIFT, "PyPy (MIT), "),
                                     ("README-Luraph151.txt", "Luraph 15.1 (all in one)", README_ALL, "PyPy (MIT), "),
                                     ("README-App.txt", "Luraph 15.1 (window)", README_APP, "PyPy (MIT), ")):
        v = {"title": title, "ver": ver, "pypy": pypy_mb, "third": third}
        v["line"] = "=" * len("%(title)s (tool version %(ver)s)" % v)
        with open(os.path.join(out, name), "w", encoding="utf-8", newline="\r\n") as f:
            f.write((README_HEAD + body + README_TAIL) % v)


def make_pypy_zip(pypy, work):
    """work/pypy.zip + work/pypy.id from the PyPy folder (trimmed). -> (files, unpacked MB)"""
    if not os.path.isfile(os.path.join(pypy, "pypy3.exe")):
        sys.exit("no pypy3.exe in %s (pass --pypy FOLDER)" % pypy)
    entries = []
    for d, subdirs, files in os.walk(pypy):
        rel = os.path.relpath(d, pypy)
        subdirs[:] = sorted(s for s in subdirs if s.lower() not in PYPY_SKIP_DIRS)
        for f in sorted(files):
            if rel == "." and f.lower() not in PYPY_KEEP_TOP:
                continue
            if f.endswith((".pyc", ".pyo", ".pdb", ".lib")):
                continue
            p = os.path.join(d, f)
            entries.append((p, f if rel == "." else os.path.join(rel, f).replace(os.sep, "/")))
    h = hashlib.sha1()
    total = 0
    for p, name in entries:
        size = os.path.getsize(p)
        total += size
        h.update(("%s|%d\n" % (name, size)).encode("utf-8"))
    zpath = os.path.join(work, "pypy.zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p, name in entries:
            z.write(p, name)
    with open(os.path.join(work, "pypy.id"), "w", encoding="ascii") as f:
        f.write(h.hexdigest()[:12])
    return len(entries), total >> 20


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=os.path.join(os.path.dirname(ROOT), "Luraph151"))
    ap.add_argument("--pypy", default=os.path.join(os.path.dirname(ROOT), "pypy"))
    ap.add_argument("--work", default=os.path.join(ROOT, "output", "build151"))
    ap.add_argument("--root", default=ROOT,
                    help="the tree to pack (default: this one; a frozen copy from snapshot151.py is safer "
                         "while other sessions edit the tree)")
    ap.add_argument("--only", choices=("dump", "lift", "all", "app"),
                    help="copy only this exe to --out (the others there stay as they are)")
    a = ap.parse_args()
    work = os.path.abspath(a.work)
    os.makedirs(work, exist_ok=True)
    print("[1/3] packing PyPy from %s ..." % a.pypy, flush=True)
    n, mb = make_pypy_zip(os.path.abspath(a.pypy), work)
    print("      %d files, %d MB unpacked, %.1f MB zipped" % (n, mb, os.path.getsize(os.path.join(work, "pypy.zip")) / 1e6))
    print("[2/3] PyInstaller ...", flush=True)
    root = os.path.abspath(a.root)
    env = dict(os.environ, L151_BUILD=work, L151_ROOT=root)
    dist = os.path.join(work, "dist")
    r = subprocess.run([sys.executable, "-m", "PyInstaller", os.path.join(HERE, "Luraph151.spec"), "--noconfirm",
                        "--clean", "--distpath", dist, "--workpath", os.path.join(work, "pyi"), "--log-level", "WARN"],
                       env=env, cwd=work)
    if r.returncode:
        sys.exit("BUILD FAILED (PyInstaller exit %d)" % r.returncode)
    print("[3/3] copying ...", flush=True)
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(root, "VERSION"), encoding="utf-8") as f:
        ver = f.read().strip()
    sys.path.insert(0, ROOT)
    from app import tool151
    for kind, name in (("dump", "Luraph151-Dump.exe"), ("lift", "Luraph151-Lift.exe"), ("all", "Luraph151.exe"),
                       ("app", "Luraph151-App.exe")):
        if a.only and a.only != kind:
            continue
        src = os.path.join(dist, name)
        if not os.path.isfile(src):
            sys.exit("BUILD FAILED: %s was not produced" % src)
        shutil.copyfile(src, os.path.join(out, name))
        print("      %s  %.1f MB" % (os.path.join(out, name), os.path.getsize(src) / 1e6))
    write_readmes(out, "%s-%s" % (ver, tool151.BUILD), mb)
    old = os.path.join(out, "README.txt")
    if os.path.isfile(old):
        os.remove(old)          # (one README per exe now: they are handed out separately)
    # what exactly went in (sha1 of every packed tool file), next to the build's scratch files
    import filelist
    import json
    for kind in ("dump", "lift", "all", "app"):
        if a.only and a.only != kind:
            continue
        man = {}
        for p, dest in filelist.tool_files(root, kind):
            with open(p, "rb") as f:
                man[os.path.join(dest, os.path.basename(p)).replace(os.sep, "/")] = hashlib.sha1(f.read()).hexdigest()
        lst = os.path.join(work, "packed-files-%s.json" % kind)
        with open(lst, "w", encoding="utf-8") as f:
            json.dump(man, f, indent=1, sort_keys=True)
        print("      %s exe: %d tool files packed (list: %s)" % (kind, len(man), lst))
    print("Done: " + out)


if __name__ == "__main__":
    main()
