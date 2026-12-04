"""Auto-update for Deobfuscator.exe (this file is updated together with the code).

The exe calls check() at start. It looks for project zips
(luraph-project-*.zip, deobf-update*.zip) next to the exe, in Downloads and
on the Desktop (plus folders listed in update-folders.txt next to the exe),
and installs the one with the HIGHEST version into deobf\\ next to the exe
when it is newer than the code in use. It never downgrades. The previous
code is kept in deobf.old\\ (`deobf-cli.exe --rollback` puts it back).

Version of a zip: its VERSION file, else the highest CHANGES-roundN.md or
"roundN" in the file name. update-url.txt (a zip URL) is downloaded at most
once an hour and handled like a dropped zip.
"""
import glob
import hashlib
import os
import re
import shutil
import time
import zipfile

PATTERNS = ("luraph-project-*.zip", "deobf-update*.zip")


def _vt(v):
    """'16.2' -> (16, 2); unknown -> ()"""
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3])


def folder_version(d):
    p = os.path.join(d, "VERSION")
    if os.path.isfile(p):
        try:
            return open(p, encoding="utf-8").read().strip()
        except OSError:
            pass
    rounds = [int(m.group(1)) for f in glob.glob(os.path.join(d, "CHANGES-round*.md"))
              for m in [re.search(r"round(\d+)", os.path.basename(f))] if m]
    return str(max(rounds)) if rounds else ""


def zip_version(zpath):
    try:
        with zipfile.ZipFile(zpath) as z:
            names = z.namelist()
            for n in names:
                if n.split("/")[-1] == "VERSION" and n.count("/") <= 1:
                    return z.read(n).decode("utf-8", "replace").strip()
            rounds = [int(m.group(1)) for n in names
                      for m in [re.search(r"CHANGES-round(\d+)\.md$", n)] if m]
            if rounds:
                return str(max(rounds))
    except (OSError, zipfile.BadZipFile):
        return ""
    m = re.search(r"round(\d+)", os.path.basename(zpath))
    return m.group(1) if m else ""


def search_dirs(base):
    home = os.path.expanduser("~")
    dirs = [base, os.path.join(home, "Downloads"), os.path.join(home, "Desktop"),
            os.path.join(home, "OneDrive", "Desktop")]
    extra = os.path.join(base, "update-folders.txt")
    if os.path.isfile(extra):
        for line in open(extra, encoding="utf-8", errors="replace"):
            line = line.strip().strip('"')
            if line and not line.startswith("#"):
                dirs.append(line)
    seen, out = set(), []
    for d in dirs:
        k = os.path.normcase(os.path.abspath(d))
        if k not in seen and os.path.isdir(d):
            seen.add(k)
            out.append(d)
    return out


def _download(base, log):
    url_file = os.path.join(base, "update-url.txt")
    if not os.path.isfile(url_file):
        return
    url = open(url_file, encoding="utf-8").read().strip()
    last = os.path.join(base, ".update-checked")
    if not url or (os.path.isfile(last) and time.time() - os.path.getmtime(last) < 3600):
        return
    import urllib.request
    with open(last, "w") as f:
        f.write(url)
    dst = os.path.join(base, "deobf-update-download.zip")
    tmp = dst + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "Deobfuscator-updater"})
    with urllib.request.urlopen(req, timeout=15) as r, open(tmp, "wb") as f:
        f.write(r.read())
    h = hashlib.sha1(open(tmp, "rb").read()).hexdigest()
    prev = open(dst + ".sha1").read().strip() if os.path.isfile(dst + ".sha1") else ""
    if h != prev:
        os.replace(tmp, dst)
        with open(dst + ".sha1", "w") as f:
            f.write(h)
        log("[*] downloaded an update from %s" % url)
    else:
        os.remove(tmp)


def _sane(folder):
    """the unpacked code must at least compile (deob.py, the app, this updater)"""
    for rel in ("deob.py", "harness.py", os.path.join("app", "server.py"), os.path.join("app", "engine.py")):
        p = os.path.join(folder, rel)
        if not os.path.isfile(p):
            return "missing " + rel
        try:
            compile(open(p, encoding="utf-8").read(), p, "exec")
        except SyntaxError as e:  # noqa: PERF203
            return "%s: %s" % (rel, e)
    return None


