"""Every model in tests/samples goes through the whole tool: real slicing, reordering and checking.
Drop a .3mf or .stl in that folder and it is tested too. Nothing here contacts the printer.

SAMPLE=name   only samples whose name contains this
LEVEL=name    only this slider position. On GitHub each one is a job: it leaves its scores in RESULTS_DIR, and the class
              Compared checks them against each other afterwards
"""
import concurrent.futures, contextlib, glob, hashlib, io, json, os, re, shlex, shutil, subprocess, sys, tempfile, unittest, zipfile
import helpers
from helpers import loaded, shop, slot
import autoprint as ap
import config
import filaments
import lock
import measure
import models
import printer
import printers
import represet
import shapes
import faults
from make_print import failed, gbench, slice_project, violations
from sweep import make_3mf


def samples(name):
    """The sample with this file name, so that the job of cup.stl does not slice teacup.stl too. Else each one whose name contains it."""
    found = sorted(p for e in ('3mf', 'stl') for p in glob.glob(os.path.join(helpers.ROOT, 'tests', 'samples', '*.' + e)))
    return [p for p in found if os.path.basename(p) == name] or [p for p in found if name in os.path.basename(p)]


SAMPLES = samples(os.environ.get('SAMPLE', ''))
RACK = loaded(slot('A1', colour='#C12E1F'), slot('A2', colour='#000000'), slot('A3', 'ABS', '#789D4A', 'Bambu ABS', 'GFB00'), slot('A4', colour='#FFFFFF', name='PolyLite PLA', fid='GFL00'))
LEVELS = {'quality': ['--want', 'quality'], 'speed': ['--speed', '100', '--quality', '0', '--strength', '0'], 'strength': ['--want', 'strength']}
SCORES = ('estimated_seconds', 'quality_score', 'strength_score')


def compare_levels(test, got):
    """The sliders do what they say: got = {level: report}."""
    test.assertEqual(set(got), set(LEVELS))
    test.assertLessEqual(got['speed']['estimated_seconds'], got['quality']['estimated_seconds'])
    test.assertGreaterEqual(got['quality']['quality_score'], got['speed']['quality_score'])
    test.assertGreaterEqual(got['strength']['strength_score'], got['speed']['strength_score'])


def run(model, *args, rack=RACK, out=None, tries=9, conf=None, **cfg):
    c = conf or helpers.cfg(**cfg)
    a = ap.arguments([*(model if isinstance(model, list) else [model]), '--out', out, '--tries', str(tries), *args], c)
    with contextlib.redirect_stdout(io.StringIO()):
        return ap.run(a, c, rack)


