# PyInstaller spec (Round 35b): two ONE-FILE console exes for Luraph 15.1
#   Luraph151-Dump.exe   offline dump only (no PyPy, no need for one)
#   Luraph151-Lift.exe   dump + lift, with PyPy packed inside as pypy.zip
# Do not run this directly: python packaging151/build151.py prepares pypy.zip and calls it.
import ast, importlib.util, os, sys

# the tree to pack: this one, or a frozen copy of it (build151.py --root, see snapshot151.py)
ROOT = os.environ.get("L151_ROOT") or os.path.abspath(os.path.join(SPECPATH, ".."))
BUILD = os.environ["L151_BUILD"]                                # folder with pypy.zip / pypy.id

# What goes into the exes: packaging151/filelist.py (an allow-list)
sys.path.insert(0, SPECPATH)
import filelist
files = filelist.tool_files(ROOT, "app")      # (the superset: for the import scan below)

# the tool runs from bundled SOURCE (deob.py through runpy / PyPy), so every stdlib module it
# imports must be frozen into the exe: scan the shipped .py files for imports
mods = set()
for p, _ in files:
    if p.endswith(".py"):
        try:
            tree = ast.parse(open(p, encoding="utf-8", errors="replace").read())
        except SyntaxError:
            continue
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                mods.update(a.name for a in n.names)
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                mods.add(n.module)
hidden = []
for m in sorted(mods):
    if m.split(".")[0] in sys.stdlib_module_names:
        try:
            if importlib.util.find_spec(m) is not None:
                hidden.append(m)
        except (ImportError, ValueError):
            pass
hidden += ["http.server", "runpy", "concurrent.futures", "ctypes", "ctypes.wintypes", "sqlite3", "json", "zlib",
           "lzma", "bz2", "hashlib", "multiprocessing", "platform", "tempfile", "struct", "base64", "zipfile",
           "urllib.request", "urllib.parse", "queue", "threading", "argparse", "shutil", "traceback", "glob",
           "secrets", "webbrowser", "types"]
hidden = sorted(set(hidden))

icon = os.path.join(SPECPATH, "icon.ico")
icon = icon if os.path.isfile(icon) else None
EXCLUDES = ["tkinter", "matplotlib", "numpy", "pandas", "PIL", "pytest", "setuptools", "pip"]


def one_file(kind, extra, name=None, console=True):
    a = Analysis([os.path.join(SPECPATH, "Luraph151%s.py" % kind)], pathex=[],
                 datas=filelist.tool_files(ROOT, kind.lower()) + extra,
                 hiddenimports=hidden, excludes=EXCLUDES, noarchive=False)
    pyz = PYZ(a.pure)
    return EXE(pyz, a.scripts, a.binaries, a.datas, [], name=name or "Luraph151-%s" % kind, console=console,
               icon=icon, upx=False, runtime_tmpdir=None)


PYPY = [(os.path.join(BUILD, "pypy.zip"), "."), (os.path.join(BUILD, "pypy.id"), ".")]
dump_exe = one_file("Dump", [])
lift_exe = one_file("Lift", PYPY)
all_exe = one_file("All", PYPY, "Luraph151")      # Luraph151.exe: dump + trace + lift in one program
app_exe = one_file("App", PYPY, "Luraph151-App", console=False)     # the same with a window
