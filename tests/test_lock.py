"""lock.py: the settings of a fit go from one print to the next, and only the region changes."""
import contextlib, copy, io, json, os, tempfile, unittest, zipfile

import helpers  # noqa: F401
import lock
from make_print import Failed

CONFIG = {'layer_height': '0.2', 'initial_layer_print_height': '0.2', 'min_layer_height': '0.08', 'max_layer_height': '0.28',
          'nozzle_diameter': '0.4', 'curr_bed_type': 'Textured PEI Plate', 'filament_settings_id': '"Bambu ABS @BBL X1C"',
          'nozzle_temperature': '270', 'filament_flow_ratio': '0.95', 'wall_loops': '2', 'sparse_infill_density': '15%',
          'outer_wall_speed': '200', 'outer_wall_line_width': '0.42', 'wall_generator': 'arachne', 'default_acceleration': '10000',
          'outer_wall_acceleration': '5000', 'inner_wall_acceleration': '0', 'top_surface_acceleration': '2000',
          'sparse_infill_acceleration': '100%', 'initial_layer_acceleration': '500', 'initial_layer_speed': '50',
          'machine_max_acceleration_extruding': '20000,20000'}


def gcode(heights, **change):
    """G-code in the form of Bambu Studio: each layer has an outer wall, an inner wall, infill and a prime tower."""
    c = {**CONFIG, **{k: str(v) for k, v in change.items()}}
    out = ['; HEADER_BLOCK_START', '; BambuStudio 02.08.02.61', '; filament: 1', '; HEADER_BLOCK_END', '; CONFIG_BLOCK_START',
           *(f'; {k} = {v}' for k, v in c.items()), '; CONFIG_BLOCK_END', 'M204 P20000 R5000 T20000', 'M83']
    z = 0
    for n, h in enumerate(heights):
        z += h
        out += ['; CHANGE_LAYER', f'; Z_HEIGHT: {z:g}', f'; LAYER_HEIGHT: {h:g}', 'M106 S128']
        for feature, a in ('Outer wall', 5000), ('Inner wall', 10000), ('Sparse infill', 10000), ('Prime tower', 5000):
            out += [f'M204 S{10000 if n else 6000}', 'G1 X0 Y0 F30000', f'; FEATURE: {feature}', '; LINE_WIDTH: 0.42',
                    f'M204 S{a if n else 500}', 'G1 X50 Y0 E2 F12000']
    return out


def lines(edited):
    return '\n'.join(edited).split('\n')


SLOW = {'default_acceleration': '4000', 'outer_wall_acceleration': '1000'}


class Bands(unittest.TestCase):
    def check(self, z, height, rest, first=0.2, least=0.08):
        """The layers fill each range exactly, and no layer is thinner than the hot end allows."""
        b = [(*x[:3], x[3] is not None) for x in lock.bands([(*z, height)], rest, first, least)]
        at = 0.0
        for n, (lo, hi, h, _) in enumerate(b):
            self.assertAlmostEqual(lo, at, 4); at = hi
            self.assertGreaterEqual(h, least - 1e-6)
            self.assertLessEqual(h, max(height, rest) + 1e-6)
            if hi < lock.TOP:
                count = (hi - (lo if n else first)) / h
                self.assertAlmostEqual(count, round(count), 2)
        self.assertEqual([x[3] for x in b], [False] * (len(b) - 1) + [True])
        return b

    def test_the_region_starts_exactly_where_asked(self):
        self.assertEqual(self.check((3, 12), 0.12, 0.2), [(0, 3, 0.2, False), (3, 12, 0.12, True)])
        self.assertEqual(self.check((3.08, 12), 0.12, 0.2)[1], (2.8, 3.08, 0.14, False))
        for height in 0.08, 0.12, 0.28:
            for rest in 0.1, 0.2, 0.28:
                for k in range(40, 90):
                    b = self.check((k / 20, 8), height, rest)
                    self.assertAlmostEqual(b[-1][0], k / 20)

    def test_too_near_to_the_plate_starts_at_the_plate(self):
        for lo in 0, 0.1, 0.2, 0.25:
            self.assertEqual(self.check((lo, 5), 0.12, 0.2)[0][0], 0)
            self.assertEqual(len(self.check((lo, 5), 0.12, 0.2)), 1)

    def test_the_top_is_the_end_of_a_layer(self):
        self.assertAlmostEqual(self.check((3, 4), 0.28, 0.2)[-1][1], 4.12)
        self.assertEqual(self.check((3, lock.TOP), 0.28, 0.2)[-1][1], lock.TOP)

    def test_several_regions(self):
        """Layers fill the space between the regions, so that each starts where it was asked."""
        b = lock.bands([(3, 5, 0.12), (7, 8, 0.28), (20, lock.TOP, 0.08)], 0.2, 0.2, 0.08)
        self.assertEqual([x[0] for x in b if x[3] is not None], [3, 7, 20])
        for (_, hi, _, _), (lo, *_) in zip(b, b[1:]):
            self.assertEqual(hi, lo)
        for lo, hi, h, _ in b[1:-1]:
            self.assertGreaterEqual(h, 0.08 - 1e-6)
            self.assertAlmostEqual((hi - lo) / h, round((hi - lo) / h), 2)
        # too little space between two regions: the second one starts where the first one ends
        b = lock.bands([(3, 5, 0.12), (5.1, 6, 0.2)], 0.2, 0.2, 0.08)
        self.assertEqual((b[-2][1], b[-1][0]), (5.04, 5.04))
        with self.assertRaisesRegex(Failed, 'no place'):
            lock.bands([(3, 5, 0.28), (5, 5.05, 0.2)], 0.2, 0.2, 0.08)

    def test_range(self):
        self.assertEqual(lock.zrange('3:12'), (3, 12))
        self.assertEqual(lock.zrange('3:'), (3, lock.TOP))
        self.assertEqual(lock.zrange(':2.5'), (0, 2.5))
        for bad in '3', ':', '5:3', 'a:b', '':
            with self.assertRaises(Failed):
                lock.zrange(bad)


