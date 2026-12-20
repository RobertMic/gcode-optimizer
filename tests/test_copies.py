"""--copies, and the plate that a filament must not be printed on. Nothing here slices or needs the printer."""
import itertools
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from unittest import mock

import helpers
import autoprint as ap
import filaments
import models
import printers
import swaps

GOLD, WHITE = '#E5B03D', '#FFFFFF'


def blank(nozzle, colours):
    return {'filament_settings_id': ['Generic PLA'] * colours, 'filament_ids': ['GFL99'] * colours, 'nozzle_diameter': [str(nozzle)]}, 'BambuStudio-02.00.00.00'


def meta(e):
    return {m.get('key'): m.get('value') for m in e.findall('metadata')}


class Places(unittest.TestCase):
    def test_every_copy_has_room_for_its_brim(self):
        to = printers.now(); x0, y0, x1, y1 = to.excluded
        for size, n in itertools.product(((20, 20), (80, 30), (10, 110), (100, 100), (4, 4)), (2, 3, 4, 5, 12)):
            at = ap.places(size, n)
            if not at:
                continue
            with self.subTest(size=size, n=n):
                self.assertEqual(len(at), n)
                half = [s / 2 + 5 for s in size]        # with a brim of 5 mm
                for x, y in at:
                    self.assertTrue(half[0] <= x <= to.bed[0] - half[0] and half[1] <= y <= to.bed[1] - half[1])
                    self.assertFalse(x - half[0] < x1 and x + half[0] > x0 and y - half[1] < y1 and y + half[1] > y0)
                for (ax, ay), (bx, by) in itertools.combinations(at, 2):
                    self.assertTrue(abs(ax - bx) >= 2 * half[0] or abs(ay - by) >= 2 * half[1])

    def test_one_copy_stays_in_the_middle(self):
        self.assertEqual(ap.places((250, 250), 1), [(128, 128)])

    def test_the_limit(self):
        self.assertTrue(ap.places((100, 100), 4))
        self.assertIsNone(ap.places((100, 100), 5))


