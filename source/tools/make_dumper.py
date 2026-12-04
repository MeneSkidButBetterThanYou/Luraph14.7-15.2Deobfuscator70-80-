"""Dump build of a Luraph v15 script for a REAL Roblox run (executor or Studio).

    python deob.py input.lua --make-dumper [--prev-dump input.protos.json] [--cfg dump_after=10 ...]
    python tools/make_dumper.py input.lua [-o input.dumper.lua] [--prev-dump D] [--cfg k=v ...]

The result (input.dumper.lua) is the script with the same VM hooks the
offline harness uses (driver.patch_entries) plus a small runtime on line 1
(tools/dumper_rt.luau) that serializes the VM protos after the script ran for
`dump_after` seconds. Run it in Roblox; it writes input.protos.json
(writefile) or prints it to the Output in chunks (tools/join_dump.py rebuilds
the file). Then: python deob.py input.lua --from-dump input.protos.json

Nothing else of the offline harness is added: no fake globals, no wrapped
main chunk (the C-call depth is the normal one), line numbers unchanged (the
runtime sits on line 1, in front of Luraph's header comment).

--cfg options (dumper only):
  dump_after=N     seconds after start to dump (default 10)
  dump_again=N     dump again every N seconds (executor: overwrites the file)
  oracle=true      pre-decode lazy constants (experimental, can hang: off by default)
  hooks=false      (diagnosis) no VM hooks: the dump is empty
  verbose=false    no progress messages in the console
  heartbeat_s=N    print an 'alive' line every N seconds (diagnosis)
  oracle_max=N     highest operand value decoded per decoder (default: highest seen, <= 65535)
  oracle_seconds=N time limit for the pre-decoding (default 120)
  chunks=false     keep the real loadstring in the VM table (no chunk capture)
  spin=false       no loop counter (then a runaway decode cannot be stopped)
  writefile=false  always print the dump (Studio-style) even if writefile exists
  clipboard=false  never setclipboard the dump
  chunk_size=N     characters per printed Output chunk (default 190000)
  yield_ms=N       yield (task.wait) every N ms while dumping (default 250, 0 = never)
  out_name=NAME    file name for writefile (default <input>.protos.json)
  sink=test        (offline tests) hand the dump to the global __DEOB_TEST_SINK()
  exec_hash=true   record the execution trace (exec_hash_block=N, exec_seq_from=K, exec_seq_n=M)
  exec_stop=N      with exec_hash: every VM thread raises after N dispatch iterations (the
                   script's application code never starts; for comparison runs)
  exec_only=true   dump the execution trace alone (no protos, no tables: a small file)
  exec_pcs=true    record the executed pcs and their successors ("executed", "run_succ")
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

RT_NAMES = "__PID,__ENT,__SKIPP,__PF,__PM,__PLAST,__PA,__PK,__SPIN,__LS"
RT_TUPLE = "PID, ENT, SKIPP, PF, PM, PLAST, PA, PK, SPIN, LS"

GLOBAL_FNS = ("assert error getmetatable ipairs next newproxy pairs pcall print rawequal rawget rawlen rawset "
              "select setmetatable tonumber tostring type typeof unpack xpcall getfenv setfenv loadstring "
              "require tick time wait delay spawn warn gcinfo collectgarbage elapsedTime settings UserSettings "
              "version printidentity ypcall stats "
              # executor API (as envlog's roblox_only list)
              "makefolder clonefunction setrawmetatable hookmetamethod getexecutorname getrawmetatable "
              "isgameactive getrenv toclipboard newcclosure request isfunctionhooked cloneref isexecutorclosure "
              "hookfunction isfile isrbxactive setidentity ishooked makereadonly getnilinstances restorefunction "
              "setclipboard isreadonly getscriptclosure getconnections checkcaller setreadonly getinstances "
              "checkclosure firetouchinterest queueonteleport compareinstances delfile readfile base64_encode "
              "lz4decompress isfolder getthreadidentity setthreadidentity newlclosure getthreadcontext getidentity "
              "getcallingscript getgenv getsenv getscripts getrunningscripts getloadedmodules getreg base64_decode "
              "fireproximityprompt http_request queue_on_teleport islclosure getcustomasset gethui listfiles "
              "fireclickdetector writefile lz4compress appendfile getgc makewritable getnamecallmethod "
              "replaceclosure iscclosure identifyexecutor").split()
LIBS = "string table math bit32 buffer coroutine utf8 os debug task vector".split()
DATATYPES = ("Vector3 Vector2 CFrame Color3 UDim UDim2 BrickColor Instance TweenInfo NumberRange NumberSequence "
             "NumberSequenceKeypoint ColorSequence ColorSequenceKeypoint Rect Ray Region3 Region3int16 Random "
             "DateTime PhysicalProperties Axes Faces Vector3int16 Vector2int16 Path2DControlPoint Font "
             "OverlapParams RaycastParams SharedTable Content CatalogSearchParams DockWidgetPluginGuiInfo "
             "FloatCurveKey RotationCurveKey PathWaypoint").split()


def lua_str(s):
    """A one-line Luau string literal (the runtime must stay on line 1)."""
    out = []
    for ch in s:
        o = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif 32 <= o < 127:
            out.append(ch)
        else:
            out.append("\\%03d" % o)
    # \ddd followed by a digit would be read as part of the escape: %03d is always 3 digits, fine
    return '"' + "".join(out) + '"'


def lua_lit(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None:
        return "nil"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return lua_str(v)
    if isinstance(v, dict):
        return "{" + ",".join("[%s]=%s" % (lua_lit(k), lua_lit(x)) for k, x in v.items()) + "}"
    if isinstance(v, (list, tuple)):
        return "{" + ",".join(lua_lit(x) for x in v) + "}"
    raise TypeError(v)


def minify(src):
    """Comments out, every token on one line (lexer.py)."""
    import lexer
    toks = [t for k, t in lexer.tokenize(src) if k != "comment"]
    for t in toks:
        if "\n" in t:
            raise ValueError("dumper runtime: token with a newline: %r" % t[:40])
    return " ".join(toks)


def globals_lua():
    fns = ",".join("[%s]=%s" % (lua_str(n), n) for n in GLOBAL_FNS)
    libs = ",".join("%s=%s" % (n, n) for n in LIBS)
    dts = ",".join("%s=%s" % (n, n) for n in DATATYPES)
    return ("{fns={%s},libs={%s},dts={%s},G=_G,testsink=function() local g=getgenv and getgenv() return (type(g)=='table' and rawget(g,'__DEOB_TEST_SINK')) or __DEOB_TEST_SINK end,"
            "executor=(function() local f=identifyexecutor or getexecutorname if type(f)=='function' then "
            "local ok,a,b=pcall(f) if ok then return tostring(a)..(b and (' '..tostring(b)) or '') end end "
            "return nil end)()}" % (fns, libs, dts))


LOADSTRING_SLOT = re.compile(r"(?<![.\w])((?:\[\d+\]|[A-Za-z_]\w*)\s*=\s*)loadstring(?=\s*[,;}])")


EXEC_RE = re.compile(r"\bwhile\s*(?:true\b|\(\s*true\s*\))\s*do\b\s*(?:local\s+)?([A-Za-z_]+)(?:,[A-Za-z_]+)*=([A-Za-z_]+)\[([A-Za-z_]+)\];")


def patch_exec_hash(text):
    """Round 24: every dispatch loop head feeds (pc, array length) into a block
    hash (__SPIN.xs) and, inside the window, records [len, pc, op, i]
    (__SPIN.xw). Table operations on the hook table only; the same formula as
    driver.patch_exec's so tools/exec_divergence.py can compare the two runs."""
    def snip(m):
        op, arr, pc = m.group(1), m.group(2), m.group(3)
        return (m.group(0) + "__SPIN.xn=__SPIN.xn+1;if __SPIN.xn>__SPIN.xstop then __SPIN.xe(__SPIN.xerr,0) end;"
                "__SPIN.xh=(__SPIN.xh*31+%s*7+#%s)%%2147483648;"
                "if __SPIN.xn%%__SPIN.xb==0 then __SPIN.xs[#__SPIN.xs+1]=__SPIN.xh;__SPIN.xh=0;end;"
                "if __SPIN.xn>=__SPIN.xf and __SPIN.xm<__SPIN.xN then __SPIN.xm=__SPIN.xm+1;"
                "__SPIN.xw[__SPIN.xm]={#%s,%s,%s,__SPIN.xn};end;" % (pc, arr, arr, pc, op)
                + watch.replace("%PC%", pc))
    # Round 33: DEOB_DUMP_WATCH=LO:HI:expr1,expr2 (raw Lua, no calls) -> "reg_watch" rows
    watch = ""
    dw = os.environ.get("DEOB_DUMP_WATCH")
    if dw:
        lo, hi, cells = dw.split(":", 2)
        watch = ("if __SPIN.xn>=%s and __SPIN.xn<=%s then __SPIN.rw[#__SPIN.rw+1]={__SPIN.xn,%%PC%%,%s,n=%d};end;"
                 % (lo, hi, cells, len(cells.split(",")) + 2))
    return EXEC_RE.sub(snip, text)


