import itertools, random, unittest
import helpers
from helpers import shop
import autoprint as ap
import config
import filaments as F
import swaps
import tradeoff as T

CARD, SHARE = ['#F7F7F5', '#171717', '#D8292F'], [0.95, 0.03, 0.02]
EVEN = dict(speed=50, quality=50, strength=50)


def on(cfg):
    l = cfg['loaded']
    return {'slots': [F.spool(cfg['filaments'][i], k) for k, i in l['slots'].items() if i], 'hotend': l['hotend'], 'plate': l['plate'], 'warnings': [], 'source': 'config.toml'}


def end(cfg, n):
    return next(h for h in cfg['hotends'] if h['diameter'] == n)


def pick(model, cfg, n=0.4, sliders=EVEN, decline=(), before=None):
    r = swaps.best_pick(model, on(cfg), cfg, end(cfg, n), sliders, swaps.Declined(decline, cfg), before)
    return r and [(s['slot'], s['id']) for s in r[0]]


def now(model, cfg):
    l = on(cfg)
    r, makeshift = swaps.loaded_pick(model, l['slots'], [end(cfg, l['hotend'])], l['plate'])
    return r['pick'], makeshift


@unittest.skipUnless(helpers.PROFILES, 'needs Bambu Studio')
class Choosing(unittest.TestCase):
    def test_white_is_suggested_for_a_white_card_where_the_clear_spool_was(self):
        c = shop(); m = swaps.Model(CARD, SHARE, ['PLA'])
        b, _ = now(m, c)
        self.assertEqual([s['id'] for s in b], ['clear', 'black', 'red'])
        p = pick(m, c, before=b)
        self.assertIn(p[0], (('A4', 'white'), ('A4', 'fast-white')))
        self.assertEqual(p[1:], [('A2', 'black'), ('A1', 'red')])

    def test_the_fast_white_for_speed_the_tough_white_for_strength(self):
        c = shop(); m = swaps.Model(CARD, SHARE, ['PLA'])
        self.assertEqual(pick(m, c, sliders=T.want('speed'))[0][1], 'fast-white')
        self.assertEqual(pick(m, c, sliders=T.want('strength'))[0][1], 'white')

    def test_nothing_is_swapped_when_the_right_things_are_loaded(self):
        c = shop(load={'A4': 'white'})
        for s in (EVEN, T.want('speed'), T.want('quality'), T.want('strength'), T.want('quality,speed')):
            self.assertEqual(pick(swaps.Model(CARD, SHARE, ['PLA']), c, sliders=s), [('A4', 'white'), ('A2', 'black'), ('A1', 'red')])
            self.assertTrue(pick(swaps.Model([None], [1]), c, sliders=s)[0][1] in ('white', 'black', 'red'))

    def test_gold_is_not_printed_in_red_because_red_is_faster(self):
        for s in (EVEN, T.want('speed'), T.want('quality,speed')):
            self.assertEqual([i for _, i in pick(swaps.Model(['#F4EE2A', '#E5B03D'], [.5, .5]), shop(), sliders=s)], ['yellow', 'gold'])

    def test_a_spool_is_not_swapped_for_one_that_is_as_wrong(self):
        c = shop(filaments=[x for x in helpers.SHELF if x['id'] != 'slate'] + [helpers.fila('bronze', hex='#847D48')])
        self.assertNotIn('bronze', [i for _, i in pick(swaps.Model(CARD + ['#777C80'], [.965, .02, .01, .005], ['PLA']), c)])

    def test_the_users_example(self):
        """Only TPU on a 0.2 mm hot end: not something Bambu supports, and worth changing."""
        c = shop(load={'hotend': 0.2, 'A1': '', 'A2': '', 'A3': '', 'A4': '', 'EXT': 'flex'}); m = swaps.Model([None], [1])
        b, makeshift = now(m, c)
        self.assertEqual(([s['id'] for s in b], makeshift), (['flex'], True))
        (slot, i), = pick(m, c, 0.6)
        self.assertNotEqual(i, 'flex'); self.assertEqual(slot, 'A1')
        self.assertEqual(pick(m, c, 0.6, decline=['filament']), [('EXT', 'flex')])

    def test_a_material_the_user_needs(self):
        m = swaps.Model([None], [1], ['TPU'], True)
        self.assertEqual(pick(m, shop()), [('EXT', 'flex')], 'never in the AMS')
        self.assertEqual(now(m, shop())[0][0]['type'], 'PLA')
        c = shop(load={'hotend': 0.2, 'EXT': 'flex'})
        b, makeshift = now(m, c)
        self.assertEqual((b[0]['id'], makeshift), ('flex', True), 'asked for and loaded: try, though Bambu has no settings')

    def test_tpu_cannot_take_part_in_colour_changes(self):
        self.assertNotIn('flex', [i for _, i in pick(swaps.Model(['#0072CE', '#000000'], [.5, .5]), shop())])

    def test_support_material_and_carbon_on_a_soft_nozzle_are_never_used(self):
        for n, s, w in itertools.product((0.2, 0.4, 0.6), (EVEN, T.want('speed')), ('#FFFFFF', '#000000')):
            p = pick(swaps.Model([w], [1]), shop(), n, s)
            self.assertNotIn('support', [i for _, i in p])
            if n == 0.2:
                self.assertNotIn('carbon', [i for _, i in p])
        c = shop(load={'hotend': 0.2, 'A1': 'carbon', 'A2': '', 'A3': '', 'A4': ''})
        with self.assertRaisesRegex(F.NoFilament, 'wear out'):
            now(swaps.Model([None], [1]), c)

    def test_a_plate_the_filament_must_not_be_used_on(self):
        c = shop(plates=['Engineering Plate', 'High Temp Plate'], load={'plate': 'Engineering Plate'}); m = swaps.Model(CARD, SHARE, ['PLA'])
        with self.assertRaisesRegex(F.NoFilament, 'Engineering'):
            now(swaps.Model(['#FFFFFF'], [1]), dict(c, loaded=dict(c['loaded'], slots={'A1': 'red'})))
        r = lambda *no: swaps.best_pick(m, on(c), c, end(c, 0.4), EVEN, swaps.Declined(no, c))
        self.assertEqual(r()[1], 'High Temp Plate')
        self.assertTrue(r('plate') is None or r('plate')[0][0]['type'] == 'ABS')

    def test_the_reason_why_the_material_the_user_asked_for_is_not_used(self):
        c = shop(plates=['Engineering Plate', 'High Temp Plate'], load={'plate': 'Engineering Plate'}); m = swaps.Model([None], [1], ['PLA'], True)
        why = lambda plate: swaps.why_not_asked(m, on(c)['slots'], end(c, 0.4), plate)
        self.assertIn('must not be printed on the Engineering Plate', ' '.join(why('Engineering Plate')))
        self.assertEqual(why('High Temp Plate'), [])

    def test_random_shelves(self):
        """Whatever is owned, loaded and declined: one kind per print, spools where they fit, nothing declined is touched."""
        rng = random.Random(7); ids = [x['id'] for x in helpers.SHELF]
        for _ in range(150):
            load = {s: rng.choice(ids + ['']) for s in ('A1', 'A2', 'A3', 'A4')}
            load['EXT'] = rng.choice(['', 'flex'])
            c = shop(load=load, filaments=helpers.SHELF)
            n = rng.randint(1, 5); m = swaps.Model(['#%06X' % rng.randrange(1 << 24) for _ in range(n)], [1 / n] * n, rng.choice([[], ['PLA'], ['ABS'], ['PETG']]))
            no = rng.choice([[], ['A1'], ['A1', 'A3'], ['filament'], ['white'], ['EXT']])
            size = rng.choice((0.2, 0.4, 0.6))
            r = swaps.best_pick(m, on(c), c, end(c, size), dict(speed=rng.randint(0, 100), quality=rng.randint(0, 100), strength=rng.randint(1, 100)), swaps.Declined(no, c))
            if not r:
                continue
            p = r[0]
            self.assertEqual(len(p), n)
            self.assertEqual(len({F.kind(s['type']) for s in p}), 1)
            by_slot = {}
            for s in p:
                self.assertEqual(by_slot.setdefault(s['slot'], s['id']), s['id'], 'one spool per slot')
                self.assertTrue(F.in_ams(s) or s['slot'] == 'EXT')
                self.assertTrue(n == 1 or s['slot'] != 'EXT')
                F.usable(s, end(c, size), [r[1]])
                if s['new']:
                    self.assertNotIn(s['slot'], no); self.assertNotIn('filament', no); self.assertNotIn(s['id'], no)
                else:
                    self.assertEqual(load[s['slot']], s['id'])

    def test_tpu_in_the_ams_is_moved_to_the_external_holder(self):
        c = shop(load={'A1': 'flex', 'A2': '', 'A3': '', 'A4': ''}); m = swaps.Model([None], [1], ['TPU'], True)
        with self.assertRaisesRegex(F.NoFilament, 'external'):
            now(m, c)
        self.assertEqual(pick(m, c), [('EXT', 'flex')])


