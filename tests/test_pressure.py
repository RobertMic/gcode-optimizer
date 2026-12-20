"""The accurate mode: pressure in the nozzle. No slicer is necessary. The formulas are tested in verifier/src/pressure.rs."""
import os, unittest

import faults
from test_faults import GBENCH, examine
from test_heat import HERE

FAST = (*HERE, '--raster', '--voxel', '0.5', '--without', 'shrinkage')


def pressure(text, *args):
    return examine(text, None, *FAST, *args)[1]['pressure']


def worst(p, kind):
    return next((r for r in p['risks'] if r['kind'] == kind), None)


def wall(speeds, factor=None, layers=3, length=80, push=0.8):
    """One outer wall for each layer. Each speed (mm/s) has an equal part of its length."""
    p = faults.Print()
    if factor is not None:
        p.add(f'M900 K{factor} M0.1')
    part = length / len(speeds)
    for i in range(1, layers + 1):
        z = round(i * faults.HEIGHT, 3)
        p.layer(z)
        p.top = z
        p.add('; OBJECT_ID: 1', f'G1 Z{z + 0.4:.3f} F1200', 'G1 X60 Y100 F30000', f'G1 Z{z:.3f} F1200', f'G1 E{push} F1800', '; FEATURE: Outer wall',
              f'; LINE_WIDTH: {faults.WIDTH}')
        p.add(*(f'G1 X{60 + part * (n + 1):.3f} Y100 E{part * faults.BEAD:.5f} F{v * 60}' for n, v in enumerate(speeds)), 'G1 E-.8 F1800')
    return p.text()


@unittest.skipUnless(os.path.exists(GBENCH), 'the Rust tools are not built: ./dev setup')
class Pressure(unittest.TestCase):
    def test_a_good_print(self):
        p = pressure(faults.base())
        self.assertEqual({r['layer'] for r in p['risks']} - {1, 11}, set(), 'only directly after the start line and after the flush')
        self.assertEqual((p['factor_s'], p['factor_source']), (0.02, 'nozzle'))
        self.assertLess(p['leak_mm3'], 0.01)

    def test_a_wall_that_becomes_slow_suddenly_has_a_blob(self):
        even, slow = pressure(wall([100, 100])), pressure(wall([100, 10]))
        blob = worst(slow, 'line_too_wide')
        self.assertEqual((blob['risk'], blob['confidence'], blob['in_fast']), ('R2', 'low', False))
        self.assertGreater(blob['value'], 2 * even['most_out_mm'])
        self.assertAlmostEqual(blob['position'][0], 100, delta=2, msg='where the speed changes')

    def test_a_thin_start(self):
        """The extruder pushes back less than it pulled."""
        self.assertIsNone(worst(pressure(wall([100])), 'line_too_thin'))
        thin = worst(pressure(wall([100], push=0.6)), 'line_too_thin')
        self.assertEqual((thin['risk'], thin['confidence']), ('R2', 'low'))
        self.assertAlmostEqual(thin['position'][0], 60, delta=2)

    def test_a_wait_takes_the_pressure_away(self):
        text = faults.base().replace('; filament start gcode', '; filament start gcode\nM400 S3')
        self.assertNotIn(11, {r['layer'] for r in pressure(text)['risks']}, 'Bambu waits after a filament change')

    def test_the_factor_comes_from_the_gcode_or_the_nozzle(self):
        low, high = pressure(wall([100, 10], 0.01)), pressure(wall([100, 10], 0.04))
        self.assertEqual((low['factor_s'], low['factor_source'], high['factor_s']), (0.01, 'gcode', 0.04))
        self.assertLess(low['most_out_mm'], high['most_out_mm'])

    def test_a_travel_without_retraction_leaks(self):
        def two(back):
            """Two walls, with 30 mm of open air between them."""
            p = faults.Print()
            p.add('M900 K0.04')
            for i in range(1, 11):
                z = round(i * faults.HEIGHT, 3)
                p.layer(z)
                p.top = z
                p.add('; OBJECT_ID: 1', f'G1 Z{z:.3f} F1200', '; FEATURE: Outer wall', f'; LINE_WIDTH: {faults.WIDTH}')
                for x in (60, 110):
                    p.add(f'G1 X{x} Y100 F12000', f'G1 E{back} F1800', 'G1 F12000', f'G1 X{x + 20} Y100 E{20 * faults.BEAD:.5f}', f'G1 E-{back} F1800')
            return p.text()

        good, bad = pressure(two(0.8)), pressure(two(0))
        string = worst(bad, 'leak_in_open_air')
        self.assertEqual((string['risk'], string['confidence'], string['in_fast']), ('R1', 'low', True))
        self.assertIsNone(worst(good, 'leak_in_open_air'))
        self.assertGreater(bad['leak_mm3'], 10 * good['leak_mm3'])
        self.assertEqual(pressure(two(0), '--effect', 'stringing=off')['leak_mm3'], 0)

    def test_no_check_and_no_score_changes(self):
        text = wall([100, 10])
        with_it, without = examine(text, None, *FAST), examine(text, None, *HERE, '--raster', '--voxel', '0.5', '--without', 'shrinkage,pressure')
        self.assertIsNone(without[1]['pressure'])
        self.assertEqual((with_it[0], with_it[1]['scores'], with_it[1]['checks']), (without[0], without[1]['scores'], without[1]['checks']))
        self.assertEqual(with_it[1]['pressure'], pressure(text), 'the same file gives the same result')


if __name__ == '__main__':
    unittest.main()
