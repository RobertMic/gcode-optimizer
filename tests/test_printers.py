"""printers/ (what each type of printer can do) and environment.py (what differs from one computer to the next)."""
import copy, json, os, re, subprocess, sys, tempfile, unittest
from unittest import mock
import helpers
import config
import environment
import filaments
import printers
import represet
import tradeoff

X1C = printers.find(printers.FIRST)


def small(data):
    """A pretend printer, smaller and slower than the first one."""
    d = copy.deepcopy(data)
    d.update(name='Pretend Printer', short='PP')
    d['space'].update(size=[180, 180, 180], model=[174, 174, 180])
    d['motion'].update(speed=[200, 250, 10, 20], acceleration=[6000, 5000, 100, 1000])
    d['hotends']['list'] = [{**d['hotends']['list'][1], 'machine': 'Pretend Printer 0.4 nozzle', 'process': '0.20mm Standard @BBL PP'}]
    d['plates']['list'] = ['Textured PEI Plate']
    d['slots']['pattern'] = 'EXT'
    return d


class Printers(unittest.TestCase):
    def setUp(self):
        self.addCleanup(printers.select, printers.now().name)

    def test_each_file_names_its_sources(self):
        for p in printers.known().values():
            for part, values in p.data.items():
                if isinstance(values, dict):
                    self.assertGreater(len(values.get('source', '')), 10, f'{p.name}: {part} has no source')

    def test_the_first_printer(self):
        self.assertEqual((X1C.sizes, X1C.bed, X1C.model_size, X1C.max_speed, X1C.max_accel), ((0.2, 0.4, 0.6, 0.8), (256, 256), (250, 250, 250), 500, 20000))
        self.assertTrue(X1C.fits((250, 250, 250)) and not X1C.fits((10, 251, 10)))
        self.assertEqual(set(X1C.plates), set(filaments.BED))

    def test_an_unknown_printer_is_refused(self):
        with self.assertRaisesRegex(config.ConfigError, 'Bambu Lab A1".*X1 Carbon'):
            config.parse({'printer': {'model': 'Bambu Lab A1'}})

    @unittest.skipUnless(helpers.PROFILES, 'needs the profiles of Bambu Studio')
    def test_the_data_are_those_of_bambu_studio(self):
        d = X1C.data
        for size, h in X1C.hotends.items():
            m = represet.load('machine', h['machine'])
            first = lambda k: float(m[k][0] if isinstance(m[k], list) else m[k])
            with self.subTest(hotend=size):
                self.assertEqual([float(m[f'machine_max_speed_{a}'][0]) for a in 'xyze'], d['motion']['speed'])
                self.assertEqual([float(m[f'machine_max_acceleration_{a}'][0]) for a in 'xyze'], d['motion']['acceleration'])
                self.assertEqual([float(m[f'machine_max_jerk_{a}'][0]) for a in 'xyze'], d['motion']['jerk'])
                self.assertEqual([first(f'machine_max_acceleration_{a}') for a in ('extruding', 'retracting', 'travel')], [d['motion'][a] for a in ('extruding', 'retracting', 'travel')])
                self.assertEqual([first('min_layer_height'), first('max_layer_height')], h['layer_height'])
                self.assertEqual(m['default_print_profile'], h['process'])
                self.assertEqual([first('machine_load_filament_time'), first('machine_unload_filament_time')], [d['filament']['load'], d['filament']['unload']])
                s = d['space']
                self.assertEqual([first(k) for k in ('printable_height', 'extruder_clearance_height_to_rod', 'extruder_clearance_dist_to_rod', 'extruder_clearance_height_to_lid',
                                                     'extruder_clearance_max_radius', 'nozzle_height')],
                                 [s['size'][2], s['rod_height'], s['rod_distance'], s['lid_height'], s['head_radius'], s['nozzle_height']])

    def test_another_printer_needs_only_its_file(self):
        with tempfile.TemporaryDirectory() as d:
            for name, data in (('a', X1C.data), ('b', small(X1C.data))):
                with open(os.path.join(d, name + '.json'), 'w') as f:
                    json.dump(data, f)
            with open(os.path.join(d, 'config.toml'), 'w') as f:
                f.write('[printer]\nmodel = "Pretend Printer"\n[inventory]\nhotends = [{ diameter = 0.4 }]\nplates = ["Textured PEI Plate"]\n')
            self.addCleanup(printers.known.cache_clear)
            with mock.patch.object(printers, 'FOLDER', d):
                printers.known.cache_clear()
                self.addCleanup(setattr, printers, '_now', printers.FIRST)
                self.assertEqual(config.load(os.path.join(d, 'config.toml'))['model'], 'Pretend Printer')
                self.assertEqual(filaments.machine(0.4), 'Pretend Printer 0.4 nozzle')
                s = tradeoff.settings(tradeoff.Point(0.4, 0.2, 10, 5), 0.42, 0.45)
                speeds = [float(v) for k, v in s.items() if k.endswith('_speed') and re.fullmatch(r'[\d.]+', str(v))]
                self.assertLessEqual(max(speeds), 200)
                for wrong in ('hotends = [{ diameter = 0.6 }]', 'hotends = [{ diameter = 0.4 }]\nplates = ["Cool Plate"]'):
                    with open(os.path.join(d, 'config.toml'), 'w') as f:
                        f.write(f'[printer]\nmodel = "Pretend Printer"\n[inventory]\n{wrong}\n')
                    with self.assertRaises(config.ConfigError):
                        config.load(os.path.join(d, 'config.toml'))
                with self.assertRaises(config.ConfigError):
                    config.changes(['A1=pla-red'])


