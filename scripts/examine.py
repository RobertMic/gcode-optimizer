#!/usr/bin/env python3
"""Examine one version of a model: make one slice of it and say how fast, good and strong the print is, and what can go wrong.
It is a test of the design. It makes no file to print with and nothing goes to the printer: use autoprint.py for that.

  examine.py FILE --out FOLDER [--accurate] [--here] [--voxel MM] [--plate N] [-- OPTIONS OF autoprint.py]
  examine.py --compare OLD NEW

FILE is a model (.3mf project or .stl), which autoprint.py slices for what is loaded in config.toml, or a file that is already sliced
(.gcode.3mf or .gcode). After -- come options for autoprint.py, for example --want strength --filament "Bambu ABS".
--accurate adds the accurate mode of simulate.py (heat, shrinkage, pressure) and a page for a person. --here permits it on this
computer; without --here it runs in CI only. Usually you do not start this script, but ./dev examine, which runs it on GitHub.

FOLDER gets examination.json, examination.md (the same for a person), page.html with --accurate, and the slice in print/.
--compare shows what changed between two examinations of a design. OLD and NEW are their folders, folders of jobs,
or their examination.json.

Exit: 0 done, 1 a hard check failed, 2 it could not examine the file or not all of it.
"""
import argparse, json, os, subprocess, sys, tempfile, traceback, zipfile

from compare import activities, hms, settings_of
from make_print import Failed, failed, gbench, tip_for, violations
from simulate import gcode_of

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = 'examination.json'
# The search must not depend on how fast the machine is, or two examinations cannot be compared.
SEARCH = ['--decline', 'all', '--tries', '15', '--time-limit', '1200']
NOTE = 'The accurate mode is a first version. No test print has proved its numbers (docs/TEST_PARTS.md): use them to compare two versions, not as facts.'


def is_slice(path):
    """G-code without a model. A project that has both is a model, and a broken file is not a slice."""
    if path.lower().endswith('.gcode'):
        return True
    if not zipfile.is_zipfile(path):
        return False
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        return any(n.endswith('.gcode') for n in names) and not any(n.endswith('.model') and b'<triangle' in z.read(n) for n in names)


def prepare(path, out, plate, options):
    """The report of autoprint.py for this model."""
    r = subprocess.run([sys.executable, os.path.join(HERE, 'autoprint.py'), path, '--out', out, '--plate', str(plate), *SEARCH, *options],
                       stdout=subprocess.PIPE, text=True)
    try:
        rep = json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Failed(f'autoprint.py stopped with exit {r.returncode}')
    if rep.get('error') or not rep.get('print_file'):
        raise Failed(rep.get('error') or 'nothing that is loaded can print this model: ' + '; '.join(rep.get('warnings', [])))
    return rep


def layers(worst):
    """A risk can go on for many layers; its position is the worst place in them."""
    a, b = worst['layer'], worst.get('to_layer', worst['layer'])
    return f'layer {a}' if a == b else f'layers {a} to {b}'


def short(risks, source):
    """One line for each kind of risk: how many, and the worst place."""
    out = {}
    for r in risks:
        k = out.setdefault((r['risk'], r['kind']), {'risk': r['risk'], 'kind': r['kind'], 'from': source, 'count': 0, 'worst': None})
        k['count'] += 1
        # for some kinds a smaller value is worse: the distance from the limit is right for both
        if k['worst'] is None or abs(r['value'] - r['limit']) > abs(k['worst']['value'] - k['worst']['limit']):
            k['worst'] = {n: r[n] for n in ('value', 'limit', 'unit', 'confidence', 'layer', 'position')}
            k['worst']['to_layer'] = r.get('to_layer', r['layer'])
    return list(out.values())


