import itertools, json, os, random, shutil, tempfile, time, unittest, zipfile
import helpers
from helpers import slot
import config
import filaments as F

RED, BLACK, WHITE, GREY, GREEN = '#C12E1F', '#000000', '#FFFFFF', '#808080', '#789D4A'
CARD = ['#F7F7F5', '#171717', '#D8292F', '#777C80']          # base, text, accents, small print
SHARE = [0.965, 0.02, 0.01, 0.005]


def names(r):
    return [s['slot'] for s in r['pick']]


class Colours(unittest.TestCase):
    def test_every_colour_loaded(self):
        for order in itertools.permutations([WHITE, BLACK, RED, GREY]):
            s = [slot(f'A{i + 1}', colour=c) for i, c in enumerate(order)]
            r = F.choose(CARD, s, ['PLA'] * 4, SHARE)
            self.assertEqual([x['colour'] for x in r['pick']], [WHITE, BLACK, RED, GREY])
            self.assertEqual(r['notes'], [])

    def test_missing_grey_becomes_black_not_the_white_it_sits_on(self):
        s = [slot('A1', colour=RED), slot('A2', colour=BLACK), slot('A3', colour=WHITE)]
        r = F.choose(CARD, s, ['PLA'] * 4, SHARE)
        self.assertEqual(names(r), ['A3', 'A2', 'A1', 'A2'])
        self.assertTrue(any('will both come out of A2' in n for n in r['notes']))

    def test_what_is_in_the_printer_today(self):
        s = [slot('A1', colour=RED), slot('A2', colour=BLACK), slot('A3', 'ABS', GREEN, 'Bambu ABS', 'GFB00'), slot('A4', colour=WHITE, name='PolyLite PLA', fid='GFL00', clear=True)]
        r = F.choose(CARD, s, ['PLA'] * 4, SHARE)
        self.assertEqual(names(r), ['A4', 'A2', 'A1', 'A2'])
        self.assertIn('clear', ' '.join(r['notes']))

    def test_text_stays_readable_when_no_colour_fits(self):
        r = F.choose(['#FFFFFF', '#000000'], [slot('A1', colour=GREEN), slot('A2', colour=RED)], None, [0.9, 0.1])
        self.assertNotEqual(*names(r))

    def test_one_spool_prints_everything_and_says_so(self):
        r = F.choose(CARD, [slot('A1', colour=RED)], ['PLA'] * 4, SHARE)
        self.assertEqual(set(names(r)), {'A1'})
        # one line for all that is wrong with that spool, one for what can no longer be told apart
        self.assertEqual(len(r['notes']), 2, r['notes'])
        self.assertIn('WRONG COLOUR: ', r['notes'][0]); self.assertIn(' and ', r['notes'][0])
        self.assertIn('will all come out of A1', r['notes'][1])

    def test_solid_white_beats_clear(self):
        s = [slot('A1', colour=WHITE, clear=True), slot('A2', colour='#F0F0F0')]
        self.assertEqual(names(F.choose(['#FFFFFF'], s)), ['A2'])

    def test_any_colour_takes_the_fastest_filament(self):
        s = [slot('A1', name='slow'), slot('A2', name='fast')]
        self.assertEqual(names(F.choose([None], s, flow=lambda x: 24 if x['name'] == 'fast' else 12)), ['A2'])

    def test_the_order_of_slots_does_not_matter(self):
        random.seed(1)
        cols = ['#%06X' % random.randrange(1 << 24) for _ in range(4)]
        s = [slot(f'A{i + 1}', colour=c) for i, c in enumerate(cols)]
        want = ['#%06X' % random.randrange(1 << 24) for _ in range(3)]
        a = [x['colour'] for x in F.choose(want, s)['pick']]
        for p in itertools.permutations(s):
            self.assertEqual([x['colour'] for x in F.choose(want, list(p))['pick']], a)


