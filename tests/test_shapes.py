"""shapes.py and the shape regions of lock.py: any closed 3D shape, what is inside it, and how it goes into a project."""
import os, re, tempfile, unittest, zipfile

import helpers
import lock
import models
import shapes
from make_print import Failed
from test_lock import gcode, lines

MODEL = ('<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>{}</resources><build><item objectid="2" transform="1 0 0 0 1 0 0 0 1 {} 100 0"/>{}</build></model>')
CUBE = shapes.prism([(0, 0), (40, 0), (40, 20), (0, 20)], 0, 30)


def mesh(vs, fs):
    return ('<mesh><vertices>' + ''.join('<vertex x="%g" y="%g" z="%g"/>' % v for v in vs) + '</vertices><triangles>'
            + ''.join('<triangle v1="%d" v2="%d" v3="%d"/>' % f for f in fs) + '</triangles></mesh>')


def project(path, x=100, more='', subtype='normal_part'):
    """A Bambu project: one object of one part, 40 x 20 x 30 mm, from (x, 100)."""
    parts = f'<object id="1" type="model">{mesh(*CUBE)}</object><object id="2" type="model"><components><component objectid="1"/></components></object>'
    with zipfile.ZipFile(path, 'w') as f:
        f.writestr('3D/3dmodel.model', MODEL.format(parts, x, more))
        f.writestr('Metadata/model_settings.config', '<config><object id="2"><metadata key="name" value="cube"/><part id="1" subtype="normal_part">'
                   f'</part>{"" if subtype == "normal_part" else f"""<part id="9" subtype="{subtype}"/>"""}</object>'
                   '<plate><metadata key="plater_id" value="1"/><model_instance><metadata key="object_id" value="2"/>'
                   '<metadata key="instance_id" value="0"/></model_instance></plate></config>')
        f.writestr('Metadata/project_settings.config', '{}')
    return path


class Place(unittest.TestCase):
    def test_what_the_user_can_write(self):
        self.assertEqual(shapes.read('3:'), (3, shapes.TOP))
        b = shapes.read('box:-1,2,3,4,5,6')
        self.assertEqual((b.low, b.high, b.z), ([-1, 2, 3], [4, 5, 6], (3, 6)))
        c = shapes.read('cylinder:10,20,5,0,8')
        for got, want in zip(c.low + c.high, (5, 15, 0, 15, 25, 8)):
            self.assertAlmostEqual(got, want)
        for bad, why in (('box:1,2,3', 'is not a shape'), ('box:4,0,0,1,1,1', 'low one'), ('cylinder:0,0,-1,0,5', 'is not a shape'),
                         ('box:0,0,0,nan,1,1', 'is not a shape'), ('ball:1,2', 'not a place'), ('no.stl', 'no.stl')):
            with self.subTest(bad), self.assertRaisesRegex(Failed, why):
                shapes.read(bad)

    def test_a_mesh_must_be_closed(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'a.stl')
            helpers.write_stl(p, *helpers.box(0, 0, 0, 10, 10, 10))
            self.assertEqual(shapes.read(p).high, [10, 10, 10])
            vs, fs = helpers.box(0, 0, 0, 10, 10, 10)
            helpers.write_stl(p, vs, fs[1:])
            with self.assertRaisesRegex(Failed, 'not a closed shape'):
                shapes.read(p)

    def test_inside(self):
        c = shapes.read('cylinder:10,20,5,2,8')
        at = c.cut(4, 0.2)
        for x, y, want in ((10, 20, True), (14.9, 20, True), (15.1, 20, False), (13.4, 23.4, True), (13.8, 23.8, False), (10, 14.9, False)):
            self.assertIs(at.has(x, y), want, (x, y))
        self.assertIsNone(c.cut(2, 0.2)); self.assertIsNone(c.cut(9, 0.2))

    def test_a_ring_and_bodies_that_overlap(self):
        """The inside of a hole is outside, whatever shape the mesh has."""
        out, (vs, fs) = shapes.prism([(0, 0), (20, 0), (20, 20), (0, 20)], 0, 5), shapes.prism([(5, 5), (15, 5), (15, 15), (5, 15)], 0, 5)
        ring = shapes.Shape('ring', out[0] + vs, out[1] + [tuple(i + 8 for i in f[::-1]) for f in fs])
        both = shapes.Shape('both', out[0] + vs, out[1] + [tuple(i + 8 for i in f) for f in fs])
        self.assertEqual([s.cut(2, 0.2).has(x, 10) for s in (ring, both) for x in (2, 10, 18)], [True, False, True, True, True, True])

    def test_the_layer_at_the_edge(self):
        """The middle of the layer decides. A shape that starts exactly there has the layer, one that ends there does not."""
        box = shapes.read('box:0,0,0.6,5,5,1')
        self.assertEqual([bool(box.cut(z, 0.2)) for z in (0.5, 0.7, 0.70000001, 0.9, 1.0999999, 1.1, 1.3)], [False, True, True, True, False, False, False])

    def test_the_text_in_the_print_gives_the_same_shape(self):
        a = shapes.read('cylinder:10,20,5,2,8')
        b = shapes.Shape.unpack('x', a.pack())
        self.assertEqual(a.faces, b.faces)
        self.assertTrue(all(abs(p - q) < 6e-4 for v, w in zip(a.verts, b.verts) for p, q in zip(v, w)))


