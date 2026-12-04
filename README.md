<div align="center">

<img src="images/banner.webp" alt="Aether Zero" width="100%" />

# Aether Zero

**A Luraph 14.7 – 15.2 deobfuscator / lifter.**
Turns obfuscated Luraph scripts back into readable Luau — **100% on your PC, offline.**

[![Discord](https://img.shields.io/badge/Discord-join%20the%20server-5865F2?style=for-the-badge&logo=discord&logoColor=white)](https://discord.gg/jNwmQKfzPT)

</div>

---

## What it is

Aether Zero takes a script that was obfuscated with **Luraph** (the virtualized Lua/Luau
obfuscator) and reconstructs clean, readable Luau source from it. It doesn't just pretty-print —
it **lifts the virtual machine**: it walks the obfuscated bytecode, recovers the real control
flow, constants, and function structure, and emits code you can actually read.

Everything runs locally. There is no account, no license server, no upload.

### Supported versions

| 14.7 | 14.8 | 14.9 | 15.0 | 15.1 | 15.2 |
|:----:|:----:|:----:|:----:|:----:|:----:|

A script that isn't Luraph, or is a different version, is detected and reported (you can force a
run with `--any-version`).

---

## Quick start

1. Grab **`App.exe`** from the [Releases](../../releases) page and unzip it.
2. Run **`App.exe`**.
3. A window opens — drop a Luraph script on it (or **Browse** / **Paste**), pick **Everything**,
   and wait. Small scripts take seconds; a big hub can take minutes.
4. Read, copy, or download the result when it's done.

> The first launch unpacks its bundled runtime once (~100 MB to `%LOCALAPPDATA%`). It's one file —
> nothing to install.

Command-line and single-stage (dump / trace / lift) tools are included too; see the
`README-*.txt` files in the release.

---

## "Is this a virus / RAT?" — No. Here's exactly what it does.

<div align="center">
<img src="images/how-it-works.svg" alt="How Aether Zero works" width="100%" />
</div>

Aether Zero is a tool for **safely inspecting untrusted, obfuscated scripts** — the opposite of
malware. When it lifts a script, it *runs* that script to observe it, but it runs it inside a
**fake Roblox environment** (`envlog.luau`) on a **patched build of the open-source
[Luau](https://github.com/luau-lang/luau) VM**. Every call the script makes is intercepted:

- `game:HttpGet` / `HttpPost` / `WebSocket` / `request()` → **faked, go nowhere**, returns canned data
- file, instance, and service calls → **faked and logged**, never touch your real machine

So even a genuinely malicious obfuscated script **cannot reach the network or your files** while
Aether Zero analyzes it.

**What it does _not_ do:** no outbound connections while lifting · no telemetry / phone-home ·
no registry or startup persistence · doesn't read your personal files · the UI is bound to
`127.0.0.1` only.

### Then why does my antivirus flag it?

Because the `.exe` is **unsigned** and **PyInstaller-packed** (it bundles Python + an
interpreter into one file). Heuristic antivirus engines flag *that packaging shape* as suspicious
by default — it's a **false positive**, not detection of real malware. Lots of legitimate packed
Python tools get the same warning.

**Don't take my word for it — the proof is static, not "trust me":** a program's safety isn't shown
by one clean scan or one quiet traffic capture (those can be fooled). It's shown by what every file
*is* and by being able to rebuild it. So:
- **Read the source** in [`source/`](source/) — nothing is minified or hidden.
- **Rebuild the exe yourself** and compare (`python packaging151/build151.py --only app`) — the only
  real proof a packed exe matches its source.

**See [`SECURITY.md`](SECURITY.md)** for the full breakdown: what's inside the exe, what **each**
binary in `bin/` is (and which ones the app doesn't even use), every place the code touches the
network or runs code — file by file — and how the fake-Roblox sandbox works.

---

## Examples

Real obfuscated inputs and the exact readable output Aether Zero produced from them, in
[`samples/`](samples/):

| Version | Obfuscated input | Lifted output | Result |
|---------|------------------|---------------|--------|
| 14.7 | [`14.7-obf.lua`](samples/14.7-obf.lua) (450 KB) | [`14.7-lifted.luau`](samples/14.7-lifted.luau) (2,145 lines) | clean, 0 holes |
| 14.8 | [`14.8-obf.lua`](samples/14.8-obf.lua) (156 KB) | [`14.8-lifted.luau`](samples/14.8-lifted.luau) (256 lines) | clean, 0 holes |
| 14.9 | [`14.9-obf.lua`](samples/14.9-obf.lua) (205 KB) | [`14.9-lifted.luau`](samples/14.9-lifted.luau) (297 lines) | clean, 0 holes |
| 15.1 | [`15.1-obf.lua`](samples/15.1-obf.lua) (582 KB) | [`15.1-lifted.luau`](samples/15.1-lifted.luau) (9,671 lines) | clean, 0 holes |
| 15.2 | [`15.2-obf.lua`](samples/15.2-obf.lua) (215 KB) | [`15.2-lifted.luau`](samples/15.2-lifted.luau) (49 lines) | clean, 0 holes |

Anything the lifter can't fully recover is marked in the output (`error("devirt: ...")` for a
missing block, `constant not decoded` for a missing value) — so you always know what's real.

---

## Build from source

The whole lifter is in [`source/`](source/) (Python, runs on PyPy). To rebuild the exe yourself:

```powershell
# from the source/ folder, with PyInstaller + a PyPy folder available
python packaging151/build151.py --only app
```

The bundled `bin/luau.exe` is the open-source [Luau](https://github.com/luau-lang/luau) VM
(tag 0.739) with two small local patches (a writable vector metatable so `Vector3` members work,
and a narrowed C-stack for deep scripts). Rebuild it with `source/build_luau.py`.

---

## Notes

- Unsigned build — Windows may warn about an "unknown publisher" on first run.
- A script locked to one game or behind a key/whitelist will stop at that gate; the tool says so
  and lifts whatever ran.

<div align="center">

**`-- @unique.bobo`** · [discord.gg/jNwmQKfzPT](https://discord.gg/jNwmQKfzPT)

</div>
