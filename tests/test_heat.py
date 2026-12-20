"""The accurate mode: heat between voxels. No slicer is necessary. The formulas are tested in verifier/src/heat.rs."""
import json, os, subprocess, sys, tempfile, unittest

import faults
import helpers
from test_faults import GBENCH, examine

ABS = {'filament_type': 'ABS;ABS', 'filament_settings_id': '"Bambu ABS @BBL X1C";"Bambu ABS @BBL X1C"',
       'nozzle_temperature_range_low': '190,190', 'nozzle_temperature_range_high': '260,260'}
HERE = ('--accurate', '--here', '--cores', '1')
SIMULATE = os.path.join(helpers.ROOT, 'scripts', 'simulate.py')
sys.path.insert(0, os.path.dirname(SIMULATE))


def wall(layers=8, length=160, height=0.3, width=0.42, speed=100, pause=0):
    """The wall of ABS that Seppala and Migler measured (Addit Manuf 2016): one bead thick, always left to right,
    plate 110 °C. No fan is our assumption."""
    p = faults.Print(ABS)
    bead = ((width - height) * height + faults.math.pi * (height / 2) ** 2) / (faults.math.pi * (1.75 / 2) ** 2)
    p.add('M140 S110', 'M104 S230', 'M106 S0', 'G1 E.8 F1800')
    for i in range(layers):
        z = height * (i + 1)
        p.add(f'G4 P{pause * 1000}')
        p.layer(round(z, 3), height)
        p.add('; OBJECT_ID: 1', f'G1 Z{z:.3f} F1200', 'G1 X40 Y100 F30000', '; FEATURE: Outer wall',
              f'; LINE_WIDTH: {width}', f'G1 F{speed * 60}', f'G1 X{40 + length} Y100 E{length * bead:.5f}')
        p.top = z
    return p.text()


def tower(size=5, layers=30, fan=255):
    """A small tower: there is no time for each layer to become cold."""
    p = faults.Print()
    p.add(f'M106 S{fan}')
    for i in range(layers):
        z = round(faults.HEIGHT * (i + 1), 3)
        p.layer(z)
        p.square(1, 100, 100, size, z)
    return p.text()


def heat(text, *args, voxel=0.2):
    return examine(text, None, *HERE, '--voxel', str(voxel), *args)[1]['heat']