def fast(gcode, work, humidity):
    cfg = settings_of(gcode)
    nozzle = float(str(cfg.get('nozzle_diameter', '0.4')).split(',')[0])
    j, _ = gbench(gcode, os.path.join(work, 'fast.json'), '--ref', gcode, '--raster', '--tip', str(tip_for(nozzle)), *humidity)
    r = j['report']
    risks = []
    for x in j['risks']:
        for s in short([{**f, 'risk': x['risk']} for f in x['findings']], 'fast'):
            risks.append({**s, 'count': x['count'] if len({f['kind'] for f in x['findings']}) == 1 else s['count']})
    bad = {**failed(j), **{f'limit {k}': f'{v} times' for k, v in violations(r).items()}}
    return {
        'checks': {'result': 'fail' if bad else 'ok', 'failed': bad},
        'speed': {'seconds': round(r['total_s']), 'with_heating_seconds': round(r['total_with_heating_s']), 'layers': r['counts']['layers'],
                  'filament_changes': r['counts']['filament_changes'], 'parts_of_the_time': activities(r)},
        'quality': {'score': round(100 * j['scores']['quality']['score'])},
        'strength': {'score': round(100 * j['scores']['strength']['score']), 'walls': cfg.get('wall_loops'), 'infill': cfg.get('sparse_infill_density')},
        'setup': {'hotend': nozzle, 'layer_height': cfg.get('layer_height'), 'plate': cfg.get('curr_bed_type'), 'filaments': [f.strip(' "') for f in str(cfg.get('filament_settings_id', '')).split(';')]},
        'risks': risks,
    }


def accurate(gcode, out, work, here, voxel, humidity):
    """(heat, movement and pressure in short, the risks), or a reason why not."""
    js = os.path.join(work, 'accurate.json')
    r = subprocess.run([sys.executable, os.path.join(HERE, 'simulate.py'), gcode, '--json', js, '--page', os.path.join(out, 'page.html'),
                        *['--here'] * here, *(['--voxel', str(voxel)] if voxel else []), *humidity], stdout=sys.stderr)
    if r.returncode not in (0, 1) or not os.path.exists(js):
        return None, 'the accurate mode stopped: read the text above'
    with open(js) as f:
        j = json.load(f)
    heat, shape, pressure = (j.get(k) or {} for k in ('heat', 'shape', 'pressure'))
    warp, bond = shape.get('warp') or {}, heat.get('bond') or {}
    return {
        'note': NOTE, 'voxel_mm': heat.get('voxel_mm'), 'air_c': heat.get('chamber_c'), 'hottest_below_c': heat.get('below_hottest_c'), 'soft_c': heat.get('soft_c'),
        'bond_median_s': bond.get('median_s'), 'bond_worst_tenth_s': bond.get('p10_s'),
        'plate_tension_mpa': warp.get('plate_tension_mpa'), 'plate_bond_mpa': warp.get('plate_bond_mpa'), 'corner_lift_mm': warp.get('lift_mm'), 'comes_loose_at_mm': warp.get('lost_at_mm'),
        'nozzle_force_n': (shape.get('force') or {}).get('most_n'), 'uneven_walls': pressure.get('uneven'),
        'warnings': [w for p in (heat, shape, pressure) for w in p.get('warnings', [])],
        'risks': [r for k, p in (('heat', heat), ('shape', shape), ('pressure', pressure)) for r in short(p.get('risks', []), f'accurate, {k}')],
    }, None


def examine(a, options):
    e = {'made_from': 'slice' if is_slice(a.file) else 'model', 'mode': 'accurate' if a.accurate else 'fast', 'warnings': []}
    with tempfile.TemporaryDirectory(prefix='examine_') as work:
        rep, humidity, sliced = None, [], a.file
        if e['made_from'] == 'model':
            rep = prepare(a.file, os.path.join(a.out, 'print'), a.plate, options)
            sliced, e['warnings'] = rep['print_file'], rep['warnings']
            humidity = [x for f in rep['filaments'] if f['humidity_from'] not in (None, 'assumed') for x in ('--rh', f"{f['filament']}={f['humidity']:g}")]
        elif options:
            raise Failed('the file is sliced, so the options of autoprint.py cannot change it')
        gcode = gcode_of(sliced, a.plate, work)
        e.update(fast(gcode, work, humidity))
        if rep:         # these scores compare with the finest hot end, so they know which details are gone
            e['quality'] = {'score': rep['quality_score'], 'detail_kept': rep['detail_kept'], 'compared_with_hotend': rep['detail_compared_with'], 'lost_strokes': rep['lost_strokes']}
            e['strength']['score'], e['colour'] = rep['strength_score'], {'score': rep['colour_score']}
            e['setup'].update(filaments=[f['name'] for f in rep['filaments']], support=rep['support'])
        else:
            e['warnings'].append('a slice has no finer version to compare with: the quality score does not know which details are gone')
        if a.accurate:
            e['accurate'], why = accurate(gcode, a.out, work, a.here, a.voxel, humidity)
            if why:
                e['incomplete'] = why
    return e


