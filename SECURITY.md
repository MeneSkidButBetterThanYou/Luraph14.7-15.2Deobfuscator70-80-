# Security — what every part of Aether Zero actually is

People see a bundled `.exe`, a "modified Luau", and imports like `http.server` and assume malware.
This page goes through **every piece** and says what it is and what it does.

**Why this page doesn't tell you to "just scan it" or "just watch the traffic":** a clean antivirus
result or an empty packet capture doesn't *prove* anything — well-written malware can stay
undetected and can sit quiet while it's being watched. The only thing that actually proves a program
is safe is **knowing what every component is, being able to read the source, and rebuilding it
yourself.** So that's what this page gives you.

---

## 1. What you downloaded — file by file

| Item | What it is |
|------|-----------|
| `App.exe` | The app (a packaged Python program — see §2). |
| `README.md` | Overview and usage. |
| `SECURITY.md` | This file. |
| `images/` | The banner, logo, and the how-it-works diagram (just pictures). |
| `samples/` | Example obfuscated scripts and the readable output the tool produced from them. Plain text. |
| `source/` | The complete source code the `.exe` is built from. Read it; rebuild it. |

## 2. What's actually inside `Aether-Zero-App.exe`

It's a **PyInstaller one-file bundle**. Unzipped at runtime, it is exactly three things:

1. **The Python lifter** — every `.py` file you can already read in `source/`.
2. **A PyPy runtime** (~100 MB unpacked) — a standard, open-source Python interpreter. This is the
   bulk of the file size, and the reason heuristic antivirus dislikes it: *any* program that packs
   Python + an interpreter into one `.exe` gets flagged by shape alone. That is a packaging pattern,
   not a payload.
3. **Two Luau programs** (`bin/luau.exe`, `bin/luau-ast.exe`) and a few data files
   (`envlog.luau`, Roblox API tables).

There is nothing else inside it — no fourth hidden program, no installer, no second stage.

## 3. The binaries in `source/bin/` — each one

`bin/` contains **six** binaries, but the app uses only **two** of them. Here is every one:

| File | Type | Used by the app? | What it is |
|------|------|:---:|-----------|
| `luau.exe` | Windows | **Yes** | The patched **Luau interpreter**. This is the program that *runs* an obfuscated script so the tool can watch it — but only inside the fake-Roblox sandbox (§5). |
| `luau-ast.exe` | Windows | **Yes** | Luau's **parser / compiler front-end**. The tool uses it to parse code and to *compile-check* that the readable output it produced is valid Luau. It does not run your script. |
| `luau` | Linux (ELF) | No | A Linux build of `luau`, left over from building on Linux. The Windows app never touches it. |
| `luau-ast` | Linux (ELF) | No | A Linux build of `luau-ast`. Same — unused on Windows. |
| `luau.r30.exe` | Windows | No | An **older** patched build (from an earlier version), kept as a fallback reference. |
| `luau.stock.exe` | Windows | No | The **unmodified, official** Luau, kept so the patched build can be compared against the stock one. |

