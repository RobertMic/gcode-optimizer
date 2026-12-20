"""scripts/examine.py: one report about one version of a model, and what changed between two."""
import copy, json, os, subprocess, sys, tempfile, unittest, zipfile

import helpers

sys.path.insert(0, os.path.join(helpers.ROOT, 'scripts'))
import examine

SCRIPT = os.path.join(helpers.ROOT, 'scripts', 'examine.py')
RISK = {'risk': 'R3', 'kind': 'soft_layer', 'value': 120.0, 'limit': 116.0, 'unit': '°C', 'confidence': 'medium', 'layer': 4, 'position': [1.0, 2.0, 3.0]}


def example():
    return {'made_from': 'model', 'mode': 'accurate', 'warnings': ['a warning'], 'checks': {'result': 'ok', 'failed': {}},
            'speed': {'seconds': 600, 'with_heating_seconds': 900, 'layers': 10, 'filament_changes': 0},
            'quality': {'score': 80, 'detail_kept': 0.99}, 'strength': {'score': 50, 'walls': '2', 'infill': '15%'}, 'colour': {'score': 100},
            'setup': {'hotend': 0.4, 'layer_height': '0.2', 'plate': 'Engineering Plate', 'filaments': ['Bambu ABS']}, 'risks': [],
            'accurate': {'note': examine.NOTE, 'air_c': 35.0, 'hottest_below_c': 120.0, 'soft_c': 116.4, 'plate_tension_mpa': 0.5, 'plate_bond_mpa': 0.9, 'corner_lift_mm': 0.2,
                         'comes_loose_at_mm': None, 'warnings': [], 'risks': examine.short([RISK, {**RISK, 'value': 130.0, 'layer': 7}], 'accurate, heat')}}


class Examine(unittest.TestCase):
    def test_worst_place(self):
        """Also for a kind of risk where a small value is bad."""
        self.assertEqual([(r['count'], r['worst']['layer']) for r in examine.short([RISK, {**RISK, 'value': 130.0, 'layer': 7}], 'x')], [(2, 7)])
        low = {**RISK, 'kind': 'short_layer_time', 'limit': 12.0}
        long = examine.short([{**RISK, 'to_layer': 9}], 'x')[0]['worst']
        self.assertEqual((examine.layers(long), examine.layers(RISK)), ('layers 4 to 9', 'layer 4'))
        self.assertEqual(examine.short([{**low, 'value': 5.0, 'layer': 1}, {**low, 'value': 9.0, 'layer': 2}], 'x')[0]['worst']['layer'], 1)

    def test_text(self):
        """A person and an LLM see each risk with its place, and that the accurate mode is not proved."""
        t = examine.text(example())
        for part in ('10m00s', '80 of 100', 'all good', 'soft layer, 2 places. Worst: 130 °C (limit 116) in layer 7 at X1 Y2 Z3.0', 'a warning', 'No test print has proved'):
            self.assertIn(part, t)
        self.assertNotIn('comes loose', t)
        self.assertIn('FAILED: C1 x: 2 times', examine.text({**example(), 'checks': {'result': 'fail', 'failed': {'C1 x': '2 times'}}}))
        self.assertIn('Not examined: no', examine.text({'error': 'no'}))

    def test_compare(self):
        old, new = example(), example()
        self.assertEqual(examine.compare(old, new), ['no change'])
        new['speed']['seconds'], new['strength']['score'], new['setup']['layer_height'] = 480, 60, '0.28'
        new['checks'] = {'result': 'fail', 'failed': {'C1 x': '2 times'}}
        new['accurate']['risks'] = examine.short([{**RISK, 'kind': 'curl', 'risk': 'R8'}], 'accurate, shape')
        self.assertEqual(examine.compare(old, new), ['time: 10m00s -> 8m00s (-20%)', 'strength: 50 -> 60', 'layer height: 0.2 -> 0.28', 'hard check FAILS now: C1 x: 2 times',
                                                     'new risk: R8 curl, worst 120 °C in layer 4', 'risk is gone: R3 soft layer'])
        # a fast examination does not know the risks of the accurate mode: they are not gone
        fast = copy.deepcopy(old)
        fast['mode'] = 'fast'
        del fast['accurate']
        self.assertEqual(examine.compare(old, fast), ['not the same examination: model, accurate -> model, fast'])
        self.assertEqual(examine.compare(old, {'error': 'no'}), ['the new one has no result: no'])

    def test_kind_of_file(self):
        with tempfile.TemporaryDirectory() as d:
            for name, files, want in (('slice.gcode.3mf', {'Metadata/plate_1.gcode': 'G1', '3D/3dmodel.model': '<model/>'}, True),
                                      ('project.3mf', {'Metadata/plate_1.gcode': 'G1', '3D/Objects/a.model': '<triangle v1="0"/>'}, False), ('model.3mf', {'3D/3dmodel.model': '<triangle />'}, False)):
                with zipfile.ZipFile(os.path.join(d, name), 'w') as z:
                    for n, t in files.items():
                        z.writestr(n, t)
                self.assertEqual(examine.is_slice(os.path.join(d, name)), want, name)
            for name, want in (('a.gcode', True), ('a.stl', False), ('broken.3mf', False)):
                with open(os.path.join(d, name), 'w') as f:
                    f.write('x')
                self.assertEqual(examine.is_slice(os.path.join(d, name)), want, name)

    def run_it(self, *args, code=0):
        r = subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, cwd=helpers.ROOT, env={k: v for k, v in os.environ.items() if k != 'CI'})
        self.assertEqual(r.returncode, code, r.stderr + r.stdout)
        return r.stdout

    def test_cannot_examine(self):
        """It says so in the report, and the exit code is not the one of a failed check."""
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, 'bad.gcode')
            with open(bad, 'w') as f:
                f.write('G1 X1\n')
            self.run_it(bad, '--out', d, code=2)
            with open(os.path.join(d, examine.NAME)) as f:
                self.assertIn('error', json.load(f))
            self.assertIn('cannot change it', self.run_it(bad, '--out', d, '--', '--want', 'speed', code=2))
            for name in ('old', 'new'):
                os.makedirs(os.path.join(d, name, 'out-0'))
                with open(os.path.join(d, name, 'out-0', examine.NAME), 'w') as f:
                    json.dump(example(), f)
            self.assertEqual(self.run_it('--compare', os.path.join(d, 'old'), os.path.join(d, 'new')), 'no change\n')


@helpers.ci_only
class Slices(unittest.TestCase):
    """A real model, from the file to the report."""

    def test_model(self):
        with tempfile.TemporaryDirectory() as d:
            model = os.path.join(helpers.ROOT, 'tests', 'samples', 'cup.stl')
            r = subprocess.run([sys.executable, SCRIPT, model, '--out', d, '--accurate', '--here', '--voxel', '0.5', '--', '--tries', '1'], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            with open(os.path.join(d, examine.NAME)) as f:
                e = json.load(f)
            self.assertEqual((e['made_from'], e['mode'], e['checks']['result']), ('model', 'accurate', 'ok'))
            for part in (e['speed']['seconds'], e['quality']['score'], e['strength']['score'], e['accurate']['air_c']):
                self.assertGreater(part, 0)
            self.assertEqual({'examination.json', 'examination.md', 'page.html', 'print'}, set(os.listdir(d)))


if __name__ == '__main__':
    unittest.main()
