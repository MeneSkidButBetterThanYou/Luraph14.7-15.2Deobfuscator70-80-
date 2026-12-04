"""What goes into the Luraph151 exes (used by Luraph151.spec and build151.py).

An allow-list, not "the folder minus some things": the tree also holds samples, run outputs
and notes that must never be shipped."""
import os

SKIP_TOP = {"Deobfuscator.py", "updater.py", "build_luau.py", "gen_roblox.py", "gen_unicode.py"}
EXTRA = ("app/__init__.py", "app/engine.py", "app/tool151.py",
         "tools/__init__.py", "tools/make_dumper.py", "tools/dumper_rt.luau", "tools/join_dump.py",
         "research/compile_check.py",        # (driver._compile_lift: every lift is validated with it)
         "bin/luau.exe", "bin/luau-ast.exe")
APP_ONLY = ("app/server151.py", "app/ui151.html")       # Luraph151-App.exe: the window


# The dump exe gets only what making a dump loads (measured with output/round35/closure.py on
# --detect, --dump-only and --make-dumper runs, plus the trace renderers a failed run falls
# back to). The lifter itself stays out of it: obfuscators/luraph_v15/devirt.py, luasym.py,
# the back end passes (ir, structure, loops, cff, codegen, idioms, packs, spill, ...) and the
# other plugins' internals. Somebody who is handed only the dump exe does not get the lifter.
DUMP_ONLY = ("VERSION", "deob.py", "harness.py", "traceout.py", "tidy.py", "fold.py", "spacing.py", "localfuncs.py",
             "fsutil.py", "lexer.py", "backend.py",
             "envlog.luau", "unicode_data.luau", "roblox_api.luau", "datatypes.luau",
             "obfuscators/__init__.py", "obfuscators/base.py", "obfuscators/generic.py",
             "obfuscators/luraph_v14/__init__.py",
             "obfuscators/luraph_v15/__init__.py", "obfuscators/luraph_v15/driver.py",
             "obfuscators/luraph_v15/vmmap.py",
             "app/__init__.py", "app/engine.py", "app/tool151.py",
             "tools/__init__.py", "tools/make_dumper.py", "tools/dumper_rt.luau", "tools/join_dump.py",
             "bin/luau.exe", "bin/luau-ast.exe")


def profile_files(root):
    """app/profiles151/<GameId>.json + .lua: what is known about a game's state (Round 40);
    both exes that run the script need them."""
    d = os.path.join(root, "app", "profiles151")
    if not os.path.isdir(d):
        return []
    return [(os.path.join(d, f), os.path.join("deobf", "app", "profiles151"))
            for f in sorted(os.listdir(d)) if f.endswith((".json", ".lua"))]


def platform_files(root):
    """deobf/platforms/*.luau: the --cfg platform=<name> environment stubs (FiveM, GMod).
    Data-only prelude snippets, so the dump exe may carry them too (no lifter import)."""
    d = os.path.join(root, "platforms")
    if not os.path.isdir(d):
        return []
    return [(os.path.join(d, f), os.path.join("deobf", "platforms"))
            for f in sorted(os.listdir(d)) if f.endswith(".luau")]


def tool_files(root, kind="lift"):
    """[(file, folder inside the bundle)] for the lift exe (everything) or the dump exe"""
    if kind == "dump":
        files = profile_files(root)
        for rel in DUMP_ONLY:
            p = os.path.join(root, *rel.split("/"))
            if not os.path.isfile(p):
                raise SystemExit("missing tool file: " + p)
            files.append((p, os.path.normpath(os.path.join("deobf", os.path.dirname(rel)))))
        return files + platform_files(root)
    files = []
    for f in sorted(os.listdir(root)):
        p = os.path.join(root, f)
        if os.path.isfile(p) and ((f.endswith(".py") and f not in SKIP_TOP) or f.endswith(".luau") or f == "VERSION"):
            files.append((p, "deobf"))
    for d, subdirs, fs in os.walk(os.path.join(root, "obfuscators")):
        subdirs[:] = sorted(s for s in subdirs if s not in ("__pycache__", "probes"))
        for f in sorted(fs):
            if f.endswith((".py", ".luau", ".txt")):
                files.append((os.path.join(d, f), os.path.join("deobf", os.path.relpath(d, root))))
    # the window exe also needs its server and page (kind "app")
    for rel in EXTRA + (APP_ONLY if kind == "app" else ()):
        p = os.path.join(root, *rel.split("/"))
        if not os.path.isfile(p):
            raise SystemExit("missing tool file: " + p)
        files.append((p, os.path.join("deobf", os.path.dirname(rel))))
    return files + profile_files(root) + platform_files(root)
