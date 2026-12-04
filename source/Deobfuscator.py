"""Deobfuscator app entry point.

  Deobfuscator.exe                      open the app window
  deobf-cli.exe FILE... [-o DIR]        adaptive deobfuscation from a terminal (see app/engine.py)
  deobf-cli.exe dump FILE [-o DIR]      one stage: run offline, save the dump (app/engine.py STEPS)
  deobf-cli.exe trace FILE [-o DIR]     one stage: behaviour trace only
  deobf-cli.exe lift FILE [-o DIR]      one stage: lift the saved dump (or --dump X.protos.json)
  deobf-cli.exe dumper FILE [-o DIR]    write the build that dumps inside real Roblox
  deobf-cli.exe --serve [--port N]      UI server only (open the printed URL in a browser)
  deobf-cli.exe --update ZIP            install a project zip as the code the exe runs
  deobf-cli.exe --rollback              go back to the previous code (deobf.old)
  (internal) --worker SCRIPT ARGS...    run a tool script (deob.py) inside the bundled Python

Auto-update (updater.py, updated together with the code): at start the exe
installs the highest-version luraph-project-*.zip found next to it, in
Downloads or on the Desktop, if it is newer than the code in use (never older).

Updating without rebuilding the exe: the exe runs the deobfuscator code from
`deobf\\` next to it when that folder has a deob.py, else the copy bundled at
build time. Put a project zip (luraph-project-*.zip or deobf-update*.zip)
next to the exe and start it: the newest one is unpacked into `deobf\\`
(once; the old folder is kept as `deobf.old\\`). `update-url.txt` next to the
exe with the URL of such a zip (e.g. a GitHub branch archive
https://github.com/USER/REPO/archive/refs/heads/main.zip) makes it download a
new version at start, at most once an hour. DEOBF_SOURCE=folder overrides all.
"""
import os
import runpy
import sys


def _app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _bundled_dir():
    if getattr(sys, "frozen", False):
        return os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)), "deobf")
    return os.path.dirname(os.path.abspath(__file__))


