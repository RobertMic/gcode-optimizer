"""`gopt` makes fewer filament changes, and the nozzle keeps away from plastic that is already higher. No slicer is necessary."""
import os, subprocess, tempfile, unittest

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


if __name__ == '__main__':
    unittest.main()
