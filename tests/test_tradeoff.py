import itertools, random, unittest
import helpers
import tradeoff as T
from dataclasses import dataclass
from tradeoff import Point

LAYERS = {0.2: [0.06, 0.08, 0.1, 0.12, 0.14], 0.4: [0.08, 0.12, 0.16, 0.2, 0.24, 0.28], 0.6: [0.18, 0.24, 0.3, 0.36, 0.42]}
W = {0.2: 0.22, 0.4: 0.42, 0.6: 0.62}


# The scores of a pretend print, from its settings. Real scores come from gbench, which needs a slice (tests/test_faults.py).
@dataclass
class Shape:
    """What matters about the model: share of its surface that is upright or sloped (0 to 1), and its thickness in mm."""
    upright: float = 0.5
    sloped: float = 0.0
    thickness: float = 10.0

    @property
    def relief(self):
        return min(1.0, 0.5 * self.upright + self.sloped)


clamp = lambda x, a=0.0, b=1.0: max(a, min(b, x))


def quality(p, shape, kept=1.0):
    """`kept`: share of the model's details (text, edges, small shapes) that survive, against the finest hot end."""
    detail = clamp((kept - 0.5) / 0.5) ** 1.5 * (1 - 0.15 * (p.nozzle - 0.2) / 0.4)
    lines = clamp(1 - (p.layer - 0.06) / 0.36)
    finish = p.finish / T.KNOB
    w_lines = 0.35 * shape.relief * 2
    return (0.5 * detail + w_lines * lines + 0.2 * finish) / (0.7 + w_lines)


def strength(p, shape, s):
    """`s`: the settings of the point (walls, shells, infill)."""
    wall = int(s['wall_loops']) * p.nozzle * 1.08
    skin = (int(s['top_shell_layers']) + int(s['bottom_shell_layers'])) / 2 * p.layer
    side = clamp(shape.upright + shape.sloped)
    shell = wall * side + skin * (1 - side)
    core = (1 - clamp(2 * shell / max(shape.thickness, 0.1))) ** 3        # bending: the outside carries most of the load
    solid = float(s['sparse_infill_density'].rstrip('%')) / 100
    section = 1 - core * (1 - solid ** 1.5)
    bond = 1 - 0.3 * clamp((p.layer / p.nozzle - 0.4) / 0.35)             # thick layers are pressed together less
    return section * bond


SHAPES = {'flat card': Shape(0.1, 0.0, 2.0), 'box': Shape(0.6, 0.0, 15.0), 'figurine': Shape(0.3, 0.6, 12.0), 'thin cup': Shape(0.9, 0.05, 3.0)}


def made(p, shape, detail):
    """A pretend print: time from how much plastic goes where and how fast, detail lost on wide hot ends."""
    s = T.settings(p, W[p.nozzle], W[p.nozzle])
    flow = {0.2: 2, 0.4: 15, 0.6: 20}[p.nozzle]
    area, vol = 12000, 12000 * shape.thickness / 2
    wall = min(vol * 0.9, area * int(s['wall_loops']) * W[p.nozzle])
    outer = area * W[p.nozzle]
    speed = min(float(s['outer_wall_speed']), flow / (W[p.nozzle] * p.layer))
    inside = (wall - min(wall, outer)) + (vol - wall) * float(s['sparse_infill_density'][:-1]) / 100
    sec = 400 + outer / (speed * W[p.nozzle] * p.layer) * 1.3 + inside / min(flow, 250 * W[p.nozzle] * p.layer)
    kept = 1 - detail * (p.nozzle - 0.2) - 0.1 * detail * (p.layer / 0.42)
    return T.Result(p, sec, kept, settings=s).score(quality(p, shape, kept), strength(p, shape, s))


def grid(shape, detail):
    return [made(Point(n, h, f, b), shape, detail) for n, hs in LAYERS.items() for h in hs for f in range(11) for b in range(11)]


GRIDS = {(k, d): grid(s, d) for k, s in SHAPES.items() for d in (0.1, 0.8)}


