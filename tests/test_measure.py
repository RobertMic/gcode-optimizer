"""measure.py: sizes of separate bodies in the G-code, without supports and brim."""
import contextlib, io, os, tempfile, unittest, zipfile

import helpers  # noqa: F401
import measure
from make_print import Failed


def wall(x0, y0, x1, y1):
    """One line around a rectangle, 0.4 mm wide: the outside is 0.2 mm further out."""
    return [f'G1 X{x0} Y{y0} F9000'] + [f'G1 X{x} Y{y} E1' for x, y in ((x1, y0), (x1, y1), (x0, y1), (x0, y0))]


def layers(*shapes, count=10, height=0.2):
    out = ['M83']
    for n in range(1, count + 1):
        out += [f'; Z_HEIGHT: {n * height:g}', f'; LAYER_HEIGHT: {height:g}']
        for feature, moves in shapes:
            out += [f'; FEATURE: {feature}', '; LINE_WIDTH: 0.4', *moves]
    return out


TWO_PINS = layers(('Outer wall', wall(10.2, 10.2, 14.8, 19.8)), ('Outer wall', wall(30.2, 10.2, 37.8, 19.8)),
                  ('Brim', wall(0, 0, 60, 60)), ('Support', wall(20, 10, 25, 20)))


class Measure(unittest.TestCase):
    def near(self, got, want, places=2):
        self.assertEqual(len(got), len(want))
        for g, w in zip(got, want):
            self.assertAlmostEqual(g, w, places)

    def test_two_bodies_without_support_and_brim(self):
        whole, found = measure.measure(TWO_PINS)
        self.near(measure.size(whole), (28, 10, 2))
        self.assertEqual(len(found), 2)
        self.near(measure.rows(found)[0][:3], (5, 10, 2))
        self.near(measure.rows(found)[1], (8, 10, 2, 21.5))

    def test_a_large_gap_joins_them(self):
        self.assertEqual(len(measure.measure(TWO_PINS, gap=14.9)[1]), 2)
        self.assertEqual(len(measure.measure(TWO_PINS, gap=15.1)[1]), 1)

    def test_box_from_both_sides(self):
        _, found = measure.measure(TWO_PINS, measure.parse_box('-8.5,-3,1,,,'))
        self.near(found[0], (30, 17, 1, 38, 20, 2))
        with self.assertRaises(Failed):
            measure.measure(TWO_PINS, measure.parse_box(',,5,,,'))

    def test_an_arc_counts_with_its_bulge(self):
        for way, ends in ('G3', 'X20 Y10'), ('G2', 'X20 Y10'):
            whole, _ = measure.measure(layers(('Outer wall', ['G1 X10 Y10', f'{way} {ends} I5 J0 E1'])))
            self.near(measure.size(whole)[:2], (10.4, 5.4))
            self.near((whole[1],), (4.8 if way == 'G3' else 9.8,))
        circle, _ = measure.measure(layers(('Outer wall', ['G1 X10 Y10', 'G3 X10 Y10 I5 J0 E1'])))
        self.near(measure.size(circle)[:2], (10.4, 10.4), 1)

    def test_absolute_extrusion(self):
        lines = ['M82', 'G92 E0', '; FEATURE: Outer wall', '; LINE_WIDTH: 0.4', '; Z_HEIGHT: 0.2', '; LAYER_HEIGHT: 0.2',
                 'G1 X10 Y10 E0', 'G1 X20 Y10 E1', 'G1 X90 Y10 E0.5', 'G92 E0', 'G1 X20 Y20', 'G1 X20 Y15 E1']
        self.near(measure.size(measure.measure(lines)[0]), (10.4, 10.4, 0.2))

    def test_wrong_input(self):
        for box in '1,2,3', 'a,,,,,':
            with self.assertRaises(Failed):
                measure.parse_box(box)
        with self.assertRaises(Failed):
            measure.measure(['G1 X1 Y1 E1'])

    def test_command_compares_with_the_first(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, 'a.gcode.3mf'), os.path.join(d, 'b.gcode')
            with zipfile.ZipFile(a, 'w') as z:
                z.writestr('Metadata/plate_1.gcode', '\n'.join(TWO_PINS))
            with open(b, 'w', encoding='utf-8') as f:
                f.write('\n'.join(layers(('Outer wall', wall(10.2, 10.2, 14.9, 19.8)),
                                         ('Outer wall', wall(30.2, 10.2, 37.8, 19.8)), count=7, height=0.3)))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(measure.main([a, b]), 0)
            self.assertIn('body 1: width 5.10 (+0.10), depth 10.00 (+0.00), height 2.10 (+0.10)', out.getvalue())
            with self.assertRaises(Failed):
                measure.main([a, '--plate', '2'])


if __name__ == '__main__':
    unittest.main()
