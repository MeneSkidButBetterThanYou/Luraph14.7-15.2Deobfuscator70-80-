# PyInstaller spec: builds dist/Deobfuscator/ with
#   Deobfuscator.exe  (windowed app)   and   deobf-cli.exe  (console: CLI + pipeline worker)
# Run from the deobf folder:  pyinstaller packaging/Deobfuscator.spec --noconfirm
import ast, importlib.util, os, sys

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
SKIP_DIRS = {".git", "__pycache__", "build", "dist", "packaging", ".work", "output"}

# the tool runs from bundled source (deob.py via runpy), so every stdlib module it imports
# must be frozen into the exe: scan the tree for imports
mods = set()
datas = []
for d, subdirs, files in os.walk(ROOT):
    subdirs[:] = [s for s in subdirs if s not in SKIP_DIRS]
    rel = os.path.relpath(d, ROOT)
    if os.path.normpath(rel) == os.path.normpath("tests/samples"):
        continue    # test inputs: not needed by the app (keeps the exe folder small)
    for f in files:
        p = os.path.join(d, f)
        if f.endswith((".pyc", ".pk", ".pkl")):
            continue
        datas.append((p, os.path.normpath(os.path.join("deobf", rel))))
        if f.endswith(".py"):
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
    top = m.split(".")[0]
    if top in sys.stdlib_module_names:
        try:
            if importlib.util.find_spec(m) is not None:
                hidden.append(m)
        except (ImportError, ValueError):
            pass
hidden += ["http.server", "webbrowser", "runpy", "concurrent.futures", "ctypes", "sqlite3", "json",
           "zlib", "lzma", "bz2", "hashlib", "multiprocessing", "platform", "tempfile", "struct", "base64"]
# Linux helper binaries are useless on Windows: keep only the .exe tools in bin/
if os.name == "nt":
    datas = [(p, t) for p, t in datas if not (os.path.basename(t) == "bin" and not p.lower().endswith((".exe", ".txt", ".dll")))]

a = Analysis([os.path.join(ROOT, "Deobfuscator.py")], pathex=[ROOT], datas=datas,
             hiddenimports=sorted(set(hidden)), excludes=["tkinter", "matplotlib", "numpy", "pandas", "PIL"],
             noarchive=False)
pyz = PYZ(a.pure)
icon = os.path.join(SPECPATH, "icon.ico")
icon = icon if os.path.isfile(icon) else None
gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Deobfuscator", console=False, icon=icon,
          version=os.path.join(SPECPATH, "version.txt"))
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="deobf-cli", console=True, icon=icon,
          version=os.path.join(SPECPATH, "version.txt"))
coll = COLLECT(gui, cli, a.binaries, a.datas, name="Deobfuscator")