def all_risks(e):
    return e.get('risks', []) + ((e.get('accurate') or {}).get('risks', []))


def number(v):
    return f'{v:.3g}' if isinstance(v, float) else str(v)


def text(e):
    """The examination for a person."""
    if e.get('error'):
        return f"# Examination\n\nNot examined: {e['error']}\n"
    s, u, acc = e['speed'], e['setup'], e.get('accurate')
    o = ['# Examination', '', f"{'One slice of the model' if e['made_from'] == 'model' else 'A file that was sliced before'}, {e['mode']} mode.", '', '| | |', '|---|---|',
         f"| Speed | {hms(s['seconds'])} ({hms(s['with_heating_seconds'])} with heating), {s['layers']} layers, {s['filament_changes']} filament changes |",
         f"| Quality | {e['quality']['score']} of 100" + (f", {100 * e['quality']['detail_kept']:.1f}% of the details kept" if e['quality'].get('detail_kept') is not None else '') + ' |',
         f"| Strength | {e['strength']['score']} of 100, {e['strength']['walls']} walls, infill {e['strength']['infill']} |",
         f"| Hard checks | {'all good' if e['checks']['result'] == 'ok' else 'FAILED: ' + '; '.join(f'{k}: {v}' for k, v in e['checks']['failed'].items())} |",
         f"| Set up | {u['hotend']:g} mm hot end, layers of {u['layer_height']} mm, {u['plate']}, {', '.join(u['filaments'])} |", '']
    risks = all_risks(e)
    o += ['Risks (predictions, not facts):', ''] if risks else ['No risk found.', '']
    for r in risks:
        w = r['worst']
        x, y, z = w['position']
        o.append(f"- {r['risk']} {r['kind'].replace('_', ' ')}, {r['count']} {'place' if r['count'] == 1 else 'places'}. Worst: {' '.join([number(w['value']), w['unit']]).strip()} (limit {number(w['limit'])}) in {layers(w)} at "
                 f"X{x:.0f} Y{y:.0f} Z{z:.1f}. Confidence {w['confidence']}, {r['from']}.")
    if acc:
        o += ['', f"Heat: air {acc['air_c']:.0f} °C, hottest plastic below a bead {acc['hottest_below_c']:.0f} °C (soft from {acc['soft_c']:.0f} °C)." if acc['hottest_below_c'] is not None else '']
        if acc['corner_lift_mm'] is not None:
            o.append(f"Corners go up {acc['corner_lift_mm']:.2f} mm" + (f", and the print comes loose at a height of {acc['comes_loose_at_mm']:.1f} mm" if acc['comes_loose_at_mm'] is not None else '') +
                     f". Tension on the plate {acc['plate_tension_mpa']:.2f} MPa of {acc['plate_bond_mpa']:.2f} MPa.")
        o += ['', acc['note']]
    if e.get('incomplete'):
        o += ['', f"NOT COMPLETE: {e['incomplete']}"]
    warnings = e['warnings'] + (acc or {}).get('warnings', [])
    return '\n'.join(o + (['', 'Warnings:', ''] + [f'- {w}' for w in dict.fromkeys(warnings)] if warnings else [])) + '\n'


