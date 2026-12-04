"""Rebuild <name>.protos.json from Roblox Studio's Output (dumper build, no writefile).

    python tools/join_dump.py output.txt [-o sample.protos.json]

Copy the whole Output window (right-click > Select All, Ctrl+C) into a text
file first. Timestamps / "- Client" prefixes are ignored. The DEOBDUMP-BEGIN
line has the size and a checksum: the result is checked against both.
"""
import argparse
import re
import sys


def checksum(s):
    h = 0
    for b in s.encode("latin-1", "replace"):
        h = (h * 31 + b) % 2147483648
    return h


def join(text):
    """-> list of (name, json, ok, message), one per dump in the text."""
    out = []
    for m in re.finditer(r"DEOBDUMP-BEGIN (\S+) parts=(\d+) bytes=(\d+) sum=(\d+)", text):
        name, n, size, total = m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4))
        parts = {}
        for p in re.finditer(r"DEOBDUMP (\d+)/%d (\S+)" % n, text[m.end():]):
            i = int(p.group(1))
            if i not in parts:
                parts[i] = p.group(2)
            if len(parts) == n:
                break
        missing = [i for i in range(1, n + 1) if i not in parts]
        js = "".join(parts.get(i, "") for i in range(1, n + 1))
        if missing:
            out.append((name, js, False, "missing parts %s (copy the whole Output)" % missing[:10]))
        elif len(js) != size or checksum(js) != total:
            out.append((name, js, False, "size/checksum mismatch (%d of %d bytes): the Output cut a line?" % (len(js), size)))
        else:
            out.append((name, js, True, "ok, %d bytes" % size))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("output_txt")
    ap.add_argument("-o", "--output")
    a = ap.parse_args()
    with open(a.output_txt, encoding="utf-8", errors="replace") as f:
        dumps = join(f.read())
    if not dumps:
        sys.exit("[!] no DEOBDUMP-BEGIN line found: did the dump run (wait the full time) and did you copy all of the Output?")
    name, js, ok, msg = ([d for d in dumps if d[2]] or dumps)[-1]
    path = a.output or name
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(js)
    print(("[+] " if ok else "[!] ") + "%s: %s" % (path, msg))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