class Lock(unittest.TestCase):
    def setUp(self):
        self.print = gcode([0.2] * 30)
        self.lock = lock.save(gcode([0.2] * 30, **SLOW))

    def edit(self, z=(2, 4), g=None, **change):
        k = copy.deepcopy(self.lock)
        for name, v in change.items():
            k[name].update(v)
        return lock.Plan([lock.Fit(k, z)]).edit(g or self.print)

    def test_only_the_region_gets_other_accelerations(self):
        out, problem = self.edit()
        self.assertIsNone(problem)
        out = lines(out)
        now, role, z, seen = None, '', 0, {}
        for l in out:
            if l.startswith('; Z_HEIGHT'):
                z = float(l.split(':')[1])
            elif l.startswith('; FEATURE'):
                role = l.split(': ')[1]
            elif l.startswith('M204 S'):
                now = float(l[6:])
            elif l.startswith('G1'):
                seen[round(z, 2), role if ' E' in l else 'travel'] = now
        for k in range(1, 31):
            z = round(k * 0.2, 2); inside = 2.1 < z < 4.1
            want = {'travel': 10000, 'Outer wall': 1000 if inside else 5000, 'Inner wall': 4000 if inside else 10000,
                    'Sparse infill': 4000 if inside else 10000, 'Prime tower': 5000}
            if k == 1:
                want = {'travel': 6000, **{r: 500 for r in want if r != 'travel'}}
            self.assertEqual({r: seen[z, r] for r in want}, want, z)
        strip = lambda g: [l for l in g if not l.startswith(('M204 S', lock.MARK))]
        self.assertEqual(strip(out), strip(self.print))
        self.assertIn('M204 P20000 R5000 T20000', out)

    def test_equal_settings_change_nothing(self):
        self.lock = lock.save(self.print)
        a, b = lock.seen(self.print, (0, 99)), lock.seen(lines(self.edit()[0]), (0, 99))
        self.assertEqual(a, b); self.assertEqual(lock.differences(a, b), [])

    def test_knows_if_the_print_had_a_brim(self):
        self.assertIs(lock.save(self.print)['brim'], False)
        at = self.print.index('; CHANGE_LAYER') + 1
        self.assertIs(lock.save(self.print[:at] + ['; FEATURE: Brim'] + self.print[at:])['brim'], True)

    def test_lock_of_a_locked_print_is_the_same_lock(self):
        out = lines(self.edit((2, 4))[0])
        again, = lock.embedded(out)
        self.assertEqual(again['z'], [2, 4])
        self.assertEqual(again['lock']['acceleration'], self.lock['acceleration'])
        with self.assertRaisesRegex(Failed, 'own settings, 2 mm to 4 mm'):
            lock.save(out, (1, 3))
        self.assertEqual(lock.save(out)['acceleration'], self.lock['acceleration'])
        self.assertEqual(lock.save(out, (4, 6))['acceleration'], lock.save(self.print)['acceleration'], 'outside the region')

    def test_each_region_gets_its_own_settings(self):
        """One region from a lock, one from sliders that asks for less than a lock does."""
        c = {**CONFIG, 'outer_wall_acceleration': ['3000']}
        goal = lock.goal({'wall_loops': '6'}, c, 0.4)
        self.assertEqual((goal['region']['wall_loops'], goal['acceleration']['outer_wall_acceleration']), ('6', '3000'))
        out, problem = lock.Plan([lock.Fit(goal, (4.4, 5)), lock.Fit(self.lock, (2, 4))]).edit(self.print)
        self.assertIsNone(problem)
        out = lines(out)
        of = lambda *z: lock.seen(out, z)['Outer wall']['acceleration']
        self.assertEqual([of(*z) for z in ((0.2, 2), (2, 4), (4, 4.4), (4.4, 5), (5, 6))], [5000, 1000, 5000, 3000, 5000])
        self.assertEqual([m['z'] for m in lock.embedded(out)], [[2, 4], [4.4, 5]])
        # both come back out of the print as complete locks, and only one at a time
        again = lock.save(out, (4.4, 5))
        self.assertEqual((again['region']['wall_loops'], again['acceleration']['outer_wall_acceleration']), ('6', '3000'))
        self.assertEqual(again['filaments'], self.lock['filaments'])
        self.assertEqual(lock.save(out, (2.2, 3.8))['acceleration'], self.lock['acceleration'])
        with self.assertRaisesRegex(Failed, 'inside one of them'):
            lock.save(out)

    def test_regions_that_touch(self):
        other = copy.deepcopy(self.lock); other['acceleration']['outer_wall_acceleration'] = '2000'
        out = lines(lock.Plan([lock.Fit(self.lock, (2, 4)), lock.Fit(other, (4, 5))]).edit(self.print)[0])
        of = lambda *z: lock.seen(out, z)['Outer wall']['acceleration']
        self.assertEqual([of(*z) for z in ((3.8, 4), (4, 4.2), (5, 5.2))], [1000, 2000, 5000])

    def test_a_region_without_walls_is_named(self):
        k = lock.Fit(self.lock, (2, 4)), lock.Fit(self.lock, (8, 9), 'the upper lock')
        self.assertIn('where the upper lock must apply', lock.Plan(k).edit(self.print)[1])

    def test_regions_that_cannot_be_together(self):
        with self.assertRaisesRegex(Failed, 'overlap'):
            lock.Plan([lock.Fit(self.lock, (3, 5)), lock.Fit(self.lock, (2, 4))])
        other = copy.deepcopy(self.lock); other['whole_print']['wall_generator'] = 'classic'
        with self.assertRaisesRegex(Failed, 'needs wall_generator = arachne, and B needs classic'):
            lock.Plan([lock.Fit(self.lock, (2, 4), 'A'), lock.Fit(other, (4, 5), 'B')])

    def test_stops_if_the_slicer_did_something_else(self):
        for g, want in ((gcode([0.2] * 10 + [0.1] * 20), 'made a layer of 0.1 mm'), (gcode([0.2] * 5), 'no walls from 2 mm'),
                        (gcode([0.2] * 30, wall_generator='classic'), 'wall_generator = classic'),
                        (gcode([0.2] * 30, filament_settings_id='"Bambu PLA Basic @BBL X1C"'), 'not the filament of'),
                        (gcode([0.2] * 30, nozzle_temperature=260), 'nozzle_temperature 260, not 270'),
                        (gcode([0.2] * 30, machine_max_acceleration_extruding='3000'), 'above the 3000')):
            with self.subTest(want):
                self.assertIn(want, self.edit(g=g)[1] or '')

    def test_refuses_another_hot_end_and_filament(self):
        f = lock.Plan([lock.Fit(self.lock, (2, 4))])
        self.assertIsNone(f.refuse(0.4, ['Bambu ABS @BBL X1C']))
        self.assertIn('0.4 mm hot end', f.refuse(0.6, ['Bambu ABS @BBL X1C']))
        self.assertIn('not for PLA', f.refuse(0.4, ['PLA']))

    def test_differences_are_in_words(self):
        a, b = lock.seen(self.print, (2, 4)), lock.seen(gcode([0.1] * 60), (2, 4))
        self.assertEqual(lock.differences(a, b), ['Outer wall: layer height 0.1 mm, not 0.2 mm', 'Inner wall: layer height 0.1 mm, not 0.2 mm'])
        self.assertEqual(a['Outer wall'], {'layer_height': 0.2, 'line_width': 0.42, 'speed': 200, 'acceleration': 5000, 'fan': 50})
        self.assertIn('cools', lock.differences({'layer_time': 10}, {'layer_time': 20})[0])


