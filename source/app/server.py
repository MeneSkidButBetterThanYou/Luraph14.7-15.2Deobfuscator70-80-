"""Local web UI server for Deobfuscator (127.0.0.1 only) + job queue."""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import engine

def _read_version():
    here = os.environ.get("DEOBF_TOOL") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        return open(os.path.join(here, "VERSION"), encoding="utf-8").read().strip() or "1.0.0"
    except OSError:
        return "1.0.0"


VERSION = _read_version()
_PENDING = {"t": 0, "v": ""}


def update_note():
    """' (update X ready: restart the app)' when a newer zip was dropped while running"""
    if time.time() - _PENDING["t"] > 60:
        _PENDING["t"] = time.time()
        try:
            import importlib.util
            tool = os.environ.get("DEOBF_TOOL") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            spec = importlib.util.spec_from_file_location("deobf_updater_rt", os.path.join(tool, "updater.py"))
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            base = os.environ.get("DEOBF_APP_DIR") or tool
            _PENDING["v"] = m.pending(base, os.environ.get("DEOBF_BUNDLED") or tool)
        except Exception:  # noqa: BLE001
            _PENDING["v"] = ""
    return (" (update %s ready: restart the app)" % _PENDING["v"]) if _PENDING["v"] else ""
HERE = os.path.join(engine.TOOL, "app")     # ui.html (bundled as data when frozen)


def data_home():
    if os.name == "nt":
        docs = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "Documents")
        return os.path.join(docs if os.path.isdir(docs) else os.path.expanduser("~"), "Deobfuscator")
    return os.path.join(os.path.expanduser("~"), "Deobfuscator")


def config_path():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "Deobfuscator", "settings.json")


DEFAULTS = {
    "mode": "auto",            # auto | single | trace | dump | lift (Round 35: one stage at a time)
    "max_attempts": 6,
    "time_limit_min": 180,
    "devirt_budget": 900,
    "obfuscator": "",          # "" = detect
    "keep_work": False,
    "parallel": 1,
    "output_dir": "",
    "executor": "",
    "input_text": "",
}


class Job:
    _n = 0

    def __init__(self, path, name):
        Job._n += 1
        self.id = Job._n
        self.path = path
        self.name = name
        self.status = "queued"      # queued running done failed cancelled
        self.log = []
        self.cancel = threading.Event()
        self.started = self.finished = None
        self.attempt = 0
        self.max_attempts = 0
        self.label = ""
        self.phase = ""
        self.best = ""
        self.result = None
        self.report = None
        self.metrics = None
        self.attempts = []
        self.summary = ""           # one line about a finished dump / lift step
        self.size = os.path.getsize(path) if os.path.isfile(path) else 0

    def add_log(self, line):
        self.log.append(line)
        m = re.search(r"\[\*\] (tracing .*?\(run \d+\)|devirt round \d+|devirtualizing|lift_program still working"
                      r" \(\d+s|obfuscator: [^(]+)", line)
        if m:
            self.phase = m.group(1).strip()
            if self.phase.startswith("tracing"):
                self.phase = "tracing " + re.sub(r".*\(", "(", self.phase)

    def view(self):
        el = None
        if self.started:
            el = (self.finished or time.time()) - self.started
        return {"id": self.id, "name": self.name, "path": self.path, "status": self.status, "size": self.size,
                "attempt": self.attempt, "max_attempts": self.max_attempts, "label": self.label,
                "phase": self.phase, "best": self.best, "elapsed": el, "result": self.result,
                "metrics": self.metrics, "attempts": self.attempts, "log_len": len(self.log),
                "summary": self.summary}


