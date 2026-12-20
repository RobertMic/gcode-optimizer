"""The page that shows the simulation (simulate.py --page): its data agree with the G-code and the report. No slicer is necessary."""
import array, base64, gzip, json, os, re, subprocess, sys, tempfile, unittest

import faults
from test_faults import GBENCH
from test_heat import ABS, SIMULATE
from test_shape import bar

TYPES = {'f32': 'f', 'u32': 'I', 'u16': 'H', 'i16': 'h', 'u8': 'B'}
NAME = 'a</script><b>'


def page(text, *args):
    """Run simulate.py. Returns the HTML, its data, its columns and the report."""
    with tempfile.TemporaryDirectory() as d:
        g, js, out = (os.path.join(d, n) for n in ('a.gcode', 'r.json', 'page.html'))
        with open(g, 'w') as f:
            f.write(text)
        subprocess.run([sys.executable, SIMULATE, g, '--here', '--voxel', '0.4', '--json', js, '--page', out, *args], check=True, capture_output=True)
        with open(out, encoding='utf-8') as f, open(js) as r:
            html, rep = f.read(), json.load(r)
    part = lambda name: re.search(rf'id="{name}"[^>]*>(.*?)</script>', html, re.S).group(1)
    data, raw, columns, at = json.loads(part('head')), gzip.decompress(base64.b64decode(part('beads'))), {}, 0
    for c in data['view']['columns']:
        a = array.array(TYPES[c['type']])
        size = data['view']['beads'] * c['size'] * a.itemsize
        a.frombytes(raw[at:at + size]); at += size
        columns[c['name']] = a
    assert at == len(raw), 'the columns do not fill the data'
    return html, data, columns, rep


@unittest.skipUnless(os.path.exists(GBENCH), 'the Rust tools are not built: ./dev setup')
class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = bar(ABS)
        cls.html, cls.data, cls.columns, cls.report = page(cls.text)

    def test_it_needs_nothing_from_the_internet(self):
        self.assertIn("default-src 'none'", self.html)
        self.assertNotRegex(self.html, r'https?://')
        self.assertNotIn('__HEAD__', self.html)
        self.assertNotIn('__BEADS__', self.html)

    def test_each_bead_is_the_line_of_the_gcode(self):
        view, lines = self.data['view'], self.text.split('\n')
        self.assertEqual(view['beads'], sum(bool(re.match(r'G1 X.* E(?!-)', l)) for l in lines[lines.index('; OBJECT_ID: 1'):]))
        for i in (0, view['beads'] // 2, view['beads'] - 1):
            x, y = re.match(r'G1 X(\S+) Y(\S+) E', lines[self.columns['line'][i] - 1]).groups()
            end = [self.columns['place'][6 * i + 3 + k] * 0.01 + view['corner'][k] for k in (0, 1)]
            self.assertAlmostEqual(end[0], float(x), delta=0.011)
            self.assertAlmostEqual(end[1], float(y), delta=0.011)
        self.assertEqual(list(self.columns['time']), sorted(self.columns['time']))

    def test_it_has_each_risk_of_the_report(self):
        want = [r for k in ('heat', 'shape', 'pressure') for r in self.report[k]['risks']]
        self.assertTrue(want)
        self.assertEqual(self.data['parts']['accurate'], want)
        self.assertEqual(self.data['parts']['checks'], self.report['checks']['checks'])

    def test_the_part_lifts_inside_its_own_edge(self):
        """The blocks of the calculation must end where the plastic ends. Else the lift is too large."""
        w = faults.WIDTH / 2 + 0.01
        for r in self.report['shape']['risks']:
            self.assertTrue(50 - w <= r['position'][0] <= 200 + w and 100 - w <= r['position'][1] <= 110 + w, r)
        unknown = self.data['view']['unknown']
        most = max(v for v in self.columns['lift'] if v != unknown) * 0.001
        lift = self.report['shape']['warp']['lift_mm']
        self.assertTrue(0.5 * lift < most < 1.2 * lift, (most, lift))

    def test_a_name_cannot_end_the_script(self):
        import simulate
        with tempfile.TemporaryDirectory() as d:
            view, out = os.path.join(d, 'v'), os.path.join(d, 'p.html')
            with open(view, 'wb') as f:
                f.write(b'{}\n')
            simulate.write_page(out, NAME, {'checks': {'checks': []}, 'risks': []}, view)
            with open(out, encoding='utf-8') as f:
                self.assertNotIn(NAME, f.read())

    def test_it_needs_the_accurate_mode(self):
        with tempfile.TemporaryDirectory() as d:
            g = os.path.join(d, 'a.gcode')
            with open(g, 'w') as f:
                f.write(faults.base())
            r = subprocess.run([GBENCH, g, '--view', os.path.join(d, 'v')], capture_output=True, text=True)
            self.assertEqual((r.returncode, '--view needs --accurate' in r.stderr), (2, True), r.stderr)


if __name__ == '__main__':
    unittest.main()