class ColourWishes(unittest.TestCase):
    """A white box must not be offered black filament."""
    SLIDERS = (EVEN, T.want('speed'), T.want('quality'), T.want('strength'))
    WHITE = F.colour('white')

    def test_a_white_box_is_only_ever_offered_white(self):
        c = shop(); box = swaps.Model([self.WHITE], [1])
        for s in self.SLIDERS:
            self.assertIn(pick(box, c, sliders=s)[0][1], ('white', 'fast-white'))

    def test_with_no_white_owned_nothing_wrong_is_offered(self):
        c = shop(filaments=[x for x in helpers.SHELF if 'white' not in x['id']]); box = swaps.Model([self.WHITE], [1])
        for s in self.SLIDERS:
            r = swaps.best_pick(box, on(c), c, end(c, 0.4), s, swaps.Declined((), c), None)
            self.assertFalse(any(x.get('new') for x in r[0]), r[0])
            self.assertEqual(swaps.wrong(box, r[0]), [0])
        spool, fits = swaps.nearest(self.WHITE, c, on(c))
        self.assertFalse(fits)
        self.assertIn('no white', ap.not_owned(box, on(c), c)[0])

    def test_when_colours_do_not_matter(self):
        c = shop()
        anything = swaps.Model([None], [1])
        for s in self.SLIDERS:
            b, _ = now(anything, c)
            self.assertEqual(swaps.wrong(anything, b), [])
        # strength: nothing clearly stronger than the PLA already loaded, so no spool is changed
        r = swaps.best_pick(anything, on(c), c, end(c, 0.4), T.want('strength'), swaps.Declined((), c), None)
        self.assertFalse(any(x.get('new') for x in r[0]), r[0])
        # parts drawn in two colours still look different
        two = swaps.Model([None, None], [.9, .1], drawn=['#FFFFFF', '#000000'])
        b, _ = now(two, c)
        self.assertNotEqual(b[0]['colour'], b[1]['colour'])

    def test_what_is_asked_for(self):
        import types
        own, drawn = [F.NAMED['white'], None], [F.NAMED['white'], '#000000']
        def wishes(colours, default='match', files=()):
            return ap.wishes(types.SimpleNamespace(colours=colours, copies=None), {'colours': default}, list(files), own, drawn, [0, 1])
        self.assertEqual(wishes(None)[0], own)
        self.assertEqual(wishes('any')[0], [None, None])
        self.assertEqual(wishes(None, 'any')[0], [None, None])
        self.assertEqual(wishes('match', 'any')[0], own, 'asked for this once')
        self.assertEqual(wishes(None, 'any', [('a.stl', own[0]), ('b.stl', None)])[0], own, 'a colour given with the file still counts')
        named = [F.colour('red'), None]
        self.assertEqual(wishes(named), (named, [F.colour('red'), '#000000']))
        with self.assertRaisesRegex(ap.Failed, '2'):
            wishes([F.colour('red')])

    def test_right_colours_come_before_a_better_score(self):
        from types import SimpleNamespace as R
        def result(q, wrong=(), lost=None):
            return T.Result(T.Point(0.4, 0.2, 2, 0), 1000, q=q, t=q, lost=lost)
        def with_rack(r, wrong=()):
            r.rack = R(wrong=list(wrong)); return r
        good, pretty, coarse = with_rack(result(10)), with_rack(result(99), [0]), with_rack(result(99, lost='text'))
        self.assertIs(ap.winner([pretty, coarse, good], EVEN), good)
        self.assertIs(ap.winner([pretty, coarse], EVEN), pretty, 'a wrong colour is better than missing text')
        self.assertIsNone(ap.winner([], EVEN))