**What "Luau" even is:** [Luau](https://github.com/luau-lang/luau) is **Roblox's own open-source
scripting language and its reference interpreter/compiler.** `luau.exe` and `luau-ast.exe` are those
official Roblox tools. The only change in `luau.exe` is two small, documented source patches (a
writable vector metatable so `Vector3` members work, and a wider C-stack for deep scripts) — the
patch script is `source/build_luau.py`, and you can rebuild it from upstream Luau **0.739** and diff
the result.

> Four of the six binaries (`luau`, `luau-ast`, `luau.r30.exe`, `luau.stock.exe`) are **dev
> leftovers** and can be deleted with zero effect on the tool. They're the "why are there so many
> `.exe`s" that makes people nervous — they don't need to be in the release at all.

## 4. Everywhere the code touches the network or runs code — each file

This is the part that matters, so every spot is listed, with whether it's in the shipped app:

| File | In the app? | What it does |
|------|:---:|-----------|
| `app/server151.py` | **Yes** | The **local UI web server**. Binds `127.0.0.1` only, on a random port, needs a per-start token on every request, and **refuses any request whose Host isn't `127.0.0.1`/`localhost`**. It serves the page to your own browser and never connects outward. (`webbrowser.open` just opens that `http://127.0.0.1:<port>` page in Chrome/Edge — that's the `webbrowser` import.) |
| `harness.py` → `STUDIO_LOADER` | Yes (only `--studio` mode) | A snippet **you** paste into **your own** Roblox Studio. It does `loadstring(HttpService:GetAsync("http://127.0.0.1:<port>/harness"))` — i.e. it fetches from **your own machine**, the `deob.py` process you started. It turns Studio's HTTP off while the target script runs and restores your setting after. No external server. |
| `harness.py` → `find_luau` download | Yes, but dormant | If `bin/luau.exe` is **missing**, on Windows it downloads the **official** Luau release from GitHub. Because the app ships `luau.exe`, this branch never runs. It only ever fetches stock Luau, never arbitrary code. |
| `Deobfuscator.py`, `updater.py` | **No** (excluded from the build) | An optional auto-updater that can fetch tool updates over HTTPS. It is **not packed into the exe** — the build explicitly skips it. |
| `gen_roblox.py`, `gen_unicode.py` | **No** (excluded) | Developer scripts that regenerate data tables; one fetches Roblox's **public API dump**. Run by the developer, never shipped. |
| `luauvmp/lua_expert.py` | **No** (not packed) | An **optional, off-by-default** decompiler backend. When a user explicitly enables it, it uploads *compiled standard Luau bytecode* (never your Luraph input) to a decompiler service. It does nothing unless turned on, and it isn't in the exe. |
| `app/server.py`, `app/ui.html` | **No** | The **older** UI, replaced by `server151.py` / `ui151.html`. Left in source history, not packed. |

## 5. `envlog.luau` — the sandbox (the whole point of the tool)

When Aether Zero "runs" an obfuscated script to observe it, it does **not** run it against real
Roblox or your real machine. `envlog.luau` is a **fake Roblox**: `game`, `HttpService`,
`workspace`, every service and global is a stand-in. Specifically:

- `HttpGet` / `HttpGetAsync` / `HttpPost` / `WebSocket` / `request()` → **return faked data and are
  just logged.** They reach no network.
- Instance, file, and service calls → **faked and logged**, never touching your system.

This is why the tool is *safe to point at hostile scripts*: even if the script you're analyzing is
itself malware, it is boxed inside a fake world and can't reach the internet, your files, or Roblox.
A RAT does the opposite of this.

## 6. What the tool deliberately never does (and where to check)

- **No persistence.** No registry writes, no `...\CurrentVersion\Run` key, no scheduled task
  (`schtasks`), no Startup-folder drop, no self-copy into `AppData`. Grep the source — none exist.
- **No anti-analysis.** No debugger detection, no VM/sandbox detection, no process-watching. (The
  `ptrace` you'll find in the code is a *print-trace* debug flag, not the Linux anti-debug syscall;
  the `sandbox` you'll find is the tool sandboxing scripts, per §5.)
- **No hidden remote payload.** There is no `loadstring` of an **external** URL anywhere. The only
  fetch-and-run path points at `127.0.0.1` (§4).

## 7. How to be certain

1. **Read `source/`.** It's all there, nothing minified or hidden.
2. **Rebuild the app yourself and compare.** This is the only real proof a packed `.exe` matches its
   source:
   ```powershell
   # in source/, with PyInstaller + a PyPy folder available
   python packaging151/build151.py --only app
   ```
3. **Rebuild the Luau binary** from upstream and diff it:
   ```powershell
   python build_luau.py --tag 0.739
   ```
   then compare against the official [luau-lang/luau](https://github.com/luau-lang/luau) 0.739 — the
   difference is only the two documented patches.

If someone says "it could be hiding something" — don't argue, hand them this page and the source.
Anyone can read it and build it. That's the proof.
