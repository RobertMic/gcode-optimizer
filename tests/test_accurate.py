"""The numbers of the `accurate` mode must stay the same as in tests/accurate.json. A change in either direction of more than 2% is an error,
because nobody can say without a measurement if a new prediction is better.

python3 tests/test_accurate.py            compare with the record
python3 tests/test_accurate.py --record   write the record again. Say in the commit message why the numbers changed, and correct docs/TEST_PARTS.md
"""
import json, os, sys, unittest
from concurrent.futures import ThreadPoolExecutor

import faults
from test_faults import GBENCH, examine
from test_heat import ABS, HERE
from test_page import show
from test_shape import lean

RECORD = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'accurate.json')
LIMIT, SMALL = 0.02, 0.001      # part of the value; and for a value near zero
EFFORT = ('work', 'steps')      # how much the program calculates, not what it predicts

PRINTS = {
    'bar and tower, ABS': show,
    'bar and tower, PLA': lambda: show({}),
    'overhang, ABS': lambda: lean(0.3, 16, 25, ABS),
    'bridge, PLA': lambda: faults.bridge(40),
}


def numbers(value, name=''):
    """All numbers and words of a part of the report, with their place in it. A new number comes in by itself."""
    if isinstance(value, dict):
        return {k: v for key, part in value.items() if key not in EFFORT for k, v in numbers(part, f'{name}.{key}' if name else key).items()}
    if isinstance(value, list):
        return {k: v for i, part in enumerate(value) for k, v in numbers(part, f'{name}[{i}]').items()} | {f'{name}.count': len(value)}
    return {name: float(f'{value:.5g}') if isinstance(value, float) else value}


def measure(name):
    report = examine(PRINTS[name](), None, *HERE, '--voxel', '0.4')[1]
    out = {}
    for part in ('heat', 'shape', 'pressure'):
        p = dict(report[part])
        worst = {}                  # for each kind of risk: how many, and the largest value
        for r in p.pop('risks'):
            w = worst.setdefault(f'{r["risk"]} {r["kind"]}', {'times': 0, 'most': 0.0, 'limit': r['limit']})
            w['times'] += 1
            w['most'] = max(w['most'], r['value'])
        out[part] = numbers({**p, 'risks': worst})
    return out


def changed(record, now):
    """What is not the same as the record."""
    out = [f'{n}: not in {os.path.basename(RECORD)}' for n in now if n not in record] + [f'{n}: not measured' for n in record if n not in now]
    for name in record.keys() & now.keys():
        for part in record[name].keys() | now[name].keys():
            old, new = record[name].get(part, {}), now[name].get(part, {})
            for k in old.keys() | new.keys():
                a, b = old.get(k), new.get(k)
                number = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (a, b))
                if abs(a - b) > max(LIMIT * abs(a), SMALL) if number else a != b:
                    out.append(f'{name}, {part}: {k} {a} -> {b}')
    return sorted(out)


def measure_all():
    with ThreadPoolExecutor(2) as ex:
        return dict(zip(PRINTS, ex.map(measure, PRINTS)))


class Comparison(unittest.TestCase):
    def test_each_change_is_an_error(self):
        record = {'a': {'heat': {'t': 100.0, 'zero': 0.0, 'count': 2, 'word': 'x'}}}
        for key, value, errors in (('t', 101.9, 0), ('t', 102.1, 1), ('t', 97.9, 1), ('zero', 0.0009, 0), ('zero', 0.002, 1), ('count', 3, 1), ('word', 'y', 1), ('new', 1.0, 1)):
            with self.subTest(f'{key} {value}'):
                self.assertEqual(len(changed(record, {'a': {'heat': {**record['a']['heat'], key: value}}})), errors)
        self.assertEqual(len(changed(record, {'a': {'heat': {}}})), 4)
        self.assertEqual(len(changed({'a': {}}, {'b': {}})), 2)

    def test_the_record_has_each_effect(self):
        """Each risk that the accurate mode can find must be in a print of the record, or it can change and nobody sees it."""
        with open(RECORD) as f:
            text = f.read()
        for kind in ('soft_layer', 'lifts_from_plate', 'shrinkage_pulls_print_loose', 'nozzle_hits_moved_plastic', 'line_too_wide', 'line_too_thin', 'sag[0].sag_mm', 'curl[0].lift_mm'):
            self.assertIn(kind, text)


@unittest.skipUnless(os.path.exists(GBENCH), 'the Rust tools are not built: ./dev setup')
class Record(unittest.TestCase):
    def test_the_predictions_did_not_change(self):
        with open(RECORD) as f:
            record = json.load(f)
        self.assertEqual(changed(record, measure_all()), [], 'If this is the intention: python3 tests/test_accurate.py --record')


if __name__ == '__main__':
    if '--record' in sys.argv:
        now = measure_all()
        with open(RECORD, 'w') as f:
            f.write(json.dumps(now, indent=1) + '\n')
        print(f'{len(now)} prints written to {RECORD}')
    else:
        unittest.main()