class Worth(unittest.TestCase):
    R = staticmethod(lambda s, q=.5, t=.5, **k: T.Result(T.Point(0.4, 0.2, 5, 5), s, q=q, t=t, **k))

    def test_swapping_ten_minutes_to_save_five_does_not_pay(self):
        base = self.R(3600)
        for saved, better in ((300, False), (1800, True)):
            r = self.R(3600 - saved, swaps=1, swap_s=600, against=3600)
            self.assertEqual(T.best([base, r], T.want('speed')) is r, better, saved)

    def test_swap_time_is_not_held_against_a_better_print(self):
        a, b = self.R(3700, swap_s=0, against=3600), self.R(3700, swap_s=900, against=3600)
        self.assertEqual(T.total(a, EVEN), T.total(b, EVEN))

    def test_a_swap_that_changes_nothing_is_not_suggested(self):
        base = self.R(3600); self.assertIs(T.best([self.R(3600, swaps=1, swap_s=0, against=3600), base], EVEN), base)

    def test_wrong_colours_and_weak_layers_cost(self):
        p = T.Point(0.4, 0.2, 5, 5)
        r = lambda **k: T.Result(p, 100, **k).score(0.6, 0.5)
        for w in (EVEN, T.want("speed"), T.want("strength"), T.want("quality")):
            self.assertLess(T.total(r(colour=0.5), w), T.total(r(), w) - 0.1, 'the model asks for its colours, whatever the sliders say')
        self.assertLess(r(bond=0.8).t, r().t); self.assertEqual(r(bond=0.8).q, r().q)
        self.assertLess(T.total(r(misfit=0.25), EVEN), T.total(r(), EVEN))


