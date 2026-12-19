"""The scores of some small prints must not become worse than tests/scores.json by more than 2%. No slicer is necessary.

python3 tests/test_scores.py            compare with the record
python3 tests/test_scores.py --record   write the record again. Say in the commit message why the scores changed
"""
import json, os, subprocess, sys, tempfile, unittest

import faults
import test_reorder
from test_faults import GBENCH

RECORD = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'scores.json')
LIMIT = 0.02
TIP = ['--tip', '0.4']
KEEP = ['--keep-order', '--smart-hop']


def walls():
    """A square and eight separate short walls. The nozzle goes up for each travel, but nothing is in its way."""
    p = faults.Print()
    for i in range(1, 11):
        z = i * faults.HEIGHT
        p.layer(z)
        p.square(1, 100, 100, 12, z)
        for x in range(90, 66, -3):
            p.add(f'G1 X{x} Y113 Z{z + 0.4:.3f} F30000', f'G1 X{x} Y100 F30000', f'G1 Z{z:.3f}', 'G1 E.8 F1800', '; FEATURE: Outer wall',
                  'G1 F6000', f'G1 X{x} Y112 E{12 * faults.BEAD:.5f}', 'G1 E-.8 F1800')
    return p.text()


# name: the G-code, then the options for gopt. Do not name these prints in the instructions for an LLM (14.1, 13.3 in the spec).
PRINTS = {
    'two parts, two filaments': (lambda: faults.neighbours(3), ['--smart-hop']),
    'two near parts': (lambda: faults.neighbours(1.6), []),
    'one part, filament changes': (faults.base, ['--smart-hop']),
    'lifts': (lambda: test_reorder.Clearance.hops(''), KEEP),
    'separate walls': (walls, KEEP),
    'two towers': (lambda: faults.towers(6, 60, 40, False), KEEP),
    'solid block': (faults.block, KEEP),
    'block with little infill': (lambda: faults.block(infill=8, size=40, tall=3), KEEP),
    'bridge': (lambda: faults.bridge(5), KEEP),
}


def measure(path, reference=None):
    """Time without the start (it is the same for each print and hides changes), and the two scores."""
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, 'report.json')
        r = subprocess.run([GBENCH, path, '--raster', *TIP, '--json', out, *(['--ref', reference] if reference else [])], capture_output=True, text=True)
        if r.returncode:
            raise AssertionError(f'gbench stopped with {r.returncode}: {(r.stderr or r.stdout)[-500:]}')
        rep = json.load(open(out))
    return {'seconds': round(rep['report']['total_with_heating_s'] - rep['report']['sections_s']['start'], 2),
            **{k: round(rep['scores'][k]['score'], 4) for k in ('quality', 'strength')}}


def scores(name):
    make, options = PRINTS[name]
    with tempfile.TemporaryDirectory() as d:
        was, now = os.path.join(d, 'was.gcode'), os.path.join(d, 'now.gcode')
        with open(was, 'w') as f:
            f.write(make())
        r = subprocess.run([test_reorder.GOPT, was, now, *TIP, *options], capture_output=True, text=True)
        if r.returncode not in (0, 3):
            raise AssertionError(f'gopt stopped with {r.returncode}: {r.stderr[-500:]}')
        before = measure(was)
        # 3: gopt has nothing to gain, and the file of the slicer is the result
        return {'before': before, 'after': before if r.returncode == 3 else measure(now, was)}


def worse(record, now, limit=LIMIT):
    """What is worse than the record by more than the limit. A better value is never an error."""
    out = [f'{n}: not in {os.path.basename(RECORD)}' for n in now if n not in record] + [f'{n}: not measured' for n in record if n not in now]
    for name in record.keys() & now.keys():
        for stage, values in record[name].items():
            for k, old in values.items():
                new = now[name][stage][k]
                if new > old * (1 + limit) if k == 'seconds' else new < old * (1 - limit):
                    out.append(f'{name}, {stage} gopt: {k} {old} -> {new}')
    return sorted(out)


class Comparison(unittest.TestCase):
    def test_only_worse_values_are_errors(self):
        record = {'a': {'after': {'seconds': 100, 'quality': 0.8, 'strength': 0.5}}}
        for key, value, errors in (('seconds', 103, 1), ('seconds', 101, 0), ('seconds', 50, 0), ('quality', 0.77, 1), ('quality', 0.79, 0),
                                   ('quality', 0.9, 0), ('strength', 0.48, 1), ('strength', 0.495, 0)):
            with self.subTest(f'{key} {value}'):
                self.assertEqual(len(worse(record, {'a': {'after': {**record['a']['after'], key: value}}})), errors)

    def test_each_print_needs_a_record(self):
        self.assertEqual(len(worse({'a': {}}, {'b': {}})), 2)


@unittest.skipUnless(os.path.exists(GBENCH), 'the Rust tools are not built: ./dev setup')
class Record(unittest.TestCase):
    def test_scores_are_not_worse(self):
        with open(RECORD) as f:
            record = json.load(f)
        bad = worse(record, {n: scores(n) for n in PRINTS})
        self.assertEqual(bad, [], 'If this is the intention: python3 tests/test_scores.py --record')


if __name__ == '__main__':
    if '--record' in sys.argv:
        now = {n: scores(n) for n in PRINTS}
        with open(RECORD, 'w') as f:
            f.write(json.dumps(now, indent=1) + '\n')
        print(f'{len(now)} prints written to {RECORD}')
    else:
        unittest.main()
