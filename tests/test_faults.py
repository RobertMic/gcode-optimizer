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


@unittest.skipUnless(os.path.exists(GBENCH), 'the Rust tools are not built: ./dev setup')
class Scores(unittest.TestCase):
    """The scores come from the plastic: a change of the plastic moves the correct score in the correct direction."""

    def scores(self, text):
        s = examine(text, None, '--raster', '--tip', '0.4')[1]['scores']
        for part in (s['quality'], s['strength']):
            for key in ('score', 'detail', 'lines', 'finish', 'holes', 'stiffness', 'bond', 'weakest'):
                self.assertTrue(0 <= part.get(key, 0) <= 1, f'{key}: {part.get(key)}')
        return s['quality'], s['strength']

    def test_layer_height(self):
        (q1, s1), (q2, s2), (q3, s3) = (self.scores(faults.block(height=h)) for h in (0.12, 0.2, 0.28))
        self.assertTrue(q1['lines'] > q2['lines'] > q3['lines'])
        self.assertTrue(q1['score'] > q2['score'] > q3['score'])
        self.assertTrue(s1['bond'] >= s2['bond'] > s3['bond'])

    def test_infill(self):
        (q1, s1), (q2, s2), (q3, s3) = (self.scores(faults.block(infill=i)) for i in (4, 2, faults.WIDTH))
        self.assertTrue(s1['stiffness'] < s2['stiffness'] < s3['stiffness'])
        self.assertTrue(s1['weakest'] < s2['weakest'] < s3['weakest'])
        self.assertTrue(s1['score'] < s2['score'] < s3['score'])
        for q in (q2, q3):                                       # nobody sees the infill
            self.assertAlmostEqual(q['score'], q1['score'], delta=0.01)

    def test_wall_speed(self):
        (q1, s1), (q2, s2) = (self.scores(faults.block(speed=v)) for v in (2400, 6000))
        self.assertGreater(q1['score'], q2['score'])
        self.assertEqual(s1, s2)

    def test_missing_beads(self):
        """A solid layer without some of its beads has holes and is weaker."""
        good = faults.block(infill=faults.WIDTH)
        lines, n, out = good.split('\n'), 0, []
        solid = False
        for l in lines:
            if l.startswith('; FEATURE: '):
                solid = 'infill' in l.lower()
            if solid and faults.is_bead(l):
                n += 1
                if n % 10 == 0:
                    l = l.split(' E')[0]
            out.append(l)
        (q1, s1), (q2, s2) = self.scores(good), self.scores('\n'.join(out))
        self.assertGreater(q2['holes'], q1['holes'] + 0.03)
        self.assertLess(q2['score'], q1['score'])
        self.assertLess(s2['score'], s1['score'])


if __name__ == '__main__':
    unittest.main()
