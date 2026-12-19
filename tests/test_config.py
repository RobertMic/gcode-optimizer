import os, shutil, tempfile, unittest
import helpers
import config
from helpers import fila


class Config(unittest.TestCase):
    def bad(self, **kw):
        with self.assertRaises(config.ConfigError) as e:
            helpers.cfg(**kw)
        return str(e.exception)

    def test_humidity(self):
        self.assertEqual(config.humidity([]), {})
        self.assertEqual(config.humidity(['wet']), {None: 90})
        self.assertEqual(config.humidity(['35', 'a4=dry, EXT=normal']), {None: 35, 'A4': 10, 'EXT': 50})
        for bad in ('damp', '101', '-1', 'nan', 'A9=50', '=50', 'A1='):
            with self.subTest(bad), self.assertRaises(config.ConfigError):
                config.humidity([bad])

    def test_the_real_file(self):
        c = config.load()
        self.assertEqual([h['diameter'] for h in c['hotends']], [0.2, 0.4, 0.6])
        self.assertTrue(c['plates'] and c['filaments'])
        self.assertIn(c['loaded']['hotend'], (0.2, 0.4, 0.6))

    def test_hot_ends(self):
        self.assertEqual([h['diameter'] for h in helpers.cfg(hotends=[{'diameter': 0.6}, {'diameter': 0.2}])['hotends']], [0.2, 0.6])
        self.assertIn('0.5', self.bad(hotends=[{'diameter': 0.5}]))
        self.assertIn('twice', self.bad(hotends=[{'diameter': 0.4}, {'diameter': 0.4}]))
        self.assertIn('no hotends', self.bad(hotends=[]))
        self.assertIn('material', self.bad(hotends=[{'diameter': 0.4, 'material': 'cheese'}]))

    def test_colour_matching_is_optional(self):
        self.assertEqual(helpers.cfg()['colours'], 'match')
        self.assertEqual(helpers.cfg(defaults={'colours': 'any'})['colours'], 'any')
        self.assertIn('colours', self.bad(defaults={'colours': 'white'}))

    def test_filaments(self):
        f = helpers.cfg(filaments=[fila('a'), fila('b', hex=['#aabbcc', '#000000'], clear=True, grams=250, spools=2, note='hi')])['filaments']
        self.assertEqual((f['a']['hex'], f['a']['grams'], f['a']['spools'], f['a']['clear']), (['#FFFFFF'], 1000, 1, False))
        self.assertEqual((f['b']['hex'], f['b']['grams'], f['b']['spools'], f['b']['clear'], f['b']['note']), (['#AABBCC', '#000000'], 250, 2, True, 'hi'))
        for x, msg in ((fila('A b'), 'small letters'), (fila('a', hex='red'), 'hex'), (fila('a', hex=[]), 'hex'), (fila('a', name=''), 'name'), (fila('a', grams=0), 'grams'),
                       (fila('a', spools=1.5), 'spools'), (fila('a', colour='x'), 'colour'), ({'name': 'x'}, 'id')):
            self.assertIn(msg, self.bad(filaments=[x]), x)
        self.assertIn('twice', self.bad(filaments=[fila('a'), fila('a')]))

    def test_loaded_must_be_in_the_inventory(self):
        c = helpers.shop()
        self.assertEqual(c['loaded'], {'hotend': 0.6, 'plate': 'High Temp Plate', 'slots': {'A1': 'red', 'A2': 'black', 'A3': 'olive', 'A4': 'clear'}})
        self.assertIsNone(helpers.shop(load={'A4': ''})['loaded']['slots']['A4'])
        for load, msg in (({'hotend': 0.8}, '0.8'), ({'plate': 'Cool Plate'}, 'Cool Plate'), ({'A1': 'rde'}, 'did you mean red'), ({'A5': 'red'}, 'A5'), ({'nozzle': 0.4}, 'nozzle')):
            with self.assertRaisesRegex(config.ConfigError, msg):
                helpers.shop(load=load)

    def test_nothing_loaded_is_allowed(self):
        self.assertEqual(helpers.cfg()['loaded'], {'hotend': None, 'plate': None, 'slots': {}})

    def test_sliders_and_minutes(self):
        self.assertEqual(helpers.cfg()['defaults'], {'speed': 50, 'quality': 50, 'strength': 50})
        for v in (-1, 101, 'high', True):
            self.assertIn('speed', self.bad(defaults={'speed': v}))
        self.assertEqual(helpers.cfg(swap_minutes={'hotend': 3})['swap_minutes'], {'hotend': 3, 'filament': 2, 'plate': 1})
        self.assertIn('minutes', self.bad(swap_minutes={'hotend': -3}))
        self.assertEqual(helpers.cfg()['simulator'], {'minutes': 30})
        self.assertEqual(helpers.cfg(simulator={'minutes': 5})['simulator'], {'minutes': 5})
        for v in (0, 361, '5', True):
            self.assertIn('minutes', self.bad(simulator={'minutes': v}))

    def test_rejects_typos(self):
        self.assertIn('lodaed', self.bad(lodaed={}))
        self.assertIn('fast', self.bad(defaults={'fast': 3}))
        self.assertIn('Wooden', self.bad(plates=['Wooden Plate']))
        self.assertIn('access_code_from', self.bad(printer={'access_code_from': 'guess'}))

    def test_the_old_layout_is_explained(self):
        for old in ({'hotends': [{'diameter': 0.4}]}, {'loaded': [{'slot': 'A1'}]}, {'slots': {}}):
            with self.assertRaisesRegex(config.ConfigError, r'\[inventory\]'):
                config.parse(old)

    def test_refuses_an_access_code_in_the_file(self):
        self.assertIn('do not write', self.bad(printer={'access_code': '12345678'}))

    def test_missing_and_broken_files(self):
        with self.assertRaises(config.ConfigError):
            config.load('/nowhere/config.toml')
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'c.toml')
            with open(p, 'w') as f:
                f.write('[printer\n')
            with self.assertRaises(config.ConfigError):
                config.load(p)


