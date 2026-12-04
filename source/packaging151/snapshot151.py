"""Freeze the tool files for a build (Round 35d).

Other sessions edit the live tree while an exe is being built; a build that packs the tree
"as it is right now" can pick up a half-finished lifter change. This copies the files the exes
pack into a folder of their own and checks every one against the list of a build whose lift
was verified, so the new exe carries the verified lifter:

    python packaging151/snapshot151.py --ref output/build151/packed-files-all.json
           [--out output/build151/tree] [--use backend.py=backend.py.before_dumploops ...]
           [--mine app/tool151.py ...]

  --ref    packed-files-*.json of the verified build (file -> sha1)
  --use    for a file that differs from the reference: take this other file instead (it must
           have the reference's sha1), e.g. the backup another session made before its edit
  --mine   files that are allowed to differ from the reference (this build's own changes)
Files not in the reference (new ones) are copied as they are and listed.
Exit code 1 when a file differs and neither --use nor --mine explains it.
Then: python packaging151/build151.py --root <the folder>
"""
import argparse
import hashlib
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import filelist  # noqa: E402


def sha1(path):
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ref", required=True)
    ap.add_argument("--out", default=os.path.join(ROOT, "output", "build151", "tree"))
    ap.add_argument("--use", action="append", default=[], metavar="FILE=OTHER")
    ap.add_argument("--mine", action="append", default=[], metavar="FILE")
    a = ap.parse_args()
    with open(a.ref, encoding="utf-8") as f:
        ref = {k.split("/", 1)[1]: v for k, v in json.load(f).items()}
    use = dict(u.split("=", 1) for u in a.use)
    mine = set(a.mine)
    out = os.path.abspath(a.out)
    shutil.rmtree(out, ignore_errors=True)
    bad, new, swapped, same = [], [], [], 0
    for p, dest in filelist.tool_files(ROOT, "app"):
        rel = os.path.relpath(p, ROOT).replace(os.sep, "/")
        src = p
        if rel in ref and sha1(p) != ref[rel]:
            if rel in use:
                cand = os.path.join(ROOT, *use[rel].split("/"))
                if os.path.isfile(cand) and sha1(cand) == ref[rel]:
                    src = cand
                    swapped.append("%s <- %s" % (rel, use[rel]))
                else:
                    bad.append("%s: %s does not have the reference content either" % (rel, use[rel]))
            elif rel in mine:
                new.append(rel + " (changed for this build)")
            else:
                bad.append("%s differs from the verified build" % rel)
        elif rel not in ref:
            new.append(rel + " (new)")
        else:
            same += 1
        dst = os.path.join(out, *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
    print("snapshot: %s" % out)
    print("  %d files identical to the verified build" % same)
    for s in swapped:
        print("  taken from the pre-edit copy: " + s)
    for s in new:
        print("  not from the verified build: " + s)
    for s in bad:
        print("  [!] " + s)
    if bad:
        # Round 36: an unexplained difference leaves NO folder behind (a build started right
        # after, with its exit status lost in a pipe, packed the live files once)
        shutil.rmtree(out, ignore_errors=True)
        print("  [!] nothing was frozen: explain each difference with --use or --mine")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
