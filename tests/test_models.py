import os, shutil, struct, tempfile, unittest, zipfile
import helpers
from helpers import box, write_3mf, write_stl
import models
from make_print import Failed


class Files(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.p = lambda n: os.path.join(self.d, n)

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_stl_both_flavours(self):
        for text in (False, True):
            v, f = models.read_stl(write_stl(self.p('a.stl'), *box(0, 0, 0, 10, 20, 5), text=text))
            self.assertEqual((len(v), len(f)), (8, 12))
            self.assertAlmostEqual(models.volume(v, f), 1000)
            self.assertEqual(models.open_edges(f), 0)

    def test_stl_rubbish(self):
        for b in (b'', b'not a model', b'\0' * 84, b'\0' * 80 + struct.pack('<I', 99) + b'short'):
            open(self.p('b.stl'), 'wb').write(b)
            with self.assertRaises(Failed):
                models.read_stl(self.p('b.stl'))

    def test_3mf_colours_names_and_units(self):
        v, f = box(0, 0, 0, 10, 10, 2)
        parts, warn = models.read_plain_3mf(write_3mf(self.p('a.3mf'), [('base', '#FFFFFF', v, f), ('text', '#112233', v, f), ('bare', None, v, f)]))
        self.assertEqual([(p[0], p[1]) for p in parts], [('base', '#FFFFFF'), ('text', '#112233'), ('bare', None)])
        parts, _ = models.read_plain_3mf(write_3mf(self.p('i.3mf'), [('x', None, v, f)], unit='inch'))
        self.assertAlmostEqual(max(p[0] for p in parts[0][2]), 254)

    def test_3mf_places_parts(self):
        v, f = box(0, 0, 0, 1, 1, 1)
        extra = '<object id="50" type="model"><components><component objectid="10" transform="2 0 0 0 2 0 0 0 2 5 6 7"/></components></object>'
        p = write_3mf(self.p('a.3mf'), [('x', '#FF0000', v, f)], extra=extra)
        z = zipfile.ZipFile(p); m = z.read('3D/3dmodel.model').decode().replace('<item objectid="10"/>', '<item objectid="50" transform="1 0 0 0 1 0 0 0 1 100 0 0"/>'); z.close()
        with zipfile.ZipFile(p, 'w') as z:
            z.writestr('3D/3dmodel.model', m)
        (name, colour, vs, _), = models.read_plain_3mf(p)[0]
        self.assertEqual((colour, min(vs), max(vs)), ('#FF0000', (105, 6, 7), (107, 8, 9)))

    def test_3mf_without_a_model(self):
        with zipfile.ZipFile(self.p('e.3mf'), 'w') as z:
            z.writestr('x.txt', 'x')
        with self.assertRaises(Failed):
            models.read_plain_3mf(self.p('e.3mf'))

    def test_holes_are_noticed(self):
        _, f = box(0, 0, 0, 1, 1, 1)
        self.assertEqual(models.open_edges(f[:-1]), 3)


if __name__ == '__main__':
    unittest.main()
