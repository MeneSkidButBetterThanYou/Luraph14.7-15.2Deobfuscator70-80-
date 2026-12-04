"""
Builds bin/luau(.exe) from Luau source with one patch: the vector type's
metatable is left writable (stock Luau freezes it in lveclib.cpp).

In Roblox, Vector3 *is* the native vector type and the engine gives it a
metatable with the Vector3 members (Magnitude, Unit, Dot, Cross, Lerp, ...).
envlog.luau installs the same members on the local VM's vector metatable;
with a stock (frozen) build, `v:Dot(w)` or `v.Magnitude` on a Vector3 value
fails with "attempt to index vector with 'Dot'".

Needs git, cmake and a C++ compiler (MSVC via a developer prompt, or gcc,
e.g. MSYS2's; Ninja is used when installed).
    python deobf/build_luau.py [--tag 0.739] [--src DIR] [--portable]

No compiler installed (a plain Windows box)? A user-local toolchain from pip is
enough: `python -m pip install --user cmake ninja ziglang`, then run this script
again: it uses zig's bundled clang (`zig cc` / `zig c++`) through small wrapper
scripts and the cmake/ninja executables of those packages (no MSVC, no admin).
`--no-zig` disables that fallback. Round 21: the Windows bin/luau.exe had been a
STOCK download (harness.find_luau), which made every 15.1 run trap in the
Vector3 check; the runtime prints a STOCKLUAU marker for that now.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "bin")
REPO = "https://github.com/luau-lang/luau.git"
TAG = "0.739"
FREEZE = "    lua_setreadonly(L, -1, true);\n    lua_pop(L, 1); // pop the metatable\n"
PATCHED = "    // deobf: left writable, envlog.luau adds Roblox's Vector3 members\n    lua_pop(L, 1); // pop the metatable\n"


def run(cmd, cwd=None):
    print("[*] " + " ".join(cmd), file=sys.stderr)
    subprocess.run(cmd, cwd=cwd, check=True)


def patch(src):
    path = os.path.join(src, "VM", "src", "lveclib.cpp")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if PATCHED in text:
        return
    if text.count(FREEZE) != 1:
        sys.exit("[!] lveclib.cpp changed upstream: patch createmetatable() by hand")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text.replace(FREEZE, PATCHED))


CSTACK_MARK = "deobf: harness frames exempt from the C-stack ceiling"


def _sub(path, pairs):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    for old, new in pairs:
        if old not in text:
            sys.exit("[!] %s changed upstream: cannot find %r" % (os.path.basename(path), old[:60]))
        text = text.replace(old, new, 1)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


NARROW_OLD = "\n".join([
    "            if (deobf_is_harness_closure(cl))",
    "                return;",
])
NARROW_NEW = "\n".join([
    "            // Round 31 (--narrow-cstack): a C function counts as harness only",
    "            // when a harness Lua closure called it; the engine's own tostring /",
    "            // pcall called straight from script code keep Roblox's ceiling",
    "            bool exempt = deobf_is_harness_closure(cl);",
    "            if (exempt && cl && cl->isC)",
    "            {",
    "                CallInfo* below = L->ci - 1;",
    "                Closure* bl = (below >= L->base_ci && below->func && ttisfunction(below->func)) ? clvalue(below->func) : nullptr;",
    "                exempt = bl && !bl->isC && deobf_is_harness_closure(bl);",
    "            }",
    "            if (exempt)",
    "                return;",
])


GROW_OLD = "\n".join([
    "        Closure* cl = (L->ci->func && ttisfunction(L->ci->func)) ? clvalue(L->ci->func) : nullptr;",
    "        if (deobf_is_harness_closure(cl))",
    "            return ++L->ci;",
])
GROW_NEW = "\n".join([
    "        Closure* cl = (L->ci->func && ttisfunction(L->ci->func)) ? clvalue(L->ci->func) : nullptr;",
    "        // Round 32 (--narrow-ci): a C frame (pcall, xpcall, ...) is exempt from the",
    "        // CallInfo ceiling only when a harness Lua closure called it; script code at",
    "        // the 20000-frame limit calling pcall(f) overflows like in Roblox",
    "        bool exempt = deobf_is_harness_closure(cl);",
    "        if (exempt && cl && cl->isC)",
    "        {",
    "            CallInfo* below = L->ci - 1;",
    "            Closure* bl = (below >= L->base_ci && below->func && ttisfunction(below->func)) ? clvalue(below->func) : nullptr;",
    "            exempt = bl && !bl->isC && deobf_is_harness_closure(bl);",
    "        }",
    "        if (exempt)",
    "            return ++L->ci;",
])


def patch_narrow_ci(src):
    """Round 32: narrow the C-closure exemption of the CallInfo ceiling (see GROW_NEW)."""
    _sub(os.path.join(src, "VM", "src", "ldo.cpp"), [(GROW_OLD, GROW_NEW)])


def patch_narrow(src):
    """Round 31: narrow the C-closure exemption of patch_cstack (see NARROW_NEW)."""
    _sub(os.path.join(src, "VM", "src", "ldo.cpp"), [(NARROW_OLD, NARROW_NEW)])


def patch_cstack(src):
    """Second patch (Round 21, after the MIT ServerDeadd/luraph-v15-deobfuscator
    fork's build_luau.py): Luraph 15.1 probes the C-stack ceiling (198 nested
    coroutine.wrap calls, then pcall/xpcall/metamethods at the bottom). Roblox's
    engine functions are C functions there, but the harness answers through Lua
    closures (proxies, datatype models), each one a C-call level deeper, so the
    harness overflowed where Roblox does not and the script folded that into its
    key. Closures whose chunk name contains "harness" / "envlog" (and the
    prelude) no longer count against LUAI_MAXCCALLS / the CallInfo ceiling; the
    script's own frames keep the stock limits (19997 recursion / 200 C levels
    are fingerprints 15.1 checks). `--no-cstack-patch` builds without this."""
    ldo = os.path.join(src, "VM", "src", "ldo.cpp")
    with open(ldo, encoding="utf-8") as f:
        if CSTACK_MARK in f.read():
            return
    helper = "\n".join([
        "// " + CSTACK_MARK,
        "static bool deobf_is_harness_closure(Closure* cl)",
        "{",
        "    if (!cl)",
        "        return false;",
        "    if (cl->isC)",
        "        return true;",
        "    if (!cl->l.p || !cl->l.p->source)",
        "        return false;",
        "    const char* s = getstr(cl->l.p->source);",
        "    return strstr(s, \"harness\") != nullptr || strstr(s, \"envlog\") != nullptr ||",
        "           strcmp(s, \"=prelude\") == 0;",
        "}",
        "",
        "CallInfo* luaD_growCI(lua_State* L)",
    ])
    grow_old = "    if (L->size_ci >= hardlimit)\n        luaD_throw(L, LUA_ERRERR); // error while handling stack error"
    grow_new = "\n".join([
        "    if (L->size_ci >= LUAI_MAXCALLS && L->ci >= L->base_ci && L->ci < L->base_ci + L->size_ci + 120)",
        "    {",
        "        Closure* cl = (L->ci->func && ttisfunction(L->ci->func)) ? clvalue(L->ci->func) : nullptr;",
        "        if (deobf_is_harness_closure(cl))",
        "            return ++L->ci;",
        "    }",
        "",
        grow_old,
    ])
    ccall_old = "    if (L->nCcalls == LUAI_MAXCCALLS)\n        luaG_runerror(L, \"C stack overflow\");"
    ccall_new = "\n".join([
        "    if (L->nCcalls == LUAI_MAXCCALLS)",
        "    {",
        "        if (L->ci > L->base_ci)",
        "        {",
        "            Closure* cl = (L->ci->func && ttisfunction(L->ci->func)) ? clvalue(L->ci->func) : nullptr;",
        "            if (deobf_is_harness_closure(cl))",
        "                return;",
        "        }",
        "        luaG_runerror(L, \"C stack overflow\");",
        "    }",
    ])
    _sub(ldo, [
        ("luaM_reallocarray(L, L->base_ci, L->size_ci, newsize, CallInfo, L->memcat);",
         "luaM_reallocarray(L, L->base_ci, L->size_ci + 128, newsize + 128, CallInfo, L->memcat);"),
        ("CallInfo* luaD_growCI(lua_State* L)", helper),
        (grow_old, grow_new),
        (ccall_old, ccall_new),
        # lua_resume accounting: a thread resumed from C starts one level lower.
        # With this the script-visible limits move by one (wrapnest 201 ...),
        # which the driver compensates by running the main chunk one C level
        # deeper (main_direct=false). Round 21: this build + main_direct=false
        # is what makes 15.1's payload key come out right (sample.txt decodes).
        ("    L->baseCcalls = ++L->nCcalls;", "    L->baseCcalls = from ? ++L->nCcalls : 0;"),
        ("    L->nCcalls = oldnCcalls - 1;", "    L->nCcalls = oldnCcalls > 0 ? oldnCcalls - 1 : 0;"),
    ])
    _sub(os.path.join(src, "VM", "src", "lstate.cpp"), [
        ("L1->base_ci = luaM_newarray(L, BASIC_CI_SIZE, CallInfo, L1->memcat);",
         "L1->base_ci = luaM_newarray(L, BASIC_CI_SIZE + 128, CallInfo, L1->memcat);"),
        ("luaM_freearray(L, L1->base_ci, L1->size_ci, CallInfo, L1->memcat);",
         "luaM_freearray(L, L1->base_ci, L1->size_ci + 128, CallInfo, L1->memcat);"),
    ])
    _sub(os.path.join(src, "VM", "src", "ldo.h"), [
        ("#define incr_ci(L) ((L->ci == L->end_ci) ?", "#define incr_ci(L) ((L->ci >= L->end_ci) ?"),
        ("(p) <= L->base_ci + L->size_ci, (char*)(p) - (char*)L->base_ci)",
         "(p) <= L->base_ci + L->size_ci + 128, (char*)(p) - (char*)L->base_ci)"),
        ("(size_t)(n) <= sizeof(CallInfo) * L->size_ci, (CallInfo*)((char*)L->base_ci + (n)))",
         "(size_t)(n) <= sizeof(CallInfo) * (L->size_ci + 128), (CallInfo*)((char*)L->base_ci + (n)))"),
    ])


def _pip_tool(name):
    """cmake / ninja: the one on PATH, else the executable from the pip package
    of that name (user Scripts folder or the package's data/bin), else the name."""
    exe = name + (".exe" if os.name == "nt" else "")
    found = shutil.which(name)
    if found:
        return found
    import sysconfig
    for scheme in (("nt_user",) if os.name == "nt" else ("posix_user",)):
        d = sysconfig.get_path("scripts", scheme=scheme)
        if d and os.path.exists(os.path.join(d, exe)):
            return os.path.join(d, exe)
    try:
        mod = __import__(name)
        for d in (getattr(mod, "BIN_DIR", None), os.path.join(os.path.dirname(mod.__file__), "data", "bin")):
            if d and os.path.exists(os.path.join(d, exe)):
                return os.path.join(d, exe)
    except Exception:
        pass
    return name


def _zig_exe():
    """zig(.exe) of the pip `ziglang` package, or None."""
    try:
        import ziglang
    except Exception:
        return None
    exe = os.path.join(os.path.dirname(ziglang.__file__), "zig.exe" if os.name == "nt" else "zig")
    return exe if os.path.exists(exe) else None


def _zig_wrappers(build, zig):
    """cmake wants plain executables: `zig cc` and friends go through wrappers."""
    os.makedirs(build, exist_ok=True)
    out = {}
    for name, sub in (("cc", "cc"), ("cxx", "c++"), ("ar", "ar"), ("ranlib", "ranlib")):
        if os.name == "nt":
            w = os.path.join(build, "zig-%s.cmd" % name)
            with open(w, "w", newline="") as f:
                f.write("@echo off" + chr(13) + chr(10) + '"%s" %s %%*' % (zig, sub) + chr(13) + chr(10))
        else:
            w = os.path.join(build, "zig-%s.sh" % name)
            with open(w, "w", newline=chr(10)) as f:
                f.write("#!/bin/sh" + chr(10) + 'exec "%s" %s "$@"' % (zig, sub) + chr(10))
            os.chmod(w, 0o755)
        out[name] = w.replace(chr(92), "/")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("--tag", default=TAG, help="Luau release tag (default %(default)s)")
    ap.add_argument("--src", help="existing checkout to use (default: fresh clone in a temp folder)")
    ap.add_argument("--portable", action="store_true",
                    help="gcc: no -march=native (for a binary copied to another machine)")
    ap.add_argument("--no-zig", action="store_true",
                    help="do not fall back to the pip `ziglang` compiler when no C++ compiler is found")
    ap.add_argument("--no-cstack-patch", action="store_true",
                    help="only the vector patch: no harness exemption from the C-stack ceiling "
                         "(Luraph 15.1 payloads then decode with a wrong key, see NOTES Round 21)")
    ap.add_argument("--narrow-cstack", action="store_true",
                    help="Round 31: exempt a C function only when a harness Lua closure called it")
    ap.add_argument("--narrow-ci", action="store_true",
                    help="Round 32: the same narrowing for the CallInfo (20000 frames) ceiling")
    ap.add_argument("--out", help="write the binary here instead of bin/luau(.exe)")
    args = ap.parse_args()
    tmp = None
    src = args.src
    if not src:
        tmp = tempfile.mkdtemp(prefix="luau-build-")
        src = os.path.join(tmp, "luau")
        run(["git", "clone", "-q", "--depth", "1", "--branch", args.tag, REPO, src])
    patch(src)
    if not args.no_cstack_patch:
        patch_cstack(src)
        if args.narrow_cstack:
            patch_narrow(src)
        if args.narrow_ci:
            patch_narrow_ci(src)
    build = os.path.join(src, "build-deobf")
    cmake_exe, ninja_exe = _pip_tool("cmake"), _pip_tool("ninja")
    cfg = [cmake_exe, "-S", src, "-B", build, "-DCMAKE_BUILD_TYPE=Release",
           "-DLUAU_BUILD_TESTS=OFF", "-DLUAU_STATIC_CRT=ON"]
    if os.path.isabs(ninja_exe) or shutil.which("ninja"):
        cfg += ["-G", "Ninja", "-DCMAKE_MAKE_PROGRAM=" + ninja_exe]
    zig = None if (args.no_zig or shutil.which("cl") or shutil.which("g++")) else _zig_exe()
    if zig:
        # pip `ziglang`: clang + lld + libc++ in one package, no install needed
        wrap = _zig_wrappers(build, zig)
        # no FMA contraction, baseline CPU: an FMA build changes math.noise by 1 ULP vs Roblox
        opt = "-O2 -DNDEBUG -ffp-contract=off -mcpu=baseline"
        cfg += ["-DCMAKE_C_COMPILER=" + wrap["cc"], "-DCMAKE_CXX_COMPILER=" + wrap["cxx"],
                "-DCMAKE_AR=" + wrap["ar"], "-DCMAKE_RANLIB=" + wrap["ranlib"],
                "-DCMAKE_C_FLAGS_RELEASE=" + opt, "-DCMAKE_CXX_FLAGS_RELEASE=" + opt,
                "-DCMAKE_EXE_LINKER_FLAGS=-static"]
        print("[*] no C++ compiler on PATH: using the pip ziglang compiler (%s)" % zig, file=sys.stderr)
    elif not shutil.which("cl") and shutil.which("g++"):
        # MinGW/Linux gcc; static so the binary needs no compiler runtime DLLs.
        # Plain -O3 ran the pipeline ~30% slower than the official MSVC build;
        # with -march=native + LTO it is a bit faster (fetched.lua 33 s vs 35 s).
        opt = "-O3 -flto" + ("" if args.portable else " -march=native")
        cfg += ["-DCMAKE_C_COMPILER=gcc", "-DCMAKE_CXX_COMPILER=g++",
                "-DCMAKE_C_FLAGS_RELEASE=%s -DNDEBUG" % opt,
                "-DCMAKE_CXX_FLAGS_RELEASE=%s -DNDEBUG" % opt,
                "-DCMAKE_EXE_LINKER_FLAGS=-static " + opt]
    run(cfg)
    run([cmake_exe, "--build", build, "--config", "Release", "--target", "Luau.Repl.CLI",
         "--parallel"])
    exe = "luau.exe" if os.name == "nt" else "luau"
    for cand in (os.path.join(build, "Release", exe), os.path.join(build, exe)):
        if os.path.exists(cand):
            dest = args.out or os.path.join(BIN, exe)
            os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
            shutil.copy2(cand, dest)
            print("[+] wrote " + dest, file=sys.stderr)
            break
    else:
        sys.exit("[!] built binary not found under " + build)
    if tmp:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