def w(s, q, t):
    return dict(speed=s, quality=q, strength=t)


class Sliders(unittest.TestCase):
    """On every combination of settings, so these hold exactly, not just mostly."""

    def test_raising_a_slider_never_makes_its_own_score_worse(self):
        get = {'speed': lambda r: -r.seconds, 'quality': lambda r: r.q, 'strength': lambda r: r.t}
        for g in GRIDS.values():
            for k in T.SLIDERS:
                for others in ((20, 20), (50, 50), (20, 80), (90, 60)):
                    last = None
                    for v in range(5, 101, 5):
                        s = dict(zip([x for x in T.SLIDERS if x != k], others), **{k: v})
                        now = get[k](T.best(g, s))
                        if last is not None:
                            self.assertGreaterEqual(now, last - 1e-9, (k, v, others))
                        last = now

    def test_it_is_a_spectrum_not_three_presets(self):
        for name, g in GRIDS.items():
            seen = {T.best(g, w(v, 100 - v, 40)).point for v in range(0, 101, 2)}
            self.assertGreaterEqual(len(seen), 6, name)     # a thin card has the fewest useful steps

    def test_only_the_balance_counts(self):
        for g in GRIDS.values():
            for a in (w(100, 60, 20), w(90, 90, 90), w(30, 80, 50)):
                self.assertEqual(T.best(g, a).point, T.best(g, {k: v / 2 for k, v in a.items()}).point)

    def test_extremes(self):
        for g in GRIDS.values():
            self.assertLessEqual(T.best(g, w(100, 0, 0)).seconds, 1.06 * min(r.seconds for r in g))
            self.assertGreater(T.best(g, w(0, 100, 0)).q, 0.97 * max(r.q for r in g))
            self.assertGreater(T.best(g, w(0, 0, 100)).t, 0.97 * max(r.t for r in g))

    def test_pick_two_gives_up_the_third(self):
        for g in GRIDS.values():
            even = T.best(g, w(50, 50, 50))
            self.assertLessEqual(T.best(g, T.want('quality,speed')).t, even.t + 1e-9)
            self.assertGreaterEqual(T.best(g, T.want('quality,strength')).seconds, even.seconds - 1e-9)
            self.assertLessEqual(T.best(g, T.want('speed,strength')).q, even.q + 1e-9)

    def test_free_improvements_are_taken_even_at_zero(self):
        p = Point(0.4, 0.2, 5, 2)
        a, b = T.Result(p, 100, q=.5, t=.5), T.Result(p, 100, q=.5, t=.6)
        self.assertIs(T.best([a, b], w(100, 0, 0)), b)

    def test_want(self):
        self.assertEqual(T.want('speed, quality,strength'), w(50, 50, 50))
        self.assertGreater(T.want('quality')['quality'], T.want('quality,speed')['quality'])
        for bad in ('', 'fast', 'speed,cheap'):
            with self.assertRaises(ValueError):
                T.want(bad)