class Recording(unittest.TestCase):
    """`config.py loaded ...` edits the user's file, so it must touch nothing else."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(); self.p = os.path.join(self.dir, 'config.toml')
        shutil.copy(config.PATH, self.p)
        config.record({'hotend': 0.6, 'A4': 'polylite-clear', 'EXT': ''}, self.p)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def lines(self):
        with open(self.p) as f:
            return f.read().split('\n')

    def test_changes_only_those_lines(self):
        before = self.lines()
        c = config.record(config.changes(['hotend=0.4,A4=pla-jade-white', 'ext=tpu-blue']), self.p)
        self.assertEqual((c['loaded']['hotend'], c['loaded']['slots']['A4'], c['loaded']['slots']['EXT']), (0.4, 'pla-jade-white', 'tpu-blue'))
        after = self.lines()
        self.assertEqual(len(before), len(after))
        diff = [b for a, b in zip(before, after) if a != b]
        self.assertEqual(len(diff), 3)
        self.assertTrue(any('#' in x for x in diff), 'comments stay')
        self.assertEqual(config.load(self.p), c)

    def test_new_slots_are_added_to_the_right_section(self):
        n = len(self.lines())
        c = config.record({'B2': 'pla-red'}, self.p)
        self.assertEqual((c['loaded']['slots']['B2'], len(self.lines())), ('pla-red', n + 1))

    def test_refuses_what_is_not_owned_and_leaves_the_file_alone(self):
        before = self.lines()
        for x in ({'A1': 'unicorn'}, {'hotend': 0.8}, {'plate': 'Cool Plate'}):
            with self.assertRaises(config.ConfigError):
                config.record(x, self.p)
        self.assertEqual(self.lines(), before)
        self.assertEqual(os.listdir(self.dir), ['config.toml'])

    def test_reading_changes(self):
        self.assertEqual(config.changes(['HOTEND=0.4', 'plate=High Temp Plate, a1=']), {'hotend': 0.4, 'plate': 'High Temp Plate', 'A1': ''})
        for bad in ('0.4', 'hotend=big', 'A9=x', 'nozzle=0.4'):
            with self.assertRaises(config.ConfigError):
                config.changes([bad])


if __name__ == '__main__':
    unittest.main()