class Wishes(unittest.TestCase):
    def test_colours_as_people_write_them(self):
        self.assertEqual(F.colour('White'), F.NAMED['white'])
        self.assertEqual(F.colour(' Gray '), F.colour('grey'))
        self.assertEqual((F.colour('f7f7f5'), F.colour('#f7f7f5')), ('#F7F7F5', '#F7F7F5'))
        self.assertEqual((F.colour('clear'), F.colour('transparent')), (F.SEE_THROUGH, F.SEE_THROUGH))
        self.assertIsNone(F.colour('any'))
        with self.assertRaisesRegex(ValueError, 'white'):
            F.colour('blurple')

    def test_what_passes_for_a_colour(self):
        white, black, clear = slot(), slot(colour='#000000'), slot(clear=True)
        want = F.colour('white')
        self.assertTrue(F.suits(want, white))
        self.assertFalse(F.suits(want, black))
        self.assertFalse(F.suits(want, clear), 'clear is not white')
        self.assertTrue(F.suits(F.SEE_THROUGH, clear))
        self.assertFalse(F.suits(F.SEE_THROUGH, white))
        self.assertTrue(F.suits(None, black))
        self.assertFalse(F.suits(F.colour('black'), white))

    def test_every_name_means_the_spool_it_says(self):
        """Colours of real spools: one that is owned must not be reported as missing."""
        for name, hex_, product in (('white', '#FFFFFF', 'Bambu PLA Basic'), ('black', '#000000', 'Bambu PLA Basic'), ('red', '#C12E1F', 'Bambu PLA Basic'), ('brown', '#995F11', 'Bambu PLA Wood'), ('grey', '#8E9089', 'Bambu PLA Sparkle'), ('gold', '#E5B03D', 'Bambu PLA Silk')):
            self.assertTrue(F.suits(F.colour(name), slot(colour=hex_, name=product)), name)

    def test_the_report_calls_a_wrong_colour_wrong(self):
        said = ' '.join(F.remarks([F.colour('white')], [slot(colour='#000000')]))
        self.assertIn('WRONG COLOUR: white', said)
        self.assertNotIn('WRONG', ' '.join(F.remarks([F.colour('white')], [slot()])))
        self.assertNotIn('WRONG', ' '.join(F.remarks([None], [slot(colour='#000000')], drawn=['#FFFFFF'])))

    def test_another_material_than_the_user_asked_for_is_called_wrong(self):
        abs_ = [slot('A3', 'ABS', GREEN, 'Bambu ABS', 'GFB00')]
        firm = F.remarks([None], abs_, {'PLA'}, None, True, ['Bambu PLA Basic must not be printed on the Engineering Plate'])[0]
        self.assertTrue(firm.startswith('WRONG MATERIAL: PLA was asked for, but this file is for ABS'), firm)
        self.assertIn('Engineering Plate', firm)
        self.assertIn('made for PLA', F.remarks([None], abs_, {'PLA'})[0], 'only the model says PLA: no more than a note')
        self.assertEqual(F.remarks([None], abs_, {'ABS'}, None, True), [])


class Looks(unittest.TestCase):
    def test_plain_beats_special_finishes(self):
        s = [slot('A1', colour='#E5B03D', name='Bambu PLA Silk'), slot('A2', colour='#E0B040')]
        self.assertEqual(names(F.choose(['#E5B03D'], s)), ['A2'])

    def test_a_gradient_is_as_wrong_as_its_worst_part(self):
        g = dict(slot(colour='#307FE2'), colours=['#307FE2', '#54FF9B'])
        self.assertGreater(F.mismatch('#307FE2', g), 25)

    def test_grey_is_not_bronze(self):
        s = [slot('A1'), slot('A2', colour=BLACK), slot('A3', colour='#847D48')]
        self.assertEqual(names(F.choose([WHITE, GREY], s, share=[.9, .1])), ['A1', 'A2'])

    def test_but_details_stay_readable(self):
        """Grey next to black: in black it would vanish, so the off colour is the lesser evil."""
        s = [slot('A1'), slot('A2', colour=BLACK), slot('A3', colour='#847D48')]
        self.assertEqual(names(F.choose([WHITE, BLACK, GREY], s, share=[.4, .3, .3])), ['A1', 'A2', 'A3'])

    def test_many_colours_and_spools_are_quick_and_still_right(self):
        rng = random.Random(6); cols = ['#%06X' % rng.randrange(1 << 24) for _ in range(20)]
        t = time.time()
        p, _ = F.assign(cols[:8], [slot(str(i), colour=c) for i, c in enumerate(cols)])
        self.assertEqual(p, list(range(8)))
        self.assertLess(time.time() - t, 5)


