"""Diff the harness's environment layout with Roblox's (roblox_layout.txt).

    python tools/layout_check.py [--cfg k=v ...]

Runs tools/layout_probe.luau through the harness in the Luraph 15.1
configuration and prints one line per difference (exit 1 if any)."""
import os, re, subprocess, sys

here = os.path.dirname(os.path.abspath(__file__))
root = os.path.dirname(here)
want = {}
for line in open(os.path.join(root, 'roblox_layout.txt'), encoding='utf-8'):
    line = line.strip()
    if not line or line.startswith('#') or line.startswith('err '):
        continue
    parts = line.split(' ')
    key = ' '.join(parts[:2]) if parts[0] == 'lib' else parts[0]
    val = parts[2] if parts[0] == 'lib' else (parts[1] if len(parts) > 1 else '')
    if parts[0] == 'env':
        val = ','.join(sorted(val.split(',')))
    want[key] = val
out_dir = os.path.join(root, 'output', 'layout_check')
os.makedirs(out_dir, exist_ok=True)
cmd = [sys.executable, os.path.join(root, 'deob.py'), os.path.join(here, 'layout_probe.luau'),
       '--obfuscator', 'luraph_v15', '--max-runs', '1', '--no-devirt',
       '--cfg', 'main_direct=false', '--cfg', 'wait_yields=1',
       '-o', os.path.join(out_dir, 'probe.lua'), '--raw', os.path.join(out_dir, 'probe.raw.txt')]
for a in sys.argv[1:]:
    cmd.append(a)
subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
raw = open(os.path.join(out_dir, 'probe.raw.txt'), encoding='latin-1').read()
m = re.search(r'LAYOUTPROBE\\n(.*?)\\nLAYOUTPROBE-END', raw, re.S)
if not m:
    m = re.search(r'LAYOUTPROBE\n(.*?)\nLAYOUTPROBE-END', raw, re.S)
if not m:
    print('probe output not found; see', os.path.join(out_dir, 'probe.raw.txt'))
    sys.exit(2)
got = {}
for line in m.group(1).replace('\\n', '\n').split('\n'):
    parts = line.strip().split(' ')
    if not parts or not parts[0]:
        continue
    key = ' '.join(parts[:2]) if parts[0] == 'lib' else parts[0]
    val = parts[2] if parts[0] == 'lib' and len(parts) > 2 else (parts[1] if parts[0] != 'lib' and len(parts) > 1 else '')
    got[key] = val
bad = 0
for key, val in want.items():
    g = got.get(key)
    if g != val:
        bad += 1
        print('DIFF %-14s roblox: %s' % (key, val))
        print('     %-14s harness: %s' % ('', g))
print('%d of %d layout items match Roblox' % (len(want) - bad, len(want)))
sys.exit(1 if bad else 0)
