"""Each risk finds its print, no risk stops a print, and the humidity comes from the right place. No slicer is necessary."""
import glob, json, os, subprocess, tempfile, unittest

import faults
import helpers
from test_faults import GBENCH, examine, results


def found(report):
    """{risk: its first finding}, for the risks that have one."""
    return {r['risk']: r['findings'][0] for r in report['risks'] if r['count']}


def losses(report):
    return report['scores']['losses']


@unittest.skipUnless(os.path.exists(GBENCH), 'the Rust tools are not built: ./dev setup')
class Risks(unittest.TestCase):
    def risk(self, name, kind, confidence, text, reference=None, *args):
        """A risk of this kind is there, and the print still passes."""
        code, rep = examine(text, reference, '--raster', *args)
        self.assertEqual((code, results(rep)), (0, set()), 'a risk never becomes a fail')
        f = found(rep).get(name)
        self.assertIsNotNone(f, f'{name} not found')
        self.assertEqual((f['kind'], f['confidence']), (kind, confidence))
        return f, rep

    def test_good_print_has_none(self):
        good = faults.base()
        for ref in (None, good):
            self.assertEqual(found(examine(good, ref)[1]), {})

    def test_no_retraction(self):
        good = faults.base()
        bad = faults.broken(good, faults.no_retraction)
        f, rep = self.risk('R1', 'open_air_without_retraction', 'medium', bad, good)
        self.assertIs(f['in_reference'], False)
        self.assertGreater(losses(rep)['strings'], losses(examine(good, good)[1])['strings'])
        self.assertIs(self.risk('R1', 'open_air_without_retraction', 'medium', bad, bad)[0]['in_reference'], True)
        self.assertIsNone(self.risk('R1', 'open_air_without_retraction', 'medium', bad)[0]['in_reference'], 'nothing to compare with')

    def test_short_layer_time(self):
        f, _ = self.risk('R3', 'short_layer_time', 'medium', faults.base({'slow_down_layer_time': '60,60'}))
        self.assertLess(f['value'], f['limit'])
        self.assertEqual(f['limit'], 60)

    def test_small_contact_area_changes_no_score(self):
        f, rep = self.risk('R4', 'small_contact_area', 'low', faults.block(infill=10))
        self.assertIsNone(f['in_reference'])
        self.assertNotIn('bond', losses(rep))

    def test_plastic_over_air(self):
        self.assertNotIn('R5', found(examine(faults.bridge(5), None, '--raster')[1]), 'a short bridge holds')
        f, _ = self.risk('R5', 'long_bridge', 'low', faults.bridge(20))
        self.assertAlmostEqual(f['value'], 20, delta=0.5)
        _, rep = self.risk('R5', 'free_overhang', 'low', faults.bridge(20, role='Outer wall'))
        self.assertGreater(losses(rep)['sag'], 0)

    def test_fan(self):
        good = faults.base()
        f, _ = self.risk('R6', 'fan_differs', 'high', faults.broken(good, faults.fan_off), good)
        self.assertEqual((f['value'], f['limit']), (0, 100))
        own = faults.base({'reduce_fan_stop_start_freq': '1,1', 'fan_min_speed': '100,100', 'fan_max_speed': '100,100', 'close_fan_the_first_x_layers': '1,1'})
        self.assertNotIn('R6', found(examine(own)[1]))
        self.risk('R6', 'fan_too_slow', 'medium', faults.broken(own, faults.fan_off))

    def test_tall_and_thin(self):
        self.assertNotIn('R7', found(examine(faults.towers(10, 30, 0, False))[1]))
        self.risk('R7', 'tall_on_small_foot', 'low', faults.towers(30, 30, 0, False))

    def test_wet_filament(self):
        good = faults.base()
        self.risk('R9', 'wet_filament', 'medium', good, None, '--rh', 'wet')
        self.risk('R9', 'wet_filament', 'low', good, None, '--rh', 'wet', '--effect', 'moisture=like Bambu ABS')
        weak = {h: losses(examine(good, None, '--raster', '--rh', h)[1])['strength'] for h in ('dry', 'normal', 'wet')}
        self.assertTrue(weak['dry'] > weak['normal'] > weak['wet'], weak)

    def test_an_effect_that_is_off_changes_no_score(self):
        bad = faults.broken(faults.bridge(20, role='Outer wall'), faults.no_retraction)
        _, rep = examine(bad, None, '--raster', '--rh', 'wet', '--effect', 'moisture=off', '--effect', 'stringing=off', '--effect', 'sag=off')
        self.assertEqual((losses(rep)['strings'], losses(rep)['sag'], losses(rep)['strength']), (0, 0, 1))
        self.assertFalse({'R1', 'R5', 'R9'} & set(found(rep)))
        for m in rep['materials']:
            self.assertEqual({k: v['state'] for k, v in m['effects'].items() if k in ('moisture', 'stringing', 'sag')}, dict.fromkeys(('moisture', 'stringing', 'sag'), 'off'))

    def test_same_files_same_report(self):
        bad = faults.broken(faults.base(), faults.no_retraction)
        with tempfile.TemporaryDirectory() as d:
            a, b, js = (os.path.join(d, n) for n in ('a.gcode', 'b.gcode', 'r.json'))
            for path, text in ((a, bad), (b, faults.base())):
                with open(path, 'w') as f:
                    f.write(text)
            reports = []
            for _ in range(2):
                subprocess.run([GBENCH, a, '--ref', b, '--raster', '--json', js], capture_output=True, check=True)
                with open(js) as f:
                    reports.append(f.read())
        self.assertTrue(reports[0] == reports[1], 'the report changed')