class Copies(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.dir = d.name
        m = mock.patch.object(ap, 'blank_settings', side_effect=blank); self.blank = m.start(); self.addCleanup(m.stop)

    def out(self, name):
        return os.path.join(self.dir, name)

    def stl(self, size=20, name='box.stl'):
        return helpers.write_stl(self.out(name), *helpers.box(0, 0, 0, size, size, 5))

    def read(self, model, *argv, **cfg):
        """What --copies makes of a model: (arguments, the wished colours, the project's own colours)."""
        c = helpers.shop(**cfg); files = [m if isinstance(m, tuple) else (m, None) for m in (model if isinstance(model, list) else [model])]
        a = ap.arguments([f for f, _ in files] + list(argv), c)
        pcfg, own, *_ = ap.read_model(a, files, 'thing', 0.4, self.out('p.3mf'), self.dir, [])
        drawn = [x[:7].upper() for x in pcfg['filament_colour']]
        return ap.wishes(a, c, files, own, drawn, list(range(len(drawn))))[0], drawn

    def objects(self):
        """[(the object's filament, the filaments of its parts)], in the order of the copies."""
        with zipfile.ZipFile(self.out('p.3mf')) as z:
            config, model = ET.fromstring(z.read('Metadata/model_settings.config')), ET.fromstring(z.read('3D/3dmodel.model'))
        listed = [meta(i)['object_id'] for i in config.iter('model_instance')]
        found = {o.get('id'): (meta(o)['extruder'], [meta(p)['extruder'] for p in o.findall('part')]) for o in config.findall('object')}
        self.assertEqual(listed, [i.get('objectid') for i in model.iter(models.CORE + 'item')])
        self.assertEqual(sorted(listed), sorted(found))
        ids = [o.get('id') for o in model.iter(models.CORE + 'object')]
        self.assertEqual(len(ids), len(set(ids)))
        return [found[i] for i in listed]

    def test_each_named_colour_is_an_object_in_that_colour(self):
        wanted, drawn = self.read(self.stl(), '--copies', f'{GOLD},{WHITE},{GOLD}')
        self.assertEqual((wanted, drawn), ([GOLD, WHITE], [GOLD, WHITE]))
        self.assertEqual(self.objects(), [('1', ['1']), ('2', ['2']), ('1', ['1'])])     # two gold, one white, also the brims

    def test_a_number_keeps_the_colours_of_the_model(self):
        p = helpers.write_3mf(self.out('two.3mf'), [('base', WHITE, *helpers.box(0, 0, 0, 20, 20, 2)), ('bar', GOLD, *helpers.box(5, 5, 2, 9, 9, 3))])
        self.assertEqual(self.read(p, '--copies', '3')[0], [WHITE, GOLD])
        self.assertEqual(self.objects(), [('1', ['1', '2'])] * 3)
        parts, _ = models.read_plate(self.out('p.3mf'), 1, printers.now().bed)
        self.assertEqual(len(parts), 6)
        self.assertEqual({min(z for _, _, z in p[2]) for p in parts}, {0, 2})

    def test_one_copy_is_the_same_as_before(self):
        self.read(self.stl()); a = open(self.out('p.3mf'), 'rb').read()
        self.read(self.stl(), '--copies', '1'); self.assertEqual(len(open(self.out('p.3mf'), 'rb').read()), len(a))
        self.assertEqual(self.objects(), [('1', ['1'])])

    def test_any_and_clear_stay_apart_from_the_other_colours(self):
        wanted, drawn = self.read(self.stl(), '--copies', 'any,white,clear,' + filaments.CLEAR)
        self.assertEqual(wanted, [None, WHITE, filaments.SEE_THROUGH, filaments.CLEAR])
        self.assertEqual(len(set(drawn)), 4)

    def test_a_named_copy_counts_when_the_default_is_any(self):
        self.assertEqual(self.read(self.stl(), '--copies', 'gold,white', defaults={'colours': 'any'})[0], [filaments.colour('gold'), WHITE])

    def test_clear_messages(self):
        two = helpers.write_3mf(self.out('two.3mf'), [('a', WHITE, *helpers.box(0, 0, 0, 9, 9, 2)), ('b', GOLD, *helpers.box(0, 0, 2, 9, 9, 3))])
        for model, argv, text in ((self.stl(100, 'big.stl'), ['--copies', '5'], '5 copies of 100 x 100 mm do not fit .* at most 4 fit'),
                                  (self.stl(200, 'huge.stl'), ['--copies', '99999'], 'at most 1 fits'),
                                  (two, ['--copies', 'gold,white'], 'for a model of one colour'),
                                  (self.stl(), ['--copies', '0'], 'at least 1'), (self.stl(), ['--copies', 'gold,nothing'], 'not a colour'),
                                  (self.stl(), ['--copies', 'gold,white', '--colours', 'red'], 'leave out --colours')):
            with self.subTest(argv), self.assertRaisesRegex(ap.Failed, text):
                self.read(model, *argv)
        self.blank.assert_not_called()      # each of these stops before Bambu Studio runs
        self.read(self.stl()); os.rename(self.out('p.3mf'), self.out('project.3mf'))
        with mock.patch.object(ap, 'open_project', return_value={'filament_colour': [WHITE]}), self.assertRaisesRegex(ap.Failed, 'is a Bambu Studio project'):
            self.read(self.out('project.3mf'), '--copies', '2')

    def test_a_shape_is_for_one_copy_and_a_range_of_heights_for_all(self):
        c = helpers.shop()
        for copies in ('2', 'gold,white'):
            with self.subTest(copies), self.assertRaisesRegex(ap.Failed, 'a shape is for one copy only.*LOW:HIGH'):
                ap.arguments([self.stl(), '--copies', copies, '--region', 'box:0,0,0,5,5,5=quality'], c)
        for argv in (['--copies', '2', '--region', '1:3=quality'], ['--copies', '1', '--region', 'box:0,0,0,5,5,5=quality']):
            with self.subTest(argv):
                self.assertTrue(ap.arguments([self.stl(), *argv], c).regions)


@unittest.skipUnless(helpers.PROFILES, 'needs Bambu Studio')
class Plate(unittest.TestCase):
    """PLA must not be printed on the Engineering Plate. ABS may."""
    OWNED = ['Engineering Plate', 'High Temp Plate']

    def run_it(self, *argv, **load):
        """Run until the first slice would start. Returns what was raised and the warnings."""
        c = helpers.shop(plates=self.OWNED, load={'plate': 'Engineering Plate', **load}, hotends=[{'diameter': 0.6}])
        l = c['loaded']
        now = {'slots': [filaments.spool(c['filaments'][i], k) for k, i in l['slots'].items() if i], 'hotend': l['hotend'], 'plate': l['plate'], 'warnings': [], 'source': 'config.toml'}
        pcfg = {'filament_settings_id': ['Generic PLA'], 'filament_colour': ['#C12E1F'], 'nozzle_diameter': ['0.4']}
        with tempfile.TemporaryDirectory() as d:
            model = helpers.write_stl(os.path.join(d, 'box.stl'), *helpers.box(0, 0, 0, 20, 20, 5))
            a = ap.arguments([model, '--out', d, *argv], c)
            with mock.patch.object(ap, 'read_model', return_value=(pcfg, ['#C12E1F'], ['PLA'], ap.overhangs.unavailable('test'), (0, 0, 0))), \
                    mock.patch.object(ap, 'Rack', side_effect=ap.Failed('the first slice')), mock.patch.object(ap, 'cache_prune'), self.assertRaises(ap.Failed) as e:
                ap.run(a, c, now)
        return str(e.exception), ' '.join(a.warnings)

    def test_a_named_filament_stops_before_the_slicer(self):
        why, _ = self.run_it('--filament', 'Bambu PLA Basic')
        for text in ('WRONG PLATE', 'Bambu PLA Basic', 'must not be printed on the Engineering Plate', 'Put on the High Temp Plate by hand', "--use 'plate=High Temp Plate'"):
            self.assertIn(text, why)
        self.assertEqual(self.run_it('--filament', 'Bambu PLA Basic', '--use', 'plate=High Temp Plate')[0], 'the first slice')
        self.assertEqual(self.run_it('--filament', 'Bambu ABS')[0], 'the first slice')
        self.assertIn('WRONG PLATE', self.run_it('--filaments', 'project')[0])

    def test_another_loaded_spool_is_used_but_never_silently(self):
        why, warnings = self.run_it()
        self.assertEqual(why, 'the first slice')
        self.assertRegex(warnings, r'WRONG PLATE: Bambu PLA Basic .* Put on the High Temp Plate by hand.*This file uses Bambu ABS .*\(A3\) instead')
        self.assertNotIn('WRONG PLATE', self.run_it(plate='High Temp Plate')[1])

    def test_nothing_loaded_may_go_on_the_plate(self):
        why, warnings = self.run_it('--decline', 'all', A2='', A3='', A4='')
        self.assertRegex(why, 'cannot be printed with what is loaded: .*Put on the High Temp Plate by hand')
        self.assertIn('WRONG PLATE', warnings)

    def test_no_owned_plate_is_right(self):
        c = helpers.shop(plates=self.OWNED)
        red = filaments.spool(c['filaments']['red'], 'A1')
        say = lambda owned: swaps.wrong_plate([red], c['hotends'], 'Engineering Plate', owned)
        self.assertIn('No other plate', say(['Engineering Plate']))
        self.assertIsNone(swaps.wrong_plate([red], c['hotends'], None, self.OWNED))


if __name__ == '__main__':
    unittest.main()
