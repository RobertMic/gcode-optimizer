"""Compare gbench's time model with Bambu Studio's own estimates on a set of sliced files.

usage: python3 calibrate.py DIR [DIR ...]        e.g. runs/n04 runs/polysonic

Each DIR holds the folders sweep.py writes (NAME/plate_1.gcode and NAME/result.json). Prints both times and the
error per file, then the mean. Run it after changing the planner in verifier/ or updating Bambu Studio: the last
figures are in docs/findings/bambu-studio.md. FLAGS="g29_before_print_flag=0" passes firmware flags on to gbench.
"""
import json, subprocess, sys, glob, os, re
GB = os.path.join(os.path.dirname(__file__), '..', 'verifier', 'target', 'release', 'gbench')
roots = sys.argv[1:]
if not roots or {'-h', '--help'} & set(roots):
    print(__doc__); sys.exit(0 if roots else 2)
flags = os.environ.get('FLAGS', '').split()
rows = []
for root in roots:
    for res in sorted(glob.glob(os.path.join(root, '*', 'result.json'))):
        d = os.path.dirname(res); g = os.path.join(d, 'plate_1.gcode')
        if not os.path.exists(g): continue
        r = json.load(open(res))
        if r.get('return_code') != 0: continue
        bambu = r['sliced_plates'][0]['total_predication']
        head = open(g).read(4000)
        m = re.search(r'model printing time: (?:(\d+)h )?(\d+)m (\d+)s', head)
        model_t = (int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3))) if m else None
        out = os.path.join(d, 'gbench.json')
        cmd = [GB, g, '--json', out, '--brief'] + sum([['--flag', f] for f in flags], [])
        subprocess.run(cmd, capture_output=True)
        rep = json.load(open(out))['report']
        rows.append((os.path.relpath(d, os.path.dirname(root)), bambu, model_t, rep['total_s'], rep['sections_s']))
errs = []
for name, bambu, model_t, ours, sec in rows:
    e = (ours - bambu) / bambu * 100; errs.append(e)
    print(f"{name:42s} bambu {bambu/60:7.1f} min   gbench {ours/60:7.1f} min   {e:+5.1f}%   (start {sec['start']/60:.1f}, end {sec['end']/60:.1f})")
if errs:
    import statistics
    print(f"\n{len(errs)} files: mean error {statistics.mean(errs):+.2f}%, mean |error| {statistics.mean(map(abs, errs)):.2f}%, worst {max(errs, key=abs):+.2f}%")
