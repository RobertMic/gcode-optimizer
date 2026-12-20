"""Measure what a sliced print really puts on the plate: the size of pins, walls and gaps in the G-code.

usage: python3 measure.py PRINT [PRINT ...] [options]

PRINT   a finished .gcode.3mf or a .gcode from Bambu Studio. With more than one, each is compared with the first:
        for example a fit test that was good, and the full part at another layer height or hot end.

  --box X0,Y0,Z0,X1,Y1,Z1   measure only in this box, in mm from the left, front and bottom of the printed part.
                            A negative number counts from the right, back or top. An empty one has no limit.
                            Example, the last 5 mm at the back, above 8 mm: --box=,-5,8,,,
  --gap MM                  bodies with at least this much air between them (seen from above) are separate (default 1)
  --plate N                 plate of a multi-plate file (default 1)

Supports, brim, skirt and prime tower do not count. For each body it prints the outer width (X), depth (Y) and height
(Z), and the distance from the centre of the body before it. Use = after --box, because the value can start with a minus.
These are the sizes in the G-code. Plastic shrinks and lines spread, so a printed part can differ: compare with a part
that was printed. Contacts nothing. Exit code 0, or 1 with a message.
"""
import sys
if sys.version_info < (3, 11):      # macOS's own python3 is older
    import os
    new = '/opt/homebrew/bin/python3'
    if os.path.exists(new) and os.path.realpath(sys.executable) != os.path.realpath(new):
        os.execv(new, [new] + sys.argv)
    sys.exit('needs Python 3.11 or newer')
import argparse, math, zipfile

from make_print import Failed

NOT_PART = 'Brim', 'Skirt', 'Custom', 'Prime tower'


def read(path, plate=1):
    """The lines of a .gcode, or of one plate in a .gcode.3mf."""
    try:
        if path.lower().endswith('.gcode'):
            with open(path, encoding='utf-8', errors='replace') as f:
                return f.read().splitlines()
        with zipfile.ZipFile(path) as z:
            return z.read(f'Metadata/plate_{plate}.gcode').decode('utf-8', 'replace').splitlines()
    except KeyError:
        raise Failed(f'{path}: no G-code for plate {plate}. Give a sliced .gcode.3mf, not a project') from None
    except (OSError, zipfile.BadZipFile) as e:
        raise Failed(f'{path}: {e}') from None


def points(x, y, nx, ny, i, j, way):
    """The ends of a G1 move, or points on a G2/G3 arc at most 5 degrees apart."""
    if not way:
        return [(x, y), (nx, ny)]
    cx, cy, r = x + i, y + j, math.hypot(i, j)
    a, b = math.atan2(y - cy, x - cx), math.atan2(ny - cy, nx - cx)
    turn = (b - a) * way % math.tau or math.tau      # the same start and end is a full circle
    n = math.ceil(turn / math.radians(5))
    return [(x, y)] + [(cx + r * math.cos(a + way * turn * k / n), cy + r * math.sin(a + way * turn * k / n))
                       for k in range(1, n)] + [(nx, ny)]


def beads(lines):
    """Each printed straight line of the part: (x0, y0, x1, y1, bottom, top, line width)."""
    out, x, y, z, h, w, e, feature, relative = [], 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, '', True
    for l in lines:
        if l.startswith(';'):
            key, _, value = l[1:].partition(':')
            key = key.strip()
            if key == 'FEATURE':
                feature = value.strip()
            elif key in ('Z_HEIGHT', 'LAYER_HEIGHT', 'LINE_WIDTH'):
                v = float(value)
                if key == 'Z_HEIGHT': z = v
                elif key == 'LAYER_HEIGHT': h = v
                else: w = v
            continue
        word = l.split(';')[0].split()
        if not word:
            continue
        if word[0] in ('M82', 'M83'):
            relative = word[0] == 'M83'
        if word[0] not in ('G0', 'G1', 'G2', 'G3', 'G92'):
            continue
        c = {a[0]: float(a[1:]) for a in word[1:] if a[0] in 'XYEIJ' and len(a) > 1}
        if word[0] == 'G92':
            e = c.get('E', e)
            continue
        nx, ny, ne = c.get('X', x), c.get('Y', y), c.get('E', 0.0 if relative else e)
        pushed = ne if relative else ne - e
        way = {'G2': -1, 'G3': 1}.get(word[0], 0)
        if pushed > 0 and (way or (nx, ny) != (x, y)) and feature and feature not in NOT_PART and 'upport' not in feature:
            p = points(x, y, nx, ny, c.get('I', 0.0), c.get('J', 0.0), way)
            out += [(*a, *b, z - h, z, w) for a, b in zip(p, p[1:])]
        x, y, e = nx, ny, ne
    if not out:
        raise Failed('no printed lines of a part found: this reads only G-code from Bambu Studio')
    return out


