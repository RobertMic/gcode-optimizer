"""compare.py finds the algorithms that help, and never keeps one that makes a hard check fail."""
import contextlib, io, json, os, subprocess, sys, tempfile, unittest
from unittest import mock

import faults
import helpers
import algorithms
import compare
from test_faults import GBENCH

EQUAL = {'speed': 50.0, 'quality': 50.0, 'strength': 50.0}
PROFILE = {'sparse_infill_line_width': '0.45', 'internal_solid_infill_line_width': '0.42', 'initial_layer_line_width': '0.5', 'support_line_width': '0.6',
           'sparse_infill_speed': '270', 'internal_solid_infill_speed': '250', 'layer_height': '0.2', 'machine_max_speed_x': '500,200',
           'machine_max_speed_y': '500,200', 'filament_max_volumetric_speed': '21,12'}


class Settings(unittest.TestCase):
    def test_hidden_beads_as_wide_as_the_profile_permits(self):
        new, why = algorithms.wide_infill(PROFILE)
        self.assertEqual((new, why), ({'sparse_infill_line_width': '0.5', 'internal_solid_infill_line_width': '0.5'}, None))
        self.assertIsNone(algorithms.wide_infill({**PROFILE, **new})[0])

    def test_hidden_beads_never_faster_than_the_machine(self):
        new, _ = algorithms.fast_infill(PROFILE)
        self.assertEqual(new, {'internal_solid_infill_speed': '500'})      # 270 mm/s of sparse infill is already 21 mm³/s

    def test_no_change_where_the_filament_is_the_limit(self):
        new, why = algorithms.fast_infill({**PROFILE, 'filament_max_volumetric_speed': '2'})
        self.assertIsNone(new); self.assertIn('filament', why)

    def test_options_and_names(self):
        self.assertIsNone(algorithms.gopt_options(['wide-infill']))
        self.assertEqual(algorithms.gopt_options(['colour-order']), '')
        self.assertEqual(algorithms.gopt_options(['no-lift']), '--keep-order --smart-hop')
        self.assertEqual(algorithms.gopt_options(['no-lift', 'colour-order']), '--smart-hop')
        self.assertEqual(algorithms.select('no-lift,colour-order', 'no-lift'), ['colour-order'])
        with self.assertRaises(ValueError):
            algorithms.select('magic')

    def test_each_algorithm_says_what_it_shortens(self):
        for a in algorithms.ALGORITHMS.values():
            self.assertIn(a.shortens, ('changes', 'beads', 'travel', 'start_end', 'other'))
            self.assertIn(a.changes, ('settings', 'gcode'))


@unittest.skipUnless(os.path.exists(GBENCH), 'the Rust tools are not built: ./dev setup')
class Compare(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.dir = d.name
        self.file = os.path.join(self.dir, 'two.gcode')
        open(self.file, 'w').write(faults.neighbours(3))

    def record(self, *args):
        rec = os.path.join(self.dir, 'rec.jsonl')
        with mock.patch.object(sys, 'argv', ['compare.py', *args, '--record', rec]), contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()):
            code = compare.main()
        return code, [json.loads(l) for l in open(rec)], out.getvalue()

    def test_finds_the_algorithm_that_helps_and_records_it(self):
        code, rec, out = self.record(self.file)
        self.assertEqual(code, 0)
        by = {'+'.join(r['algorithms']): r for r in rec if r['how'] == 'alone'}
        self.assertEqual(list(by), list(algorithms.ALGORITHMS))
        self.assertEqual(by['colour-order']['result'], 'better', by['colour-order'])
        self.assertLess(by['colour-order']['seconds'], by['colour-order']['base']['seconds'])
        self.assertEqual(by['wide-infill']['result'], 'no change'); self.assertIn('project', by['wide-infill']['why'])
        for r in rec:
            self.assertEqual(r['print'], 'two.gcode')       # no folder names in the record
            self.assertAlmostEqual(sum(r['activities'].values()), 1, delta=0.01)
        self.assertIn('best: colour-order', out)

    def test_never_keeps_one_that_breaks_a_check(self):
        """It is faster, but the nozzle goes through plastic."""
        def bad(src, work, tip, options, log):
            path = os.path.join(work, 'bad.gcode')
            lines = open(src).read().split('\n'); faults.low_travel(lines)
            open(path, 'w').write('\n'.join(lines))
            return path, None, None, None
        with mock.patch.object(compare, 'reorder', bad):
            p = compare.Print(self.file, self.dir, EQUAL)
            got = {n[0]: r for n, r, _ in p.compare(['colour-order', 'no-lift'])}
        self.assertEqual({r['result'] for r in got.values()}, {'fail'}, got)
        self.assertIn('C1', got['no-lift']['why'])
        self.assertEqual(p.kept, [])

    def test_one_bad_file_does_not_stop_the_others(self):
        code, rec, _ = self.record('/nothing/here.gcode', self.file, '--only', 'no-lift')
        self.assertEqual((code, len(rec)), (2, 1))


@helpers.ci_only
@unittest.skipUnless(helpers.BAMBU, 'needs Bambu Studio')
class Sliced(unittest.TestCase):
    def test_settings_on_a_project(self):
        """The algorithms that change the settings: each result is checked, and the best set has no failed check."""
        with tempfile.TemporaryDirectory() as d:
            p = compare.Print(os.path.join(helpers.ROOT, 'tests', 'samples', 'boarding_pass.3mf'), d, EQUAL)
            rows = [(n, {k: r[k] for k in ('result', 'why', 'seconds', 'quality', 'strength', 'score')}) for n, r, _ in p.compare(['wide-infill', 'fast-infill'])]
            print('\nboarding_pass', p.first['seconds'], p.first['quality'], p.first['strength'], *rows, sep='\n  ')
            self.assertEqual(p.first['fails'], {})
            self.assertEqual([r for _, r in rows if r['result'] == 'fail'], [])
            self.assertTrue(any(r['seconds'] != p.first['seconds'] for _, r in rows), 'no setting reached the slicer')


if __name__ == '__main__':
    unittest.main()