def install(zpath, base, log=print):
    new, cur, old = (os.path.join(base, n) for n in ("deobf.new", "deobf", "deobf.old"))
    shutil.rmtree(new, ignore_errors=True)
    with zipfile.ZipFile(zpath) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        tops = {n.split("/", 1)[0] for n in names}
        strip = len(tops) == 1 and all("/" in n for n in names)
        for n in names:
            rel = n.split("/", 1)[1] if strip else n
            parts = rel.split("/")
            if not rel or "__pycache__" in parts or rel.startswith(("dist/", "build/", "output/")):
                continue
            dst = os.path.join(new, *parts)
            if not os.path.abspath(dst).startswith(os.path.abspath(new) + os.sep):
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with z.open(n) as src, open(dst, "wb") as out:
                shutil.copyfileobj(src, out)
    bad = _sane(new)
    if bad:
        shutil.rmtree(new, ignore_errors=True)
        log("[!] update %s is broken (%s), not installed" % (os.path.basename(zpath), bad))
        return False
    if not os.path.isfile(os.path.join(new, "VERSION")):
        with open(os.path.join(new, "VERSION"), "w", encoding="utf-8") as f:
            f.write(zip_version(zpath) + "\n")
    # keep the user's own files from the old folder (bin\ extras, settings)
    if os.path.isdir(os.path.join(cur, "bin")):
        for f in os.listdir(os.path.join(cur, "bin")):
            s, d = os.path.join(cur, "bin", f), os.path.join(new, "bin", f)
            if os.path.isfile(s) and not os.path.exists(d):
                os.makedirs(os.path.dirname(d), exist_ok=True)
                shutil.copy2(s, d)
    if os.path.isdir(cur):
        shutil.rmtree(old, ignore_errors=True)
        os.replace(cur, old)
    os.replace(new, cur)
    with open(os.path.join(cur, ".installed-from"), "w", encoding="utf-8") as f:
        f.write(os.path.abspath(zpath))
    log("[+] updated to version %s (from %s)" % (folder_version(cur), zpath))
    return True


def rollback(base, log=print):
    cur, old = os.path.join(base, "deobf"), os.path.join(base, "deobf.old")
    if not os.path.isdir(old):
        if not os.path.isdir(cur):
            log("[!] nothing to roll back to")
            return False
        # first update: go back to the copy bundled with the exe
        ver = folder_version(cur)
        shutil.rmtree(cur, ignore_errors=True)
        with open(os.path.join(base, ".update-skip"), "w", encoding="utf-8") as f:
            f.write(ver + "\n")
        log("[+] rolled back to the code bundled with the exe")
        return True
    tmp = os.path.join(base, "deobf.rb")
    shutil.rmtree(tmp, ignore_errors=True)
    if os.path.isdir(cur):
        os.replace(cur, tmp)
    os.replace(old, cur)
    if os.path.isdir(tmp):
        os.replace(tmp, old)
    # do not reinstall the zip we just rolled back from
    with open(os.path.join(base, ".update-skip"), "w", encoding="utf-8") as f:
        f.write(folder_version(old) + "\n")
    log("[+] rolled back to version %s" % folder_version(cur))
    return True


def newest_zip(base):
    best = None
    for d in search_dirs(base):
        for pat in PATTERNS:
            for z in glob.glob(os.path.join(d, pat)):
                v = _vt(zip_version(z))
                if v and (best is None or (v, os.path.getmtime(z)) > (best[0], best[2])):
                    best = (v, z, os.path.getmtime(z))
    return best


def current_version(base, bundled):
    cur = os.path.join(base, "deobf")
    if os.path.isfile(os.path.join(cur, "deob.py")):
        return folder_version(cur)
    return folder_version(bundled)


def check(base, bundled, log=print):
    """install a newer zip if there is one; never fatal. -> installed version or None"""
    try:
        try:
            _download(base, log)
        except Exception as e:  # noqa: BLE001 - offline is fine
            log("[!] update download failed: %s" % e)
        best = newest_zip(base)
        if not best:
            return None
        have = _vt(current_version(base, bundled))
        skip = os.path.join(base, ".update-skip")
        if os.path.isfile(skip) and _vt(open(skip).read()) >= best[0]:
            return None
        if best[0] > have:
            log("[*] found version %s in %s (running %s)" % (".".join(map(str, best[0])), best[1],
                                                              ".".join(map(str, have)) or "?"))
            if install(best[1], base, log):
                return best[0]
    except Exception as e:  # noqa: BLE001 - an update problem must not stop the app
        log("[!] update check failed: %s" % e)
    return None


def pending(base, bundled):
    """a newer zip appeared while the app runs -> its version text, else ''"""
    try:
        best = newest_zip(base)
        if best and best[0] > _vt(current_version(base, bundled)):
            return ".".join(map(str, best[0]))
    except Exception:  # noqa: BLE001
        pass
    return ""
