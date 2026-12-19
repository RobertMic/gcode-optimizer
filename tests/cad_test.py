"""cad/design.py. Runs in the cad/ environment, not with the other tests: uv run --project cad python -m unittest cad_test"""
import contextlib, io, os, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'cad'), os.path.join(ROOT, 'scripts')]
import design
import models
from build123d import Box, Cylinder, Pos

TEMPLATE = os.path.join(ROOT, 'cad', 'template.py')


class Design(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def run_model(self, path=TEMPLATE, text=None, **options):
        if text:
            path = os.path.join(self.d.name, 'm.py')
            with open(path, 'w') as f:
                f.write('from build123d import *\nfrom design import guess\n' + text)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = design.run(path, out=self.d.name, hotend=0.6, **{'pictures': False, **options})
        return code, out.getvalue(), sorted(n for n in os.listdir(self.d.name) if n != 'm.py')

    def test_template_gives_a_model_that_the_print_tool_reads(self):
        code, out, files = self.run_model(pictures=True)
        self.assertEqual((code, files), (0, ['template.3mf', 'template.png']), out)
        parts, warnings = models.read_plain_3mf(os.path.join(self.d.name, 'template.3mf'))
        (name, colour, v, f), = parts
        self.assertEqual((name, colour.upper()[:7], models.open_edges(f)), ('tray', design.COLOURS[0], 0))
        self.assertAlmostEqual(min(p[2] for p in v), 0)
        self.assertAlmostEqual(max(p[0] for p in v) - min(p[0] for p in v), 80, 2)

    def test_failed_requirement_gives_no_model(self):
        code, out, files = self.run_model(pairs=['clear=-1'])
        self.assertEqual((code, files), (1, []))
        self.assertIn('FAIL cup lifts out', out)

    def test_a_guess_gives_only_a_draft_until_it_is_set(self):
        text = "PARAMS = dict(w=guess(20, 'width of the slot'))\ndef build(p): return {'a': Box(p.w, 20, 20)}\ndef checks(p, parts, others, c): pass\n"
        _, out, files = self.run_model(text=text)
        self.assertEqual(files, ['m_draft.3mf'])
        self.assertIn('guess w = 20: width of the slot', out)
        _, _, files = self.run_model(text=text, pairs=['w=21'])
        self.assertIn('m.3mf', files)

    def test_general_faults_are_found(self):
        for body, fault in (("{'a': Box(9, 9, 9) + Pos(20, 0, 0) * Box(9, 9, 9)}", 'a: one valid solid'),
                            ("{'a': Box(9, 9, 9), 'b': Box(5, 5, 5)}", 'a and b do not overlap'),
                            ("{'a': Box(251, 9, 9)}", 'fits the printer'),
                            ("{'a': Box(30, 30, 1)}", 'a: walls')):
            code, out, files = self.run_model(text=f'PARAMS = {{}}\ndef build(p): return {body}\ndef checks(p, parts, others, c): pass\n')
            self.assertEqual((code, files), (1, []), fault)
            self.assertIn('FAIL ' + fault, out)

    def test_each_check_can_fail(self):
        a, b = Box(10, 10, 10), Pos(12, 0, 0) * Box(10, 10, 10)
        c = design.Checks()
        for good, call in ((True, lambda: c.gap('', a, b, 1.9, 2.1)), (False, lambda: c.gap('', a, b, 2.1)), (False, lambda: c.gap('', a, b, 0, 1.9)),
                           (False, lambda: c.gap('', a, Pos(5, 0, 0) * a)), (True, lambda: c.size('', a, 10)), (False, lambda: c.size('', a, z=10.2)),
                           (True, lambda: c.solid_at('', a, (0, 0, 0))), (False, lambda: c.solid_at('', a, (6, 0, 0))),
                           (True, lambda: c.empty_at('', a, (6, 0, 0))), (False, lambda: c.empty_at('', a, (0, 0, 0))),
                           (False, lambda: c.overlaps('', a, b)), (True, lambda: c.overlaps('', a, Pos(1, 0, 0) * a)),
                           (True, lambda: c.moves('', a, [b], [(0, 0, 0), (0, 0, 30)], at_least=2)),
                           (False, lambda: c.moves('', a, [b], [(0, 0, 0), (30, 0, 0)])),
                           (True, lambda: c.moves('', a, [b], [(0, 0, 0), (0, 0, 12), (30, 0, 12)]))):
            call()
            self.assertEqual(c.rows[-1][0], good, c.rows[-1])

    def test_thin_wall_is_measured(self):
        v, f = design.mesh(Box(20, 20, 20) - Pos(0.5, 0, 5) * Box(17, 17, 20))
        self.assertAlmostEqual(design.thinnest(v, f)[0], 1, 2)

    def test_picture_and_cut(self):
        tube = Cylinder(10, 20) - Cylinder(8, 20)
        v, f = design.mesh(design.cut(tube, 'y', 0))
        self.assertAlmostEqual(v[:, 1].min(), 0, 3)
        picture, scale = design.draw([(v, f, '#FF0000')], (1, 0, 0), (0, 0, 1), 140)
        self.assertAlmostEqual(scale, 5)
        self.assertEqual(picture.getpixel((2, 2)), (255, 255, 255))
        self.assertGreater(picture.getpixel((25, 70))[0], picture.getpixel((25, 70))[1])

    def test_wrong_parameter_is_refused(self):
        for pair in ('nothing=1', 'width', 'width=wide'):
            with self.assertRaises(design.Broken):
                self.run_model(pairs=[pair])


if __name__ == '__main__':
    unittest.main()