class Settings(unittest.TestCase):
    def test_each_knob_moves_only_its_own_side(self):
        body = {'wall_loops', 'sparse_infill_density', 'bottom_shell_layers', 'top_shell_thickness', 'sparse_infill_pattern'}
        for n, hs in LAYERS.items():
            a = T.settings(Point(n, hs[2], 3, 4), W[n], W[n])
            b = T.settings(Point(n, hs[2], 3, 9), W[n], W[n])
            c = T.settings(Point(n, hs[2], 8, 4), W[n], W[n])
            self.assertLessEqual({k for k in b if b[k] != a.get(k)}, body | {'top_shell_layers'})
            self.assertFalse({k for k in c if c[k] != a.get(k)} & body)

    def test_monotone(self):
        num = lambda s, k: float(s[k].rstrip('%'))
        for n, hs in LAYERS.items():
            for h in hs:
                rows = [T.settings(Point(n, h, 5, b), W[n], W[n]) for b in range(11)]
                for k in ('wall_loops', 'sparse_infill_density', 'top_shell_layers', 'bottom_shell_layers'):
                    v = [num(r, k) for r in rows]; self.assertEqual(v, sorted(v))
                rows = [T.settings(Point(n, h, f, 5), W[n], W[n]) for f in range(11)]
                for k in ('outer_wall_speed', 'outer_wall_acceleration', 'top_surface_speed', 'bridge_speed'):
                    v = [num(r, k) for r in rows]; self.assertEqual(v, sorted(v, reverse=True))

    def test_never_faster_than_the_machine(self):
        for f, b in itertools.product(range(11), range(11)):
            s = T.settings(Point(0.4, 0.2, f, b), 0.42, 0.45, max_speed=180, max_accel=4000)
            self.assertTrue(all(float(v) <= 180 for k, v in s.items() if k.endswith('_speed')), s)
            self.assertTrue(all(float(v) <= 4000 for k, v in s.items() if k.endswith('_acceleration')), s)

    def test_always_a_printable_minimum(self):
        for n, hs in LAYERS.items():
            for h in hs:
                s = T.settings(Point(n, h, 0, 0), W[n], W[n])
                self.assertGreaterEqual(int(s['wall_loops']), 2)
                self.assertGreaterEqual(int(s['top_shell_layers']), 3)
                self.assertGreaterEqual(int(s['sparse_infill_density'][:-1]), 10)

    def test_same_strength_level_means_the_same_shell_on_every_hot_end(self):
        for b in range(11):
            t = [int(T.settings(Point(n, LAYERS[n][2], 5, b), W[n], W[n])['wall_loops']) * W[n] for n in LAYERS]
            self.assertLess(max(t) - min(t), 0.75)


class Scores(unittest.TestCase):
    def test_bounds(self):
        for g in GRIDS.values():
            self.assertTrue(all(0 <= r.q <= 1 and 0 <= r.t <= 1 for r in g))

    def test_quality(self):
        p, s = Point(0.4, 0.2, 5, 5), SHAPES['figurine']
        q = quality(p, s, 0.9)
        self.assertGreater(quality(p, s, 1.0), q)
        self.assertGreater(quality(Point(0.4, 0.12, 5, 5), s, 0.9), q)
        self.assertGreater(quality(Point(0.4, 0.2, 9, 5), s, 0.9), q)
        self.assertEqual(quality(Point(0.4, 0.2, 5, 9), s, 0.9), q, 'infill does not show')

    def test_layer_height_hardly_matters_on_a_flat_card(self):
        d = lambda s: quality(Point(0.4, 0.08, 5, 5), s) - quality(Point(0.4, 0.28, 5, 5), s)
        self.assertLess(d(SHAPES['flat card']), 0.25 * d(SHAPES['figurine']))

    def test_solid_is_strongest_and_thin_parts_need_less(self):
        t = lambda b, s, h=0.2: strength(Point(0.4, h, 5, b), s, T.settings(Point(0.4, h, 5, b), 0.42, 0.45))
        for s in SHAPES.values():
            v = [t(b, s) for b in range(11)]
            self.assertEqual(v, sorted(v))
        self.assertGreater(t(2, SHAPES['thin cup']), t(2, SHAPES['box']))
        self.assertGreater(t(5, SHAPES['box'], 0.16), t(5, SHAPES['box'], 0.28), 'thick layers bond less')

    def test_halving_the_time_is_worth_half_a_point(self):
        self.assertAlmostEqual(T.speed(1800) - T.speed(3600), 0.5)


