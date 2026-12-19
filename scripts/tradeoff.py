"""Speed, quality and strength as three sliders (0 to 100), and the search for the settings that fit them best.

What the sliders mean
  Each print gets three scores, and the sliders say how much each score counts:
      total = speed/100 * S  +  quality/100 * Q  +  strength/100 * T
  S  speed: halving the print time is worth 0.5. Time comes from slicing, reordering and gbench.
  Q  quality, 0 to 1: detail that survives (compared with the finest hot end), layer lines, surface finish.
  T  strength, 0 to 1: bending stiffness against a solid part, and how well layers bond.
  The filament counts too: layers that bond less (Bambu's own impact figures) lower T. Wrong colours and the wrong
  kind of plastic cost points whatever the sliders say, because the model asks for them.
  Only the balance between sliders matters: 100/100/100 gives the same print as 50/50/50. Asking for all
  three means a compromise; leaving one low is what lets the other two win.

  Q and T are estimates from geometry and settings, not measurements of printed parts. They are good for
  ranking settings of one model, not for saying how much load a part holds.

What is tuned
  hot end, layer height, finish (0-10: speed of visible surfaces) and body (0-10: walls, shells, infill).
"""
import math
from dataclasses import dataclass, field

KNOB = 10                   # finish and body run from 0 to 10
SLIDERS = ('speed', 'quality', 'strength')


# ---------------------------------------------------------------- sliders

def want(names):
    """'quality,speed' -> slider values: the named ones high, the rest low (pick one or two)."""
    names = [n.strip().lower() for n in names.split(',') if n.strip()]
    bad = [n for n in names if n not in SLIDERS]
    if bad or not names:
        raise ValueError('pick from ' + ', '.join(SLIDERS) + (f'; not {", ".join(bad)}' if bad else ''))
    hi, lo = {1: (90, 30), 2: (80, 15), 3: (50, 50)}[len(set(names))]
    return {s: float(hi if s in names else lo) for s in SLIDERS}


# ---------------------------------------------------------------- what a point means in settings

@dataclass(frozen=True, order=True)
class Point:
    nozzle: float
    layer: float
    finish: int             # 0 fast and rough ... 10 slow and even
    body: int               # 0 light ... 10 solid


def between(a, b, t):
    """Geometric step from a (t = 0) to b (t = 1)."""
    return a * (b / a) ** t


def body_preset(sliders, requested):
    """Resolve the relative priorities, including explicit numeric sliders."""
    if requested != 'auto':
        return requested
    strength = sliders['strength']
    other = max(sliders['speed'], sliders['quality'])
    if strength >= 2 * other and strength > 0:
        return 'solid'
    if strength >= other and strength > min(sliders['speed'], sliders['quality']):
        return 'functional'
    return 'standard'


def settings(p, lw_outer, lw_inner, max_speed=500, max_accel=20000, preset='standard'):
    """Bambu Studio settings for a point. Line widths come from the hot end's process preset."""
    f, b = p.finish / KNOB, p.body / KNOB
    shell = 0.8 + 1.8 * b                                         # wall thickness in mm, the same on every hot end
    walls = max(2, 1 + math.ceil((shell - lw_outer) / lw_inner - 0.15))
    skin = 0.6 + 1.0 * b
    top = max(3, math.ceil((skin + 0.3 * f) / p.layer - 0.05))    # a little more on top hides the infill
    bottom = max(2, math.ceil(skin / p.layer - 0.05))
    infill = min(100, round(between(10, 100, b)))
    s = {
        'layer_height': f'{p.layer:g}',
        'wall_loops': str(walls), 'sparse_infill_density': f'{infill}%',
        'top_shell_layers': str(top), 'bottom_shell_layers': str(bottom), 'top_shell_thickness': f'{skin:.2g}', 'bottom_shell_thickness': '0',
        'outer_wall_speed': f'{min(max_speed, round(between(300, 60, f))):g}',
        'outer_wall_acceleration': f'{min(max_accel, round(between(10000, 2000, f), -2)):g}',
        'top_surface_speed': f'{min(max_speed, round(between(300, 100, f))):g}',
        'top_surface_acceleration': f'{min(max_accel, round(between(10000, 2000, f), -2)):g}',
        'bridge_speed': f'{round(between(100, 50, min(1, 2 * f))):g}',
        # never visible, so always quick
        'inner_wall_speed': f'{min(max_speed, 300)}', 'sparse_infill_speed': f'{min(max_speed, 300)}', 'internal_solid_infill_speed': f'{min(max_speed, 300)}',
        'enable_prime_tower': '0',
    }
    if preset != 'standard':
        solid = preset == 'solid'
        s['wall_loops'] = str(max(walls, 6 if solid else 4))
        infill = 100 if solid else max(40, infill)
        s['sparse_infill_density'] = f'{infill}%'
        s['outer_wall_speed'] = f"{min(float(s['outer_wall_speed']), 50 if solid else 80):g}"
    if infill == 100:
        s['sparse_infill_pattern'] = 'alignedrectilinear'
    return s


# ---------------------------------------------------------------- scores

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
    finish = p.finish / KNOB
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


def speed(seconds, ref=3600.0):
    return 0.5 * math.log2(ref / seconds)


