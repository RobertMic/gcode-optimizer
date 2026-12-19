#!/usr/bin/env python3
"""Find which algorithms make a print better. Nothing is packaged and nothing goes to the printer.

  compare.py PRINT [PRINT ...] [--only NAMES] [--skip NAMES] [--want speed,quality] [--plate N] [--record FILE] [--list]

PRINT is a Bambu Studio project (.3mf), which is sliced without a prime tower, or a file that is already sliced (.gcode), where only
the algorithms that change G-code can work. Each algorithm (--list) is tried alone. Then the good ones are added one at a time,
the best first, and each one that makes the score better stays. gbench compares each result with the unchanged print: an
algorithm that makes a hard check fail is never good. Each result is added to the record, runs/algorithms.jsonl, one JSON object
for each line.

Exit: 0 all prints compared, 2 one of them could not be.
"""
import argparse, datetime, json, os, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

import tradeoff
from algorithms import ALGORITHMS, first, gopt_options, select
from make_print import Failed, failed, gbench, reorder, slice_project, tip_for, violations
from sweep import make_3mf

RECORD = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'runs', 'algorithms.jsonl')
WORTH = 0.0005      # a smaller gain is noise: about 5 s of an hour with equal sliders


def settings_of(gcode):
    """The settings that Bambu Studio writes into its G-code."""
    cfg, on = {}, False
    for l in open(gcode, errors='replace'):
        if l.startswith('; CONFIG_BLOCK_'):
            on = 'START' in l
        elif on and ' = ' in l:
            k, v = l[2:].rstrip('\n').split(' = ', 1)
            cfg[k] = v
    return cfg


def activities(report):
    """Where the time goes, as docs/SIMULATOR_SPEC.md 11.1 divides it: parts of the time with heating, which the sections include."""
    s, all_s = report['sections_s'], report['total_with_heating_s']
    t = {'changes': s['tool_change'] + s['flush'], 'beads': report['flow']['extrusion_time_s'],
         'travel': report['travel_s'] + report['retract_wipe_s'], 'start_end': s['start'] + s['end']}
    t['other'] = max(0.0, all_s - sum(t.values()))
    return {k: round(v / all_s, 3) for k, v in t.items()}


class Print:
    """One print, and what each set of algorithms makes of it."""

    def __init__(self, path, work, sliders, plate=1):
        self.path, self.work, self.sliders, self.plate = path, work, sliders, plate
        self.sliced, self.tried = {}, {}
        self.project = not path.lower().endswith('.gcode')
        self.base = self.slice({})
        self.cfg = settings_of(self.base)
        self.tip = tip_for(first(self.cfg, 'nozzle_diameter', 0.4))
        self.grid = os.path.join(work, 'base.grid')
        self.report = None
        self.first = self.measure(self.base, 'base')
        self.report = self.first['report']

    def slice(self, over):
        if not self.project:
            return os.path.abspath(self.path)
        key = json.dumps(over, sort_keys=True)
        if key not in self.sliced:
            d = tempfile.mkdtemp(dir=self.work)
            p = os.path.join(d, 'in.3mf')
            make_3mf(self.path, p, {'enable_prime_tower': '0', **over})     # gopt cannot move a prime tower
            self.sliced[key] = slice_project(p, d, self.plate)
        return self.sliced[key]

    def measure(self, gcode, name):
        j, _ = gbench(gcode, os.path.join(self.work, name + '.json'), '--ref', self.base, '--ref-cache', self.grid,
                      '--limits', self.base, '--raster', '--tip', str(self.tip))
        bad = {**failed(j), **({f'limit {k}': f'{v} times' for k, v in violations(j['report'], self.report).items()} if self.report else {})}
        q, t = j['scores']['quality']['score'], j['scores']['strength']['score']
        r = tradeoff.Result(None, seconds=j['report']['total_s']).score(q, t)
        return {'report': j['report'], 'fails': bad, 'seconds': round(r.seconds, 1), 'quality': round(q, 4), 'strength': round(t, 4),
                'score': round(tradeoff.total(r, self.sliders), 5)}

    def try_(self, names):
        """{'result': 'better' | 'not better' | 'fail' | 'no change', 'why', 'seconds', 'score', ...} of these algorithms together."""
        key = frozenset(names)
        if key not in self.tried:
            self.tried[key] = self.attempt(sorted(key))
        return self.tried[key]

    def attempt(self, names):
        same = lambda why, result='no change', **v: {**{k: v for k, v in self.first.items() if k != 'report'}, 'result': result, 'why': why, **v}
        over = {}
        for n in names:
            if ALGORITHMS[n].changes == 'settings':
                new, why = ALGORITHMS[n].work(self.cfg) if self.project else (None, 'it changes the settings, so it needs the project, not G-code')
                if why:
                    return same(why)
                over.update(new)
        try:
            gcode = self.slice(over)
            options = gopt_options(names)
            if options is not None:
                gcode, _, _, why = reorder(gcode, tempfile.mkdtemp(dir=self.work), self.tip, options, log=lambda s: None)
                if why:
                    return same(why, 'fail', fails={'gopt': why}) if 'failed the checks' in why or 'every bead' in why else same(why)
            r = self.measure(gcode, '+'.join(names))
        except Failed as e:
            return same(str(e))
        gain = r['score'] - self.first['score']
        unchanged = all(r[k] == self.first[k] for k in ('seconds', 'quality', 'strength'))
        result = 'fail' if r['fails'] else 'no change' if unchanged else 'better' if gain > WORTH else 'not better'
        why = '; '.join(f'{k}: {v}' for k, v in r['fails'].items()) or ('objects of the project can have their own settings' if unchanged else None)
        return {**{k: v for k, v in r.items() if k != 'report'}, 'result': result, 'why': why}

    def compare(self, names):
        """Each one alone, then the good ones together. Yields (names, result, 'alone' or 'added'); then self.kept is the best set."""
        with ThreadPoolExecutor(1 if self.project else 3) as pool:      # Bambu Studio alone already uses all processors
            for n, r in zip(names, pool.map(lambda n: self.try_([n]), names)):
                yield [n], r, 'alone'
        good = sorted((n for n in names if self.try_([n])['result'] == 'better'), key=lambda n: -self.try_([n])['score'])
        kept = good[:1]
        for n in good[1:]:
            r = self.try_(kept + [n])
            stays = r['result'] == 'better' and r['score'] > self.try_(kept)['score'] + WORTH
            yield kept + [n], r, 'added'
            if stays:
                kept = kept + [n]
        self.kept = kept