@unittest.skipUnless(os.path.exists(GBENCH), 'the Rust tools are not built: ./dev setup')
class Heat(unittest.TestCase):
    def test_the_rest_of_the_report_stays_the_same(self):
        text = faults.base()
        fast, accurate = examine(text)[1], examine(text, None, *HERE, '--voxel', '0.4')[1]
        self.assertIn('voxel_mm', accurate.pop('heat'))
        self.assertIn('warp', accurate.pop('shape'))
        self.assertIn('factor_s', accurate.pop('pressure'))
        for r in (fast, accurate):
            r.pop('file'), r.pop('limits_from')
        self.assertEqual(fast, accurate)

    def test_a_hard_check_still_fails(self):
        check, kind, fault = next(iter(faults.FAULTS.values()))
        code, rep = examine(faults.broken(faults.base(), fault), faults.base(), *HERE, '--voxel', '0.4')
        self.assertEqual(code, 1)
        self.assertIn('heat', rep)

    def test_the_same_print_gives_the_same_report(self):
        text = tower()
        self.assertEqual(heat(text), heat(text, '--cores', '2'))

    def test_wall_of_seppala_and_migler(self):
        """They measured 1 to 2 s above the glass temperature for the bond at the top, and less than 100 °C two layers below.
        They do not give the time between two layers: 10 s is our assumption."""
        h = heat(wall(pause=10), '--chamber', '25', voxel=0.1)
        self.assertEqual(h['data']['glass_temperature'], 106.4)
        self.assertGreater(h['bond']['shortest_z'], 1.7)
        self.assertTrue(1 < h['bond']['shortest_s'] < 2, h['bond'])
        self.assertLess(h['below_mean_c'], 100)

    def test_a_small_tower_stays_soft(self):
        hot, big = heat(tower()), heat(faults.base())
        self.assertEqual([r['kind'] for r in hot['risks']], ['soft_layer'])
        self.assertEqual((hot['risks'][0]['risk'], hot['risks'][0]['confidence'], hot['risks'][0]['to_layer']), ('R3', 'medium', 30))
        self.assertEqual(big['risks'], [])
        self.assertGreater(hot['below_hottest_c'], big['below_hottest_c'] + 50)
        self.assertGreater(heat(tower(fan=0))['below_mean_c'], hot['below_mean_c'] + 10)

    def test_difference_to_the_fast_mode(self):
        """The report says which findings of R3 are in one mode only (docs/SIMULATOR_SPEC.md, 6.3.1)."""
        rep = examine(tower(), None, *HERE)[1]
        short = [f for r in rep['risks'] for f in r['findings'] if f['kind'] == 'short_layer_time']
        self.assertTrue(short)
        self.assertTrue(any(r['in_fast'] for r in rep['heat']['risks']))
        self.assertEqual(rep['heat']['only_fast'], [])

    def test_voxel_size_changes_little(self):
        a, b = (heat(tower(), voxel=v) for v in (0.1, 0.2))
        self.assertLess(abs(a['below_mean_c'] - b['below_mean_c']), 10)

    def test_chamber(self):
        h = heat(tower())
        self.assertEqual(h['chamber_source'], 'calculated')
        self.assertTrue(23 < h['chamber_range_c'][0] <= h['chamber_c'] <= h['chamber_range_c'][1] < 40, h)
        self.assertAlmostEqual(heat(tower(), '--room', '28')['chamber_c'] - h['chamber_c'], 5, delta=1.5)
        cold, warm = (heat(tower(), '--chamber', c) for c in ('20', '50'))
        self.assertEqual((warm['chamber_c'], warm['chamber_source']), (50, 'option'))
        self.assertGreater(warm['below_mean_c'], cold['below_mean_c'])

    def test_estimate(self):
        """It does not start the calculation, and it counts the same work."""
        rep = examine(tower(), None, '--estimate')[1]
        self.assertNotIn('heat', rep)
        sizes = {e['voxel_mm']: e for e in rep['estimate']['sizes']}
        real = heat(tower())
        self.assertEqual((sizes[0.2]['work'], sizes[0.2]['steps']), (real['work'], real['steps']))
        self.assertGreater(sizes[0.1]['work'], 20 * sizes[0.2]['work'])

    def refused(self, *args, env=None):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'a.gcode')
            open(path, 'w').write(faults.base())
            r = subprocess.run([GBENCH, path, *args], capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != 'CI'})
        self.assertEqual(r.returncode, 2, r.stdout[-300:])
        return r.stderr

    def test_a_person_must_permit_it_here(self):
        self.assertIn('--here', self.refused('--accurate'))

    def test_time_limit(self):
        self.assertIn('larger voxels', self.refused('--accurate', '--here', '--minutes', '0.01', '--speed', '1'))
        self.assertIn('stopped at the time limit', self.refused('--accurate', '--here', '--voxel', '0.1', '--minutes', '0.01', '--speed', '100000'))

    def test_bad_options(self):
        self.assertIn('0.1 to 0.5', self.refused('--voxel', '0.05'))
        self.assertIn('no filament of this print has heat data', self.refused('--estimate', '--effect', 'heat=off'))


@unittest.skipUnless(os.path.exists(GBENCH), 'the Rust tools are not built: ./dev setup')
class Simulate(unittest.TestCase):
    def test_choice_of_the_voxel_size(self):
        import simulate
        sizes = [{'voxel_mm': v, 'seconds': s, 'memory_mb': m} for v, s, m in ((0.1, 10, 9), (0.2, 100, 9), (0.3, 20, 9000), (0.4, 5, 9))]
        self.assertEqual([simulate.choose(sizes, t) for t in (200, 50, 1)], [0.2, 0.4, None])

    def test_record_of_run_times(self):
        import simulate
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 't.jsonl')
            self.assertIsNone(simulate.speed(path))
            rows = [{'ci': simulate.in_ci(), 'work': w, 'seconds': 2, 'cores': 2} for w in (4000, 8000, 6000, 8)]
            open(path, 'w').write('\n'.join(map(json.dumps, rows + [{**rows[0], 'ci': not simulate.in_ci(), 'work': 10 ** 6}])))
            self.assertEqual(simulate.speed(path), 1500)

    def test_from_start_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            path, js = os.path.join(d, 'a.gcode'), os.path.join(d, 'r.json')
            open(path, 'w').write(tower())
            run = lambda *a: subprocess.run([sys.executable, SIMULATE, path, *a], capture_output=True, text=True)
            r = run('--estimate')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('voxel 0.2 mm', r.stdout)
            r = run('--here', '--json', js)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.load(open(js))['heat']['voxel_mm'], 0.2)


if __name__ == '__main__':
    unittest.main()