class Placed(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.dir = d.name

    def put(self, *texts, **kw):
        p = project(os.path.join(self.dir, f'{len(os.listdir(self.dir))}.3mf'), **kw)
        return p, *shapes.placed(p, 1, (256, 256), tuple(shapes.read(t) for t in texts))

    def test_a_modifier_at_the_right_place(self):
        p, text, added = self.put('box:100,100,10,110,120,20', 'cylinder:130,110,4,0,30')
        self.assertEqual(added, {'2': [(3, 0), (4, 1)]})
        vs = [[float(v) for v in m] for m in re.findall(r'<vertex x="([^"]+)" y="([^"]+)" z="([^"]+)"', text.split('<object id="3"')[1].split('</object>')[0])]
        self.assertEqual([round(min(v[i] for v in vs[:8]), 1) for i in range(3)], [0, 0, 10], 'in the coordinates of the object')
        self.assertRegex(text, r'<object id="2".*<component objectid="1"/><component objectid="3"/><component objectid="4"/></components>')
        conf = shapes.settings(p, added, ['a', 'b"<'], [{'wall_loops': '5'}, {'wall_loops': '2'}])
        self.assertEqual(re.findall(r'<part id="(\d)" subtype="modifier_part">', conf), ['3', '4'])
        self.assertIn('&lt;', conf)

    def test_the_box_of_a_small_shape_is_larger_than_the_model(self):
        """Without this, Bambu Studio ignores a shape that is away from the middle when the model has ranges of heights."""
        s = shapes.read('box:100,100,10,101,101,20')
        vs, fs = shapes.wide(s, (100, 100, 0), (140, 120, 30))
        self.assertEqual(models.open_edges(fs), 0); self.assertGreater(models.volume(vs, fs), 0)
        for i in (0, 1):
            self.assertAlmostEqual((min(v[i] for v in vs) + max(v[i] for v in vs)) / 2, 100.5, 6, 'the middle stays')
        for x, y, _ in vs[8:]:
            self.assertFalse(100 <= x <= 140 or 100 <= y <= 120, 'the needles are beside the model')
        self.assertLess(models.volume(vs, fs) - 10, 0.01)

    def test_finds_a_surface_just_outside_the_shape(self):
        """The model is at X 100 to 140, Y 100 to 120. A strip of 1 mm beside a shape would get the settings of the rest."""
        p = project(os.path.join(self.dir, 'm.3mf'))
        missed = lambda text: shapes.missed(p, 1, (256, 256), shapes.read(text))
        far, along, low, high = missed('box:101,95,5,120,125,10')
        self.assertAlmostEqual(far, 1, 6); self.assertGreater(along, 18); self.assertAlmostEqual(low[0], 100); self.assertAlmostEqual(high[0], 100)
        self.assertRegex(shapes.missed_text(shapes.read('box:101,95,5,120,125,10'), missed('box:101,95,5,120,125,10')), 'up to 1.0 mm before.*X 100 to 100')
        for right in 'box:99,95,5,120,125,10', 'box:100,100,5,120,120,10', 'box:110,105,0,130,115,30', 'box:120,95,0,121,125,9', 'cylinder:120,120,8,0,30':
            with self.subTest(right):
                self.assertIsNone(missed(right))

    def test_refusals(self):
        with self.assertRaisesRegex(Failed, 'does not touch the model.*X 100 to 140, Y 100 to 120, Z 0 to 30'):
            self.put('box:0,0,0,10,10,10')
        with self.assertRaisesRegex(Failed, '2 times on the plate'):
            two = '<item objectid="2" transform="1 0 0 0 1 0 0 0 1 180 100 0"/>'
            p = project(os.path.join(self.dir, 'two.3mf'), more=two)
            with zipfile.ZipFile(p) as z:
                files = {n: z.read(n).decode() for n in z.namelist()}
            one = re.search(r'<model_instance>.*?</model_instance>', files['Metadata/model_settings.config'])[0]
            files['Metadata/model_settings.config'] = files['Metadata/model_settings.config'].replace(one, one + one.replace('"instance_id" value="0"', '"instance_id" value="1"'))
            with zipfile.ZipFile(p, 'w') as z:
                for n, t in files.items():
                    z.writestr(n, t)
            shapes.placed(p, 1, (256, 256), (shapes.read('box:100,100,0,110,110,10'),))

    def test_warns_about_modifiers_of_the_user(self):
        k = lock.save(gcode([0.2] * 30))
        p = project(os.path.join(self.dir, 'm.3mf'), subtype='modifier_part')
        self.assertIn('its own modifiers', ' '.join(lock.Plan([lock.Fit(k, (2, 4))]).overrides(p)))
        box = shapes.read('box:100,100,2,110,110,4')
        self.assertIn('its own modifiers', ' '.join(lock.Plan([lock.Fit(k, None, 'a', box)]).overrides(p)), 'a lock sets the height of full layers')
        sliders = lock.Plan([lock.Fit(None, None, 'a', box, lambda h: lock.goal({}, k['region'], 0.4))]).at(0.2)
        self.assertEqual((sliders.heights, sliders.overrides(p)), ([], []), 'sliders in a shape do not')


def two(heights, left='0.42', **kw):
    """The print of test_lock, with each line in two halves: X 0 to 25, where a wall has the width `left`, and X 25 to 50."""
    out = []
    for l in gcode(heights, **kw):
        if l == 'G1 X50 Y0 E2 F12000':
            out[-2:-2] = [f'; LINE_WIDTH: {left}'] if 'LINE_WIDTH' in out[-2] else []
            if 'LINE_WIDTH' in out[-2]:
                del out[-2]
            out += ['G1 X25 Y0 E1 F12000', '; LINE_WIDTH: 0.42', 'G1 X50 Y0 E1']
        else:
            out.append(l)
    return out


class Regions(unittest.TestCase):
    """The accelerations and the checks, with other settings at the same height."""

    def setUp(self):
        self.slow = lock.save(gcode([0.2] * 30, default_acceleration='4000', outer_wall_acceleration='1000'))
        self.other = lock.save(gcode([0.2] * 30, outer_wall_acceleration='3000'))

    def accel(self, out, x, z):
        """The acceleration of the outer wall that ends at x, in the layer at z."""
        now = role = at = None
        for l in lines(out):
            if l.startswith('; Z_HEIGHT'): at = float(l.split(':')[1])
            elif l.startswith('; FEATURE'): role = l.split(': ')[1]
            elif l.startswith('M204 S'): now = float(l[6:])
            elif l.startswith(f'G1 X{x} ') and role == 'Outer wall' and abs(at - z) < 1e-6: return now

    def fit(self, k, text, name='a'):
        return lock.Fit(k, None, name, shapes.read(text))

    def test_two_settings_in_the_same_layer(self):
        plan = lock.Plan([self.fit(self.slow, 'box:-5,-5,2,25,5,4'), self.fit(self.other, 'box:25,-5,3,60,5,5', 'b')])
        out, problem = plan.edit(two([0.2] * 30))
        self.assertIsNone(problem)
        self.assertEqual([[self.accel(out, x, z) for x in (25, 50)] for z in (1.8, 2.6, 3.6, 4.6, 5.4)],
                         [[5000, 5000], [1000, 5000], [1000, 3000], [5000, 3000], [5000, 5000]])
        # both come back out of the print, with their shape
        a, b = lock.embedded(lines(out))
        self.assertEqual((a['lock']['acceleration']['outer_wall_acceleration'], b['shape']), ('1000', 'box:25,-5,3,60,5,5'))
        self.assertEqual(lock.where(b).high, [60, 5, 5])

    def test_the_last_shape_wins_and_a_shape_wins_over_a_range(self):
        plan = lock.Plan([self.fit(self.other, 'box:-5,-5,2,60,5,4'), self.fit(self.slow, 'box:-5,-5,2,25,5,4', 'b'), lock.Fit(self.slow, (2, 6), 'c')])
        out, problem = plan.edit(two([0.2] * 30))
        self.assertIsNone(problem)
        self.assertEqual([[self.accel(out, x, z) for x in (25, 50)] for z in (3, 5)], [[1000, 3000], [1000, 1000]])

    def test_one_layer_height_at_each_height(self):
        fine = lock.save(gcode([0.1] * 60, layer_height=0.1))
        with self.assertRaisesRegex(Failed, 'layer'):
            lock.heights([self.fit(self.slow, 'box:0,0,2,5,5,4'), self.fit(fine, 'box:10,0,3,15,5,5', 'b')])
        lock.heights([self.fit(self.slow, 'box:0,0,2,5,5,4'), self.fit(fine, 'box:10,0,4,15,5,6', 'b')])

    def test_stops_if_a_shape_had_no_effect(self):
        thick = lock.save(gcode([0.2] * 30, outer_wall_line_width='0.6'))
        fit = self.fit(thick, 'box:-5,-5,2,25,5,4')
        self.assertIn('did not use the settings of a', lock.Plan([fit]).edit(two([0.2] * 30))[1])
        self.assertIsNone(lock.Plan([fit]).edit(two([0.2] * 30, left='0.6'))[1])
        self.assertIn('nothing of the model is printed in the shape', lock.Plan([self.fit(self.slow, 'box:70,0,2,75,5,4')]).edit(two([0.2] * 30))[1])


if __name__ == '__main__':
    unittest.main()
