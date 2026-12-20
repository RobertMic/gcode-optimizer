#!/usr/bin/env python3
"""The accurate mode of the simulator: how warm the plastic is during a print, how it moves, and the pressure in the nozzle. Nothing goes to the printer.

  simulate.py FILE [--estimate] [--here] [--voxel MM] [--chamber C] [--room C] [--minutes N] [--plate N] [--ref FILE] [--rh [N=]VALUE]
              [--effect [N=]NAME=STATE] [--without STEPS] [--json FILE]

FILE is sliced: a .gcode file or a .gcode.3mf file. First gbench gives an estimate of the run time for each voxel size. --estimate
stops there. Then the accurate mode starts with voxels of 0.2 mm, or with the smallest larger ones that are fast enough. The limit
is `minutes` in the section [simulator] of config.toml (30 if it is not there); --minutes goes before it. The estimate is for the
heat only. The movement of the plastic (shrinkage, gravity, force of the nozzle) usually adds 2 to 40 s; --without turns steps off
(shrinkage, gravity, force, pressure).

The accurate mode runs in CI. A person must ask for it with --here to run it on this computer, where it uses 2 cores at most.
Never run a private model in the public CI. Each real run time goes to runs/simulator/times.jsonl and makes the next estimates better.

Exit: 0 done, 1 a hard check failed, 2 it could not start or it stopped at the limit.
"""
import argparse, datetime, json, os, re, statistics, subprocess, sys, tempfile, zipfile

import config

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
GBENCH = os.path.join(ROOT, 'verifier', 'target', 'release', 'gbench')
TIMES = os.path.join(ROOT, 'runs', 'simulator', 'times.jsonl')
USUAL = 0.2             # mm
MEMORY = 6000           # MB, the most that is permitted (docs/SIMULATOR_SPEC.md, section 4)
ENOUGH = 500            # million voxels: a shorter run says nothing about the speed


def in_ci():
    return os.environ.get('CI') == 'true'


def speed(path=TIMES):
    """Million voxels for each second and core: the median of the last runs at this place, or None."""
    try:
        rows = [json.loads(l) for l in open(path)]
    except (OSError, ValueError):
        return None
    last = [r['work'] / r['seconds'] / r['cores'] for r in rows if r['ci'] == in_ci() and r['work'] >= ENOUGH and r['seconds'] > 0][-5:]
    return statistics.median(last) if last else None


def choose(sizes, limit_s):
    """The voxel size to use: USUAL, or the smallest larger one that is fast enough. None if there is none."""
    return min((e['voxel_mm'] for e in sizes if e['voxel_mm'] >= USUAL and e['seconds'] <= limit_s and e['memory_mb'] <= MEMORY), default=None)


def gcode_of(path, plate, folder):
    if not path.endswith('.3mf'):
        return path
    with zipfile.ZipFile(path) as z:
        name = f'Metadata/plate_{plate}.gcode'
        if name not in z.namelist():
            raise SystemExit(f'error: {os.path.basename(path)} has no G-code for plate {plate}: slice it first')
        out = os.path.join(folder, 'plate.gcode')
        with open(out, 'wb') as f:
            f.write(z.read(name))
        return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('file')
    ap.add_argument('--estimate', action='store_true')
    ap.add_argument('--here', action='store_true')
    for n in ('--voxel', '--chamber', '--room', '--minutes'):
        ap.add_argument(n, type=float)
    ap.add_argument('--plate', type=int, default=1)
    ap.add_argument('--ref')
    ap.add_argument('--rh', action='append', default=[])
    ap.add_argument('--effect', action='append', default=[])
    ap.add_argument('--without')
    ap.add_argument('--json')
    a = ap.parse_args()
    try:
        minutes = a.minutes or config.load()['simulator']['minutes']
    except config.ConfigError as e:
        print(f'error: {e}', file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as d:
        js = os.path.join(d, 'r.json')
        cmd = [GBENCH, gcode_of(a.file, a.plate, d), '--minutes', str(minutes)]
        for k, v in [('--rh', v) for v in a.rh] + [('--effect', v) for v in a.effect]:
            cmd += [k, v]
        known = speed()
        if known:
            cmd += ['--speed', f'{known:.0f}']
        r = subprocess.run([*cmd, '--estimate', '--json', js], capture_output=True, text=True)
        if r.returncode not in (0, 1):
            sys.stderr.write(r.stderr)
            return 2
        est = json.load(open(js))['estimate']
        print(f'estimate for {est["cores"]} cores, limit {minutes:g} minutes ({"from real run times" if known else "no real run time yet"}):')
        for e in est['sizes']:
            print(f'    voxel {e["voxel_mm"]} mm: {e["seconds"]:.0f} s, {e["memory_mb"]:.0f} MB')
        if a.estimate:
            return 0
        voxel = a.voxel or choose(est['sizes'], est['limit_s'])
        if voxel is None:
            print('error: no voxel size is fast enough: a person can make the limit higher (--minutes)', file=sys.stderr)
            return 2
        cmd += ['--accurate', '--voxel', str(voxel), '--json', os.path.abspath(a.json) if a.json else js]
        cmd += ['--here'] * a.here + [x for k in ('chamber', 'room') if getattr(a, k) is not None for x in (f'--{k}', str(getattr(a, k)))] + (['--ref', a.ref] if a.ref else []) + (['--without', a.without] if a.without else [])
        sys.stdout.flush()
        r = subprocess.run(cmd, stderr=subprocess.PIPE, text=True)
        sys.stderr.write(r.stderr)
        m = re.search(r'run time ([\d.]+) s, (\d+) cores, work (\d+) million', r.stderr)
        if m:
            os.makedirs(os.path.dirname(TIMES), exist_ok=True)
            with open(TIMES, 'a') as f:
                f.write(json.dumps({'date': datetime.date.today().isoformat(), 'ci': in_ci(), 'voxel': voxel, 'seconds': float(m[1]),
                                    'cores': int(m[2]), 'work': int(m[3])}) + '\n')
        return r.returncode


if __name__ == '__main__':
    sys.exit(main())
