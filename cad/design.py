"""Build a model from its script, check it with numbers, draw it, and write a 3MF for autoprint.py.

usage: uv run --project cad cad/design.py MODEL.py [options]

       --set NAME=VALUE     use another value for a parameter; can be repeated
       --out DIR            where the files go; default: the folder of MODEL.py
       --hotend MM          hot end for the wall check; default: the one loaded in config.toml
       --no-pictures        numbers only; faster

Writes NAME.3mf and NAME.png (all views on one sheet). NAME_draft.3mf instead, as long as a parameter is a guess.
Exit 0: all checks passed. Exit 1: a check failed, and no 3MF is written. Exit 2: wrong options or a broken script.

MODEL.py holds (see cad/template.py):
  PARAMS = dict(...)        every dimension in mm, by name. guess(72, 'what to measure') marks one that nobody measured
  build(p)                  {name: part} or {name: (part, '#RRGGBB')}, in the position of use
  others(p)                 optional: {name: part}, the real objects around it. Drawn and checked, never exported
  checks(p, parts, others, c)   the requirements as calls of `c` (class Checks below)
  orient(p)                 optional: the Location that turns the parts into the print position
  SECTIONS = [('x', 0)]     optional: cuts to draw. A number, or the name of a parameter
"""
import argparse
import importlib.util
import math
import os
import sys
import zipfile
from types import SimpleNamespace
from xml.sax.saxutils import quoteattr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'scripts'), os.path.dirname(os.path.abspath(__file__))]
sys.modules.setdefault('design', sys.modules[__name__])      # a model that imports `design` gets this module

import numpy as np
from build123d import Box, Location, Pos, Vector
from PIL import Image, ImageDraw

import config
import models
import overhangs
import printers

TOUCH = 1e-3                    # mm³ of overlap that is only rounding
COLOURS = ['#E0762F', '#3F7FBF', '#5FA04E', '#B8A03A']
GHOST = '#9AA3AD'


class Guess(float):
    """A dimension that nobody measured yet."""
    what = ''


def guess(value, what):
    g = Guess(value)
    g.what = what
    return g


# --- checks

class Checks:
    """Each call is one requirement. It is recorded, and a failure does not stop the others."""

    def __init__(self):
        self.rows = []          # (passed, name, detail)

    def that(self, name, passed, detail=''):
        self.rows.append((bool(passed), name, detail))
        return bool(passed)

    def size(self, name, part, x=None, y=None, z=None, tol=0.05):
        """The outer size in the position of use."""
        s = part.bounding_box().size
        pairs = [(a, want, got) for a, want, got in (('x', x, s.X), ('y', y, s.Y), ('z', z, s.Z)) if want is not None]
        self.that(name, all(abs(w - g) <= tol for _, w, g in pairs), ', '.join(f'{a} {g:.2f} (want {w:.2f})' for a, w, g in pairs))

    def gap(self, name, a, b, at_least=0.0, at_most=None):
        """The smallest distance between two bodies. Overlap always fails."""
        over = overlap(a, b)
        d = 0.0 if over > TOUCH else a.distance_to(b)
        limits = f'at least {at_least:g}' + ('' if at_most is None else f', at most {at_most:g}')
        self.that(name, over <= TOUCH and d >= at_least - 1e-4 and (at_most is None or d <= at_most + 1e-4),
                  f'overlap {over:.1f} mm³' if over > TOUCH else f'{d:.2f} mm (want {limits})')

    def overlaps(self, name, a, b, at_least=TOUCH):
        """Two bodies must meet, e.g. a moved cup must hit the rim that holds it."""
        v = overlap(a, b)
        self.that(name, v >= at_least, f'{v:.2f} mm³')

    def solid_at(self, name, part, *points):
        bad = [q for q in points if not inside(part, q)]
        self.that(name, not bad, f'no material at {bad[0]}' if bad else f'{len(points)} points')

    def empty_at(self, name, part, *points):
        bad = [q for q in points if inside(part, q)]
        self.that(name, not bad, f'material at {bad[0]}' if bad else f'{len(points)} points')

    def moves(self, name, body, fixed, stops, step=2.0, at_least=0.0):
        """`body` must travel along the offsets `stops` and stay clear of every body in `fixed`."""
        worst, where = math.inf, None
        for a, b in zip(stops, stops[1:]):
            n = max(1, math.ceil(math.dist(a, b) / step))
            for i in range(n + 1):
                at = tuple(a[k] + (b[k] - a[k]) * i / n for k in range(3))
                moved = Pos(*at) * body
                for f in fixed:
                    d = -1.0 if overlap(moved, f) > TOUCH else moved.distance_to(f)
                    if d < worst:
                        worst, where = d, at
        spot = tuple(round(v, 1) for v in where)
        self.that(name, worst >= at_least - 1e-4, f'it collides at offset {spot}' if worst < 0 else f'closest {worst:.2f} mm at offset {spot} (want {at_least:g})')


