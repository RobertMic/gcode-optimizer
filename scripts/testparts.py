"""Write the small test parts that show if the risk checks of the simulator agree with reality.

usage: python3 testparts.py [--out DIR] [--only NAME]

Writes one STL for each part into DIR (default: prints/testparts) and prints what to look at after the print.
docs/TEST_PARTS.md has the steps for the print, the measurements and the results.

  card      180 x 65 x 0.8 mm. Do the corners lift from the plate (R8)?
  tower     5 x 5 x 10 mm, alone on the plate. Does it stay soft and lose its shape (R3)?
  sag       bridges of 10, 20 and 40 mm, and overhangs of 45, 55, 65 and 75 degrees (R5)
  strings   two towers, 40 mm apart: strings (R1) and blobs (R2)
  bar       100 mm with two holes and two pins, 10 and 5 mm: the shrinkage, and blobs at the ends of long lines (R2)
"""
import argparse, math, os, struct, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def prism(points, z0, z1):
    """The outline (x, y), counterclockwise and convex, from z0 to z1."""
    n, out = len(points), []
    for i in range(n):
        (ax, ay), (bx, by) = points[i], points[(i + 1) % n]
        out += [((ax, ay, z0), (bx, by, z0), (bx, by, z1)), ((ax, ay, z0), (bx, by, z1), (ax, ay, z1))]
    for i in range(1, n - 1):
        a, b, c = points[0], points[i], points[i + 1]
        out += [((*a, z1), (*b, z1), (*c, z1)), ((*a, z0), (*c, z0), (*b, z0))]
    return out


def box(x0, y0, z0, x1, y1, z1):
    return prism([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], z0, z1)


def circle(x, y, d, n=64):
    return [(x + d / 2 * math.cos(2 * math.pi * i / n), y + d / 2 * math.sin(2 * math.pi * i / n)) for i in range(n)]


def holed(x, y, size, d, z0, z1):
    """A square block around a round hole."""
    inner = circle(x, y, d)
    outer = []
    for px, py in circle(0, 0, 2):
        k = size / 2 / max(abs(px), abs(py))
        outer.append((x + px * k, y + py * k))
    out, n = [], len(inner)
    for i in range(n):
        a, b, c, e = inner[i], inner[(i + 1) % n], outer[i], outer[(i + 1) % n]
        out += [((*a, z1), (*c, z1), (*e, z1)), ((*a, z1), (*e, z1), (*b, z1)),
                ((*a, z0), (*e, z0), (*c, z0)), ((*a, z0), (*b, z0), (*e, z0)),
                ((*c, z0), (*e, z0), (*e, z1)), ((*c, z0), (*e, z1), (*c, z1)),
                ((*a, z0), (*b, z1), (*b, z0)), ((*a, z0), (*a, z1), (*b, z1))]
    return out


def lean(x, y0, y1, z0, height, thick, degrees):
    """A slab that leans `degrees` from vertical, to the right."""
    s = height * math.tan(math.radians(degrees))
    side = [(x, z0), (x + thick, z0), (x + thick + s, z0 + height), (x + s, z0 + height)]
    # the prism stands on its side: (x, z) is the outline, and y the height; the swap turns the faces inside out, so turn them back
    return [tuple((p[0], p[2], p[1]) for p in (a, c, b)) for a, b, c in prism(side, y0, y1)]


def card():
    return box(0, 0, 0, 180, 65, 0.8)


def tower():
    return box(0, 0, 0, 5, 5, 10)


def sag():
    out = box(0, 0, 0, 90, 12, 1.2)
    for x in (0, 15, 40, 85):      # gaps of 10, 20 and 40 mm
        out += box(x, 0, 0.6, x + 5, 12, 10.5)
    out += box(0, 0, 10, 90, 12, 11.2)
    x = 2
    angles = box(0, 20, 0, 92, 32, 1.2)
    for a in (45, 55, 65, 75):
        angles += lean(x, 20, 32, 0.6, 8, 4, a)
        x += 8 * math.tan(math.radians(a)) + 4 + 3
    return out + angles


def strings():
    return box(0, 0, 0, 58, 12, 1.2) + box(3, 3, 0.6, 9, 9, 20) + box(49, 3, 0.6, 55, 9, 20)


def bar():
    return (box(0, 0, 0, 21, 20, 6) + holed(30, 10, 20, 10, 0, 6) + box(39, 0, 0, 46, 20, 6) + holed(55, 10, 20, 5, 0, 6)
            + box(64, 0, 0, 100, 20, 6) + prism(circle(10, 10, 5), 5, 14) + prism(circle(80, 10, 10), 5, 14))


PARTS = {
    'card': (card, 'while the plate is still hot: which corners are loose, and how high (a sheet of paper is 0.1 mm)'),
    'tower': (tower, 'the width at 2, 5 and 9 mm height, and a photo of the top'),
    'sag': (sag, 'how far each bridge hangs down in its middle, and which overhangs curl up or look rough'),
    'strings': (strings, 'the number of strings between the towers, and a photo'),
    'bar': (bar, 'when cold: the length, the holes and the pins, each in X and Y, and a photo of the two ends'),
}


def stl(triangles):
    out = [b'gcode-optimizer test part'.ljust(80), struct.pack('<I', len(triangles))]
    for a, b, c in triangles:
        u, v = [b[i] - a[i] for i in range(3)], [c[i] - a[i] for i in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        size = math.hypot(*n) or 1
        out.append(struct.pack('<12fH', *(x / size for x in n), *a, *b, *c, 0))
    return b''.join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', default=os.path.join(ROOT, 'prints', 'testparts'))
    ap.add_argument('--only', choices=list(PARTS))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    for name, (make, look) in PARTS.items():
        if a.only in (None, name):
            with open(os.path.join(a.out, name + '.stl'), 'wb') as f:
                f.write(stl(make()))
            print(f'{name}.stl: measure {look}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
