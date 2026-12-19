import os, shutil, tempfile, unittest
import helpers
import autoprint as ap
import filaments
import look
import represet

W, K, E = b'\xe0\xe0\xe0', b'\x00\x00\x00', look.EMPTY


def card(*bars, w=60, h=40, shift=0):
    """A white card on an empty plate with black bars (x, y, width, height)."""
    rows = [[E] * w for _ in range(h)]
    for y in range(3, h - 3):
        for x in range(3, w - 3):
            rows[y][x] = W
    for x0, y0, bw, bh in bars:
        for y in range(y0, y0 + bh):
            for x in range(x0 + shift, x0 + shift + bw):
                rows[y][x] = K
    return w, h, [b''.join(r) for r in rows]


A = (10, 8, 3, 20), (20, 8, 3, 20)


class Pictures(unittest.TestCase):
    def test_write_and_read(self):
        img = card(*A)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'a.png'); look.write_png(p, img[2])
            self.assertEqual(look.read_png(p), img)

    def test_crop_past_the_edge_and_enlarge(self):
        c = look.crop(card(*A), -2, -2, 10, 6)
        self.assertEqual((len(c), {len(r) for r in c}), (6, {30}))
        big = look.enlarge(c, 3)
        self.assertEqual((len(big), {len(r) for r in big}), (18, {90}))

    def test_a_lost_stroke_counts_and_a_fat_one_does_not(self):
        img = card(*A)
        self.assertEqual(look.missing(img, img)[1], 0)
        self.assertEqual(look.missing(img, card((9, 7, 5, 22), (19, 7, 5, 22)))[1], 0)
        self.assertAlmostEqual(look.missing(img, card(A[0]))[1], 0.5)
        self.assertEqual(look.missing(img, card())[1], 1)

    def test_black_is_not_taken_for_the_empty_plate(self):
        self.assertEqual(sum(x.bit_count() for x in look.details(card(*A))), 120)

    def test_another_white_is_no_difference(self):
        a = card(*A); b = a[0], a[1], [r.replace(W, b'\xf0\xf0\xec') for r in a[2]]
        self.assertEqual((look.missing(a, b)[1], look.spots(a, b, 3)), (0, ([], 0)))

    def test_lines_the_pictures_up(self):
        a, b = card(*A), card(*A, shift=3)
        self.assertGreater(look.missing(a, b)[1], 0.5)
        self.assertEqual(look.missing(a, look.align(a, b))[1], 0)

    def test_points_at_what_is_missing(self):
        a = card((10, 10, 4, 30), (510, 310, 4, 30), w=700, h=400); b = card((10, 10, 4, 30), w=700, h=400)
        (x, y), = look.spots(a, b, 3, lost=look.missing(a, b)[0])[0][:1]
        self.assertTrue(x <= 510 <= x + 200 and y <= 310 <= y + 200)


@helpers.ci_only
@unittest.skipUnless(helpers.BAMBU, 'needs Bambu Studio')
class SmallLetters(unittest.TestCase):
    """The boarding pass drawn for the 0.2 mm hot end, moved to wider ones. A min_bead_width of 50% lost whole strokes of
    small lettering (0.9% and 1.3% missing), which the detail score did not show."""

    def test_no_strokes_get_lost_on_wider_hot_ends(self):
        src = os.path.join(helpers.ROOT, 'tests', 'samples', 'boarding_pass.3mf'); cfg = ap.read_cfg(src)
        d = tempfile.mkdtemp(prefix='letters_')
        try:
            ref = look.draw(src, d, 'ref', 1)
            look_dir = os.environ.get('LOOK_ARTIFACT_DIR')
            for n, layer in ((0.4, '0.24'), (0.6, '0.3')):
                name = filaments.find({'slot': '', 'name': 'Generic PLA', 'type': 'PLA', 'filament_id': ''}, n)[0]
                p, q = os.path.join(d, f'{n}.3mf'), os.path.join(d, f'{n}_layers.3mf')
                ap.on_hotend(src, p, cfg, n, [name] * 4, [c[:7] for c in cfg['filament_colour']], 'High Temp Plate', [])
                ap.make_3mf(p, q, {'layer_height': layer})
                img = look.align(ref, look.draw(q, d, str(n), 1))
                lost, part = look.missing(ref, img)
                if look_dir:
                    out = os.path.join(look_dir, f'boarding_pass_0.2_vs_{n:g}')
                    os.makedirs(out, exist_ok=True)
                    w, h = max(ref[0], img[0]), max(ref[1], img[1])
                    a_, b_ = look.crop(ref, 0, 0, w, h), look.crop(img, 0, 0, w, h)
                    look.write_png(os.path.join(out, 'whole.png'), a_ + [look.GAP * w] * 12 + b_ if w > h else look.beside(a_, b_))
                    where, _ = look.spots(ref, img, 3, lost=lost)
                    for i, (x, y) in enumerate(where, 1):
                        box = (x, y, 200, 200)
                        look.write_png(os.path.join(out, f'spot_{i}.png'), look.beside(look.enlarge(look.crop(ref, *box), 4), look.enlarge(look.crop(img, *box), 4), 24))
                self.assertLess(part, 0.003, f'{n} mm')
        finally:
            shutil.rmtree(d)


if __name__ == '__main__':
    unittest.main()