def overlap(a, b):
    """mm³ that two bodies share."""
    x, y = a.bounding_box(), b.bounding_box()
    if any(getattr(x.min, k) > getattr(y.max, k) or getattr(y.min, k) > getattr(x.max, k) for k in 'XYZ'):
        return 0.0
    both = a & b
    return sum(s.volume for s in both.solids()) if both else 0.0


def inside(part, point):
    return any(s.is_inside(Vector(*point)) for s in part.solids())


# --- meshes

def mesh(part, tol=0.02, angle=0.15):
    """(vertices, faces) as arrays; corners that faces share are welded."""
    vs, fs = part.tessellate(tol, angle)
    v = np.round(np.array([(p.X, p.Y, p.Z) for p in vs]), 5)
    v, index = np.unique(v, axis=0, return_inverse=True)
    f = index.reshape(-1)[np.array(fs)]
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 2] != f[:, 0])]
    return v, f


def thinnest(v, f, count=4000):
    """(mm, point) of the thinnest wall: rays from points on the surface to the opposite face."""
    a, b, c = (v[f[:, i]] for i in range(3))
    n = np.cross(b - a, c - a)
    area = np.linalg.norm(n, axis=1)
    keep = area > 1e-9
    a, b, c, n, area = a[keep], b[keep], c[keep], n[keep] / area[keep, None], area[keep]
    rng = np.random.default_rng(0)
    pick = rng.choice(len(a), count, p=area / area.sum())
    r1, r2 = np.sqrt(rng.random(count)), rng.random(count)
    start = a[pick] * (1 - r1)[:, None] + b[pick] * (r1 * (1 - r2))[:, None] + c[pick] * (r1 * r2)[:, None]
    way = -n[pick]
    e1, e2 = b - a, c - a
    best, where = math.inf, None
    for i in range(0, count, 200):
        s, d = start[i:i + 200, None], way[i:i + 200, None]
        with np.errstate(divide='ignore', invalid='ignore'):
            h = np.cross(d, e2[None])
            k = 1 / (e1[None] * h).sum(2)
            t0 = s - a[None]
            u = (t0 * h).sum(2) * k
            q = np.cross(t0, e1[None])
            w = (d * q).sum(2) * k
            t = (e2[None] * q).sum(2) * k
            # only a face that looks the other way makes a wall; a sharp edge is not one
            hit = (u >= 0) & (w >= 0) & (u + w <= 1) & (t > 1e-3) & ((d * n[None]).sum(2) > 0.8)
        t = np.where(hit, t, math.inf)
        j = np.unravel_index(np.argmin(t), t.shape)
        if t[j] < best:
            best, where = float(t[j]), tuple(round(float(x), 1) for x in start[i + j[0]])
    return best, where


