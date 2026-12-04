"""Run a dumper build (tools/make_dumper.py) offline in the harness, as a
stand-in for the real Roblox run (tests, and chunk discovery for 15.0).

    python tools/run_dumper_offline.py input.dumper.lua -o input.protos.json [--cfg k=v]

The build must be made with --cfg sink=test: the dump then goes to the real
stdout through a test-only global the harness prelude sets (a real Roblox
run uses writefile / print instead). Exit 0 when a dump was written.
"""
import argparse
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

PRELUDE = "rawset(genv, '__DEOB_TEST_SINK', rprint) rawset(genv, '__DEOB_TEST_RAW', raw)"


def run(dumper_path, out_path, cfg=None, timeout=900, v151=None, stall=120):
    """-> (ok, message). Writes the joined dump to out_path."""
    import harness
    with open(dumper_path, "rb") as f:
        src = f.read().decode("latin-1")
    c = {"time_budget": 60, "executor": "Wave", "prelude": PRELUDE, "spin": 64}
    if v151 is None:
        v151 = "Luraph Obfuscator v15.1" in src[:200000]
    if v151:
        c.update({"main_direct": True, "wait_yields": True})
    c.update(cfg or {})
    luau = harness.find_luau()
    hpath = os.path.join(tempfile.mkdtemp(prefix="deob_dumper_run_"), "harness.luau")
    body, err = harness.run_once(luau, src, c, hpath, timeout, False, None, stall)
    raw = harness.LAST_RAW[0] or ""
    parts = re.findall(r"\x00DEOBDUMP (\d+)/(\d+) ([^\n]*)", raw)
    if not parts:
        tail = (body or err or raw)[-1500:]
        return False, "no dump in the output (%s)" % tail.replace("\n", " | ")[-800:]
    # several dumps (dump_again): keep the last complete one
    groups, cur = [], []
    for i, n, data in parts:
        if i == "1":
            cur = []
            groups.append(cur)
        cur.append((int(i), int(n), data))
    best = None
    for g in groups:
        if g and len(g) == g[0][1]:
            best = g
    if best is None:
        return False, "the dump in the output is incomplete"
    js = "".join(d for _, _, d in best)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(js)
    status = re.search(r"^-- run status: ([^\r\n]*)", body or "", re.M)
    return True, "dump %d bytes (%s)" % (len(js), status.group(1) if status else "status unknown")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dumper")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--cfg", action="append", default=[])
    a = ap.parse_args()
    import harness
    cfg = {}
    for kv in a.cfg:
        k, _, v = kv.partition("=")
        cfg[k] = harness.parse_cfg_value(v)
    ok, msg = run(a.dumper, a.output, cfg, a.timeout)
    print(("[+] " if ok else "[!] ") + msg, file=sys.stderr)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