@unittest.skipUnless(helpers.PROFILES, 'needs Bambu Studio')
class Asking(unittest.TestCase):
    def test_declined(self):
        c = shop(); D = lambda *w: swaps.Declined(w, c)
        self.assertTrue(D('all').hotend(0.4) and D('all').filament('white') and D('all').plate() and D('all').slot('A1'))
        self.assertTrue(D('0.4').hotend(0.4)); self.assertFalse(D('0.4').hotend(0.2)); self.assertFalse(D('hotend').filament())
        self.assertTrue(D('white').filament('white')); self.assertFalse(D('white').filament('red')); self.assertFalse(D('white').filament())
        self.assertTrue(D('a4, plate').slot('A4') and D('A4,plate').plate())
        with self.assertRaises(config.ConfigError):
            D('nozle')

    def test_what_changes_and_what_to_do(self):
        c = shop(plates=['High Temp Plate', 'Cool Plate']); l = on(c)
        p = [dict(F.spool(c['filaments']['white'], 'A4'), new=True, replaces='PolyLite PLA clear'), dict(F.spool(c['filaments']['red'], 'A1'), new=False)]
        ch = swaps.changes(p, 0.4, 'Cool Plate', l, c['swap_minutes'])
        self.assertEqual([x['use'] for x in ch], ['hotend=0.4', 'plate=Cool Plate', 'A4=white'])
        self.assertEqual([x['minutes'] for x in ch], [10, 1, 2])
        todo = swaps.steps(ch)
        self.assertIn("printer's screen", todo[0]); self.assertIn('slot A4 (now: PolyLite PLA clear)', todo[2])
        self.assertEqual(swaps.changes(p[1:], 0.6, 'High Temp Plate', l, c['swap_minutes']), [])
        self.assertEqual(config.changes([','.join(x['use'] for x in ch)]), {'hotend': 0.4, 'plate': 'Cool Plate', 'A4': 'white'})

    def test_the_command_for_yes(self):
        import shlex
        cmd = swaps.command(['my model.stl', '--use', 'A1=red', '--want', 'speed', '--decline=plate', '--open'], ['hotend=0.4', 'plate=Cool Plate'])
        self.assertEqual(shlex.split(cmd), ['python3', 'scripts/autoprint.py', 'my model.stl', '--want', 'speed', '--use', 'hotend=0.4,plate=Cool Plate', '--decline', 'all', '--open'])

    def test_where_new_spools_go(self):
        c = shop(load={'A3': ''}); m = swaps.Model(['#FFFFFF'], [1])
        self.assertEqual(pick(m, c)[0][0], 'A3', 'an empty slot first')
        self.assertNotEqual(pick(m, c, decline=['A3'])[0][0], 'A3')
        self.assertEqual(pick(m, shop(load={'A1': '', 'A2': '', 'A3': '', 'A4': ''}))[0][0], 'A1')


if __name__ == '__main__':
    unittest.main()
