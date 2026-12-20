"""Purge volumes per colour pair, the way Bambu Studio's "Flushing volumes > Auto-calc" does it.

The Bambu Studio CLI does not calculate them: projects built outside the app keep a flat 280 mm3 for
every pair, which is too little from a dark to a light filament. Ported from Bambu Studio 02.08.02.61
(FlushVolCalc.cpp, FlushVolPredictor.cpp, get_min_flush_volumes); uses the app's own measured tables.
Covers the X1C's standard dataset (nozzle_flush_dataset 0) and PLA-like filaments, not support filaments.
"""
import json, math, os
import environment

DATA = os.path.join(environment.RESOURCES, 'flush')
MAX = 900


def rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def lab(c):
    g = [(v / 255 + .055) / 1.055 if v / 255 > .04045 else None for v in c]
    r, gg, b = [(x ** 2.4 if x is not None else v / 255 / 12.92) * 100 for x, v in zip(g, c)]
    xyz = (.412453 * r + .357580 * gg + .180423 * b, .212671 * r + .715160 * gg + .072169 * b, .019334 * r + .119193 * gg + .950227 * b)
    x, y, z = (t ** (1 / 3) if t > .008856 else 7.787 * t + .137931 for t in (xyz[0] / 95.0489, xyz[1] / 100, xyz[2] / 108.884))
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


def ciede2000(c1, c2):
    (l1, a1, b1), (l2, a2, b2) = lab(c1), lab(c2)
    cm = (math.hypot(a1, b1) + math.hypot(a2, b2)) / 2
    g = .5 * (1 - math.sqrt(cm ** 7 / (cm ** 7 + 25 ** 7)))
    a1, a2 = a1 * (1 + g), a2 * (1 + g)
    p1, p2 = math.hypot(a1, b1), math.hypot(a2, b2)
    h1, h2 = (math.atan2(b, a) % math.tau if a or b else 0 for a, b in ((a1, b1), (a2, b2)))
    dh = 0 if p1 * p2 == 0 else 2 * math.sqrt(p1 * p2) * math.sin(((h2 - h1 + math.pi) % math.tau - math.pi) / 2)
    lm, pm, hs = (l1 + l2) / 2, (p1 + p2) / 2, h1 + h2
    hmn = hs if p1 * p2 == 0 else hs / 2 if abs(h1 - h2) <= math.pi else (hs + math.tau) / 2 if hs < math.tau else (hs - math.tau) / 2
    d = math.radians
    t = 1 - .17 * math.cos(hmn - d(30)) + .24 * math.cos(2 * hmn) + .32 * math.cos(3 * hmn + d(6)) - .2 * math.cos(4 * hmn - d(63))
    rt = -math.sin(2 * d(30) * math.exp(-((hmn - d(275)) / d(25)) ** 2)) * 2 * math.sqrt(pm ** 7 / (pm ** 7 + 25 ** 7))
    sl, sc, sh = 1 + .015 * (lm - 50) ** 2 / math.sqrt(20 + (lm - 50) ** 2), 1 + .045 * pm, 1 + .015 * pm * t
    x, y, z = (l2 - l1) / sl, (p2 - p1) / sc, dh / sh
    return math.sqrt(max(0, x * x + y * y + z * z + rt * y * z))


_table = None


def measured(src, dst):
    global _table
    if _table is None:
        L = open(os.path.join(DATA, 'flush_data_standard.txt')).read().splitlines()
        _table = [c for c in L[1].split()], {(a, b): float(v) for a, b, v in (l.split() for l in L[3:] if l.strip())}
    cols, vol = _table
    near = lambda c: next((k for k in cols if ciede2000(rgb(k), c) <= 5), None)
    a, b = near(src), near(dst)
    return vol.get((a, b)) if a and b else None


def hsv(c):
    r, g, b = (v / 255 for v in c)
    hi, lo = max(r, g, b), min(r, g, b)
    d = hi - lo
    h = 0 if d < .001 else 60 * math.fmod((g - b) / d, 6) if hi == r else 60 * ((b - r) / d + 2) if hi == g else 60 * ((r - g) / d + 4)
    return h, (0 if hi < .001 else d / hi), hi


def by_colour(src, dst):
    m = measured(src, dst)
    if m is not None:
        return m
    (h1, s1, v1), (h2, s2, v2) = hsv(src), hsv(dst)
    dist = min(1.2, math.hypot(math.cos(math.radians(h1)) * s1 * v1 - math.cos(math.radians(h2)) * s2 * v2,
                               math.sin(math.radians(h1)) * s1 * v1 - math.sin(math.radians(h2)) * s2 * v2))
    lum = lambda c: (c[0] * .3 + c[1] * .59 + c[2] * .11) / 255
    a, b = lum(src), lum(dst)
    if b >= a:
        light = (b - a) ** .7 * 560
    else:
        light = (a - b) * 80
        dist = min(.67 * v2 + .33 * v1, dist)
    hue = 230 * dist
    return max(60, math.sqrt(hue * hue + light * light + hue * light))   # triangle's third edge at 120 degrees


def minimum(cfg, i):
    """Nozzle volume to clear, less what the long retraction before the cut pulls back."""
    num = lambda k, j, d: float(cfg[k][j]) if k in cfg and j < len(cfg[k]) and cfg[k][j] not in ('nil', '') else d
    level = int(cfg.get('enable_long_retraction_when_cut') or 0)
    back = num('retraction_distances_when_cut', 0, 18) if level and num('long_retractions_when_cut', 0, 0) else 0
    if not num('filament_long_retractions_when_cut', i, 0):
        back = 0
    elif level == 2:
        back = num('filament_retraction_distances_when_cut', i, num('retraction_distances_when_cut', 0, 18))
    return int(num('nozzle_volume', 0, 107) - math.pi * 1.75 ** 2 / 4 * int(back))


def matrix(cfg):
    """N x N purge volumes (mm3) as strings, row = filament being unloaded."""
    cols = [rgb(c) for c in cfg['filament_colour']]
    ids = cfg.get('filament_ids') or [''] * len(cols)
    pairs = {(p['from'], p['to']): p['purge'] for p in json.load(open(os.path.join(DATA, 'flush_data_material_pair.json')))['pairs']}
    out = []
    for i, a in enumerate(cols):
        for j, b in enumerate(cols):
            v = 0 if i == j else min(MAX, int(by_colour(a, b) + minimum(cfg, i)))
            if i != j and (ids[i], ids[j]) in pairs:
                v = min(MAX, max(v, pairs[(ids[i], ids[j])]))
            out.append(str(v))
    return out


def is_placeholder(cfg):
    """True if every pair has the same volume, or the table does not fit the number of filaments."""
    n, m = len(cfg['filament_colour']), [float(x) for x in cfg.get('flush_volumes_matrix', [])]
    return len(m) != n * n or len({v for k, v in enumerate(m) if k // n != k % n}) <= 1