class App:
    def __init__(self):
        self.jobs = {}
        self.order = []
        self.lock = threading.RLock()
        self.settings = dict(DEFAULTS)
        try:
            self.settings.update(json.load(open(config_path(), encoding="utf-8")))
        except (OSError, ValueError):
            pass
        if not self.settings.get("output_dir"):
            self.settings["output_dir"] = os.path.join(data_home(), "output")
        self.inbox = os.path.join(data_home(), "inbox")
        self.last_seen = time.time()
        self.wake = threading.Event()
        self.running = set()
        self.quit = threading.Event()
        threading.Thread(target=self.scheduler, daemon=True).start()

    def save_settings(self, new):
        for k, v in new.items():
            if k in DEFAULTS:
                t = type(DEFAULTS[k])
                try:
                    self.settings[k] = (v in (True, "true", "1", 1)) if t is bool else t(v)
                except (TypeError, ValueError):
                    pass
        os.makedirs(os.path.dirname(config_path()), exist_ok=True)
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(self.settings, f, indent=1)
        self.wake.set()

    def add(self, path, name=None):
        with self.lock:
            j = Job(path, name or os.path.basename(path))
            self.jobs[j.id] = j
            self.order.append(j.id)
        self.wake.set()
        return j

    def add_bytes(self, name, data):
        name = re.sub(r"[^\w.\- ()\[\]]+", "_", os.path.basename(name or "script.lua")) or "script.lua"
        d = os.path.join(self.inbox, time.strftime("%Y%m%d-%H%M%S") + "-%d" % (Job._n + 1))
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        with open(p, "wb") as f:
            f.write(data)
        return self.add(p, name)

    def scheduler(self):
        while not self.quit.is_set():
            self.wake.wait(1.0)
            self.wake.clear()
            with self.lock:
                free = max(1, int(self.settings.get("parallel", 1))) - len(self.running)
                for jid in self.order:
                    if free <= 0:
                        break
                    j = self.jobs[jid]
                    if j.status == "queued":
                        j.status = "running"
                        self.running.add(jid)
                        free -= 1
                        threading.Thread(target=self.run_job, args=(j,), daemon=True).start()

    def run_job(self, j):
        s = dict(self.settings)
        j.started = time.time()
        try:
            mode = s.get("mode", "auto")
            if mode in ("dump", "lift"):
                # Round 35: one stage on its own (engine.run_step): "dump" saves the dump in the
                # output folder, "lift" lifts that dump (or traces + lifts when there is none)
                j.attempt = j.max_attempts = 1
                j.label = "dump only" if mode == "dump" else "lift from the saved dump"
                res = engine.run_step(mode, j.path, s["output_dir"], {
                    "time_limit": float(s["time_limit_min"]) * 60,
                    "devirt_budget": max(int(s["devirt_budget"]), 3600) if mode == "lift" else None,
                    "obfuscator": s.get("obfuscator") or None, "executor": s.get("executor") or None,
                    "input_text": s.get("input_text") or None}, log=j.add_log, cancel=j.cancel)
                j.result, j.report, j.summary = res["result"], res.get("report"), res["summary"]
                m = res.get("metrics")
                if m:
                    j.metrics = {k: m.get(k) for k in ("functions", "unlifted", "compile_ok", "compile",
                                                       "state_machines", "exit_selectors", "lines", "symptoms",
                                                       "obfuscator", "n", "label")}
                j.status = "cancelled" if j.cancel.is_set() else "done" if res["ok"] else "failed"
                return
            opts = {
                "adaptive": mode == "auto",
                "max_attempts": s["max_attempts"] if mode == "auto" else 1,
                "time_limit": float(s["time_limit_min"]) * 60,
                "keep_work": s.get("keep_work"),
                # (several files at once already use the cores: their retries one at a time)
                "parallel_retries": 1 if int(s.get("parallel", 1) or 1) > 1 else None,
                "base_args": {"devirt_budget": s["devirt_budget"], "obfuscator": s.get("obfuscator") or None,
                              "no_devirt": mode == "trace", "executor": s.get("executor") or None,
                              "input_text": s.get("input_text") or None},
            }

            def progress(**k):
                j.attempt = k.get("attempt", j.attempt)
                j.max_attempts = k.get("max_attempts", j.max_attempts)
                j.label = k.get("label", j.label)
                if k.get("best"):
                    j.best = k["best"]
            res = engine.deobfuscate(j.path, s["output_dir"], opts, log=j.add_log, cancel=j.cancel,
                                     progress=progress)
            j.result, j.report = res["result"], res["report"]
            b = res["best"] or {}
            j.metrics = {k: b.get(k) for k in ("functions", "unlifted", "compile_ok", "compile", "state_machines",
                                               "exit_selectors", "lines", "symptoms", "obfuscator", "n", "label")}
            j.attempts = [{k: a.get(k) for k in ("n", "label", "functions", "unlifted", "compile_ok",
                                                 "state_machines", "symptoms", "seconds", "cancelled")}
                          for a in res["attempts"]]
            if j.cancel.is_set():
                j.status = "cancelled"
            else:
                j.status = "done" if j.result else "failed"
        except Exception:
            j.add_log("[!] internal error:\n" + traceback.format_exc())
            j.status = "failed"
        finally:
            j.finished = time.time()
            j.phase = ""
            with self.lock:
                self.running.discard(j.id)
            self.wake.set()

    def state(self):
        with self.lock:
            return {"version": VERSION + update_note(), "settings": self.settings,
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
    except Exception:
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
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n) if n else b""

        def _job(self, q):
            try:
                return app.jobs.get(int(q.get("id", ["0"])[0]))
            except ValueError:
                return None

        def _ok_origin(self):
            host = self.headers.get("Host", "")
            return host.startswith("127.0.0.1:") or host.startswith("localhost:")

        def do_GET(self):
            if not self._ok_origin():
                return self._send(403, {"error": "forbidden"})
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            app.last_seen = time.time()
            if u.path in ("/", "/index.html"):
                return self._send(200, open(os.path.join(HERE, "ui.html"), "rb").read(), "text/html; charset=utf-8")
            if u.path == "/api/state":
                return self._send(200, app.state())
            if u.path == "/api/log":
                j = self._job(q)
                if not j:
                    return self._send(404, {"error": "no job"})
                off = int(q.get("offset", ["0"])[0])
                return self._send(200, {"offset": len(j.log), "lines": j.log[off:off + 5000]})
            if u.path in ("/api/file", "/api/preview"):
                j = self._job(q)
                kind = q.get("kind", ["result"])[0]
                p = None
                if j and j.result:
                    p = {"result": j.result, "report": j.report,
                         "trace": re.sub(r"\.deobf\.luau$", ".trace.luau", j.result)}.get(kind)
                if not p or not os.path.isfile(p):
                    return self._send(404, {"error": "not available"})
                data = open(p, "rb").read()
                if u.path == "/api/preview":
                    lim = int(q.get("limit", ["400000"])[0])
                    return self._send(200, {"text": data[:lim].decode("utf-8", "replace"), "size": len(data),
                                            "truncated": len(data) > lim, "path": p})
                return self._send(200, data, "application/octet-stream",
                                  {"Content-Disposition": 'attachment; filename="%s"' % os.path.basename(p)})
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._ok_origin():
                return self._send(403, {"error": "forbidden"})
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            app.last_seen = time.time()
            try:
                if u.path == "/api/upload":
                    j = app.add_bytes(q.get("name", ["script.lua"])[0], self._body())
                    return self._send(200, {"id": j.id})
                body = json.loads(self._body() or b"{}")
                if u.path == "/api/paste":
                    text = body.get("text", "")
                    if not text.strip():
                        return self._send(400, {"error": "empty"})
                    j = app.add_bytes(body.get("name") or "pasted.lua", text.encode("utf-8"))
                    return self._send(200, {"id": j.id})
                if u.path == "/api/addpath":
                    p = body.get("path", "").strip().strip('"')
                    if not os.path.isfile(p):
                        return self._send(400, {"error": "file not found: " + p})
                    return self._send(200, {"id": app.add(p).id})
                if u.path == "/api/settings":
                    app.save_settings(body)
                    return self._send(200, {"ok": True})
                j = app.jobs.get(int(body.get("id", 0) or 0))
                if u.path == "/api/stop":
                    targets = [j] if j else [app.jobs[i] for i in app.order]
                    for t in targets:
                        if t.status == "queued":
                            t.status = "cancelled"
                        elif t.status == "running":
                            t.cancel.set()
                    return self._send(200, {"ok": True})
                if u.path == "/api/retry" and j and j.status not in ("running", "queued"):
                    nj = app.add(j.path, j.name)
                    return self._send(200, {"id": nj.id})
                if u.path == "/api/remove":
                    with app.lock:
                        for i in list(app.order):
                            t = app.jobs[i]
                            if (j and t is j or not j) and t.status not in ("running", "queued"):
                                app.order.remove(i)
                                del app.jobs[i]
                    return self._send(200, {"ok": True})
                if u.path == "/api/open":
                    what = body.get("what", "folder")
                    if what == "folder":
                        p = os.path.dirname(j.result) if j and j.result else app.settings["output_dir"]
                        os.makedirs(p, exist_ok=True)
                    else:
                        p = j and j.result
                    return self._send(200, {"ok": bool(p) and open_path(p)})
                if u.path == "/api/quit":
                    app.quit.set()
                    return self._send(200, {"ok": True})
                return self._send(404, {"error": "not found"})
            except Exception as e:
                return self._send(500, {"error": "%s: %s" % (type(e).__name__, e)})
    return H