EXEC_PCS = [False]      # set by build() from --cfg exec_pcs=true


def patch_exec_pcs(text):
    """Round 46: every dispatch loop head marks its pc as executed (__SPIN.ex[array][pc]) and
    notes the pc that followed the previous one of the same array (__SPIN.sx, 0 = several):
    what driver.patch_exec records offline. Table operations on the hook table only."""
    def snip(m):
        arr, pc = m.group(2), m.group(3)
        return (m.group(0)
                + "if __SPIN.ex[ARR]==nil then __SPIN.ex[ARR]={}end;__SPIN.ex[ARR][PC]=true;"
                  "if __SPIN.pa==ARR and __SPIN.pp~=PC then if __SPIN.sx[ARR]==nil then __SPIN.sx[ARR]={}end;"
                  "if __SPIN.sx[ARR][__SPIN.pp]==nil then __SPIN.sx[ARR][__SPIN.pp]=PC "
                  "elseif __SPIN.sx[ARR][__SPIN.pp]~=PC then __SPIN.sx[ARR][__SPIN.pp]=0 end;end;"
                  "__SPIN.pa=ARR;__SPIN.pp=PC;".replace("ARR", arr).replace("PC", pc))
    return EXEC_RE.sub(snip, text)


def instrument(source, path, spin=True, chunks=True, hooks=True, exec_hash=False):
    """patch_entries + loadstring slot + spin hook; -> (text, n loadstring slots)."""
    from obfuscators.luraph_v15 import driver
    text = driver.patch_entries(source, path) if hooks else source
    if exec_hash:
        text = patch_exec_hash(text)
    if EXEC_PCS[0]:
        text = patch_exec_pcs(text)
    n = 0
    if chunks:
        text, n = LOADSTRING_SLOT.subn(r"\1__LS", text)
    if spin:
        text = driver.patch_spin(text)
    return text, n


