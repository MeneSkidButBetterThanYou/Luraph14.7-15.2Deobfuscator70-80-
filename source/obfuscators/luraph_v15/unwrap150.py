"""Round 61 (maru.txt): Luraph 15.0 "compressed" files are a small decompressor
(`G="Luraph Decompression Error: "`, `[97]=loadstring`) that loadstrings the real VM
chunk (`Luraph`) and calls it with the bytecode buffer. Run inside the harness that
wrapper made the trace run out of memory, so it is unpacked here instead: the
wrapper runs in plain luau with loadstring replaced by a stub that prints the chunk
and the arguments it is called with, and stops. The result is one file
`<header> local args = ...; return (function(...) <chunk> end)(args)` that the
normal pipeline lifts (maru: 109 functions, 0 unlifted blocks).

DEOB_NO_UNWRAP150=1 turns it off. Imports nothing of the lifter (dump exe)."""
import os
import re
import subprocess
import sys

_PRELUDE = r'''
local __hex = function(s)
  return (string.gsub(s, ".", function(c) return string.format("%02x", string.byte(c)) end))
end
local __bufhex = function(b)
  local n, parts, i = buffer.len(b), {}, 0
  while i < n do
    local j = math.min(n, i + 4096)
    local t = table.create(j - i)
    for k = i, j - 1 do t[k - i + 1] = string.format("%02x", buffer.readu8(b, k)) end
    parts[#parts + 1] = table.concat(t)
    i = j
  end
  return table.concat(parts)
end
loadstring = function(src, name)
  return function(...)
    local t = table.pack(...)
    print("\0UNWRAP CHUNK " .. tostring(name))
    print(__hex(src))
    print("\0UNWRAP ARGS " .. t.n)
    for i = 1, t.n do
      local v = t[i]
      local ty = typeof(v)
      if ty == "buffer" then print("buffer"); print(__bufhex(v))
      elseif ty == "string" then print("string"); print(__hex(v))
      elseif ty == "number" then print("number"); print(string.format("%.17g", v))
      elseif ty == "boolean" then print("boolean"); print(tostring(v))
      elseif ty == "nil" then print("nil"); print("")
      else print("other"); print(ty) end
    end
    print("\0UNWRAP END")
    error("\0UNWRAP STOP", 0)
  end
end
local __wrapped = function(...)
'''

_EPILOGUE = "\nend\nprint(pcall(__wrapped))\n"


def is_compressed_wrapper(source):
    head = source[:4000]
    ends = head + source[-8000:]       # (15.2: the blob comes first, the decompressor last)
    return ("Luraph Decompression Error" in ends and "loadstring" in ends
            and (re.search(r"Luraph Obfuscator v15\.0\b", head) is not None
                 # (15.1 / 15.2 wrappers run fine in the harness for small files: opt-in)
                 or (os.environ.get("DEOB_UNWRAP150_ALL") is not None
                     and re.search(r"Luraph Obfuscator v15\.", head) is not None)))


_MODE_IF = re.compile(r"if (\w+)==(\d+) then ((?:\w+,)*\w+)=((?:\w+,)*\w+);while true do")


def hoist_mode_assign(chunk):
    """Round 61 (15.2 big): `if k==18 then U,y,L,cp=w,H,D,k;while true do ... end;else
    y,L,U,cp=H,D,w,k;end;if cp==4 then while true do ...` -> the assignment before the
    `if` (the else branch assigns the same values again), so every mode loop is the first
    statement of its `if` like the lifter expects. Only when such an else exists.
    DEOB_NO_HOIST_MODE=1: off."""
    if os.environ.get("DEOB_NO_HOIST_MODE"):
        return chunk
    out, pos, n = [], 0, 0
    for m in _MODE_IF.finditer(chunk):
        lhs, rhs = m.group(3).split(","), m.group(4).split(",")
        if len(lhs) != len(rhs):
            continue
        pairs = sorted(zip(lhs, rhs))
        found = False
        for e in re.finditer(r"else ((?:\w+,)*\w+)=((?:\w+,)*\w+);end;", chunk[m.end():m.end() + 400000]):
            l2, r2 = e.group(1).split(","), e.group(2).split(",")
            if len(l2) == len(r2) and sorted(zip(l2, r2)) == pairs:
                found = True
                break
        if not found:
            continue
        out.append(chunk[pos:m.start()])
        out.append("%s=%s;if %s==%s then while true do" % (m.group(3), m.group(4), m.group(1), m.group(2)))
        pos = m.end()
        n += 1
    if not n:
        return chunk
    out.append(chunk[pos:])
    print("[*] 15.2 mode loops: %d assignment(s) moved before their mode test" % n, file=sys.stderr)
    return "".join(out)


