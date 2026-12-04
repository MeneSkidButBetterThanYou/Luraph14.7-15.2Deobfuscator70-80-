"""First divergence between two execution traces of the same script: the
offline harness run (deob.py ... --cfg exec_hash_block=N) and a real-Roblox
run of the dumper build (--make-dumper --cfg exec_hash=true
--cfg exec_hash_block=N), or any two such dumps.

    python tools/exec_divergence.py A.protos.json B.protos.json

Both dumps carry "exec_hashes": one hash per block of N dispatch iterations
over (pc, opcode-array length). The first differing block bounds the first
instruction where the runs took different paths. When both dumps also carry
an exact window ("executed_seq": [len, pc, op, iteration] entries; harness:
--cfg exec_seq_from=K, dumper: --cfg exec_seq_from=K --cfg exec_seq_n=M),
the first differing entry is printed too.
"""
import json
import sys


def load(path):
    d = json.load(open(path, encoding="utf-8"))
    hashes = d.get("exec_hashes") or []
    block = d.get("exec_hash_block") or 0
    seq = []
    lens = {}
    for tid, t in (d.get("tables") or {}).items():
        if isinstance(t, dict) and isinstance(t.get("arr"), list):
            lens[int(tid)] = len(t["arr"])
    for e in d.get("executed_seq") or []:
        a = e[0]
        n = -a if a < 0 else lens.get(a, a)       # harness: table id (or -length); dumper: length
        seq.append((n, e[1], e[2], e[3]))
    return d, hashes, block, seq


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    da, ha, ba, sa = load(sys.argv[1])
    db, hb, bb, sb = load(sys.argv[2])
    print("A: %d blocks of %s, %s iterations, status %s" % (len(ha), ba, da.get("executed_count"), da.get("runtime_status", "-")))
    print("B: %d blocks of %s, %s iterations, status %s" % (len(hb), bb, db.get("executed_count"), db.get("runtime_status", "-")))
    if ba != bb or not ba:
        sys.exit("[!] block sizes differ or missing (%s vs %s): rerun both with the same exec_hash_block" % (ba, bb))
    n = min(len(ha), len(hb))
    i = 0
    if "--from-block" in sys.argv:      # Round 33: skip the blocks before N (a resynchronised run)
        i = int(sys.argv[sys.argv.index("--from-block") + 1])
    while i < n and ha[i] == hb[i]:
        i += 1
    if i == n:
        print("hashes agree for all %d common blocks (iterations 1..%d)" % (n, n * ba))
        if len(ha) != len(hb):
            print("one run is longer: A %d blocks, B %d blocks; the shorter one stopped inside block %d" % (len(ha), len(hb), n + 1))
    else:
        print("first differing block: %d -> iterations %d..%d (window: --cfg exec_seq_from=%d)" % (i + 1, i * ba + 1, (i + 1) * ba, max(1, i * ba - 50)))
    if sa and sb:
        j = 0
        while j < min(len(sa), len(sb)) and sa[j][:3] == sb[j][:3]:
            j += 1
        if j < min(len(sa), len(sb)):
            print("window: first differing entry at index %d (iteration A %d / B %d):" % (j, sa[j][3], sb[j][3]))
            for k in range(max(0, j - 4), min(len(sa), len(sb), j + 4)):
                print("   %s A len=%d pc=%d op=%s | B len=%d pc=%d op=%s" % ("->" if k == j else "  ", sa[k][0], sa[k][1], sa[k][2], sb[k][0], sb[k][1], sb[k][2]))
        else:
            print("window: %d common entries agree" % min(len(sa), len(sb)))


if __name__ == "__main__":
    main()