def find_browser():
    if os.name == "nt":
        cands = []
        for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            b = os.environ.get(env)
            if b:
                cands += [os.path.join(b, "Microsoft", "Edge", "Application", "msedge.exe"),
                          os.path.join(b, "Google", "Chrome", "Application", "chrome.exe")]
        for c in cands:
            if os.path.isfile(c):
                return c
        return None
    for n in ("chromium", "chromium-browser", "google-chrome", "microsoft-edge"):
        p = shutil.which(n)
        if p:
            return p
    return None


def serve(port=0, open_window=True):
    app = App()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    url = "http://127.0.0.1:%d/" % httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    proc = None
    if open_window:
        b = find_browser()
        if b:
            prof = os.path.join(os.path.dirname(config_path()), "window")
            proc = subprocess.Popen([b, "--app=" + url, "--user-data-dir=" + prof, "--window-size=1320,880",
                                     "--no-first-run", "--no-default-browser-check", "--disable-extensions"])
        else:
            import webbrowser
            webbrowser.open(url)
    if sys.stdout:
        print("Deobfuscator UI: " + url, flush=True)
    # exit when the app window is closed (or the browser tab stops polling for a while)
    while not app.quit.is_set():
        time.sleep(1)
        if proc is not None and proc.poll() is not None and time.time() - app.last_seen > 8:
            break
        if open_window and time.time() - app.last_seen > (45 if proc is None else 600):
            break
    for j in app.jobs.values():
        j.cancel.set()
    time.sleep(1.5)
    httpd.shutdown()