class Kinds(unittest.TestCase):
    def test_never_mixes_kinds(self):
        random.seed(2)
        for _ in range(60):
            s = [slot(f'A{i + 1}', random.choice(['PLA', 'PLA-CF', 'ABS', 'PETG', 'PLA-S', 'PVA']), '#%06X' % random.randrange(1 << 24)) for i in range(4)]
            try:
                r = F.choose([WHITE, BLACK, RED], s)
            except F.NoFilament:
                continue
            self.assertEqual(len({F.kind(x['type']) for x in r['pick']}), 1)
            self.assertNotIn(F.kind(r['pick'][0]['type']), ('PLA-S', 'PVA'))

    def test_keeps_the_kind_the_model_was_made_for(self):
        s = [slot('A1', 'PLA', WHITE), slot('A2', 'PETG', '#DDDDDD')]
        self.assertEqual(names(F.choose([WHITE], s, ['PETG'])), ['A2'])

    def test_uses_another_kind_if_it_must_and_says_so(self):
        r = F.choose([WHITE], [slot('A1', 'PLA', WHITE)], ['PETG'])
        self.assertEqual(names(r), ['A1'])
        self.assertIn('made for PETG', r['notes'][0])

    def test_external_spool_only_for_one_colour(self):
        ext = slot('EXT', 'PLA', RED)
        self.assertEqual(names(F.choose([RED], [ext])), ['EXT'])
        self.assertEqual(names(F.choose([RED], [ext, slot('A1', 'PLA', WHITE)])), ['EXT'], 'the right colour, even outside')
        self.assertEqual(names(F.choose([None], [ext, slot('A1', 'PLA', WHITE)])), ['A1'])
        with self.assertRaises(F.NoFilament):
            F.choose([RED, WHITE], [ext])

    def test_nothing_usable(self):
        for s in ([], [slot('A1', 'PVA')], [slot('A1', None)]):
            with self.assertRaises(F.NoFilament):
                F.choose([WHITE], s)


