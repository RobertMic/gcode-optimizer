"""`gopt` makes fewer filament changes, and the nozzle keeps away from plastic that is already higher. No slicer is necessary."""
import os, re, subprocess, tempfile, unittest

import faults
import helpers
from test_faults import GBENCH, examine, kinds, results

GOPT = os.path.join(os.path.dirname(GBENCH), 'gopt')


def reorder(text, *args):
    """The new order, or None if `gopt` finds no order with fewer filament changes."""
    with tempfile.TemporaryDirectory() as d:
        a, b = os.path.join(d, 'a.gcode'), os.path.join(d, 'b.gcode')
        open(a, 'w').write(text)
        r = subprocess.run([GOPT, a, b, '--tip', '0.5', *args], capture_output=True, text=True)
        if r.returncode == 3:
            return None
        if r.returncode:
            raise AssertionError(r.stderr[-500:])
        return open(b).read()


def changes(text):
    return text.count('; filament end gcode')


@unittest.skipUnless(os.path.exists(GOPT), 'the Rust tools are not built: ./dev setup')
class Clearance(unittest.TestCase):
    def test_near_parts_with_different_filaments(self):
        for gap in (0.45, 0.7, 0.85, 0.9, 0.95, 1.0, 1.1, 1.2, 1.3, 1.6, 2.0, 2.5):
            with self.subTest(gap):
                was = faults.neighbours(gap)
                now = reorder(was)
                if now is None:
                    self.assertLess(gap, 1.2, 'there is space for the nozzle')
                    continue
                self.assertLess(changes(now), changes(was))
                code, rep = examine(now, was, '--tip', '0.5')
                self.assertEqual((code, results(rep)), (0, set()), kinds(rep, 'C1'))

    def test_lifts_that_are_not_necessary(self):
        """The nozzle goes out of a square, then across it: only the first part needs no lift."""
        was = self.hops(' Z{up}')
        now = reorder(was, '--keep-order', '--smart-hop')
        self.assertEqual(changes(now), changes(was))
        self.assertEqual(now.count('no hop needed'), 10)
        code, rep = examine(now, was, '--tip', '0.5')
        self.assertEqual((code, results(rep)), (0, set()), kinds(rep, 'C9'))
        # where the nozzle goes across the square, and where it prints, it has the same height as before
        self.assertEqual(self.heights(now), self.heights(was))

    def test_a_lift_that_a_later_part_needs(self):
        """Bambu Studio writes one lift for the full travel. To take it out of the first part costs time: a separate lift follows."""
        self.assertTrue(reorder(self.hops(''), '--keep-order', '--smart-hop') is None, 'gopt took a lift out')

    def test_keep_order_alone_changes_nothing(self):
        self.assertIsNone(reorder(faults.base(), '--keep-order'))

    @staticmethod
    def hops(second):
        p = faults.Print()
        for i in range(1, 11):
            z = i * faults.HEIGHT; up = f'{z + 0.4:.3f}'
            p.layer(z)
            p.square(1, 100, 100, 12, z)
            # to the left of the square, across it, then one bead to its right
            p.add('G1 X99 Y106 F30000', f'G1 X98 Y107 Z{up} F30000', f'G1 X120 Y107{second.format(up=up)} F30000', f'G1 Z{z:.3f}', 'G1 E.8 F1800',
                  '; FEATURE: Outer wall', 'G1 F6000', f'G1 X120 Y112 E{5 * faults.BEAD:.5f}', 'G1 E-.8 F1800')
        return p.text()

    @staticmethod
    def heights(text):
        z, out = 0, []
        for l in text.split('; MACHINE_START_GCODE_END')[1].split('; MACHINE_END_GCODE_START')[0].splitlines():
            m = re.match(r'G1 .*?Z([0-9.]+)', l)
            z = float(m[1]) if m else z
            if l.startswith('G1 X120 '):
                out.append(round(z, 3))
        return out


if __name__ == '__main__':
    unittest.main()