class Searching(unittest.TestCase):
    def run_search(self, shape, detail, sliders, **kw):
        calls = []

        def measure(ps):
            calls.extend(ps); return [made(p, shape, detail) for p in ps]
        r = T.search(sliders, LAYERS, measure, **kw)
        return r, calls

    def test_close_to_the_best_of_all_settings(self):
        rng, gaps = random.Random(4), []
        for (k, d), g in GRIDS.items():
            for _ in range(12):
                s = w(*(rng.randint(0, 100) for _ in range(3)))
                r, _ = self.run_search(SHAPES[k], d, s, budget=45)
                gaps.append((T.total(T.best(g, s), s) - T.total(T.best(r, s), s)) / max(s.values()) * 100)
        self.assertLess(max(gaps), 0.10)
        self.assertLess(sum(gaps) / len(gaps), 0.015)

    def test_keeps_to_its_budget_and_never_repeats(self):
        for b in (3, 10, 45):
            r, calls = self.run_search(SHAPES['box'], 0.5, w(50, 50, 50), budget=b)
            self.assertLessEqual(len(r), b)
            self.assertEqual(len(calls), len(set(calls)))

    def test_only_heights_and_hot_ends_on_offer(self):
        _, calls = self.run_search(SHAPES['box'], 0.5, w(20, 90, 60))
        self.assertTrue(all(p.layer in LAYERS[p.nozzle] and 0 <= p.finish <= 10 and 0 <= p.body <= 10 for p in calls))

    def test_stops_when_told(self):
        _, calls = self.run_search(SHAPES['box'], 0.5, w(50, 50, 50), stop=lambda: True)
        self.assertEqual(len(calls), 3)

    def test_never_returns_a_rejected_setting(self):
        def measure(ps):
            return [made(p, SHAPES['box'], 0.1) if p.layer < 0.2 else T.Result(p, ok=False, why='no') for p in ps]
        r = T.search(w(100, 0, 0), LAYERS, measure)
        self.assertLess(T.best(r, w(100, 0, 0)).point.layer, 0.2)

    def test_nothing_passes(self):
        r = T.search(w(50, 50, 50), LAYERS, lambda ps: [T.Result(p, ok=False, why='no') for p in ps])
        self.assertIsNone(T.best(r, w(50, 50, 50)))

    def test_front_holds_the_choice_and_nothing_beaten(self):
        for g in GRIDS.values():
            g = random.Random(5).sample(g, 150)
            f = T.front(g)
            self.assertIn(T.best(g, w(60, 70, 30)).point, {r.point for r in f})
            for a, b in itertools.combinations(f, 2):
                self.assertFalse(a.seconds <= b.seconds and a.q >= b.q and a.t >= b.t and (a.seconds, a.q, a.t) != (b.seconds, b.q, b.t))


class Bumpy(unittest.TestCase):
    """Layer height decides how many layers need a filament change, so time jumps with it and the best height can hide
    behind a worse one. (On the boarding pass the search once stopped at 0.16 mm and missed 0.24 mm, 12 minutes faster.)"""
    LAYERS = {0.4: [0.08, 0.12, 0.16, 0.2, 0.24, 0.28], 0.6: [0.18, 0.24, 0.3, 0.36, 0.42]}

    def measure(self, jumps):
        shape = Shape()

        def one(p):
            s = T.settings(p, 0.42, 0.45)
            sec = 900 + 260 / p.layer * (1 + 0.02 * p.finish + 0.02 * p.body) + 150 * jumps[p.nozzle][self.LAYERS[p.nozzle].index(p.layer)]
            kept = 1 - 0.9 * (p.nozzle - 0.2)
            return T.Result(p, sec, kept, settings=s).score(quality(p, shape, kept), strength(p, shape, s))
        return lambda ps: [one(p) for p in ps]

    def test_finds_the_best_height_behind_a_worse_one(self):
        rng = random.Random(8)
        for _ in range(40):
            m = self.measure({n: [rng.randint(0, 12) for _ in hs] for n, hs in self.LAYERS.items()})
            w = dict(speed=rng.randint(20, 100), quality=rng.randint(20, 100), strength=rng.randint(0, 60))
            every = T.best(m([T.Point(n, h, f, b) for n, hs in self.LAYERS.items() for h in hs for f in range(T.KNOB + 1) for b in range(T.KNOB + 1)]), w)
            got = T.search(w, self.LAYERS, m, 60)
            self.assertLessEqual(len(got), 60)
            self.assertGreater(T.total(T.best(got, w), w), T.total(every, w) - 0.02, (w, every.point, T.best(got, w).point))


if __name__ == '__main__':
    unittest.main()
