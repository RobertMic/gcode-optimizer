"""The accurate mode: shrinkage, gravity and force of the nozzle. No slicer is necessary.
The solver and its formulas are tested in verifier/src/solid.rs."""
import json, os, subprocess, sys, tempfile, unittest

import faults
import helpers
from test_faults import GBENCH, examine
from test_heat import ABS, HERE, SIMULATE


def lean(step, layers=24, size=12, config=None, low_travel=False):
    """A block that leans: each layer is `step` mm farther to the left than the layer below."""
    p = faults.Print(config)
    for i in range(1, layers + 1):
        z = round(i * faults.HEIGHT, 3)
        p.layer(z)
        x = 100 - step * max(0, i - 5)
        p.square(1, x, 100, size, z)
        if low_travel and i == layers - 2:
            p.add(f'G1 Z{z + 0.01:.3f} F1200', f'G1 X{x - 5:.3f} Y106 F30000', f'G1 X{x + 5:.3f} Y106 F30000')
    return p.text()


def bar(config=None, length=150, width=10, layers=40):
    """A long bar with lines along its length. It shrinks most in that direction."""
    p = faults.Print(config)
    for i in range(1, layers + 1):
        z = round(i * faults.HEIGHT, 3)
        p.layer(z)
        p.top = z
        p.add('; OBJECT_ID: 1', f'G1 Z{z + 0.4:.3f} F1200', 'G1 X50 Y100 F30000', f'G1 Z{z:.3f} F1200', '; FEATURE: Solid infill',
              f'; LINE_WIDTH: {faults.WIDTH}', 'G1 F12000')
        for n in range(int(width / faults.WIDTH)):
            x, y = 50 + length * (n % 2 == 0), 100 + n * faults.WIDTH
            p.add(f'G1 X{x:.3f} Y{y:.3f} E{length * faults.BEAD:.5f}', f'G1 X{x:.3f} Y{y + faults.WIDTH:.3f} E{faults.WIDTH * faults.BEAD:.5f}')
    return p.text()


def block(length, width=30, high=30, speed=60):
    """A block of ABS of Ramian, Ramian and Dziob, Materials 14 (2021) 7070: plate 90 °C, nozzle 255 °C, 20% infill, open printer.
    The paper does not give the layer height or the walls: 0.2 mm, two walls, four solid layers and no fan are our assumptions."""
    p, w, n = faults.Print(ABS), faults.WIDTH, round(high / faults.HEIGHT)
    p.add('M140 S90', 'M104 S255', 'M106 S0', 'G1 E.8 F1800')
    x0, y0 = 128 - length / 2, 100
    for i in range(1, n + 1):
        z = round(i * faults.HEIGHT, 3)
        p.layer(z)
        p.top = z
        p.add('; OBJECT_ID: 1', f'G1 Z{z + 0.4:.3f} F1200', f'G1 X{x0:.3f} Y{y0:.3f} F30000', f'G1 Z{z:.3f} F1200', f'; LINE_WIDTH: {w}')
        for k, name in ((1, 'Inner wall'), (0, 'Outer wall')):
            a, b, c, d = x0 + k * w, y0 + k * w, x0 + length - k * w, y0 + width - k * w
            p.add(f'; FEATURE: {name}', f'G1 X{a:.3f} Y{b:.3f} F30000', f'G1 F{speed * 60}')
            p.add(*(f'G1 X{x:.3f} Y{y:.3f} E{e * faults.BEAD:.5f}' for x, y, e in ((c, b, c - a), (c, d, d - b), (a, d, c - a), (a, b, d - b))))
        solid, along_x = i <= 4 or i > n - 4, i % 2
        p.add('; FEATURE: ' + ('Solid infill' if solid else 'Sparse infill'))
        low, high_, side, end = (x0, x0 + length, y0, y0 + width) if along_x else (y0, y0 + width, x0, x0 + length)
        low, high_, side, end, k = low + 2 * w, high_ - 2 * w, side + 2 * w, end - 2 * w, 0
        while side < end:
            go = [f'X{v:.3f} Y{side:.3f}' if along_x else f'X{side:.3f} Y{v:.3f}' for v in (low, high_)][::1 if k % 2 else -1]
            p.add(f'G1 {go[0]} F30000', f'G1 F{speed * 60}', f'G1 {go[1]} E{(high_ - low) * faults.BEAD:.5f}')
            side, k = side + (w if solid else w / 0.2), k + 1
    return p.text()