@unittest.skipUnless(helpers.PROFILES, 'needs Bambu Studio')
class Presets(unittest.TestCase):
    def test_each_hot_end_gets_its_own_preset(self):
        s = slot(fid='GFA00')
        self.assertEqual(F.find(s, 0.2)[0], 'Bambu PLA Basic @BBL X1C 0.2 nozzle')
        self.assertEqual(F.find(s, 0.4)[0], 'Bambu PLA Basic @BBL X1C')
        self.assertEqual(F.find(s, 0.6)[0], 'Bambu PLA Basic @BBL X1C 0.6 nozzle')

    def test_own_presets_on_every_hot_end(self):
        poly = dict(slot('A4'), name='PolySonic PLA', preset='PolySonic PLA', filament_id='')
        self.assertEqual([F.find(poly, n)[0] for n in (0.2, 0.4, 0.6)], ['PolySonic PLA @BBL X1C 0.2 nozzle', 'PolySonic PLA @BBL X1C', 'PolySonic PLA @BBL X1C'])

    def test_unknown_brand_falls_back_to_generic_and_says_so(self):
        n, note = F.find(slot(fid='P1234567', name='Shop PLA'), 0.4)
        self.assertEqual(F.family(n), 'Generic PLA')
        self.assertIn('Shop PLA', note)

    def test_no_carbon_fibre_through_the_small_hot_end(self):
        s = slot(type='PLA-CF', fid='GFA50', name='Bambu PLA-CF')
        self.assertIn('PLA-CF', F.find(s, 0.4)[0])
        with self.assertRaises(F.NoFilament):
            F.find(s, 0.2)

    def test_abrasive_filament_needs_a_hard_hot_end(self):
        p = F.preset(F.find(slot(type='PLA-CF', fid='GFA50', name='Bambu PLA-CF'), 0.4)[0])[0]
        self.assertTrue(F.hard_enough(p, {'material': 'hardened_steel'}, 0.4))
        self.assertFalse(F.hard_enough(p, {'material': 'stainless_steel'}, 0.4))
        self.assertTrue(F.hard_enough(p, {'material': None}, 0.4), 'the stock 0.4 mm one is hardened')

    def test_every_x1c_preset_can_be_read(self):
        for m, fam in F.index()[0].items():
            for n in fam.values():
                v, _ = F.preset(n)
                self.assertGreater(float(F.first(v['filament_max_volumetric_speed'])), 0, n)

    def test_known_filaments_never_fall_back_to_generic(self):
        for s in (slot('EXT', 'TPU', name='TPU 95A HF', fid='GFU00'), slot(name='PLA Marble', fid='GFA07')):
            with self.assertRaisesRegex(F.NoFilament, 'no settings'):
                F.find(s, 0.2)

    def test_makeshift_settings_are_much_slower(self):
        name, flow, note = F.makeshift(slot('EXT', 'TPU', name='Bambu TPU 95A HF', fid='GFU00'), 0.2)
        self.assertIn('TPU 95A HF', name)
        self.assertLess(flow, 2, "Bambu's own limit for PLA on the 0.2 mm hot end")
        self.assertIn('clog', note)

    def test_usable(self):
        end = lambda n, m=None: {'diameter': n, 'material': m}
        with self.assertRaisesRegex(F.NoFilament, 'support'):
            F.usable(slot(type='PLA-S'), end(0.4))
        with self.assertRaisesRegex(F.NoFilament, 'wear out'):
            F.usable(slot(type='PLA-CF', name='Bambu PLA-CF', fid='GFA50'), end(0.2), cautious=False)
        with self.assertRaisesRegex(F.NoFilament, 'Engineering'):
            F.usable(slot(), end(0.4), ('Engineering Plate',))
        self.assertTrue(F.usable(slot(), end(0.4), ('Engineering Plate', 'High Temp Plate')))

    def test_only_ams_tpu_goes_through_the_ams(self):
        self.assertFalse(F.in_ams(slot(type='TPU', name='Bambu TPU 95A HF')))
        self.assertTrue(F.in_ams(slot(type='TPU-AMS', name='Bambu TPU for AMS')))
        self.assertTrue(F.in_ams(slot(type='PLA-CF')))

    def test_the_whole_real_inventory_is_known_to_bambu(self):
        """Names, colours and codes typed from labels, checked against Bambu Studio's own list."""
        import represet
        with open(os.path.join(represet.ROOT, 'filament', 'filaments_color_codes.json')) as f:
            codes = {r['fila_color_code']: r for r in json.load(f)['data']}
        for i, x in config.load()['filaments'].items():
            self.assertIsNotNone(F.type_of(x['name']), i)
            if x['code']:
                r = codes[x['code']]
                self.assertEqual([c[:7].upper() for c in r['fila_color']], x['hex'], i)
                self.assertEqual(x['color'], r['fila_color_name']['en'] if isinstance(r['fila_color_name'], dict) else r['fila_color_name'], i)
                self.assertEqual(x['name'].removeprefix('Bambu ').lower(), r['fila_type'].lower(), i)

    def test_different_filaments_side_by_side(self):
        cfg = {'filament_settings_id': ['x', 'x'], 'filament_max_volumetric_speed': ['1'] * 4, 'filament_type': ['PLA', 'PLA'], 'filament_colour': [WHITE, WHITE]}
        o = F.overrides(cfg, ['PolyLite PLA @BBL X1C', 'Bambu PLA Basic @BBL X1C'], [WHITE, RED])
        self.assertEqual(o['filament_max_volumetric_speed'], ['15', '15', '21', '29'] if o['filament_max_volumetric_speed'][3] == '29' else ['15', '15', '21', '21'])
        self.assertEqual(o['filament_colour'], [WHITE, RED])
        self.assertEqual(o['filament_ids'], ['GFL00', 'GFA00'])