def _log(msg):
    try:
        print(msg, file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001 - windowed exe without a console
        pass


def _install_zip(zpath, base):
    """Unpack a project zip into base/deobf (atomic swap). -> True if installed."""
    import shutil
    import zipfile
    new, cur, old = (os.path.join(base, n) for n in ("deobf.new", "deobf", "deobf.old"))
    shutil.rmtree(new, ignore_errors=True)
    with zipfile.ZipFile(zpath) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        tops = {n.split("/", 1)[0] for n in names}
        strip = len(tops) == 1 and all("/" in n for n in names)
        for n in names:
            rel = n.split("/", 1)[1] if strip else n
            if not rel or "__pycache__" in rel.split("/") or rel.startswith(("dist/", "build/")):
                continue
            dst = os.path.join(new, *rel.split("/"))
            if not os.path.abspath(dst).startswith(os.path.abspath(new) + os.sep):
                continue        # (no paths outside the folder)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with z.open(n) as src, open(dst, "wb") as out:
                shutil.copyfileobj(src, out)
    if not os.path.isfile(os.path.join(new, "deob.py")):
        shutil.rmtree(new, ignore_errors=True)
        _log("[!] update %s: no deob.py inside, ignored" % os.path.basename(zpath))
        return False
    if os.path.isdir(cur):
        shutil.rmtree(old, ignore_errors=True)
        os.replace(cur, old)
    os.replace(new, cur)
    _log("[+] installed %s into %s" % (os.path.basename(zpath), cur))
    return True


def _stamp(path):
    st = os.stat(path)
    return "%s|%d|%d" % (os.path.basename(path), st.st_size, int(st.st_mtime))


def _check_updates(base):
    """Install the newest dropped zip / download update-url.txt (never fatal)."""
    import glob
    import time
    marker = os.path.join(base, "deobf", ".installed-from")
    try:
        url_file = os.path.join(base, "update-url.txt")
        if os.path.isfile(url_file):
            url = open(url_file, encoding="utf-8").read().strip()
            last = os.path.join(base, ".update-checked")
            if url and (not os.path.isfile(last) or time.time() - os.path.getmtime(last) > 3600):
                import urllib.request
                with open(last, "w") as f:
                    f.write(url)
                dst = os.path.join(base, "deobf-update-download.zip")
                tmp = dst + ".part"
                req = urllib.request.Request(url, headers={"User-Agent": "Deobfuscator-updater"})
                with urllib.request.urlopen(req, timeout=15) as r, open(tmp, "wb") as f:
                    f.write(r.read())
                import hashlib
                h = hashlib.sha1(open(tmp, "rb").read()).hexdigest()
                prev = open(dst + ".sha1").read().strip() if os.path.isfile(dst + ".sha1") else ""
                if h != prev:
                    os.replace(tmp, dst)
                    with open(dst + ".sha1", "w") as f:
                        f.write(h)
                else:
                    os.remove(tmp)
        zips = glob.glob(os.path.join(base, "luraph-project-*.zip")) + \
            glob.glob(os.path.join(base, "deobf-update*.zip"))
        if not zips:
            return
        z = max(zips, key=os.path.getmtime)
        done = open(marker, encoding="utf-8").read().strip() if os.path.isfile(marker) else ""
        if done == _stamp(z):
            return
        if _install_zip(z, base):
            with open(marker, "w", encoding="utf-8") as f:
                f.write(_stamp(z))
    except Exception as ex:  # noqa: BLE001 - an update problem must not stop the app
        _log("[!] update check failed: %s" % ex)


def _updater():
    """updater.py from the installed code (deobf\\), else the bundled one, else None"""
    import importlib.util
    for d in (os.path.join(_app_dir(), "deobf"), _bundled_dir()):
        p = os.path.join(d, "updater.py")
        if os.path.isfile(p):
            try:
                spec = importlib.util.spec_from_file_location("deobf_updater", p)
                m = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(m)
                return m
            except Exception as ex:  # noqa: BLE001 - try the next copy
                _log("[!] updater in %s does not load: %s" % (d, ex))
    return None


def _tool_dir():
    env = os.environ.get("DEOBF_SOURCE")
    if env and os.path.isfile(os.path.join(env, "deob.py")):
        return env
    ext = os.path.join(_app_dir(), "deobf")
    if getattr(sys, "frozen", False) and os.path.isfile(os.path.join(ext, "deob.py")):
        return ext
    return _bundled_dir()


def main():
    argv = sys.argv[1:]
    if argv[:1] == ["--worker"]:
        script = argv[1]
        sys.argv = [script] + argv[2:]
        sys.path.insert(0, os.path.dirname(script))
        os.chdir(os.path.dirname(script))
        runpy.run_path(script, run_name="__main__")
        return 0
    up = _updater()
    if argv[:1] == ["--update"] and len(argv) > 1:
        if up:
            return 0 if up.install(argv[1], _app_dir(), _log) else 1
        return 0 if _install_zip(argv[1], _app_dir()) else 1
    if argv[:1] == ["--rollback"]:
        return 0 if up and up.rollback(_app_dir(), _log) else 1
    if getattr(sys, "frozen", False) and not os.environ.get("DEOBF_NO_UPDATE"):
        if up:
            up.check(_app_dir(), _bundled_dir(), _log)
        else:
            _check_updates(_app_dir())
    tool = _tool_dir()
    os.environ["DEOBF_TOOL"] = tool             # (engine.TOOL: where deob.py and bin\ are)
    os.environ["DEOBF_APP_DIR"] = _app_dir()    # (deob.py looks for a bundled PyPy here)
    os.environ["DEOBF_BUNDLED"] = _bundled_dir()
    _log("[*] deobfuscator code: %s" % (tool if tool != _bundled_dir() else "bundled with the exe"))
    sys.path.insert(0, tool)
    try:
        from app import server, engine  # noqa: F401
    except Exception as ex:  # noqa: BLE001 - a broken update: fall back to the bundled code
        if tool == _bundled_dir():
            raise
        _log("[!] code in %s does not load (%s); using the bundled copy" % (tool, ex))
        sys.path.remove(tool)
        for m in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
            del sys.modules[m]
        tool = _bundled_dir()
        os.environ["DEOBF_TOOL"] = tool
        sys.path.insert(0, tool)
    if argv[:1] == ["--serve"] or not argv:
        from app import server
        port = int(argv[argv.index("--port") + 1]) if "--port" in argv else 0
        server.serve(port, open_window=not argv)
        return 0
    from app import engine
    return engine.main(argv)


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        import multiprocessing
        multiprocessing.freeze_support()
    sys.exit(main())