class Project(unittest.TestCase):
    def setUp(self):
        self.lock = lock.save(gcode([0.2] * 30, layer_height=0.12, wall_loops=5))
        self.cfg = {k: [v] if k in ('min_layer_height', 'max_layer_height') else v for k, v in CONFIG.items()}

    def settings(self, z=(3, 5), cfg=None, files=None, rest=0.2, more=()):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'p.3mf')
            with zipfile.ZipFile(p, 'w') as f:
                f.writestr('3D/3dmodel.model', '<build><item objectid="2"/><item objectid="4"/><item objectid="4"/></build>')
                for n, t in (files or {}).items():
                    f.writestr(n, t)
            fit = lock.Plan([lock.Fit(self.lock, z), *more])
            return fit.settings(p, {**self.cfg, **(cfg or {})}, rest), fit.overrides(p)

    def test_ranges_for_each_object(self):
        over, warn = self.settings()
        x = over['__files']['Metadata/layer_config_ranges.xml']
        self.assertEqual((x.count('<object '), x.count('<range '), x.count('"wall_loops">5<')), (2, 4, 2))
        self.assertIn('min_z="3.00000" max_z="5.04000"', x)
        self.assertEqual(over['wall_generator'], 'arachne')
        self.assertNotIn('initial_layer_speed', over); self.assertNotIn('layer_height', over)
        self.assertEqual(warn, [])

    def test_ranges_for_each_region(self):
        goal = lock.Fit(lock.goal({'layer_height': '0.28', 'wall_loops': '2'}, self.cfg, 0.4), (10, 12))
        over, _ = self.settings(more=[goal])
        x = over['__files']['Metadata/layer_config_ranges.xml']
        one = x.split('</object>')[0]
        self.assertEqual(one.count('<range '), one.count('"layer_height">'))
        self.assertEqual((one.count('"wall_loops">5<'), one.count('"wall_loops">2<')), (1, 1))
        self.assertIn('min_z="10.00000" max_z="12.24000"', one)
        self.assertEqual(over['wall_generator'], 'arachne', 'from the lock')

    def test_first_layer_only_if_the_region_has_it(self):
        self.assertEqual(self.settings((0, 5))[0]['initial_layer_speed'], '50')

    def test_refusals(self):
        for kw, want in (({'cfg': {'max_layer_height': ['0.1']}}, 'outside the limits'), ({'cfg': {'raft_layers': '2'}}, 'raft'),
                         ({'files': {'Metadata/layer_config_ranges.xml': '<range min_z="1"/>'}}, 'its own layer heights')):
            with self.subTest(want), self.assertRaisesRegex(Failed, want):
                self.settings(**kw)

    def test_warns_about_a_part_with_its_own_settings(self):
        m = '<config><object id="2"><part id="1"><metadata key="wall_loops" value="9"/></part></object></config>'
        self.assertIn('wall_loops', self.settings(files={'Metadata/model_settings.config': m})[1][0])


class Files(unittest.TestCase):
    def test_save_show_and_load(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as out:
            g, k = os.path.join(d, 'a.gcode'), os.path.join(d, 'fit.lock.json')
            with open(g, 'w') as f:
                f.write('\n'.join(gcode([0.2] * 30)))
            self.assertEqual(lock.main(['save', g, k]), 0)
            self.assertEqual(lock.main(['show', k]), 0)
            self.assertIn('Bambu ABS', out.getvalue())
            self.assertEqual(lock.load(k)['region']['wall_loops'], '2')
            with open(k, 'w') as f:
                json.dump({'fit_lock': 99}, f)
            with self.assertRaisesRegex(Failed, 'version 99'):
                lock.load(k)


if __name__ == '__main__':
    unittest.main()