def clipped(bead, box):
    """The bounds (x0, y0, z0, x1, y1, z1) of the part of a line that is in the box, or None. The middle of the line decides."""
    x0, y0, x1, y1, low, top, w = bead
    if not box[2] <= (low + top) / 2 <= box[5]:
        return None
    a, b = 0.0, 1.0
    for p, d, lo, hi in (x0, x1 - x0, box[0], box[3]), (y0, y1 - y0, box[1], box[4]):
        if d == 0:
            if not lo <= p <= hi:
                return None
            continue
        s, t = sorted(((lo - p) / d, (hi - p) / d))
        a, b = max(a, s), min(b, t)
    if a > b:
        return None
    xs, ys = sorted((x0 + a * (x1 - x0), x0 + b * (x1 - x0))), sorted((y0 + a * (y1 - y0), y0 + b * (y1 - y0)))
    return (max(xs[0] - w / 2, box[0]), max(ys[0] - w / 2, box[1]), low,
            min(xs[1] + w / 2, box[3]), min(ys[1] + w / 2, box[4]), top)


def around(bounds):
    return tuple(min(b[i] for b in bounds) for i in range(3)) + tuple(max(b[i] for b in bounds) for i in range(3, 6))


def bodies(bounds, gap=1.0):
    """The bounds of each group that has a straight strip of air, `gap` wide, to the others. From left to right."""
    for i in 0, 1:
        bounds, groups, end = sorted(bounds, key=lambda b: b[i]), [], -math.inf
        for b in bounds:
            if not groups or b[i] - end >= gap - 1e-6:
                groups.append([])
            groups[-1].append(b)
            end = max(end, b[i + 3])
        if len(groups) > 1:
            return sorted(body for g in groups for body in bodies(g, gap))
    return [around(bounds)]


def parse_box(text):
    parts = text.split(',')
    try:
        if len(parts) != 6:
            raise ValueError
        return [float(p) if p.strip() else None for p in parts]
    except ValueError:
        raise Failed('--box needs six values X0,Y0,Z0,X1,Y1,Z1; an empty one has no limit') from None


def measure(lines, box=None, gap=1.0):
    """(bounds of the whole part, [bounds of each body in the box]), in mm on the plate."""
    lines = beads(lines)
    everywhere = (-math.inf,) * 3 + (math.inf,) * 3
    whole = around([clipped(b, everywhere) for b in lines])
    limits = list(everywhere)
    for i, v in enumerate(box or ()):
        if v is not None:      # -0.0 is the far side too
            limits[i] = whole[i % 3 + 3] + v if math.copysign(1, v) < 0 else whole[i % 3] + v
    inside = [c for b in lines if (c := clipped(b, limits))]
    if not inside:
        raise Failed('nothing is printed in this box')
    return whole, bodies(inside, gap)


def size(b):
    return tuple(b[i + 3] - b[i] for i in range(3))


def apart(a, b):
    return math.dist([a[i] + a[i + 3] for i in (0, 1)], [b[i] + b[i + 3] for i in (0, 1)]) / 2


def rows(found):
    """(width, depth, height, distance from the body before or None) of each body."""
    return [(*size(b), apart(found[i - 1], b) if i else None) for i, b in enumerate(found)]


def main(argv):
    if not argv or '-h' in argv or '--help' in argv:
        print(__doc__); return 0 if argv else 2
    p = argparse.ArgumentParser(add_help=False, usage='measure.py PRINT [PRINT ...] [--box=...] [--gap MM] [--plate N]')
    p.add_argument('prints', nargs='+'); p.add_argument('--box'); p.add_argument('--gap', type=float, default=1.0)
    p.add_argument('--plate', type=int, default=1)
    a = p.parse_args(argv)
    box, first = parse_box(a.box) if a.box else None, None
    for path in a.prints:
        try:
            whole, found = measure(read(path, a.plate), box, a.gap)
        except Failed as e:
            raise Failed(str(e) if str(e).startswith(path) else f'{path}: {e}') from None
        print(f'{path}\n  whole part: {" x ".join(f"{v:.2f}" for v in size(whole))} mm')
        now = rows(found)
        same = first is not None and len(first) == len(now)
        for n, row in enumerate(now):
            text = []
            for name, v, old in zip(('width', 'depth', 'height', 'from the one before'), row, first[n] if same else (None,) * 4):
                if v is not None:
                    text.append(f'{name} {v:.2f}' + (f' ({v - old:+.2f})' if old is not None else ''))
            print(f'  body {n + 1}: ' + ', '.join(text))
        if first is not None and not same:
            print(f'  not compared: {len(now)} bodies here, {len(first)} in the first print')
        first = first or now
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except Failed as e:
        sys.exit(str(e))