def hms(s):
    s = round(s)
    return f'{s // 3600}h{s % 3600 // 60:02d}m{s % 60:02d}s' if s >= 3600 else f'{s // 60}m{s % 60:02d}s'


def run(path, names, sliders, plate, record):
    with tempfile.TemporaryDirectory(prefix='compare_') as work:
        p = Print(path, work, sliders, plate)
        act, flow, b = activities(p.report), p.report['flow'], p.first
        limit = max((float(x) for x in p.cfg.get('filament_max_volumetric_speed', '0').split(',')), default=0)
        print(f"{os.path.basename(path)}: {hms(b['seconds'])}, quality {b['quality']:.3f}, strength {b['strength']:.3f}")
        print('  time: ' + ', '.join(f'{k} {v:.0%}' for k, v in act.items()) + f"; mean flow {flow['mean_flow']:.1f} of {limit:g} mm³/s")
        now = datetime.datetime.now().isoformat(timespec='seconds')
        for tried, r, how in p.compare(names):
            change = '' if r['result'] == 'no change' or (r['result'] == 'fail' and r['seconds'] == b['seconds']) else \
                f" {r['seconds'] - b['seconds']:+.0f} s, quality {r['quality'] - b['quality']:+.3f}, strength {r['strength'] - b['strength']:+.3f}, score {r['score'] - b['score']:+.4f}"
            print(f"  {' + '.join(tried):<26} {r['result']}{change}{': ' + r['why'] if r['why'] else ''}", flush=True)
            record.write(json.dumps({
                'when': now, 'print': os.path.basename(path), 'plate': plate, 'sliders': sliders, 'how': how,
                'algorithms': {n: ALGORITHMS[n].version for n in tried}, **r,
                'base': {k: b[k] for k in ('seconds', 'quality', 'strength', 'score', 'fails')},
                'activities': act, 'mean_flow': round(flow['mean_flow'], 2), 'flow_limit': limit}, ensure_ascii=False) + '\n')
        best = p.try_(p.kept) if p.kept else b
        print(f"  best: {' + '.join(p.kept) or 'no algorithm'}, {hms(best['seconds'])}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('prints', nargs='*', metavar='PRINT')
    ap.add_argument('--only', default=''); ap.add_argument('--skip', default='')
    ap.add_argument('--want', default='speed,quality,strength'); ap.add_argument('--plate', type=int, default=1)
    ap.add_argument('--record', default=RECORD); ap.add_argument('--list', action='store_true')
    a = ap.parse_args()
    try:
        names, sliders = select(a.only, a.skip), tradeoff.want(a.want)
    except ValueError as e:
        ap.error(str(e))
    if a.list:
        for n in names:
            x = ALGORITHMS[n]
            print(f'{n:<14} {x.idea} version {x.version}, changes the {x.changes}, shortens "{x.shortens}": {x.what}')
        return 0
    if not a.prints:
        ap.error('give a project or a G-code file')
    os.makedirs(os.path.dirname(os.path.abspath(a.record)), exist_ok=True)
    code = 0
    with open(a.record, 'a') as record:
        for path in a.prints:
            try:
                run(path, names, sliders, a.plate, record)
            except (Failed, OSError) as e:
                print(f'{path}: {e}', file=sys.stderr)
                code = 2
    return code


if __name__ == '__main__':
    sys.exit(main())