@helpers.ci_only
@unittest.skipUnless(helpers.BAMBU, 'needs Bambu Studio')
class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix='samples_'); cls.old = ap.CACHE
        ap.CACHE = os.path.join(cls.dir, 'cache')       # never trust results from an earlier version

    @classmethod
    def tearDownClass(cls):
        ap.CACHE = cls.old; shutil.rmtree(cls.dir)

    def out(self, n):
        return os.path.join(self.dir, n)

    def check_package(self, r, rack=RACK, png=None):
        """What must be true of anything handed to the user."""
        z = zipfile.ZipFile(r['print_file'])
        g = z.read('Metadata/plate_1.gcode')
        self.assertNotIn(b'<triangle', z.read('3D/3dmodel.model'), 'with a model inside, Bambu Studio would slice again')
        self.assertEqual(hashlib.md5(g).hexdigest().upper(), z.read('Metadata/plate_1.gcode.md5').decode())
        shown = int(re.search(r'key="prediction" value="(\d+)"', z.read('Metadata/slice_info.config').decode()).group(1))
        if r['reordered']:
            self.assertEqual(shown, r['with_heating_seconds'])
        else:       # Bambu's own estimate is left alone; ours should be close (its heating differs by up to a minute)
            self.assertAlmostEqual(shown, r['with_heating_seconds'], delta=60 + 0.02 * shown, msg=f"not reordered: {r['reorder_note']}")
        p = self.out('check.gcode'); open(p, 'wb').write(g)
        extra = []
        if png:
            os.makedirs(os.path.dirname(png), exist_ok=True)
            extra = ['--png', png]
        j = gbench(p, self.out('check.json'), '--ref', p, '--raster', '--tip', str(ap.tip_for(r['hotend'])), *extra)[0]
        rep = j['report']
        self.assertEqual(failed(j), {}, 'no hard check fails')
        self.assertEqual(violations(rep), {})
        self.assertEqual(rep['raster']['collision_moves'], 0)
        self.assertAlmostEqual(rep['total_s'], r['estimated_seconds'], delta=2)
        # factory printer code and limits, no scripts, only filaments that are loaded, one kind of them
        c = ap.read_cfg(r['project_file'])
        fac = represet.load('machine', filaments.machine(r['hotend']))
        for k, v in fac.items():
            if k in c and (k.endswith('_gcode') or k.startswith('machine_max_')):
                self.assertEqual(c[k], represet.fit(v, c[k]), k)
        self.assertFalse(c.get('post_process'))
        self.assertEqual(c['enable_prime_tower'], '0')
        self.assertLessEqual({f['slot'] for f in r['filaments']}, {s['slot'] for s in rack['slots']})
        kinds = {filaments.kind(s['type']) for s in rack['slots'] if s['slot'] in {f['slot'] for f in r['filaments']}}
        self.assertEqual(len(kinds), 1)
        lo, hi = float(fac['min_layer_height'][0]), float(fac['max_layer_height'][0])
        self.assertTrue(lo <= float(r['layer_height']) <= hi)
        self.assertTrue(os.path.exists(os.path.join(os.path.dirname(r['print_file']), 'report.md')))
        json.dumps(r)
        return c

    def two_colours(self):
        """A 30 mm tile with a raised bar in another colour, as a Bambu Studio project."""
        p = self.out('tile.3mf')
        if not os.path.exists(p):
            ap.fresh_project([('base', '#FFFFFF', *helpers.box(0, 0, 0, 30, 30, 2)), ('bar', '#000000', *helpers.box(5, 12, 2, 25, 18, 2.6))], 0.4, p, 'tile', [])
        return p

    def fine_lines(self):
        """A white tile with thin black lines, which only a small hot end draws well."""
        p = self.out('lines.3mf')
        if not os.path.exists(p):
            v, t = [], []
            for i in range(30):
                a, b = helpers.box(3 + i * 1.1, 3, 1.6, 3.3 + i * 1.1, 37, 2)
                t += [tuple(k + len(v) for k in x) for x in b]; v += a
            ap.fresh_project([('base', '#FFFFFF', *helpers.box(0, 0, 0, 40, 40, 1.6)), ('lines', '#000000', v, t)], 0.4, p, 'lines', [])
        return p

    def edit(self, name, over=None, files=None):
        src, dst = self.two_colours(), self.out(name + '.3mf')
        with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, 'w') as zo:
            for n in zi.namelist():
                d = zi.read(n)
                if n == 'Metadata/project_settings.config' and over:
                    d = json.dumps(dict(json.loads(d), **over)).encode()
                if files and n in files:
                    d = files[n](d.decode()).encode()
                zo.writestr(n, d)
        return dst

    def test_samples(self):
        self.assertTrue(SAMPLES, 'tests/samples is empty')
        look_dir, results = os.environ.get('LOOK_ARTIFACT_DIR'), os.environ.get('RESULTS_DIR')
        levels = {k: v for k, v in LEVELS.items() if os.environ.get('LEVEL', k) == k}
        self.assertTrue(levels, 'no such LEVEL')
        for path in SAMPLES:
            n = os.path.splitext(os.path.basename(path))[0]; got = {}
            for level, args in levels.items():
                with self.subTest(sample=n, level=level):
                    r = got[level] = run(path, *args, out=self.out(f'{n}_{level}'))
                    png = os.path.join(look_dir, f'{n}_{level}', 'whole.png') if look_dir else None
                    c = self.check_package(r, png=png)
                    self.assertEqual(c['curr_bed_type'], 'High Temp Plate')
                    if look_dir and level == 'quality':
                        # look.py cannot draw a plain model, but the project made from it
                        left = path if ap.open_project(path) else r['project_file']
                        p = subprocess.run([sys.executable, os.path.join(helpers.ROOT, 'scripts', 'look.py'), left, r['print_file'], '--out', os.path.join(look_dir, f'{n}_compare')], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                        self.assertEqual(p.returncode, 0, p.stdout)
                    if results:     # last, so that only a level that passed leaves a result
                        os.makedirs(results, exist_ok=True)
                        with open(os.path.join(results, f'{n}_{level}.json'), 'w') as f:
                            json.dump({k: r[k] for k in SCORES}, f)
                    print(f"  {n:24.24s} {level:9s} {r['estimated']:>7s}  (stock {r['stock']:>7s})  {r['hotend']:g} mm, {r['layer_height']} layers, quality {r['quality_score']}, strength {r['strength_score']}", file=sys.stderr)
            if len(got) == 3:
                with self.subTest(sample=n, level='compared'):
                    compare_levels(self, got)


@unittest.skipUnless(os.environ.get('RESULTS_DIR'), 'needs the results of the sample jobs')
class Compared(unittest.TestCase):
    """The comparison of the levels, when each one ran on its own machine. Nothing is sliced here."""
    def test_levels(self):
        self.assertTrue(SAMPLES, 'tests/samples is empty')
        for path in SAMPLES:
            n = os.path.splitext(os.path.basename(path))[0]; got = {}
            with self.subTest(sample=n):
                for level in LEVELS:        # a missing file is an error
                    with open(os.path.join(os.environ['RESULTS_DIR'], f'{n}_{level}.json')) as f:
                        got[level] = json.load(f)
                compare_levels(self, got)


@helpers.ci_only
@unittest.skipUnless(helpers.BAMBU, 'needs Bambu Studio')
class Odd(Pipeline):
    """Unusual input. Small models, so these are quick."""
    test_samples = None

    def slice(self, name, project, over=None):
        """A file directly from Bambu Studio, and gbench's result with the file as its own reference."""
        d = self.out(name); os.makedirs(d)
        p = os.path.join(d, 'in.3mf'); make_3mf(project, p, {'enable_prime_tower': '0', **(over or {})})
        g = slice_project(p, d)
        return g, gbench(g, os.path.join(d, 'g.json'), '--ref', g, '--ref-cache', g + '.grid')[0]

    def test_faults_in_a_real_slice(self):
        g, j = self.slice('s_faults', self.two_colours())
        self.assertEqual(failed(j), {})
        good = open(g, errors='replace').read(); bad = self.out('bad.gcode')
        for name, (check, kind, fault) in faults.FAULTS.items():
            with self.subTest(name):
                open(bad, 'w').write(faults.broken(good, fault))
                j = gbench(bad, self.out('bad.json'), '--ref', g, '--ref-cache', g + '.grid')[0]
                self.assertIn(check, {c.split()[0] for c in failed(j)})

    def test_no_false_alarm(self):
        """D2: files directly from Bambu Studio do not fail. A tall part, and two objects one after the other."""
        tall, two = self.out('tall.3mf'), self.out('two.3mf')
        ap.fresh_project([('tower', '#FFFFFF', *helpers.box(0, 0, 0, 12, 12, 120))], 0.4, tall, 'tower', [])
        ap.fresh_project([('block', '#FFFFFF', *helpers.box(0, 0, 0, 20, 20, 8))], 0.4, self.out('one.3mf'), 'block', [])
        # a second object, not a second copy of the first one; the setting of the plate is stronger than the global one
        def again(m):
            thing = re.search(r'  <object id="2".*?</object>\n', m, re.S).group(0)
            item = re.search(r' *<item [^>]*/>\n', m).group(0)
            t = re.search(r'transform="([^"]+)"', item).group(1).split(); t[9] = str(float(t[9]) + 90)
            copy = re.sub(r'transform="[^"]+"', 'transform="' + ' '.join(t) + '"', item).replace('objectid="2"', 'objectid="3"')
            return m.replace(thing, thing + thing.replace('id="2"', 'id="3"', 1)).replace(item, item + copy)
        def listed(m):
            thing = re.search(r'  <object id="2".*?</object>\n', m, re.S).group(0)
            one = re.search(r' *<model_instance>.*?</model_instance>\n', m, re.S).group(0)
            two = one.replace('"object_id" value="2"', '"object_id" value="3"').replace('value="102"', 'value="103"')
            return (m.replace(thing, thing + thing.replace('id="2"', 'id="3"', 1))
                    .replace(one, '    <metadata key="print_sequence" value="by object"/>\n' + one + two))
        with zipfile.ZipFile(self.out('one.3mf')) as zi, zipfile.ZipFile(two, 'w') as zo:
            for n in zi.namelist():
                d = zi.read(n)
                edit = {'3D/3dmodel.model': again, 'Metadata/model_settings.config': listed}.get(n)
                zo.writestr(n, edit(d.decode()).encode() if edit else d)
        self.assertEqual(failed(self.slice('s_tall', tall)[1]), {})
        g, j = self.slice('s_two', two, {'print_sequence': 'by object'})
        self.assertEqual(failed(j), {})
        text = open(g, errors='replace').read()
        # the height where each object starts and stops, in the sequence of the file
        z, runs = None, []
        for what, v in re.findall(r'^; (Z_HEIGHT|OBJECT_ID): *(\S+)', text, re.M):
            if what == 'Z_HEIGHT':
                z = float(v)
            elif not runs or runs[-1][0] != v:
                runs.append([v, z, z])
            else:
                runs[-1][2] = z
        tall = [r for r in runs if r[1] is not None and r[2] - r[1] > 7]
        self.assertEqual(len(tall), 2, f'each object is complete before the next one starts: {len(runs)} runs, {runs[:6]}')

    def test_each_copy_and_its_brim_have_their_own_colour(self):
        p = helpers.write_stl(self.out('copy.stl'), *helpers.box(0, 0, 0, 20, 20, 3))
        r = run(p, '--copies', 'red,black,red', '--want', 'strength', '--decline', 'all', out=self.out('o_copies'), tries=3)
        self.check_package(r)
        self.assertEqual((r['copies'], r['brim_type'], [f['slot'] for f in r['filaments']]), (3, 'outer_only', ['A1', 'A2']))
        g = zipfile.ZipFile(r['print_file']).read('Metadata/plate_1.gcode').decode(errors='replace')
        centres, tool, what, seen = ap.places((20, 20), 3), None, None, {}
        for line in g.splitlines():
            if t := re.match(r' *T(\d+)\b', line):
                tool = int(t.group(1)) if int(t.group(1)) < 16 else tool
            elif line.startswith('; FEATURE: '):
                what = line[11:].strip()
            elif what in ('Brim', 'Outer wall') and (m := re.match(r'G[123] X([\d.]+) Y([\d.]+).* E\.?\d', line)):
                x, y = float(m.group(1)), float(m.group(2))
                k = min(range(3), key=lambda i: (centres[i][0] - x) ** 2 + (centres[i][1] - y) ** 2)
                seen.setdefault((what, k), set()).add(tool)
        self.assertEqual(seen, {(w, k): {t} for w in ('Brim', 'Outer wall') for k, t in enumerate((0, 1, 0))})

    def test_strength_on_two_overhanging_ends(self):
        p = helpers.write_3mf(self.out('ends.3mf'), [
            ('grip', None, *helpers.box(0, 0, 0, 40, 10, 10)),
            ('left', None, *helpers.box(-9, 3, 3, 0, 7, 7)),
            ('right', None, *helpers.box(40, 3, 3, 49, 7, 7))])
        rack = dict(RACK, hotend=0.6)
        r = run(p, '--material', 'ABS', '--want', 'strength', '--decline', 'all',
                rack=rack, out=self.out('o_ends'), tries=3)
        c = self.check_package(r, rack)
        self.assertEqual((r['body'], r['walls'], r['infill']), ('solid', '6', '100%'))
        self.assertEqual((c['sparse_infill_pattern'], c['brim_type'], c['brim_width']), ('alignedrectilinear', 'outer_only', '5'))
        self.assertEqual(r['filaments'][0]['slot'], 'A3')
        self.assertTrue(r['support']['plate_only'])
        self.assertGreater(r['support']['volume_mm3'], 0)
        areas = r['support']['regions']
        self.assertEqual([a['bounds_mm'][0] for a in areas], [99, 148])
        self.assertTrue(all(a['support_z_mm'] and 2 <= a['support_z_mm'] < 3 for a in areas))
        self.assertGreater(r['detail_kept'], 0.5, 'brim and support must not dominate the model score')
        self.assertTrue(r['detail_regions'])
        self.assertNotIn('model: None', ' '.join(r['warnings']))

    def test_each_plate_gets_its_own_temperature(self):
        """The slicer must know every plate name used here, and heat the bed to the value written for that plate."""
        self.assertEqual(set(printers.now().plates), set(filaments.BED))
        src = self.out('plates.3mf')
        ap.fresh_project([('box', None, *helpers.box(0, 0, 0, 20, 20, 2))], 0.4, src, 'plates', [])
        first = {p: 51 + i for i, p in enumerate(printers.now().plates)}
        later = {p: 41 + i for i, p in enumerate(printers.now().plates)}
        over = {filaments.BED[p] + '_initial_layer': str(t) for p, t in first.items()}
        over.update({filaments.BED[p]: str(t) for p, t in later.items()})

        def bed(plate):
            d = self.out('plate_' + plate.replace(' ', '_')); os.makedirs(d)
            make_3mf(src, os.path.join(d, 'in.3mf'), dict(over, curr_bed_type=plate))
            g = open(slice_project(os.path.join(d, 'in.3mf'), d)).read()
            return (re.search(r'^; curr_bed_type = (.*)$', g, re.M).group(1),
                    [int(t) for t in re.findall(r'^M1[49]0 S(\d+)', g, re.M)])
        with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as ex:
            got = dict(zip(printers.now().plates, ex.map(bed, printers.now().plates)))
        for plate, (name, temps) in got.items():
            with self.subTest(plate=plate):
                self.assertEqual(name, plate)
                self.assertEqual(temps[0], first[plate])
                self.assertEqual(set(temps) - {0}, {first[plate], later[plate]})

    def test_one_plate_of_a_project_and_an_objects_own_support(self):
        """Three plates, so that plate 2 is beside plate 1 and plate 3 in the next row. The scan must find the overhang
        where the slicer prints it, and the slicer must let the object's own setting win over the project's."""
        one, src = self.out('arm.3mf'), self.out('arms.3mf')
        ap.fresh_project([('post', None, *helpers.box(0, 0, 0, 10, 10, 20)), ('arm', None, *helpers.box(10, 0, 15, 30, 10, 20))], 0.4, one, 'arm', [])

        def model(text):        # objects 3, 4 and 5 are the same shape
            obj = re.search(r' *<object id="3".*?</object>\n', text, re.S).group(0)
            item = re.search(r' *<item .*?/>\n', text).group(0)
            move = lambda n: ' '.join('%g' % (a + b) for a, b in zip((113, 123), models.plate_origin(n, 3, 256, 256)))
            self.assertIn(' 113 123 ', item)
            return text.replace(obj, obj + ''.join(obj.replace('id="3"', f'id="{n}"', 1) for n in (4, 5))).replace(item, ''.join(
                item.replace('objectid="3"', f'objectid="{n + 2}"').replace(' 113 123 ', f' {move(n)} ') for n in (1, 2, 3)))

        def plates(text):
            obj = re.search(r' *<object id="3".*?</object>\n', text, re.S).group(0)
            plate = re.search(r' *<plate>.*?</plate>\n', text, re.S).group(0)
            off = obj.replace('<object id="3">', '<object id="4"><metadata key="enable_support" value="0"/>')
            return text.replace(obj, obj + off + obj.replace('id="3"', 'id="5"', 1)).replace(plate, ''.join(
                plate.replace('"plater_id" value="1"', f'"plater_id" value="{n}"').replace('"object_id" value="3"', f'"object_id" value="{n + 2}"')
                .replace('value="103"', f'value="{102 + n}"') for n in (1, 2, 3)))
        with zipfile.ZipFile(one) as z:
            files = {'3D/3dmodel.model': model(z.read('3D/3dmodel.model').decode()),
                     'Metadata/model_settings.config': plates(z.read('Metadata/model_settings.config').decode())}
        make_3mf(one, src, {'__files': files})

        def support(plate, **over):
            d = self.out(f'arm_{plate}_{len(over)}'); os.makedirs(d)
            make_3mf(src, os.path.join(d, 'in.3mf'), over)
            return '; FEATURE: Support' in open(slice_project(os.path.join(d, 'in.3mf'), d, plate)).read()
        on = dict(enable_support='1', support_type='normal(auto)')
        self.assertTrue(support(3, **on))
        self.assertFalse(support(2, **on), "the object's own setting must win")

        for plate, expected in ((3, True), (2, False)):
            with self.subTest(plate=plate):
                r = run(src, '--plate', str(plate), '--decline', 'all', out=self.out(f'o_arm{plate}'), tries=1)
                area, = r['support']['regions']
                self.assertEqual(area['bounds_mm'], [123, 123, 143, 133])
                self.assertEqual((area['bridge_mm'], area['removal']), (None, 'below'))
                self.assertEqual((r['support']['enabled'], area['support_z_mm'] is not None), (expected, expected))
                self.assertEqual('turns support off' in ' '.join(r['warnings']), not expected)

    def test_a_region_keeps_the_settings_of_an_earlier_print(self):
        """A small test piece for quality, then a faster print of a taller part with the same settings in one region.
        The region starts at 5.1 mm, where no normal layer ends."""
        small = helpers.write_stl(self.out('fit.stl'), *helpers.box(0, 0, 0, 30, 30, 6))
        part = helpers.write_stl(self.out('part.stl'), *helpers.box(0, 0, 0, 30, 30, 14))
        test = run(small, '--want', 'quality', '--decline', 'all', out=self.out('o_fit'), tries=3)
        file = self.out('fit.lock.json')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lock.main(['save', test['print_file'], file, '--z', '2:5']), 0)
        speed = ('--speed', '100', '--quality', '0', '--strength', '0', '--decline', 'all')
        free = run(part, *speed, out=self.out('o_free'), tries=3)
        r = run(part, *speed, '--region', f'5.1:9={file}', out=self.out('o_lock'), tries=3)
        self.check_package(r)
        k, = r['regions']['regions']
        self.assertEqual(k['source'], 'lock')
        self.assertEqual(k['z'][0], 5.1); self.assertGreaterEqual(k['z'][1], 9)
        want = lock.load(file)['measured']
        for role in 'Outer wall', 'Inner wall':
            for what in 'layer_height', 'line_width', 'acceleration':
                self.assertAlmostEqual(k['measured'][role][what], want[role][what], 2, f'{role} {what}')
        g = measure.read(r['print_file'], 1)
        above, same = (lock.seen(x, (10, 14)) for x in (g, measure.read(free['print_file'], 1)))
        self.assertEqual(above['Outer wall']['acceleration'], same['Outer wall']['acceleration'], 'the rest is for speed')
        self.assertNotEqual(above['Outer wall'], want['Outer wall'])
        self.assertIn('## Regions with their own settings', open(os.path.join(os.path.dirname(r['print_file']), 'report.md')).read())
        # the lock also comes back out of this print, and another hot end is refused
        self.assertEqual(lock.save(g)['region'], lock.load(file)['region'])
        with self.assertRaisesRegex(ap.Failed, 'is for the 0.4 mm hot end'):
            run(part, *speed, '--region', f'5.1:9={file}', rack=dict(RACK, hotend=0.6), out=self.out('o_wrong'), tries=1)

    def test_regions_with_their_own_sliders(self):
        """Two regions of a fast print: one for quality, one for strength. The rest stays fast."""
        part = helpers.write_stl(self.out('tall.stl'), *helpers.box(0, 0, 0, 30, 30, 16))
        r = run(part, '--speed', '100', '--quality', '0', '--strength', '0', '--decline', 'all', '--region', '3:6=quality',
                '--region', '9:12=speed=0,strength=100', out=self.out('o_regions'), tries=3)
        self.check_package(r)
        fine, strong = r['regions']['regions']
        self.assertEqual([x['source'] for x in (fine, strong)], ['sliders'] * 2)
        self.assertEqual((fine['z'][0], strong['z'][0]), (3, 9))
        self.assertEqual((strong['sliders'], fine['sliders']['quality']), ({'speed': 0, 'quality': 0, 'strength': 100}, 90))
        g = measure.read(r['print_file'], 1)
        rest = lock.seen(g, (13, 16))['Outer wall']
        self.assertLess(fine['measured']['Outer wall']['layer_height'], rest['layer_height'])
        self.assertLess(fine['measured']['Outer wall']['acceleration'], rest['acceleration'])
        for x in fine, strong:
            self.assertAlmostEqual(x['measured']['Outer wall']['layer_height'], float(x['settings']['layer_height']), 2)
        self.assertGreater(int(strong['settings']['wall_loops']), int(r['walls']))
        self.assertGreater(strong['strength_score'], r['strength_score'])
        # a region that the sliders made can be saved as a lock
        self.assertEqual(lock.save(g, (3, 6))['region']['layer_height'], fine['settings']['layer_height'])

    def test_different_settings_at_the_same_height(self):
        """Two equal posts on a plate. One has the fit of an earlier print, the other is for speed. The plate gets a strong disc.
        The posts are far from the middle and above a range, where Bambu Studio ignores a modifier unless shapes.wide helps."""
        small = helpers.write_stl(self.out('post.stl'), *helpers.box(0, 0, 0, 12, 12, 8))
        test = run(small, '--want', 'quality', '--decline', 'all', out=self.out('o_post'), tries=2)
        file = self.out('post.lock.json')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lock.main(['save', test['print_file'], file, '--region', '2:6']), 0)
        vs, fs = [], []
        for b in (0, 0, 0, 90, 40, 4), (2, 2, 3.9, 14, 14, 16), (76, 26, 3.9, 88, 38, 16):
            v, f = helpers.box(*b)
            fs += [tuple(i + len(vs) for i in x) for x in f]; vs += v
        part = helpers.write_stl(self.out('posts.stl'), vs, fs)
        fit, disc = 'box:1,1,6,15,15,14', 'cylinder:45,20,12,0,4'
        r = run(part, '--speed', '100', '--quality', '0', '--strength', '0', '--decline', 'all', '--region', '4:5=strength=40',
                '--region', f'{fit}={file}', '--region', f'{disc}=speed=0,strength=100', out=self.out('o_posts'), tries=2)
        self.check_package(r)
        _, post, strong = r['regions']['regions']
        want = lock.load(file)['measured']['Outer wall']
        for what in 'layer_height', 'line_width', 'acceleration':
            self.assertAlmostEqual(post['measured']['Outer wall'][what], want[what], 2, what)
        g = measure.read(r['print_file'], 1)
        kept, = [lock.where(m) for m in lock.embedded(g) if m.get('shape') == fit]
        other = shapes.Shape('the other post', [(x + 74, y + 24, z) for x, y, z in kept.verts], kept.faces)
        fast = lock.seen(g, other)['Outer wall']
        self.assertAlmostEqual(fast['layer_height'], want['layer_height'], 2, 'a layer has one height')
        self.assertGreater(fast['acceleration'], want['acceleration'])
        self.assertGreater(int(strong['settings']['wall_loops']), int(r['walls']))

    def test_strength_with_kept_settings(self):
        p = self.edit('kept', dict(wall_loops='3', sparse_infill_density='21%', brim_type='no_brim'))
        r = run(p, '--want', 'strength', '--keep', 'wall_loops,sparse_infill_density,brim_type,layer_height',
                '--decline', 'all', rack=dict(RACK, hotend=0.6), out=self.out('o_kept'), tries=2)
        self.assertEqual(r['layer_height'], ap.read_cfg(p)['layer_height'])
        self.assertEqual((r['walls'], r['infill'], r['brim_type']), ('3', '21%', 'no_brim'))

    def test_real_slicer_parameter_error(self):
        p = self.edit('invalid', dict(sparse_infill_density='100%', sparse_infill_pattern='cubic'))
        with self.assertRaisesRegex(ap.Failed, 'sparse_infill_pattern.*100%.*alignedrectilinear'):
            run(p, '--decline', 'all', out=self.out('o_invalid'), tries=1)

    def test_a_tampered_project_is_made_safe(self):
        p = self.edit('bad', {'post_process': [f'touch {self.out("ran")}'], 'machine_max_acceleration_x': ['99999'] * 2, 'machine_start_gcode': 'G28\nM104 S300\n',
                              'nozzle_temperature': ['300', '300'], 'filament_max_volumetric_speed': ['60', '60']})
        r = run(p, out=self.out('o_bad'), tries=3)
        self.check_package(r)
        self.assertFalse(os.path.exists(self.out('ran')))
        w = ' '.join(r['warnings'])
        self.assertIn('post-processing script', w); self.assertIn('machine_start_gcode', w)

    def test_colours_in_one_slot_need_no_filament_change(self):
        one = loaded(slot('A2', colour='#202020'))
        r = run(self.two_colours(), out=self.out('o_one'), rack=one, tries=3)
        self.check_package(r, one)
        self.assertEqual(r['filament_changes'], 0)
        self.assertIn('will both come out of A2', ' '.join(r['warnings']))

    def test_a_painted_model(self):
        bar = lambda m: re.sub(r'<triangle v1="(\d+)" v2="(\d+)" v3="(\d+)"/>', r'<triangle v1="\1" v2="\2" v3="\3" paint_color="4"/>', m, count=12)
        ex = lambda m: m.replace('key="extruder" value="1"', 'key="extruder" value="2"')
        p = self.edit('painted', files={'3D/3dmodel.model': bar, 'Metadata/model_settings.config': ex})
        r = run(p, out=self.out('o_paint'), tries=3)
        self.check_package(r)
        self.assertEqual(len(r['filaments']), 2)
        one = loaded(slot('A2', colour='#202020'))
        r = run(p, out=self.out('o_paint1'), rack=one, tries=3)
        self.check_package(r, one)
        self.assertEqual(r['filament_changes'], 0)

    def test_coloured_stls(self):
        a, b = (helpers.write_stl(self.out(n + '.stl'), *helpers.box(*c)) for n, c in (('base', (0, 0, 0, 30, 30, 2)), ('bar', (5, 12, 2, 25, 18, 2.6))))
        r = run([a + ':#FFFFFF', b + ':#111111'], out=self.out('o_stl'), tries=3)
        self.check_package(r)
        self.assertEqual({f['slot'] for f in r['filaments']}, {'A4', 'A2'})

    def test_hot_ends(self):
        p = self.two_colours()
        for n in (0.2, 0.6):
            r = run(p, '--use', f'hotend={n}', '--decline', 'all', out=self.out(f'o_{n}'), tries=3)
            self.check_package(r)
            self.assertEqual((r['hotend'], r['question']), (n, None))
            self.assertIn(f'Fit the {n:g} mm hot end', r['before_printing'][0], 'the 0.4 mm one is fitted')
        r = run(p, out=self.out('o_only'), tries=3, hotends=[{'diameter': 0.4}])
        self.assertEqual((r['hotend'], r['question'], r['before_printing']), (0.4, None, []))
        with self.assertRaisesRegex(ap.Failed, '0.8'):
            run(p, '--use', 'hotend=0.8', out=self.out('o_8'))

    def test_a_hot_end_the_filament_cannot_use_is_skipped(self):
        cf = loaded(slot('A1', 'PLA-CF', '#222222', 'Bambu PLA-CF', 'GFA50'))
        s = helpers.write_stl(self.out('block.stl'), *helpers.box(0, 0, 0, 20, 30, 10))
        r = run(s, '--want', 'quality', out=self.out('o_cf'), rack=cf, tries=4)
        self.assertEqual(r['hotend'], 0.4)
        self.assertNotIn(0.2, [x['hotend'] for x in r['other_hotends']] + [(r['question'] or {'with_swaps': {'hotend': None}})['with_swaps']['hotend']])

    def test_kept_settings_are_kept(self):
        p = self.edit('mine', {'wall_loops': '5', 'layer_height': '0.16'})
        r = run(p, '--want', 'speed', '--keep', 'wall_loops,layer_height', out=self.out('o_keep'), tries=4)
        self.assertEqual((r['walls'], r['layer_height']), ('5', '0.16'))

    def test_little_left_on_a_spool(self):
        low = loaded(slot('A1', colour='#FFFFFF', remain=0, weight=1000), slot('A2', colour='#000000', remain=90, weight=1000))
        r = run(self.two_colours(), out=self.out('o_low'), rack=low, tries=3)
        self.assertTrue(any(w.startswith('A1 has about 0 g left') for w in r['warnings']), r['warnings'])
        self.assertFalse(any(w.startswith('A2 has') for w in r['warnings']))

    def test_other_filament_sources(self):
        p = self.two_colours()
        r = run(p, '--filament', 'PolySonic PLA', out=self.out('o_fil'), tries=3, rack=None)
        self.assertTrue(all('PolySonic' in f['preset'] for f in r['filaments']))
        r = run(p, '--filaments', 'project', out=self.out('o_proj'), tries=3, rack=None)
        self.assertEqual(r['filament_source'], 'project')

    def test_nothing_known_about_the_filaments(self):
        nothing = {'slots': [], 'hotend': None, 'plate': None, 'source': None, 'warnings': ['it is off']}
        for args in ([], ['--decline', 'all']):
            with self.assertRaisesRegex(ap.Failed, 'do not know which filaments'):
                run(self.two_colours(), *args, out=self.out('o_none'), rack=nothing)

    def test_clear_errors(self):
        sliced = run(self.two_colours(), out=self.out('o_s'), tries=3)['print_file']
        junk = self.out('junk.3mf'); open(junk, 'w').write('no')
        big = helpers.write_stl(self.out('big.stl'), *helpers.box(0, 0, 0, 300, 20, 5))
        other = self.out('x.obj'); open(other, 'w').write('v 0 0 0')
        two = self.edit('two', {'nozzle_diameter': ['0.4', '0.4']})
        for f, msg in ((sliced, 'no model'), (junk, 'not a valid 3MF'), (big, '250 mm'), (other, 'only .3mf and .stl'), (self.out('nope.stl'), 'no such file'), (two, 'two nozzles')):
            with self.assertRaisesRegex(ap.Failed, msg):
                run(f, out=self.out('o_err'))
        with self.assertRaisesRegex(ap.Failed, 'no plate 4'):
            run(self.two_colours(), '--plate', '4', out=self.out('o_err'))
        for bad in (['--speed', '150'], ['--want', 'cheap'], ['--speed', '0', '--quality', '0', '--strength', '0']):
            with self.assertRaises(ap.Failed):
                run(self.two_colours(), *bad, out=self.out('o_err'))

    def test_the_same_question_again_is_answered_from_memory(self):
        a = run(self.two_colours(), out=self.out('o_m1'), tries=6); b = run(self.two_colours(), out=self.out('o_m2'), tries=6)
        self.assertEqual((a['estimated_seconds'], a['hotend'], a['layer_height']), (b['estimated_seconds'], b['hotend'], b['layer_height']))
        self.assertLess(b['seconds_taken'], a['seconds_taken'] + 1)