@unittest.skipUnless(os.path.exists(GBENCH), 'the Rust tools are not built: ./dev setup')
class Materials(unittest.TestCase):
    def air(self, *args):
        """{filament: (humidity, where it comes from)}"""
        return {m['filament']: (m['humidity']['value'], m['humidity']['source']) for m in examine(faults.base(), None, *args)[1]['materials']}

    def test_where_the_humidity_comes_from(self):
        self.assertEqual(self.air(), {1: (50, 'assumed'), 2: (50, 'assumed')})
        self.assertEqual(self.air('--ams-rh', '30'), {1: (30, 'ams'), 2: (30, 'ams')})
        self.assertEqual(self.air('--ams-rh', '30', '--rh', '2=wet'), {1: (30, 'ams'), 2: (90, 'option')}, 'the user knows better')
        self.assertEqual(self.air('--rh', '20', '--rh', '1=dry'), {1: (10, 'option'), 2: (20, 'option')})

    def test_an_unknown_humidity_gives_a_warning(self):
        warnings = lambda *a: [w for m in examine(faults.base(), None, *a)[1]['materials'] for w in m['warnings']]
        self.assertTrue(warnings())
        self.assertEqual(warnings('--rh', 'normal'), [])

    def test_filament_without_a_file(self):
        """It has no data of its own. The report must say so."""
        m = examine(faults.base({'filament_settings_id': '"Strange @BBL X1C";"Bambu PLA Basic @BBL X1C"'}))[1]['materials'][0]
        self.assertTrue(m['warnings'])
        self.assertFalse([e for e in m['effects'].values() if e['state'] == 'on'], m)

    def test_bad_options(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'a.gcode')
            with open(path, 'w') as f:
                f.write(faults.base())
            for args in (('--rh', '120'), ('--rh', 'damp'), ('--rh', 'nan'), ('--rh', '0=50'), ('--effect', 'nothing=off'), ('--effect', 'moisture=maybe'), ('--effect', 'moisture=like Nothing')):
                with self.subTest(args):
                    r = subprocess.run([GBENCH, path, *args], capture_output=True, text=True)
                    self.assertEqual(r.returncode, 2, r.stdout[-200:] + r.stderr[-200:])
                    self.assertTrue(r.stderr.strip())


class Files(unittest.TestCase):
    """materials/: each value says where it comes from, and each gap says why."""
    def test_each_effect_has_a_source_or_a_reason(self):
        files = glob.glob(os.path.join(helpers.ROOT, 'materials', '*.json'))
        self.assertGreater(len(files), 5)
        read = {p: json.load(open(p)) for p in files}
        names = {m['name']: m for m in read.values()}
        for path, m in read.items():
            with self.subTest(os.path.basename(path)):
                self.assertEqual(set(m['effects']), {'moisture', 'stringing', 'layer_bond', 'shrinkage', 'sag', 'heat'})
                for name, e in m['effects'].items():
                    self.assertTrue(e.get('source') if e['state'] == 'on' else e.get('reason'), name)
                    if e['state'].startswith('like '):
                        self.assertEqual(names[e['state'][5:]]['effects'][name]['state'], 'on', name)
                    else:
                        self.assertIn(e['state'], ('on', 'off'))

    def test_each_file_is_in_gbench(self):
        code = open(os.path.join(helpers.ROOT, 'verifier', 'src', 'materials.rs')).read()
        for p in glob.glob(os.path.join(helpers.ROOT, 'materials', '*.json')):
            self.assertIn(os.path.basename(p)[:-5], code)


if __name__ == '__main__':
    unittest.main()