def _lua_value(kind, text):
    if kind == "buffer":
        return None     # (built from hex in the file)
    if kind == "string":
        return None
    if kind == "number":
        return text
    if kind == "boolean":
        return "true" if text.strip() == "true" else "false"
    if kind == "nil":
        return "nil"
    raise ValueError("argument of type %s" % text.strip())


def unwrap(source, luau, workdir, timeout=300):
    """-> unpacked source text, or None (not a wrapper / anything unexpected)."""
    if os.environ.get("DEOB_NO_UNWRAP150") or not is_compressed_wrapper(source):
        return None
    m = re.match(r"\s*(--[^\n]*\n)", source)
    header = m.group(1) if m else "-- This file was protected using Luraph Obfuscator v15.0 [https://lura.ph/]\n"
    script = os.path.join(workdir, "unwrap150.luau")
    with open(script, "w", encoding="latin-1", newline="\n") as f:
        f.write(_PRELUDE)
        f.write(source)
        f.write(_EPILOGUE)
    try:
        out = subprocess.run([luau, script], capture_output=True, timeout=timeout).stdout.decode("latin-1")
    except (OSError, subprocess.TimeoutExpired) as ex:
        print("[!] 15.0 wrapper: unpack run failed (%s)" % ex, file=sys.stderr)
        return None
    finally:
        try:
            os.remove(script)
        except OSError:
            pass
    out = out.replace("\r\n", "\n")
    mm = re.search(r"\x00UNWRAP CHUNK (.*)\n([0-9a-f]*)\n\x00UNWRAP ARGS (\d+)\n(.*?)\x00UNWRAP END", out, re.S)
    if not mm:
        print("[!] 15.0 wrapper: the decompressor did not reach loadstring; tracing the file as it is",
              file=sys.stderr)
        return None
    chunk = bytes.fromhex(mm.group(2)).decode("latin-1")
    chunk = hoist_mode_assign(chunk)
    n = int(mm.group(3))
    lines = mm.group(4).split("\n")
    pre, names = [], []
    try:
        for i in range(n):
            kind, text = lines[2 * i], lines[2 * i + 1]
            nm = "__LPH_ARG%d" % (i + 1)
            if kind in ("buffer", "string"):
                pre.append('local %s = "%s"\n' % (nm, text))
                if kind == "buffer":
                    pre.append("do local h, b = %s, buffer.create(#%s // 2)\n"
                               "for i = 0, #h // 2 - 1 do buffer.writeu8(b, i, tonumber(string.sub(h, 2 * i + 1, 2 * i + 2), 16)) end\n"
                               "%s = b end\n" % (nm, nm, nm))
                else:
                    pre.append("%s = (string.gsub(%s, \"%%x%%x\", function(x) return string.char(tonumber(x, 16)) end))\n"
                               % (nm, nm))
            else:
                pre.append("local %s = %s\n" % (nm, _lua_value(kind, text)))
            names.append(nm)
    except (IndexError, ValueError) as ex:
        print("[!] 15.0 wrapper: cannot rebuild the chunk's arguments (%s); tracing the file as it is" % ex,
              file=sys.stderr)
        return None
    print("[*] Luraph 15.x compressed file: unpacked the VM chunk %r (%d bytes, %d argument(s)) offline; "
          "lifting it directly (DEOB_NO_UNWRAP150=1: old way)" % (mm.group(1), len(chunk), n), file=sys.stderr)
    # The chunk called with the buffer only RETURNS the script's main function; the wrapper
    # then calls that with its own varargs (`:e()(...)` in maru, `:I()(...)` in 15.2). Round 61:
    # without that second call the lift saw only the bootstrap. The chunk stays at the top
    # level (one Lua function level fewer; 15.1/15.2 payloads check their depth).
    body = chunk.lstrip()
    tail = re.search(r"\(\s*\.\.\.\s*\)\s*;?\s*$", body)
    if body.startswith("return") and tail is not None and not os.environ.get("DEOB_UNWRAP_FUNC"):
        return (header + "".join(pre) + "local __LPH_MAIN = " + body[6:tail.start()] + "(" + ", ".join(names)
                + ")\nreturn __LPH_MAIN(...)\n")
    return (header + "".join(pre) + "return (function(...)\n" + chunk + "\nend)(" + ", ".join(names) + ")(...)\n")