class Environment(unittest.TestCase):
    def test_each_value_can_be_changed(self):
        names = {'BINARY': 'BAMBU_STUDIO', 'RESOURCES': 'BAMBU_RESOURCES', 'CONF': 'BAMBU_CONF', 'PYTHON': 'OPTIMIZER_PYTHON', 'TOOLS': 'OPTIMIZER_TOOLS', 'KEYCHAIN': 'OPTIMIZER_KEYCHAIN'}
        code = f'import environment as e; print(*[getattr(e, n) for n in {list(names)}], e.workers(), e.path().split(":")[0])'
        env = {**os.environ, **{v: f'my-{v}' for v in names.values()}, 'OPTIMIZER_WORKERS': '7'}
        r = subprocess.run([sys.executable, '-c', code], cwd=os.path.join(helpers.ROOT, 'scripts'), env=env, capture_output=True, text=True)
        self.assertEqual(r.stdout.split(), [f'my-{v}' for v in names.values()] + ['7', 'my-OPTIMIZER_TOOLS'], r.stderr)

    def test_workers_leave_room(self):
        for cores, most, n in ((None, 5, 1), (4, 5, 2), (10, 5, 5), (64, 5, 5), (64, 8, 8)):
            with mock.patch('os.cpu_count', return_value=cores), mock.patch.dict(os.environ, {'OPTIMIZER_WORKERS': ''}):
                self.assertEqual(environment.workers(most), n)

    def test_no_other_file_has_a_path_of_this_kind_of_computer(self):
        files = [os.path.join(helpers.ROOT, 'dev')] + [os.path.join(helpers.ROOT, d, f) for d in ('scripts', 'tests', 'cad') for f in os.listdir(os.path.join(helpers.ROOT, d)) if f.endswith('.py')]
        for path in files:
            if os.path.basename(path) in ('environment.py', 'test_printers.py'):
                continue
            with open(path, encoding='utf-8') as f:
                code = re.sub(r'""".*?"""', '', f.read(), flags=re.S)
            self.assertIsNone(re.search(r'/opt/homebrew|/Applications/|~/Library|X1 Carbon [{0]', code) if os.sep + 'tests' + os.sep not in path else re.search('/opt/homebrew', code), path)


if __name__ == '__main__':
    unittest.main()