def wrap_chunk(source, spin=True, chunks=True, tmpdir=None, exec_hash=False):
    """An instrumented loadstring'd VM chunk: `local <hooks> = ...; return
    function(...) <chunk> end`. The dumper's loadstring wrapper calls the
    loaded code once with its tables and returns the inner function, so the
    chunk runs with no extra frame and its line numbers unchanged."""
    import tempfile
    import harness
    d = tmpdir or tempfile.mkdtemp(prefix="deob_dumper_")
    p = os.path.join(d, "_chunk_%s.luau" % harness.chunk_key(source))
    with open(p, "w", encoding="latin-1", newline="") as f:
        f.write(source)
    try:
        text, _ = instrument(source, p, spin, chunks, True, exec_hash)
    finally:
        os.remove(p)
    return "local %s=...;return function(...) %s\nend" % (RT_NAMES, text)


def build(source, path, cfg, chunk_sources=()):
    """-> dumper text, info dict."""
    import harness
    from obfuscators.luraph_v15 import restore_header_newline
    source = restore_header_newline(source)
    spin = cfg.get("spin", True) is not False
    use_chunks = cfg.get("chunks", True) is not False
    exec_hash = bool(cfg.get("exec_hash"))
    EXEC_PCS[0] = bool(cfg.get("exec_pcs"))
    text, nls = instrument(source, path, spin, use_chunks, cfg.get("hooks", True) is not False, exec_hash)
    inst = {}
    for src in chunk_sources:
        try:
            inst[harness.chunk_key(src)] = wrap_chunk(src, spin, use_chunks, exec_hash=exec_hash)
        except Exception as e:  # noqa: BLE001
            print("[!] could not instrument a loadstring'd chunk (%s); it runs as is" % e, file=sys.stderr)
    with open(os.path.join(HERE, "dumper_rt.luau"), encoding="utf-8") as f:
        rt = f.read()
    rcfg = {k: v for k, v in cfg.items() if k not in ("discover", "hooks")}
    rt = (rt.replace("__CFG__", lua_lit(rcfg)).replace("__INST__", lua_lit(inst))
          .replace("__GLOBALS__", globals_lua()).replace("__RT_TUPLE__", RT_TUPLE))
    prefix = minify(rt)
    lines = text.split("\n")
    lines[0] = prefix + " " + lines[0]
    out = "\n".join(lines)
    if out.count("\n") != source.count("\n"):
        raise RuntimeError("dumper build changed the line count")
    return out, {"loadstring_slots": nls, "chunks_instrumented": len(inst), "bytes": len(out)}