@dataclass
class Result:
    point: Point
    seconds: float = 0.0
    kept: float = 1.0                   # detail kept, against the finest hot end
    ok: bool = True
    why: str = None
    lost: str = None                    # what of the model this hot end cannot draw, if that is a lot
    settings: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)
    q: float = 0.0
    t: float = 0.0
    # what the filaments and the swaps they need do to it; see swaps.py
    colour: float = 1.0                 # 1: every colour is right, 0: nothing like the model
    bond: float = 1.0                   # how well its layers hold together, against PLA Basic
    misfit: float = 0.0                 # cost of being another kind of plastic than the model was made for
    swaps: int = 0                      # parts to change on the printer first
    swap_s: float = 0.0                 # and how long that takes
    against: float = None               # seconds the print takes without swapping anything, if known

    def score(self, shape):
        self.q = quality(self.point, shape, self.kept)
        self.t = strength(self.point, shape, self.settings) * self.bond
        return self


COLOUR = 0.8        # what entirely wrong colours cost
BOTHER = 0.03       # every swap has to be worth at least this much (about 4% of the time, or 3 points of quality)


def effective(r):
    """Print time for comparing. The minutes spent swapping eat into the time a swap saves, so swapping for 10 minutes to
    save 5 does not pay; they are not held against a print that takes longer anyway because it is better."""
    return r.seconds if r.against is None else min(max(r.seconds, r.against), r.seconds + r.swap_s)


def total(r, w):
    # a slider at 0 still breaks ties, so anything that costs nothing is taken
    v = lambda k: max(w[k], 1) / 100
    return v('speed') * speed(effective(r)) + v('quality') * r.q + v('strength') * r.t - max(w.values()) / 100 * (COLOUR * (1 - r.colour) + r.misfit + BOTHER * r.swaps)


def best(results, w):
    ok = [r for r in results if r.ok]
    return max(ok, key=lambda r: (total(r, w), -r.seconds)) if ok else None


def front(results):
    """Results that nothing else beats on time, quality and strength at once, fastest first."""
    ok = [r for r in results if r.ok]
    beaten = lambda r: any(o is not r and o.seconds <= r.seconds and o.q >= r.q and o.t >= r.t and (o.seconds < r.seconds or o.q > r.q or o.t > r.t) for o in ok)
    return sorted((r for r in ok if not beaten(r)), key=lambda r: r.seconds)


# ---------------------------------------------------------------- search

def start(w, layers):
    """First guess for each hot end. layers: {nozzle: [heights, finest first]}"""
    lean = lambda k: max(w[k], 1) / (max(w[k], 1) + max(w['speed'], 1))
    f, b = round(KNOB * lean('quality')), round(KNOB * 0.7 * lean('strength'))
    out = []
    for n, hs in layers.items():
        i = round((len(hs) - 1) * (1 - lean('quality')))
        out.append(Point(n, hs[i], f, b))
    return out


def neighbours(p, hs, step):
    i = hs.index(p.layer)
    out = [Point(p.nozzle, hs[j], p.finish, p.body) for j in (i - 1, i + 1) if 0 <= j < len(hs)]
    for d in (-step, step):
        out.append(Point(p.nozzle, p.layer, max(0, min(KNOB, p.finish + d)), p.body))
        out.append(Point(p.nozzle, p.layer, p.finish, max(0, min(KNOB, p.body + d))))
    return [q for q in dict.fromkeys(out) if q != p]


def search(w, layers, measure, budget=60, stop=lambda: False, log=lambda s: None, first=None, floor=-math.inf):
    """Walk uphill from a first guess on every hot end at once, with shrinking steps.
    Time jumps with layer height, as that decides how many layers need a filament change, so every height gets a look.
    measure([Point]) -> [Result] (scored). `first`: points to start from, if a good guess is known.
    `floor`: a total that is already in hand, so hot ends far below it are dropped. Returns every result measured."""
    seen, centre, step = {}, {}, 3

    def look(points):
        new = [p for p in dict.fromkeys(points) if p not in seen][:max(0, budget - len(seen))]
        for p, r in zip(new, measure(new) if new else []):
            seen[p] = r
    look(first or start(w, layers))
    for n in layers:
        r = best([r for r in seen.values() if r.point.nozzle == n], w)
        if r:
            centre[n] = r
    if not centre:          # the first guess broke a limit everywhere; try the careful end of each hot end
        look([Point(n, hs[len(hs) // 2], KNOB, 3) for n, hs in layers.items()])
        centre = {n: r for n in layers if (r := best([r for r in seen.values() if r.point.nozzle == n], w))}
    def prune(margin):      # drop hot ends that are clearly behind
        top = max([total(r, w) for r in centre.values()] + [floor])
        for n, r in list(centre.items()):
            if total(r, w) < top - margin * max(w.values()) / 100:
                del centre[n]
    every_height = lambda: look([] if stop() else [Point(n, h, r.point.finish, r.point.body) for n, r in centre.items() for h in layers[n]])
    prune(0.3)
    every_height()
    while centre and len(seen) < budget and not stop():
        look([q for n, r in centre.items() for q in neighbours(r.point, layers[n], step)])
        moved = False
        for n, r in list(centre.items()):
            b = best([x for x in seen.values() if x.point.nozzle == n], w)
            if b is not r:
                centre[n] = b; moved = True
        prune(0.12)
        log(f'{len(seen)} settings tried')
        if not moved:
            if step == 1:
                n = len(seen)
                every_height()      # once more, around where it ended up
                if len(seen) == n or all(best([x for x in seen.values() if x.point.nozzle == k], w) is r for k, r in centre.items()):
                    break
                continue
            step = max(1, step - 1) if step > 2 else 1
    return list(seen.values())
