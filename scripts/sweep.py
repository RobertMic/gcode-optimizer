"""Slice a 3MF with setting overrides via the Bambu Studio CLI, then score each result with gbench.

usage: python3 sweep.py PROJECT.3mf OUTDIR VARIANTS.json [--limits REF.gcode] [--ref NAME] [--flag k=v ...]

VARIANTS.json maps a name to setting overrides, e.g. {"lean": {"sparse_infill_density": "10%"}}.
A key "__files" may hold extra files to place in the 3MF (e.g. Metadata/layer_config_ranges.xml).
Limits always come from --limits (the untouched reference slice), never from the variant itself.
"""
import json, os, shutil, subprocess, sys, zipfile, argparse
from make_print import SLICE_TIMEOUT, run_slicer, slicer_result

from environment import BINARY as BAMBU
GBENCH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'verifier', 'target', 'release', 'gbench')

def make_3mf(src, dst, over):
    over = dict(over)
    extra = over.pop('__files', {})
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zo:
        for fn, txt in extra.items():
            zo.writestr(fn, txt)
        for it in zi.infolist():
            if it.filename in extra:
                continue
            data = zi.read(it.filename)
            if it.filename == 'Metadata/project_settings.config':
                cfg = json.loads(data)
                for k, v in over.items():
                    if isinstance(cfg.get(k), list) and not isinstance(v, list):
                        v = [v] * len(cfg[k])
                    cfg[k] = v
                data = json.dumps(cfg, indent=1).encode()
            zo.writestr(it, data)

def slice_one(src, outdir, name, over):
    d = os.path.join(outdir, name)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    tmf = os.path.join(d, 'in.3mf')
    make_3mf(src, tmf, over)
    with open(os.path.join(d, 'log.txt'), 'w') as log:
        try:
            run = run_slicer([BAMBU, '--slice', '0', '--outputdir', d, tmf], timeout=SLICE_TIMEOUT, stdout=log, stderr=subprocess.STDOUT)
        except subprocess.TimeoutExpired:
            return d, {'return_code': -1, 'error_string': f'Bambu Studio timed out after {SLICE_TIMEOUT} s'}
    r = slicer_result(d, status=run.returncode)
    return d, r

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('project'); ap.add_argument('outdir'); ap.add_argument('variants')
    ap.add_argument('--limits', required=True, help="reference G-code whose limits apply, or 'self' to use each variant's own profile")
    ap.add_argument('--ref', help='variant name to compare the others against (equivalence)')
    ap.add_argument('--flag', action='append', default=[])
    a = ap.parse_args()
    variants = json.load(open(a.variants))
    os.makedirs(a.outdir, exist_ok=True)
    rows = []
    for name, over in variants.items():
        d, r = slice_one(a.project, a.outdir, name, over)
        if r.get('return_code') != 0:
            rows.append((name, None, r.get('error_string'))); continue
        g = os.path.join(d, 'plate_1.gcode')
        cmd = [GBENCH, g, '--limits', g if a.limits == 'self' else a.limits, '--json', os.path.join(d, 'gbench.json')]
        if a.ref and name != a.ref:
            cmd += ['--ref', os.path.join(a.outdir, a.ref, 'plate_1.gcode')]
        for f in a.flag: cmd += ['--flag', f]
        p = subprocess.run(cmd, capture_output=True, text=True)
        open(os.path.join(d, 'gbench.txt'), 'w').write(p.stdout + p.stderr)
        j = json.load(open(os.path.join(d, 'gbench.json')))
        rows.append((name, j, r['sliced_plates'][0]['total_predication']))
    print(f"{'variant':30s} {'gbench':>9s} {'bambu':>9s} {'bound':>9s} {'eff':>5s} {'white mm3':>9s} {'chg':>4s} {'top-col':>7s} violations")
    for name, j, x in rows:
        if j is None:
            print(f"{name:30s} FAILED {x}"); continue
        rep = j['report']; eq = j.get('compare', {}).get('equivalence')
        m = lambda s: f"{int(s//3600)}h{int(s%3600//60):02d}m"
        v = {k: n for k, n in rep['violation_counts'].items() if not k.endswith('clamped_by_firmware')}
        print(f"{name:30s} {m(rep['total_s']):>9s} {m(x):>9s} {m(rep['floor']['total_s']):>9s} {rep['efficiency']*100:4.0f}% "
              f"{rep['volume_by_tool_mm3'][0]:9.0f} {rep['counts']['filament_changes']:4d} "
              f"{(eq['top_color_agreement']*100 if eq else 100):6.2f}% {v if v else 'ok'}")

if __name__ == '__main__':
    main()