def states(code):
    """Independent reader of a painted triangle: list of filament numbers in its leaves."""
    d = [int(c, 16) for c in code][::-1]; out = []

    def walk(i):
        n = d[i]; i += 1
        kids = n % 4
        if kids:
            for _ in range(kids + 1):
                i = walk(i)
            return i
        if n // 4 == 3:
            out.append(d[i] + 3); return i + 1
        out.append(n // 4); return i
    assert walk(0) == len(d)
    return out


def paint(rng, depth=0):
    """A random painted triangle, nibbles in reading order."""
    if depth < 4 and rng.random() < 0.5:
        k = rng.randint(1, 3)
        return [rng.randint(0, 2) * 4 + k] + sum((paint(rng, depth + 1) for _ in range(k + 1)), [])
    s = rng.randint(0, 8)
    return [s * 4] if s < 3 else [12, s - 3]


class Painted(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(3)
        self.codes = [''.join(f'{x:X}' for x in reversed(paint(self.rng))) for _ in range(300)]

    def test_changing_nothing_changes_nothing(self):
        for c in self.codes:
            self.assertEqual(F.repaint(c, {}), c)

    def test_every_leaf_moves_and_no_other(self):
        m = {4: 2, 2: 1, 1: 5}
        for c in self.codes:
            self.assertEqual(states(F.repaint(c, m)), [m.get(s, s) for s in states(c)])


class Merging(unittest.TestCase):
    def test_moves_parts_paint_ranges_and_settings(self):
        d = tempfile.mkdtemp()
        try:
            a, b = os.path.join(d, 'a.3mf'), os.path.join(d, 'b.3mf')
            with zipfile.ZipFile(a, 'w') as z:
                z.writestr('Metadata/model_settings.config', '<metadata key="extruder" value="4"/><metadata key="extruder" value="1"/><metadata key="other" value="4"/>')
                z.writestr('Metadata/layer_config_ranges.xml', '<option opt_key="extruder">4</option><option opt_key="layer_height">4</option>')
                z.writestr('Metadata/project_settings.config', json.dumps({'support_filament': '4', 'wall_loops': '4', 'wall_filament': '0'}))
                z.writestr('3D/Objects/o.model', '<triangle v1="4" v2="1" v3="2" paint_color="1C"/><triangle v1="0" v2="1" v3="2" paint_color="4"/>')
                z.writestr('Metadata/plate_1.png', b'extruder="4"')
            F.merge(a, b, {4: 2})
            z = zipfile.ZipFile(b); r = lambda n: z.read(n).decode()
            self.assertEqual(r('Metadata/model_settings.config'), '<metadata key="extruder" value="2"/><metadata key="extruder" value="1"/><metadata key="other" value="4"/>')
            self.assertEqual(r('Metadata/layer_config_ranges.xml'), '<option opt_key="extruder">2</option><option opt_key="layer_height">4</option>')
            self.assertEqual(json.loads(r('Metadata/project_settings.config')), {'support_filament': '2', 'wall_loops': '4', 'wall_filament': '0'})
            self.assertEqual(r('3D/Objects/o.model'), '<triangle v1="4" v2="1" v3="2" paint_color="8"/><triangle v1="0" v2="1" v3="2" paint_color="4"/>')
            self.assertEqual(r('Metadata/plate_1.png'), 'extruder="4"')
        finally:
            shutil.rmtree(d)


if __name__ == '__main__':
    unittest.main()
