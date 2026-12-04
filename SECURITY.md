# Security — "is this a virus / RAT?"

Short answer: **no.** This page lists exactly what was checked, with evidence, and — more
importantly — **how you can verify all of it yourself.** Don't trust a claim; verify it.

> The honest bottom line up front: the only way to *prove* a packed `.exe` matches its source is
> to **build it yourself** from the included `source/` (see the bottom of this page). Everything
> below tells you what the source and the bundled binaries actually contain so you know what
> you're building.

---

## 1. `hidden = [http.server, webbrowser]` — the imports people point at

These are in the PyInstaller spec because the app has a **local UI**, not because it phones home:

- `http.server` serves the UI page on **`127.0.0.1` only** — random port, a per-start token
  required on every request, and the handler **rejects any request whose `Host` isn't
  `127.0.0.1`/`localhost`** (see `source/app/server151.py`, `ThreadingHTTPServer(("127.0.0.1", port), ...)`).
- `webbrowser.open` just launches that `http://127.0.0.1:<port>/` page in Chrome/Edge app-mode.

That is the entire "network" surface of the app: a web page served to your own machine.

## 2. "It's modified Luau"

Correct — and it's modified **openly**. `bin/luau(.exe)` is the official open-source
[Luau](https://github.com/luau-lang/luau) VM (tag **0.739**) with two small, documented patches:
a writable vector metatable (so `Vector3` members work) and a narrowed C-stack (for deep scripts).
The patch script is right there: `source/build_luau.py`. You can rebuild the binary from upstream
Luau and diff it.

**String/import scan of every binary in `bin/`:** the only URLs embedded are
`github.com/daanx/isocline` (the **isocline** REPL line-editing library) and
`github.com/luau-lang/luau/issues` (Luau's own error message). There is **no**
`socket`, `connect`, `send`, `recv`, `getaddrinfo`, `gethostbyname`, `WSAStartup`, `WinHttp`,
`InternetOpen`, `URLDownloadToFile`, `libcurl`, or `curl` anywhere in them. A network RAT cannot
operate without networking syscalls — and this interpreter imports none.

> A naive string scan also trips on `"c2"` and `"token"`. Those are **not** command-and-control
> or auth tokens — `c2` is a two-character hex substring that appears all over any compiled binary,
> and `token` is Luau's **lexer token** type. Don't take my word for it: run the scan yourself (below).

## 3. No anti-analysis — it does **not** "hide when Wireshark is open"

The whole `source/` tree was searched for evasion. There is **none**: no debugger checks
(`IsDebuggerPresent`, `ptrace` the syscall — the `ptrace` in the code is a *print-trace* config
flag), no VM/sandbox detection (`vmware`/`vbox`/`virtualbox`), no process enumeration
(`tasklist`/`psutil`), no Wireshark/Procmon checks, no timing tricks.

There is nothing to "gate," because **there is no hidden network path to turn off.** You can't
selectively disable an exfil channel that doesn't exist. The `sandbox` code you'll find in the
source is the tool sandboxing **the scripts it analyzes** — that's the safety feature, the opposite
of malware.

## 4. No persistence

No registry writes (`winreg`/`HKEY`/`...\CurrentVersion\Run`), no scheduled tasks (`schtasks`),
no Startup-folder drop, no self-copy into `AppData`. It writes its output files where you tell it
(Documents by default) and nothing else.

## 5. The one place that fetches and runs code — stated plainly

The **optional** `--studio` mode (this is **not** what `Aether-Zero-App.exe` does by default) prints
a loader you paste into *your own* Roblox Studio. That loader does
`loadstring(HttpService:GetAsync("http://127.0.0.1:<port>/harness"))`.

Yes, that is "download and run code" — but the address is **`127.0.0.1`, your own machine**: the
`deob.py` process *you* started. It never contacts an external host, it turns `HttpEnabled` off
while the target script runs, and it restores your previous setting afterward
(`source/harness.py`, `STUDIO_LOADER`). No remote server is involved.

---

## Verify it yourself — the part that actually matters

1. **Read the source.** It's all in `source/`. Nothing is minified or hidden.
2. **Build the exe yourself** and compare — this is the only real proof a packed exe matches the source:
   ```powershell
   # in source/, with PyInstaller + a PyPy folder available
   python packaging151/build151.py --only app
   ```
3. **Scan the binaries yourself** for network/C2 indicators (PowerShell):
   ```powershell
   $b=[IO.File]::ReadAllBytes("bin\luau.exe")
   $s=-join($b|%{if($_-ge32-and$_-le126){[char]$_}else{" "}})
   [regex]::Matches($s,'https?://\S+|socket|connect|getaddrinfo|WSAStartup|WinHttp|libcurl|URLDownload') | %{$_.Value} | Sort-Object -Unique
   ```
4. **Upload the exe to [VirusTotal](https://www.virustotal.com).** Expect generic, heuristic
   detections (`Wacatac`, `AIDetect`, `Convagent`, `Zusy`) — those are the well-known **PyInstaller
   false-positive** signatures that hit *any* packed-Python exe, not a specific malware match.
5. **Run it offline** (pull the network / block it in the firewall). It works fully — because it
   never needed the network.
6. **Watch it with Wireshark** during a lift. Nothing leaves your PC.

## Honest caveats

- The exe is **unsigned**, so Windows SmartScreen and heuristic AV *will* warn. That is an
  unsigned-packed-binary warning, not malware detection.
- A prebuilt binary from *anyone* (me included) deserves caution until you build it yourself or scan
  it — that's exactly why the full source and the build script are shipped with it.