def shape(text, *args):
    return examine(text, None, *HERE, '--voxel', '0.4', *args)[1]['shape']


def names(s):
    return {(r['risk'], r['kind']) for r in s['risks']}


@unittest.skipUnless(os.path.exists(GBENCH), 'the Rust tools are not built: ./dev setup')
class Shape(unittest.TestCase):
    def test_a_small_good_print_has_no_risk(self):
        s = shape(faults.base())
        self.assertEqual(names(s), set())
        self.assertEqual(s['without'], [])
        self.assertLess(s['warp']['lift_mm'], 0.05)

    def test_pla_stays_on_the_plate_and_abs_on_a_cold_plate_does_not(self):
        pla, abs_ = shape(bar()), shape(bar(ABS))
        self.assertEqual(names(pla), set())
        self.assertIsNone(pla['warp']['lost_at_mm'])
        self.assertIn(('R7', 'shrinkage_pulls_print_loose'), names(abs_))
        self.assertIn(('R8', 'lifts_from_plate'), names(abs_))
        self.assertGreater(abs_['warp']['loose_mm2'], 0.5 * abs_['warp']['foot_mm2'])

    def test_blocks_of_abs_lift_like_the_measured_blocks(self):
        """The mean measured lift was 0.86 and 2.78 mm. The calculation stops when half of the foot is loose, so it gives less."""
        for length, measured in ((30, 0.86), (90, 2.78)):
            s = shape(block(length), '--chamber', '25', '--without', 'gravity,force')
            self.assertIn(('R7', 'shrinkage_pulls_print_loose'), names(s))
            self.assertIsNotNone(s['warp']['lost_at_mm'])
            self.assertTrue(0.4 * measured < s['warp']['lift_mm'] < 1.2 * measured, (length, s['warp']))

    def test_the_nozzle_finds_plastic_that_moved_up_but_no_check_fails(self):
        code, rep = examine(bar(ABS), None, *HERE, '--voxel', '0.4')
        self.assertIn(('R8', 'nozzle_hits_moved_plastic'), names(rep['shape']))
        self.assertGreater(rep['shape']['force']['most_n'], 0)
        self.assertEqual((code, rep['checks']['result']), (0, 'ok'))

    def test_a_person_can_turn_off_each_step(self):
        off = shape(bar(ABS), '--without', 'shrinkage')
        self.assertIsNone(off['warp'])
        self.assertEqual((off['force']['hits'], names(off)), (0, set()))
        off = shape(faults.bridge(40), '--without', 'gravity,force')
        self.assertEqual((off['sag'], off['force'], off['without']), ([], None, ['gravity', 'force']))
        self.assertIsNone(shape(faults.base(), '--effect', 'shrinkage=off'))
        with self.assertRaises(AssertionError):
            shape(faults.base(), '--without', 'wind')

    def test_simulate_turns_off_a_step(self):
        with tempfile.TemporaryDirectory() as d:
            g, js = os.path.join(d, 'a.gcode'), os.path.join(d, 'r.json')
            open(g, 'w').write(faults.base())
            subprocess.run([sys.executable, SIMULATE, g, '--here', '--voxel', '0.4', '--without', 'shrinkage,force', '--json', js], check=True, capture_output=True)
            self.assertEqual(json.load(open(js))['shape']['without'], ['shrinkage', 'force'])

    def test_a_longer_bridge_sags_more(self):
        sag = [shape(faults.bridge(n), '--without', 'shrinkage,force')['sag'][0]['sag_mm'] for n in (15, 25, 40)]
        self.assertTrue(0.05 < sag[0] < sag[1] < sag[2] < 3, sag)
        self.assertIn(('R5', 'sag'), names(shape(faults.bridge(40))))

    def test_an_overhang_curls_up_and_abs_more_than_pla(self):
        pla, abs_ = (max(c['lift_mm'] for c in shape(lean(0.3, 16, 25, c))['curl']) for c in (None, ABS))
        self.assertTrue(0.001 < pla < abs_ < 0.2, (pla, abs_))

    def test_the_same_print_gives_the_same_report(self):
        self.assertEqual(shape(lean(0.3)), shape(lean(0.3)))


if __name__ == '__main__':
    unittest.main()