def compare(old, new):
    """What changed, in lines for a person."""
    for e, name in ((old, 'old'), (new, 'new')):
        if e.get('error'):
            return [f"the {name} one has no result: {e['error']}"]
    o, risk = [], lambda e: {(r['risk'], r['kind'], r['from']): r for r in all_risks(e)}
    if old['mode'] != new['mode'] or old['made_from'] != new['made_from']:
        o.append(f"not the same examination: {old['made_from']}, {old['mode']} -> {new['made_from']}, {new['mode']}")
    a, b = old['speed']['seconds'], new['speed']['seconds']
    if a != b:
        o.append(f'time: {hms(a)} -> {hms(b)} ({100 * (b / a - 1):+.0f}%)')
    for k in ('quality', 'strength', 'colour'):
        a, b = (e.get(k, {}).get('score') for e in (old, new))
        if a != b:
            o.append(f'{k}: {a} -> {b}')
    for k in old['setup'].keys() | new['setup'].keys():
        a, b = old['setup'].get(k), new['setup'].get(k)
        if a != b and k != 'support':
            o.append(f"{k.replace('_', ' ')}: {a} -> {b}")
    was, now = old['checks']['failed'], new['checks']['failed']
    o += [f'hard check FAILS now: {k}: {now[k]}' for k in now if k not in was] + [f'hard check is good now: {k}' for k in was if k not in now]
    was, now = risk(old), risk(new)
    title = lambda k: f"{k[0]} {k[1].replace('_', ' ')}"
    same_mode = lambda k, e: not k[2].startswith('accurate') or e.get('accurate')
    o += [f'new risk: {title(k)}, worst {number(now[k]["worst"]["value"])} {now[k]["worst"]["unit"]} in {layers(now[k]["worst"])}' for k in now if k not in was and same_mode(k, old)]
    o += [f'risk is gone: {title(k)}' for k in was if k not in now and same_mode(k, new)]
    for k in was.keys() & now.keys():
        a, b = was[k], now[k]
        if (a['count'], number(a['worst']['value'])) != (b['count'], number(b['worst']['value'])):
            o.append(f"{title(k)}: {a['count']} -> {b['count']} places, worst {number(a['worst']['value'])} -> {number(b['worst']['value'])} {b['worst']['unit']}")
    return o or ['no change']


def read(path):
    places = [path, os.path.join(path, NAME), os.path.join(path, 'out-0', NAME)]        # the last one: the folder of a job
    with open(next((p for p in places if os.path.isfile(p)), path)) as f:
        return json.load(f)


def main():
    argv, options = sys.argv[1:], []
    if '--' in argv:
        argv, options = argv[:argv.index('--')], argv[argv.index('--') + 1:]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, usage=argparse.SUPPRESS)
    ap.add_argument('file', nargs='?')
    ap.add_argument('--out')
    ap.add_argument('--accurate', action='store_true')
    ap.add_argument('--here', action='store_true')
    ap.add_argument('--voxel', type=float)
    ap.add_argument('--plate', type=int, default=1)
    ap.add_argument('--compare', nargs=2, metavar=('OLD', 'NEW'))
    a = ap.parse_args(argv)
    if a.compare:
        try:
            print('\n'.join(compare(*map(read, a.compare))))
        except (OSError, ValueError, KeyError) as e:
            print(f'not an examination: {e}', file=sys.stderr)
            return 2
        return 0
    if not a.file or not a.out:
        ap.error('give a FILE and --out FOLDER')
    os.makedirs(a.out, exist_ok=True)
    try:
        e = examine(a, options)
    except (Failed, OSError, zipfile.BadZipFile, SystemExit) as x:
        e = {'error': str(x)}
    except Exception as x:      # exit 1 says that a check failed, and this is not that
        traceback.print_exc()
        e = {'error': f'{type(x).__name__}: {x}'}
    with open(os.path.join(a.out, NAME), 'w') as f:
        json.dump(e, f, indent=1)
    with open(os.path.join(a.out, 'examination.md'), 'w') as f:
        f.write(text(e))
    print(text(e))
    return 2 if e.get('error') or e.get('incomplete') else 1 if e['checks']['result'] == 'fail' else 0


if __name__ == '__main__':
    sys.exit(main())
