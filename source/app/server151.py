"""The window of the Luraph 15.1 tool (Round 35d): Luraph151-App.exe.

A local page (127.0.0.1 only, random port, a per-start token on every request) shown in an
Edge / Chrome app window, plus a queue that runs one job at a time through app/tool151.py:
the same dump / trace / lift the command-line Luraph151.exe does.

  mode "all"    dump + trace + lift  -> <output>\\NAME-151\\NAME.deobf.luau, .trace.luau, .dump151.zip
  mode "dump"   dump only            -> <output>\\NAME.dump151.zip
  mode "trace"  trace only           -> <output>\\NAME-trace151\\NAME.trace.luau
  mode "lift"   lift only            -> <output>\\NAME-lift151\\NAME.deobf.luau
A NAME.dump151.zip can be given instead of a script (it is lifted).

Source checkout: python packaging151/Luraph151App.py [--port N] [--no-window]
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

from . import engine, tool151

HERE = os.path.join(engine.TOOL, "app")     # ui151.html lies next to this file (packed as data)
MODES = ("all", "dump", "trace", "lift")
DEFAULTS = {
    "mode": "all",
    "output_dir": "",           # "" = Documents\Luraph151\output
    "budget": 3600,             # the 15.1 settings (deob.py --devirt-budget / --devirt-rounds)
    "rounds": 4,
    "no_trace": False,          # mode "all" without the trace step
    "any_version": False,       # do not refuse a script without the 15.1 layout
}


def data_home():
    docs = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "Documents")
    return os.path.join(docs if os.path.isdir(docs) else os.path.expanduser("~"), "Luraph151")


def config_dir():
    return os.path.join(os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config"), "Luraph151")


class Job:
    _n = 0

    def __init__(self, path, name, mode):
        Job._n += 1
        self.id = Job._n
        self.path, self.name, self.mode = path, name, mode
        self.status = "queued"      # queued running done failed refused cancelled
        self.log = []
        self.cancel = threading.Event()
        self.user_stop = False
        self.started = self.finished = None
        self.step = 0               # mode "all": 1 dump, 2 trace, 3 lift
        self.phase = ""
        self.info = {}              # tool151.note(): result, folder, dump, trace, metrics, ...
        self.size = os.path.getsize(path) if os.path.isfile(path) else 0

    def add_log(self, line):
        self.log.append(line)
        m = re.match(r"\[(\d)/3\] (\w+)", line)
        if m:
            self.step, self.phase = int(m.group(1)), m.group(2).lower()
            return
        m = re.search(r"\[\*\] (tracing .*?\(run \d+\)|devirt round \d+|devirtualizing \(round \d+\)|"
                      r"still lifting \(\d+ min\)|lifting the saved dump)", line)
        if m:
            p = m.group(1)
            self.phase = "tracing " + re.sub(r".*\(", "(", p) if p.startswith("tracing") else p
        elif line.startswith(("Running the script offline", "Tracing", "Lifting", "First start")):
            self.phase = line.split("(")[0].strip(" .").lower()

    def problem(self):
        """The last "[!] ..." message of the log (why a job was refused or failed)."""
        for i in range(len(self.log) - 1, -1, -1):
            if self.log[i].startswith("[!]"):
                out = [self.log[i][3:].strip()]
                for nxt in self.log[i + 1:i + 6]:
                    if not nxt.strip() or nxt.startswith(("(", "[", "Done", "Folder")):
                        break
                    out.append(nxt.strip())
                return " ".join(out)
        return ""

    def view(self):
        el = (self.finished or time.time()) - self.started if self.started else None
        info = self.info
        files = {k: {"name": os.path.basename(info[k]), "size": os.path.getsize(info[k])}
                 for k in ("result", "trace", "dump", "report") if info.get(k) and os.path.isfile(info[k])}
        return {"id": self.id, "name": self.name, "path": self.path, "mode": self.mode, "status": self.status,
                "size": self.size, "step": self.step, "phase": self.phase, "elapsed": el,
                "folder": info.get("folder"), "files": files, "lifted": info.get("lifted"),
                "metrics": info.get("metrics"), "protos": info.get("protos"), "tables": info.get("tables"),
                "problem": self.problem() if self.status in ("failed", "refused") else "",
                "log_len": len(self.log)}


class App:
    def __init__(self):
        self.jobs, self.order = {}, []
        self.lock = threading.RLock()
        self.token = secrets.token_urlsafe(18)
        self.settings = dict(DEFAULTS)
        try:
            with open(os.path.join(config_dir(), "settings.json"), encoding="utf-8") as f:
                self.settings.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass
        if not self.settings.get("output_dir"):
            self.settings["output_dir"] = os.path.join(data_home(), "output")
        self.inbox = os.path.join(data_home(), "inbox")
        self.last_seen = time.time()
        self.wake = threading.Event()
        self.quit = threading.Event()
        self.running = None
        self.interp = None
        threading.Thread(target=self.scheduler, daemon=True).start()

    def save_settings(self, new):
        for k, v in new.items():
            if k not in DEFAULTS:
                continue
            t = type(DEFAULTS[k])
            try:
                v = (v in (True, "true", "1", 1)) if t is bool else t(v)
            except (TypeError, ValueError):
                continue
            if k == "mode" and v not in MODES:
                continue
            if k == "budget":
                v = max(60, min(int(v), 6 * 3600))
            if k == "rounds":
                v = max(1, min(int(v), 200))
            if k == "output_dir":
                v = os.path.abspath(v.strip().strip('"')) if v.strip() else os.path.join(data_home(), "output")
            self.settings[k] = v
        os.makedirs(config_dir(), exist_ok=True)
        with open(os.path.join(config_dir(), "settings.json"), "w", encoding="utf-8") as f:
            json.dump(self.settings, f, indent=1)

    def add(self, path, name=None, mode=None):
        with self.lock:
            j = Job(path, name or os.path.basename(path), mode if mode in MODES else self.settings["mode"])
            self.jobs[j.id] = j
            self.order.append(j.id)
        self.wake.set()
        return j

    def add_bytes(self, name, data, mode=None):
        name = re.sub(r"[^\w.\- ()\[\]]+", "_", os.path.basename(name or "script.lua")) or "script.lua"
        d = os.path.join(self.inbox, time.strftime("%Y%m%d-%H%M%S") + "-%d" % (Job._n + 1))
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        with open(p, "wb") as f:
            f.write(data)
        return self.add(p, name, mode)

    def scheduler(self):
        """One job at a time: a lift is heavy, and two of them fight for the same memory."""
        while not self.quit.is_set():
            self.wake.wait(1.0)
            self.wake.clear()
            with self.lock:
                if self.running is not None:
                    continue
                nxt = next((self.jobs[i] for i in self.order if self.jobs[i].status == "queued"), None)
                if nxt is None:
                    continue
                nxt.status = "running"
                self.running = nxt.id
            threading.Thread(target=self.run_job, args=(nxt,), daemon=True).start()

    def run_job(self, j):
        s = dict(self.settings)
        j.started = time.time()
        tls = tool151._TLS
        tls.sink, tls.cancel, tls.info = j.add_log, j.cancel, j.info
        try:
            if self.interp is None:
                self.interp = tool151.set_interpreter("lift")
            a = SimpleNamespace(out=None, any_version=bool(s["any_version"]), max_mem=None, cfg=[], env=[],
                                budget=int(s["budget"]), rounds=int(s["rounds"]), trace=j.mode == "trace",
                                dump=None, roblox=False, no_trace=bool(s["no_trace"]), no_pause=True)
            base = s["output_dir"]
            is_zip = j.path.lower().endswith(".zip")
            stem = j.name[:-len(tool151.DUMP_EXT)] if j.name.lower().endswith(tool151.DUMP_EXT) else \
                os.path.splitext(j.name)[0] if is_zip else engine.step_stem(j.path)
            os.makedirs(base, exist_ok=True)
            if is_zip and j.mode in ("dump", "trace"):
                j.add_log("[!] %s is a dump file: it can only be lifted (mode Everything or Lift only)." % j.name)
                rc = 2
            elif j.mode == "all" and not is_zip:
                rc = tool151.do_all(j.path, os.path.join(base, stem + "-151"), a)
            elif j.mode == "dump":
                rc = tool151.do_dump(j.path, base, a)
            else:
                rc = tool151.do_lift(j.path, os.path.join(base, stem + ("-trace151" if j.mode == "trace"
                                                                        else "-lift151")), a)
            j.status = "cancelled" if j.user_stop else {0: "done", 2: "refused"}.get(rc, "failed")
        except Exception:  # noqa: BLE001 - a job must never take the window down
            j.add_log("[!] internal error:")
            for line in traceback.format_exc().splitlines():
                j.add_log("    " + line)
            j.status = "cancelled" if j.user_stop else "failed"
        finally:
            tls.sink = tls.cancel = tls.info = None
            j.finished = time.time()
            j.phase = ""
            with self.lock:
                self.running = None
            self.wake.set()

    def busy(self):
        with self.lock:
            return any(self.jobs[i].status in ("running", "queued") for i in self.order)

    def state(self):
        with self.lock:
            return {"version": tool151.tool_version(), "settings": self.settings,
                    "jobs": [self.jobs[i].view() for i in self.order]}


def open_path(p):
    try:
        if os.name == "nt":
            os.startfile(p)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", p])
        else:
            subprocess.Popen(["xdg-open", p])
        return True
    except Exception:  # noqa: BLE001
        return False


def make_handler(app):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json", headers=None):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            elif isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n) if n else b""

        def _allowed(self, q):
            """Only this machine's own page: the Host must be the loopback address (no DNS
            rebinding) and every /api call carries the token the page was served with (no
            other site, and no other local program that merely found the port)."""
            host = self.headers.get("Host", "")
            if not (host.startswith("127.0.0.1:") or host.startswith("localhost:")):
                return False
            if urllib.parse.urlparse(self.path).path in ("/", "/index.html"):
                return True
            tok = self.headers.get("X-Token") or (q.get("t") or [""])[0]
            return secrets.compare_digest(tok, app.token)

        def _job(self, q):
            try:
                return app.jobs.get(int(q.get("id", ["0"])[0]))
            except ValueError:
                return None

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if not self._allowed(q):
                return self._send(403, {"error": "forbidden"})
            app.last_seen = time.time()
            if u.path in ("/", "/index.html"):
                with open(os.path.join(HERE, "ui151.html"), encoding="utf-8") as f:
                    page = f.read().replace("__TOKEN__", app.token)
                return self._send(200, page, "text/html; charset=utf-8")
            if u.path == "/api/state":
                return self._send(200, app.state())
            if u.path == "/api/log":
                j = self._job(q)
                if not j:
                    return self._send(404, {"error": "no job"})
                off = int(q.get("offset", ["0"])[0])
                return self._send(200, {"offset": min(len(j.log), off + 5000), "lines": j.log[off:off + 5000]})
            if u.path in ("/api/file", "/api/preview"):
                j = self._job(q)
                kind = q.get("kind", ["result"])[0]
                p = j.info.get(kind) if j and kind in ("result", "trace", "dump", "report") else None
                if not p or not os.path.isfile(p):
                    return self._send(404, {"error": "not available"})
                if u.path == "/api/preview":
                    lim = int(q.get("limit", ["400000"])[0])
                    size = os.path.getsize(p)
                    if p.lower().endswith(".zip"):
                        return self._send(200, {"text": "(a dump file: %d bytes; it is not text)" % size,
                                                "size": size, "truncated": False, "path": p})
                    with open(p, "rb") as f:
                        data = f.read(lim)
                    return self._send(200, {"text": data.decode("utf-8", "replace"), "size": size,
                                            "truncated": size > lim, "path": p})
                with open(p, "rb") as f:
                    data = f.read()
                return self._send(200, data, "application/octet-stream",
                                  {"Content-Disposition": 'attachment; filename="%s"' % os.path.basename(p)})
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if not self._allowed(q):
                return self._send(403, {"error": "forbidden"})
            app.last_seen = time.time()
            try:
                if u.path == "/api/upload":
                    j = app.add_bytes(q.get("name", ["script.lua"])[0], self._body(), q.get("mode", [None])[0])
                    return self._send(200, {"id": j.id})
                body = json.loads(self._body() or b"{}")
                if u.path == "/api/paste":
                    text = body.get("text", "")
                    if not text.strip():
                        return self._send(400, {"error": "empty"})
                    j = app.add_bytes(body.get("name") or "pasted.lua", text.encode("utf-8"), body.get("mode"))
                    return self._send(200, {"id": j.id})
                if u.path == "/api/addpath":
                    p = body.get("path", "").strip().strip('"')
                    if not os.path.isfile(p):
                        return self._send(400, {"error": "file not found: " + p})
                    return self._send(200, {"id": app.add(os.path.abspath(p), None, body.get("mode")).id})
                if u.path == "/api/settings":
                    app.save_settings(body)
                    return self._send(200, {"ok": True})
                j = app.jobs.get(int(body.get("id", 0) or 0))
                if u.path == "/api/stop":
                    for t in ([j] if j else [app.jobs[i] for i in app.order]):
                        if t.status == "queued":
                            t.status = "cancelled"
                        elif t.status == "running":
                            t.user_stop = True
                            t.cancel.set()
                    return self._send(200, {"ok": True})
                if u.path == "/api/retry" and j and j.status not in ("running", "queued"):
                    return self._send(200, {"id": app.add(j.path, j.name, body.get("mode") or j.mode).id})
                if u.path == "/api/remove":
                    with app.lock:
                        for i in list(app.order):
                            t = app.jobs[i]
                            if (not j or t is j) and t.status not in ("running", "queued"):
                                app.order.remove(i)
                                del app.jobs[i]
                    return self._send(200, {"ok": True})
                if u.path == "/api/open":
                    # only what a job produced, or the output folder: never a path from the request
                    if j and body.get("what") == "result" and j.info.get("result"):
                        p = j.info["result"]
                    elif j and j.info.get("folder"):
                        p = j.info["folder"]
                    else:
                        p = app.settings["output_dir"]
                        os.makedirs(p, exist_ok=True)
                    return self._send(200, {"ok": os.path.exists(p) and open_path(p)})
                if u.path == "/api/quit":
                    app.quit.set()
                    return self._send(200, {"ok": True})
                return self._send(404, {"error": "not found"})
            except Exception as e:  # noqa: BLE001
                return self._send(500, {"error": "%s: %s" % (type(e).__name__, e)})
    return H


def find_browser():
    cands = []
    for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        b = os.environ.get(env)
        if b:
            cands += [os.path.join(b, "Microsoft", "Edge", "Application", "msedge.exe"),
                      os.path.join(b, "Google", "Chrome", "Application", "chrome.exe")]
    for c in cands:
        if os.path.isfile(c):
            return c
    for n in ("msedge", "chrome", "chromium", "chromium-browser", "google-chrome", "microsoft-edge"):
        p = shutil.which(n)
        if p:
            return p
    return None


def serve(port=0, open_window=True):
    tool151.kill_children_on_exit()         # whatever a job started ends with this program
    tool151.sweep_stale_temp()              # (work files a killed run left in the temp folder)
    app = App()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    url = "http://127.0.0.1:%d/" % httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    proc = None
    if open_window:
        b = find_browser()
        if b:
            prof = os.path.join(config_dir(), "window")
            proc = subprocess.Popen([b, "--app=" + url, "--user-data-dir=" + prof, "--window-size=1280,860",
                                     "--no-first-run", "--no-default-browser-check", "--disable-extensions"])
        else:
            import webbrowser
            webbrowser.open(url)
    try:
        print("Luraph 15.1 window: " + url, flush=True)
    except Exception:  # noqa: BLE001 - a windowed exe has no stdout
        pass
    # ends when the app window is closed; in a plain browser tab, when the tab has been gone
    # for a while and nothing is running (a background tab polls rarely: never cut a lift short)
    while not app.quit.is_set():
        time.sleep(1)
        idle = time.time() - app.last_seen
        if proc is not None:
            if proc.poll() is not None and idle > 8:
                break
        elif open_window and idle > 120 and not app.busy():
            break
    for j in list(app.jobs.values()):
        j.user_stop = True
        j.cancel.set()
    time.sleep(1.5)
    httpd.shutdown()
