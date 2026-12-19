"""Each hard check finds its fault file, and finds nothing in a good print. No slicer is necessary."""
import json, os, subprocess, tempfile, unittest

import faults
import helpers

GBENCH = os.path.join(helpers.ROOT, 'verifier', 'target', 'release', 'gbench')


def examine(text, reference=None, *args):
    """Exit code and report."""
    with tempfile.TemporaryDirectory() as d:
        a, b, js = (os.path.join(d, n) for n in ('a.gcode', 'b.gcode', 'r.json'))
        open(a, 'w').write(text)
        cmd = [GBENCH, a, '--json', js, *args]
        if reference is not None:
            open(b, 'w').write(reference)
            cmd += ['--ref', b]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode not in (0, 1):
            raise AssertionError(r.stderr[-500:])
        return r.returncode, json.load(open(js))


def results(report, result='fail'):
    return {c['check'] for c in report['checks']['checks'] if c['result'] == result}


def kinds(report, check):
    return {f['kind'] for c in report['checks']['checks'] if c['check'] == check for f in c['findings']}


@unittest.skipUnless(os.path.exists(GBENCH), 'the Rust tools are not built: ./dev setup')
class Faults(unittest.TestCase):
    def test_good_print(self):
        good = faults.base()
        for ref in (None, good):
            code, rep = examine(good, ref)
            self.assertEqual((code, results(rep), results(rep, 'baseline')), (0, set(), set()))

    def test_each_fault(self):
        good = faults.base()
        for name, (check, kind, fault) in faults.FAULTS.items():
            with self.subTest(name):
                code, rep = examine(faults.broken(good, fault), good)
                self.assertEqual(code, 1)
                self.assertIn(check, results(rep))
                self.assertIn(kind, kinds(rep, check))

    def test_collisions_of_the_toolhead(self):
        for name, (check, kind, size) in faults.COLLISIONS.items():
            with self.subTest(name):
                good, bad = (faults.towers(*size, one_by_one=x) for x in (False, True))
                self.assertEqual(results(examine(good)[1]), set())
                code, rep = examine(bad, good)
                self.assertEqual(code, 1)
                self.assertIn(check, results(rep))
                self.assertIn(kind, kinds(rep, check))

    def test_depth_of_a_collision(self):
        """6.2: deeper than 0.1 mm is found; a nozzle on the top of the plastic is no collision."""
        good = faults.base()
        self.assertIn('C1', results(examine(faults.broken(good, faults.low_travel, 0.1), good)[1]))
        self.assertEqual(set(), results(examine(faults.broken(good, faults.low_travel, 0.0), good)[1]))

    def test_baseline(self):
        """The same excess in the reference is the baseline. A collision never is."""
        good = faults.base()
        hot, hit = faults.broken(good, faults.too_hot), faults.broken(good, faults.low_travel)
        code, rep = examine(hot, hot)
        self.assertEqual((code, results(rep), results(rep, 'baseline')), (0, set(), {'C8'}))
        code, rep = examine(hit, hit)
        self.assertEqual((code, results(rep)), (1, {'C1'}))

    def test_limits_come_from_the_reference(self):
        good = faults.base()
        loose = faults.broken(faults.base({'filament_max_volumetric_speed': '99,99'}), faults.too_much_plastic)
        self.assertIn('C8', results(examine(loose, good)[1]))

    def test_a_finding_says_where(self):
        good = faults.base()
        _, rep = examine(faults.broken(good, faults.low_travel), good)
        f = next(c for c in rep['checks']['checks'] if c['check'] == 'C1')['findings'][0]
        for key in ('line', 'layer', 'time_s', 'position', 'model_position', 'value', 'limit', 'plastic_line', 'object'):
            self.assertIn(key, f)

    def test_same_input_same_report(self):
        good = faults.base()
        bad = faults.broken(good, faults.low_travel)
        a, b = (examine(bad, good)[1]['checks'] for _ in range(2))
        self.assertEqual(a, b)


if __name__ == '__main__':
    unittest.main()
