"""The page that shows the simulation (simulate.py --page): its data agree with the G-code and the report. No slicer is necessary."""
import array, base64, gzip, json, os, re, subprocess, sys, tempfile, threading, unittest
from concurrent.futures import ThreadPoolExecutor

import faults
import helpers
import page_checks
from browser import CHROME, Browser
from page_faults import FAULTS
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


def show(config=ABS):
    """A print that needs all colours of the page: a bar of ABS that lifts, with a wall that becomes slow, and a small tower in a second colour that stays soft
    and has a thin wall at the top."""
    p, length, w = faults.Print({**config, 'filament_colour': '#789D4A;#C12E1F'}), 48, faults.WIDTH
    for i in range(1, 17):
        z = round(i * faults.HEIGHT, 3)
        p.layer(z)
        if i > 8:
            p.use(0)
        p.top = z
        p.add('; OBJECT_ID: 1', f'G1 Z{z + 0.4:.3f} F1200', 'G1 X60 Y100 F30000', f'G1 Z{z:.3f} F1200', f'G1 E{p.back:g} F1800', '; FEATURE: Outer wall', f'; LINE_WIDTH: {w}',
              *(f'G1 X{60 + length * (k + 1) / 8:.3f} Y100 E{length / 8 * faults.BEAD:.5f} F{9000 if k < 6 else 600}' for k in range(8)), '; FEATURE: Solid infill', 'G1 F12000')
        for n in range(1, 20):
            x, y = 60 + length * (n % 2 == 0), 100 + n * w
            p.add(f'G1 X{120 + length - x:.3f} Y{y:.3f} E{w * faults.BEAD:.5f}', f'G1 X{x:.3f} Y{y:.3f} E{length * faults.BEAD:.5f}')
        p.add('G1 E-.8 F1800')
        p.back = 0.8
        if i > 8:
            p.use(1)
            p.square(2, 60, 130, 4, z)
        else:
            p.square(2, 60, 130, 4, z)
    for i in range(17, 40):
        z = round(i * faults.HEIGHT, 3)
        p.layer(z)
        p.back = 0.6                            # the extruder pulled 0.8 mm: the wall starts thin
        p.square(2, 60, 130, 4, z)
    return p.text()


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


def example():
    """The page of show(), in a folder, and what it must show."""
    folder = tempfile.TemporaryDirectory()
    html, data, columns, _ = page(show())
    with open(os.path.join(folder.name, 'page.html'), 'w', encoding='utf-8') as f:
        f.write(html)
    return folder, html, data, columns


def try_fault(b, folder, html, data, columns, fault):
    """Put one fault in the page. Returns an error if the checks do not find it, or find something else."""
    what, old, new, words = fault
    path = os.path.join(folder.name, f'fault-{threading.get_ident()}.html')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(html.replace(old, new))
    bad = page_checks.problems(b, path, data, columns, first_only=True)
    return None if bad and re.search(words, bad[0]) else f'{what}: the checks say {bad}'


def try_faults(faults_, browsers=4):
    """Several browsers at the same time, because each fault needs about 10 s."""
    made, rest, lock = example(), iter(faults_), threading.Lock()

    def work(_):
        out = []
        with Browser(wait=30) as b:
            while True:
                with lock:
                    fault = next(rest, None)
                if fault is None:
                    return out
                out.append(try_fault(b, *made, fault))
    try:
        with ThreadPoolExecutor(browsers) as ex:
            results = [r for part in ex.map(work, range(browsers)) for r in part]
    finally:
        made[0].cleanup()
    assert len(results) == len(faults_), 'not all faults were tried'
    return [r for r in results if r]


def need_browser():
    if not CHROME:
        if os.environ.get('GITHUB_ACTIONS'):
            raise RuntimeError('GitHub must have Chrome: without it nothing tests the page')
        raise unittest.SkipTest('Chrome is not installed here. GitHub runs this test')


@unittest.skipUnless(os.path.exists(GBENCH), 'the Rust tools are not built: ./dev setup')
class InBrowser(unittest.TestCase):
    def test_a_person_can_use_the_page(self):
        need_browser()
        folder, _, data, columns = example()
        with folder, Browser(wait=120) as b:
            self.assertEqual(page_checks.problems(b, os.path.join(folder.name, 'page.html'), data, columns), [])

    def test_each_fault_changes_the_page(self):
        """The text of each fault must be in the page. Else FindsFaults tests nothing."""
        with open(os.path.join(os.path.dirname(SIMULATE), 'simulation_page.html'), encoding='utf-8') as f:
            html = f.read()
        for what, old, new, _ in FAULTS:
            with self.subTest(what):
                self.assertEqual(html.count(old), 1, 'change tests/page_faults.py with the page')
                self.assertNotEqual(old, new)


@helpers.ci_only
class FindsFaults(unittest.TestCase):
    """Does the test of the page find faults? Each copy of the page has one."""
    def test_the_checks_find_each_fault(self):
        need_browser()
        self.assertEqual(try_faults(FAULTS), [])


if __name__ == '__main__':
    if '--faults' in sys.argv:          # here, for one or a few faults: python3 tests/test_page.py --faults 'mirror|legend'
        words = sys.argv[sys.argv.index('--faults') + 1]
        bad = try_faults([f for f in FAULTS if re.search(words, f[0])], 1)
        sys.exit('\n'.join(bad) or print('all found'))
    unittest.main()