def write_3mf(path, parts):
    """[(name, colour, vertices, faces)], one object for each."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
           'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n<resources>\n<basematerials id="1">']
    out += [f'<base name={quoteattr(n)} displaycolor="{c.upper()}FF"/>' for n, c, _, _ in parts]
    out.append('</basematerials>')
    for i, (name, _, v, f) in enumerate(parts):
        out.append(f'<object id="{i + 2}" name={quoteattr(name)} type="model" pid="1" pindex="{i}"><mesh><vertices>')
        out += [f'<vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>' for x, y, z in v]
        out.append('</vertices><triangles>')
        out += [f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in f]
        out.append('</triangles></mesh></object>')
    out.append('</resources>\n<build>')
    out += [f'<item objectid="{i + 2}"/>' for i in range(len(parts))]
    out.append('</build>\n</model>\n')
    files = {'[Content_Types].xml': '<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>',
             '_rels/.rels': '<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>',
             '3D/3dmodel.model': '\n'.join(out)}
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(zipfile.ZipInfo(name), text, zipfile.ZIP_DEFLATED)       # ZipInfo: no date, so equal models give equal files


# --- pictures

def draw(items, right, up, size):
    """A picture of [(v, f, colour)] seen along right x up, without perspective, and its scale in pixels per mm."""
    right, up = np.array(right, float), np.array(up, float)
    right /= np.linalg.norm(right)
    up = up - right * (up @ right)
    up /= np.linalg.norm(up)
    look = np.cross(right, up)                  # towards the eye
    axes = np.stack([right, up, look], 1)
    seen = [(v @ axes, f, c) for v, f, c in items]
    lo = np.min([v.min(0) for v, _, _ in seen], 0)
    hi = np.max([v.max(0) for v, _, _ in seen], 0)
    scale = (size - 40) / max(hi[0] - lo[0], hi[1] - lo[1], 1e-6)
    shift = size / 2 - scale * (lo[:2] + hi[:2]) / 2
    depth = np.full((size, size), -np.inf)
    facing = np.zeros((size, size, 3))
    rgb = np.full((size, size, 3), 255.0)
    for v, f, colour in seen:
        base = np.array([int(colour[i:i + 2], 16) for i in (1, 3, 5)], float)
        xy, z = v[:, :2] * scale + shift, v[:, 2]
        for tri in f:
            (ax, ay), (bx, by), (cx, cy) = xy[tri]
            det = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
            if det < 1e-9:                      # seen from behind
                continue
            x0, x1 = max(0, math.ceil(min(ax, bx, cx) - .5)), min(size - 1, math.floor(max(ax, bx, cx) - .5))
            y0, y1 = max(0, math.ceil(min(ay, by, cy) - .5)), min(size - 1, math.floor(max(ay, by, cy) - .5))
            if x1 < x0 or y1 < y0:
                continue
            x, y = np.arange(x0, x1 + 1)[None] + .5, np.arange(y0, y1 + 1)[:, None] + .5
            u = ((x - ax) * (cy - ay) - (y - ay) * (cx - ax)) / det
            w = ((y - ay) * (bx - ax) - (x - ax) * (by - ay)) / det
            d = z[tri[0]] + u * (z[tri[1]] - z[tri[0]]) + w * (z[tri[2]] - z[tri[0]])
            box = np.s_[y0:y1 + 1, x0:x1 + 1]
            hit = (u >= -1e-6) & (w >= -1e-6) & (u + w <= 1 + 1e-6) & (d > depth[box])
            if hit.any():
                n = np.cross(v[tri[1]] - v[tri[0]], v[tri[2]] - v[tri[0]])
                n = n / np.linalg.norm(n)
                depth[box][hit] = d[hit]
                facing[box][hit] = n
                rgb[box][hit] = base * (0.45 + 0.55 * max(0.0, n @ np.array([-.35, .5, .79])))
    edge = np.zeros((size, size), bool)
    for axis in (0, 1):
        near = np.roll(depth, 1, axis)
        with np.errstate(invalid='ignore'):
            jump = np.abs(depth - near) > 4 / scale + .5
        edge |= jump | ((facing * np.roll(facing, 1, axis)).sum(2) < .8) & np.isfinite(depth) & np.isfinite(near)
    rgb[edge] = 40
    return Image.fromarray(rgb[::-1].astype('uint8')), scale


def cut(part, axis, at):
    """What is left of a part behind a plane, seen from the side that is removed."""
    big = 2000
    middle = dict(x=0, y=0, z=0)
    middle[axis] = at + (big / 2 if axis == 'y' else -big / 2)
    left = part & (Pos(*middle.values()) * Box(big, big, big))
    return left if left and left.solids() else None


SECTION_VIEW = dict(x=((0, 1, 0), (0, 0, 1)), y=((1, 0, 0), (0, 0, 1)), z=((1, 0, 0), (0, 1, 0)))


def sheet(path, parts, others, printed, sections, size=460):
    """All views on one picture. x is right, y is back, z is up."""
    def flat(group):
        return [(*mesh(b, .1, .3), c) for b, c in group]
    mine = flat(parts)
    iso = ((1, .6, 0), (-.35, .6, 1))
    views = [('in use', mine + flat(others), *iso)] if others else []
    views += [('from the front right', mine, *iso), ('from below, back left', mine, (-1, -.6, 0), (-.35, .6, 1)),
              ('front: x right, z up', mine, (1, 0, 0), (0, 0, 1)), ('right side: y right, z up', mine, (0, 1, 0), (0, 0, 1)),
              ('top: x right, y up', mine, (1, 0, 0), (0, 1, 0))]
    for axis, at in sections:
        left = [(cut(b, axis, at), c) for b, c in parts + others]
        left = flat([(b, c) for b, c in left if b])
        if left:
            views.append((f'cut at {axis} = {at:g}', left, *SECTION_VIEW[axis]))
    views.append(('print position', [(v, f, c) for _, c, v, f in printed], *iso))
    columns = 3
    rows = math.ceil(len(views) / columns)
    page = Image.new('RGB', (columns * size, rows * size), 'white')
    pen = ImageDraw.Draw(page)
    for i, (name, items, right, up) in enumerate(views):
        x, y = i % columns * size, i // columns * size
        picture, scale = draw(items, right, up, size)
        page.paste(picture, (x, y))
        pen.rectangle((x, y, x + size - 1, y + size - 1), outline='#CCCCCC')
        pen.text((x + 8, y + 6), name, fill='black', font_size=14)
        pen.line((x + 8, y + size - 10, x + 8 + 10 * scale, y + size - 10), fill='black', width=3)
        pen.text((x + 8, y + size - 30), '10 mm', fill='black', font_size=12)
    page.save(path)


# --- the run

class Broken(Exception):
    pass


def load(path):
    spec = importlib.util.spec_from_file_location('model', path)
    m = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(m)
    for name in ('PARAMS', 'build', 'checks'):
        if not hasattr(m, name):
            raise Broken(f'{path} has no {name}')
    return m


def values(m, pairs):
    p = dict(m.PARAMS)
    for pair in pairs:
        name, eq, value = pair.partition('=')
        if not eq or name not in p:
            raise Broken(f'--set {pair}: the parameters are {", ".join(p)}')
        try:
            p[name] = float(value)
        except ValueError:
            raise Broken(f'--set {pair}: not a number')
    return SimpleNamespace(**p)


def coloured(group, colours):
    out = {}
    for i, (name, b) in enumerate(group.items()):
        body, colour = b if isinstance(b, tuple) else (b, colours[i % len(colours)])
        out[name] = (body, colour)
    return out


def run(path, pairs=(), out=None, hotend=None, pictures=True):
    m = load(path)
    p = values(m, pairs)
    cfg = config.load()         # it also selects the printer
    hotend = hotend or cfg['loaded']['hotend']
    parts = coloured(m.build(p), COLOURS)
    others = coloured(m.others(p) if hasattr(m, 'others') else {}, [GHOST, '#C9B27C', '#7C8FA3'])
    c = Checks()
    for name, (b, _) in parts.items():
        solids = b.solids()
        c.that(f'{name}: one valid solid', len(solids) == 1 and b.is_valid, f'{len(solids)} solids, {b.volume / 1000:.1f} cm³')
    names = list(parts)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            v = overlap(parts[a][0], parts[b][0])
            c.that(f'{a} and {b} do not overlap', v <= TOUCH, f'{v:.2f} mm³')
    m.checks(p, SimpleNamespace(**{n: b for n, (b, _) in parts.items()}), SimpleNamespace(**{n: b for n, (b, _) in others.items()}), c)

    turn = m.orient(p) if hasattr(m, 'orient') else Location()
    turned = [(n, col, turn * b) for n, (b, col) in parts.items()]
    boxes = [b.bounding_box() for _, _, b in turned]
    low = [min(getattr(x.min, k) for x in boxes) for k in 'XYZ']
    high = [max(getattr(x.max, k) for x in boxes) for k in 'XYZ']
    onto = Pos(-(low[0] + high[0]) / 2, -(low[1] + high[1]) / 2, -low[2])
    printed = [(n, col, *mesh(onto * b)) for n, col, b in turned]
    size = [h - l for l, h in zip(low, high)]
    c.that('fits the printer', printers.now().fits(size), ' x '.join(f'{s:.1f}' for s in size) + ' mm as printed (at most {:g} x {:g} x {:g})'.format(*printers.now().model_size))
    wall = getattr(m, 'MIN_WALL', 2 * hotend)
    for n, _, v, f in printed:
        faces = [tuple(int(i) for i in t) for t in f]
        c.that(f'{n}: closed mesh', models.open_edges(faces) == 0, f'{len(faces)} triangles')
        thin, where = thinnest(v, f)
        c.that(f'{n}: walls', thin >= wall - 1e-3, f'thinnest found {thin:.2f} mm at {where} as printed (want {wall:g})')
    scan = overhangs.scan([(n, col, v.tolist(), [tuple(int(i) for i in t) for t in f]) for n, col, v, f in printed])

    name = os.path.splitext(os.path.basename(path))[0]
    out = out or os.path.dirname(os.path.abspath(path))
    os.makedirs(out, exist_ok=True)
    for passed, what, detail in c.rows:
        print(f"{'ok  ' if passed else 'FAIL'} {what}" + (f': {detail}' if detail else ''))
    if scan['reason']:
        print(f"note overhangs: not checked, {scan['reason']}")
    for r in scan['regions'][:6]:
        print(f"note overhang {r['area_mm2']:.0f} mm² at z {r['underside_z_mm']} as printed, bounds {r['bounds_mm']}: bridge or support?")
    open_values = {k: v for k, v in vars(p).items() if isinstance(v, Guess)}
    for k, v in open_values.items():
        print(f'guess {k} = {v:g}: {v.what}')
    if pictures:
        picture = os.path.join(out, name + '.png')
        cuts = [(axis, float(getattr(p, at) if isinstance(at, str) else at)) for axis, at in getattr(m, 'SECTIONS', [])]
        sheet(picture, list(parts.values()), list(others.values()), printed, cuts)
        print(f'picture: {picture}')
    failed = sum(not r[0] for r in c.rows)
    if failed:
        print(f'{failed} of {len(c.rows)} checks failed: no 3MF')
        return 1
    target = os.path.join(out, name + ('_draft' if open_values else '') + '.3mf')
    write_3mf(target, printed)
    print(f'{len(c.rows)} checks passed. model: {target}' + (f' ({len(open_values)} guesses: print only to test the fit)' if open_values else ''))
    return 0


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, usage=argparse.SUPPRESS)
    a.add_argument('model', metavar='MODEL.py', help=argparse.SUPPRESS)
    a.add_argument('--set', action='append', default=[], help=argparse.SUPPRESS)
    a.add_argument('--out', help=argparse.SUPPRESS)
    a.add_argument('--hotend', type=float, help=argparse.SUPPRESS)
    a.add_argument('--no-pictures', action='store_true', help=argparse.SUPPRESS)
    o = a.parse_args()
    try:
        return run(o.model, o.set, o.out, o.hotend, not o.no_pictures)
    except (Broken, FileNotFoundError) as e:
        print(f'stopped: {e}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