def check_syntax(path):
    """Parse the result with the bundled luau-ast (raises on a syntax error)."""
    from obfuscators.luraph_v15 import vmmap
    vmmap.load_ast(path)


def load_prev(prev_path):
    """Chunks and constant requests from an earlier dump (+ its .requests.json)."""
    chunks, req, bufs = [], None, None
    with open(prev_path, encoding="utf-8") as f:
        d = json.load(f)
    import harness
    for key, hx in (d.get("chunks") or {}).items():
        src = bytes.fromhex(hx).decode("latin-1")
        if harness.chunk_key(src) == key:      # (older dumps stored "instrumented" instead)
            chunks.append(src)
    rq = re.sub(r"\.protos\.json$|\.json$", "", prev_path) + ".requests.json"
    if os.path.isfile(rq):
        with open(rq, encoding="utf-8") as f:
            r = json.load(f)
        req, bufs = r.get("force_req") or None, r.get("force_buf") or None
    return chunks, req, bufs


def default_out_name(input_path):
    base = os.path.basename(input_path)
    return re.sub(r"(\.luau?|\.txt)?$", "", base, count=1) + ".protos.json"


def make(input_path, out_path=None, cfg=None, prev_dump=None, chunk_sources=None):
    cfg = dict(cfg or {})
    with open(input_path, "rb") as f:
        source = f.read().decode("latin-1")
    chunks = list(chunk_sources or [])
    if prev_dump:
        pc, req, bufs = load_prev(prev_dump)
        chunks += pc
        if req and "force_req" not in cfg:
            cfg["force_req"] = req
        if bufs and "force_buf" not in cfg:
            cfg["force_buf"] = bufs
    cfg.setdefault("out_name", default_out_name(input_path))
    cfg.setdefault("build", os.path.basename(input_path))
    out_path = out_path or re.sub(r"(\.luau?|\.txt)?$", "", input_path, count=1) + ".dumper.lua"
    # the hooks are placed with luau-ast on the (header-fixed) source file
    from obfuscators.luraph_v15 import restore_header_newline
    fixed = restore_header_newline(source)
    src_path = input_path
    if fixed != source:
        import tempfile
        src_path = os.path.join(tempfile.mkdtemp(prefix="deob_dumper_"), os.path.basename(input_path))
        with open(src_path, "w", encoding="latin-1", newline="") as f:
            f.write(fixed)
    seen, uniq = set(), []
    import harness
    for c in chunks:
        k = harness.chunk_key(c)
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    text, info = build(fixed, src_path, cfg, uniq)
    with open(out_path, "w", encoding="latin-1", newline="") as f:
        f.write(text)
    check_syntax(out_path)
    info["path"] = out_path
    info["out_name"] = cfg["out_name"]
    info["force_req"] = len((cfg.get("force_req") or "").split(";")) if cfg.get("force_req") else 0
    return info


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input")
    ap.add_argument("-o", "--output")
    ap.add_argument("--prev-dump", help="an earlier dump: instrument its loadstring'd chunks, answer its "
                                        "constant requests (<dump>.requests.json from --from-dump)")
    ap.add_argument("--cfg", action="append", default=[], metavar="KEY=VALUE")
    a = ap.parse_args()
    import harness
    cfg = {}
    for kv in a.cfg:
        k, _, v = kv.partition("=")
        cfg[k] = harness.parse_cfg_value(v)
    info = make(a.input, a.output, cfg, a.prev_dump)
    print(json.dumps(info))


if __name__ == "__main__":
    main()