@helpers.ci_only
@unittest.skipUnless(helpers.BAMBU, 'needs Bambu Studio')
class Swapping(Pipeline):
    """The question whether to swap parts, and every answer to it."""
    test_samples = None

    def ask(self, name, *args, tries=4, model=None, **load):
        c = shop(load=load); out = self.out(name)
        return c, run(model or self.two_colours(), *args, out=out, tries=tries, conf=c, rack=printer.loaded(c))

    def answer(self, c, command):
        """Run the command from the report, as the assistant would."""
        words = shlex.split(command)
        self.assertEqual(words[:2], ['python3', 'scripts/autoprint.py'])
        a = ap.arguments(words[2:], c)
        with contextlib.redirect_stdout(io.StringIO()):
            return ap.run(a, c, printer.loaded(c))

    def test_a_white_box_with_no_white_loaded(self):
        stl = os.path.join(self.dir, 'white_box.stl'); helpers.write_stl(stl, *helpers.box(0, 0, 0, 20, 20, 6))
        c, r = self.ask('white', model=[stl + ':white'])
        self.check_package(r, printer.loaded(c))
        self.assertEqual([(x['wanted'].split()[0], x['owned'] is not None) for x in r['wrong_colours']], [('white', True)])
        self.assertIn('WRONG COLOUR', ' '.join(r['warnings']))
        cli = open(os.path.join(helpers.ROOT, 'docs', 'CLI.md')).read()
        for field in [*r, *r['question']]:      # the reference names everything the report holds
            self.assertIn(f'`{field}`', cli)
        q = r['question']; new = [x['use'].partition('=')[2] for x in q['swaps'] if x['part'].startswith('slot')]
        self.assertTrue(new and set(new) <= {'white', 'fast-white'}, q['swaps'])
        self.assertIn('printed in', q['ask'])

        yes = self.answer(c, q['if_yes'])
        self.assertEqual(yes['wrong_colours'], [])
        self.assertIn(yes['filaments'][0]['id'], ('white', 'fast-white'))

        c, r = self.ask('any', '--colours', 'any', model=[stl + ':white'])
        self.assertEqual((r['wrong_colours'], r['colour_matching']), ([], 'any'))
        self.assertFalse([x for x in (r['question'] or {'swaps': []})['swaps'] if x['part'].startswith('slot')])

    def test_yes_no_and_only_some(self):
        c, r = self.ask('q', '--want', 'quality', tries=6, model=self.fine_lines())
        # whatever the answer is, what is loaded can be printed right away
        self.check_package(r, printer.loaded(c))
        self.assertEqual((r['hotend'], r['before_printing']), (0.6, []))
        self.assertIn('too coarse for this model', ' '.join(r['warnings']))
        q = r['question']; use = {x['use'].partition('=')[0]: x for x in q['swaps']}
        self.assertLessEqual({'hotend', 'A4'}, set(use), 'finer, and white instead of clear')
        self.assertIn('white', use['A4']['use'])
        self.assertTrue(q['ask'].endswith('?') and all(x['why'] and x['minutes'] > 0 for x in q['swaps']))
        self.assertGreater(q['with_swaps']['quality'], q['as_loaded']['quality'])
        self.assertGreater(q['with_swaps']['colours'], q['as_loaded']['colours'])
        self.assertIn('Swap something first?', open(os.path.join(self.out('q'), 'report.md')).read())

        yes = self.answer(c, q['if_yes'])
        self.check_package(yes, ap.swapped_in(printer.loaded(c), config.changes([x['use'] for x in q['swaps']]), c))
        self.assertIsNone(yes['question'])
        self.assertEqual(yes['hotend'], q['with_swaps']['hotend'])
        self.assertEqual(len(yes['before_printing']), len(q['swaps']))
        self.assertGreaterEqual(yes['quality_score'], q['with_swaps']['quality'] - 3, 'what was promised')

        some = self.answer(c, re.sub(r"(--use )\S+", r'\1' + use['A4']['use'], q['if_yes']))
        self.assertEqual((some['hotend'], some['question']), (0.6, None))
        self.assertEqual([f['id'] for f in some['filaments'] if f['slot'] == 'A4'], [use['A4']['use'][3:]])

    def test_declining_works_with_what_is_there(self):
        c, r = self.ask('no', '--decline', 'all', '--want', 'quality', model=self.fine_lines())
        self.check_package(r, printer.loaded(c))
        self.assertEqual((r['question'], r['hotend'], r['other_hotends']), (None, 0.6, []))
        self.assertIn('too coarse for this model', ' '.join(r['warnings']))
        c, r = self.ask('no_hotend', '--decline', 'hotend', '--want', 'quality', model=self.fine_lines())
        self.assertEqual([x['use'][:2] for x in r['question']['swaps']], ['A4'])
        c, r = self.ask('no_filament', '--decline', 'filament', '--want', 'quality', model=self.fine_lines())
        self.assertEqual([x['part'] for x in r['question']['swaps']], ['hot end'])

    def test_fast_is_no_excuse_for_lost_details(self):
        c, r = self.ask('fastlines', '--want', 'speed', model=self.fine_lines(), A4='fast-white')
        self.assertLess(r['question']['with_swaps']['hotend'], 0.6)
        self.assertIn('detail is lost', r['question']['as_loaded_problem'])

    def test_a_small_gain_is_not_worth_a_hot_end_change(self):
        c, r = self.ask('small', '--want', 'quality', A4='white')
        self.assertIsNone(r['question'], 'an 8 minute tile without details')
        self.assertEqual({x['hotend'] for x in r['other_hotends']}, {0.2, 0.4}, 'but the report shows them')

    def test_nothing_is_asked_when_the_best_is_loaded(self):
        c, r = self.ask('fine', '--want', 'speed', A4='fast-white')
        self.check_package(r, printer.loaded(c))
        self.assertIsNone(r['question'])

    def test_the_users_example(self):
        """TPU and the 0.2 mm hot end are loaded. Something else is better, but if declined it still has to work."""
        block = helpers.write_stl(self.out('block.stl'), *helpers.box(0, 0, 0, 20, 20, 6))
        tpu = dict(hotend=0.2, A1='', A2='', A3='', A4='', EXT='flex')
        c, r = self.ask('tpu', model=block, tries=3, **tpu)
        uses = [x['use'] for x in r['question']['swaps']]
        self.assertIn('hotend=', uses[0]); self.assertEqual(len(uses), 2)
        self.assertLess(r['question']['with_swaps']['seconds'], r['question']['as_loaded']['seconds'] / 3)
        for x in (r, self.ask('tpu_no', '--decline', 'all', model=block, tries=3, **tpu)[1]):
            self.check_package(x, printer.loaded(c))
            self.assertEqual((x['hotend'], [f['id'] for f in x['filaments']]), (0.2, ['flex']))
            self.assertIn('clog', ' '.join(x['warnings']))
            self.assertIn('external spool', ' '.join(x['before_printing']))
            self.assertLess(float(ap.read_cfg(x['project_file'])['filament_max_volumetric_speed'][0]), 2)

    def test_a_needed_material(self):
        block = helpers.write_stl(self.out('block2.stl'), *helpers.box(0, 0, 0, 20, 20, 6))
        c, r = self.ask('flex', '--material', 'TPU', model=block, tries=3)
        self.assertIn('EXT=flex', [x['use'] for x in r['question']['swaps']])
        self.assertIn('TPU', ' '.join(r['warnings']), 'what is loaded is not what was asked for')

    def test_when_nothing_loaded_can_be_printed(self):
        load = dict(hotend=0.2, A1='carbon', A2='', A3='', A4='')       # carbon fibre would wear out the 0.2 mm one
        os.makedirs(self.out('never')); stale = os.path.join(self.out('never'), 'tile.gcode.3mf'); open(stale, 'w').close()
        c, r = self.ask('never', **load)
        self.assertIsNone(r['print_file']); self.assertFalse(os.path.exists(stale), 'an older file must not be taken for this one')
        self.assertTrue(r['question']['required']); self.assertIn('wear out', r['question']['as_loaded_problem'])
        yes = self.answer(c, r['question']['if_yes'])
        self.assertTrue(os.path.exists(yes['print_file']))
        with self.assertRaisesRegex(ap.Failed, 'wear out'):
            self.ask('never', '--decline', 'all', **load)


if __name__ == '__main__':
    unittest.main()
