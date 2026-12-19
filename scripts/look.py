"""Two prints side by side from above, to see by eye what the numbers cannot tell.

usage: python3 look.py LEFT RIGHT [options]        compare two
       python3 look.py PRINT [options]             draw one

LEFT, RIGHT   .gcode, a finished .gcode.3mf, or a project .3mf (Bambu Studio slices it as it is, without prime tower).
              Usually LEFT is the original and RIGHT is what autoprint.py made. A project is a 3MF saved by Bambu
              Studio; plain models and .stl files cannot be drawn, but the _project.3mf made from them can.

  --out DIR            where to write (default: runs/look/<name of RIGHT>)
  --crop X,Y,W,H       also enlarge this area, in mm from the top left of the picture; may be repeated
  --spots N            enlarge the N areas where most is missing or different (default 3)
  --plate N            plate of a multi-plate file (default 1)

writes whole.png (LEFT above RIGHT, or side by side if the print is tall) and spot_1.png, ... (LEFT | RIGHT, 4x).
Each pixel of whole.png is 0.1 mm and shows the filament that ends up on top. This is a drawing of the G-code, not
a photo: it shows lost letters, gaps and swapped colours, but no strings, blobs or warping.

Prints how much of LEFT's coloured detail is missing from RIGHT, the share of the area that differs, and the files to
look at. Missing detail is what to worry about: under 0.3% nothing is lost, from 0.6% on letters are broken. The
share that differs is normal up to several percent: lines have another width, colours another shade.
Needs no display and contacts nothing. Exit code 0, or 1 with a message if something cannot be drawn.
"""
import sys
if sys.version_info < (3, 11):      # macOS's own python3 is older
    import os
    new = '/opt/homebrew/bin/python3'
    if os.path.exists(new) and os.path.realpath(sys.executable) != os.path.realpath(new):
        os.execv(new, [new] + sys.argv)
    sys.exit('needs Python 3.11 or newer')
import argparse, collections, functools, os, re, shutil, struct, tempfile, zipfile, zlib

from make_print import Failed, gbench, slice_project
from sweep import make_3mf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CELL = 0.1          # mm per pixel, gbench's default
SAME = 60           # colours closer than this (sum over red, green, blue) count as equal: one white for another is no loss
GAP = b'\x20\x20\x20'
EMPTY = bytes((24, 24, 28))      # what gbench paints where nothing is printed; almost black, so never compare it loosely


def read_png(path):
    """(width, height, rows of RGB bytes) of a picture gbench wrote: 8-bit RGB, no row filters."""
    with open(path, 'rb') as f:
        b = f.read()
    i, data = 8, b''
    while i < len(b):
        n, = struct.unpack('>I', b[i:i + 4]); kind, d = b[i + 4:i + 8], b[i + 8:i + 8 + n]
        if kind == b'IHDR':
            w, h, depth, colour = struct.unpack('>IIBB', d[:10])
            if (depth, colour) != (8, 2):
                raise Failed(f'{path}: not a picture made by gbench')
        if kind == b'IDAT':
            data += d
        i += 12 + n
    raw, step = zlib.decompress(data), w * 3 + 1
    return w, h, [raw[y * step + 1:(y + 1) * step] for y in range(h)]


def write_png(path, rows):
    chunk = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    with open(path, 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', len(rows[0]) // 3, len(rows), 8, 2, 0, 0, 0))
                + chunk(b'IDAT', zlib.compress(b''.join(b'\0' + r for r in rows), 6)) + chunk(b'IEND', b''))


def crop(img, x, y, w, h):
    """Rows of this area; what lies outside the picture is dark."""
    W, H, rows = img
    x0, x1 = max(0, x), max(0, min(W, x + w))
    out = []
    for r in range(y, y + h):
        seg = rows[r][x0 * 3:x1 * 3] if 0 <= r < H else b''
        left = GAP * (x0 - x) if seg else b''
        out.append((left + seg).ljust(w * 3, b'\x20'))
    return out


def enlarge(rows, n):
    out = []
    for r in rows:
        big = b''.join(r[i:i + 3] * n for i in range(0, len(r), 3))
        out += [big] * n
    return out


def beside(a, b, gap=12):
    return [x + GAP * gap + y for x, y in zip(a, b)]


@functools.lru_cache(None)
def other(p, q):
    return (p == EMPTY) != (q == EMPTY) or sum(abs(u - v) for u, v in zip(p, q)) >= SAME


def details(img):
    """One number per row with a bit set for every pixel that is neither empty nor the main colour of the print."""
    seen = collections.Counter()
    for r in img[2][::7]:
        seen.update(r[i:i + 3] for i in range(0, len(r), 21))
    main = next((c for c, _ in seen.most_common() if c != EMPTY), EMPTY)
    out = []
    for r in img[2]:
        out.append(int(''.join('1' if r[i:i + 3] != EMPTY and other(r[i:i + 3], main) else '0' for i in range(len(r) - 3, -1, -3)) or '0', 2))
    return out


def missing(a, b):
    """Coloured detail of picture a that picture b does not have within a pixel. (rows of bits, share of a's detail)"""
    p, q = details(a), details(b)
    wide = [x | x << 1 | x >> 1 for x in q] + [0] * max(0, len(p) - len(q))
    near = lambda y: wide[y] | (wide[y - 1] if y else 0) | (wide[y + 1] if y + 1 < len(wide) else 0)
    lost = [x & ~near(y) for y, x in enumerate(p)]
    total = sum(x.bit_count() for x in p)
    return lost, sum(x.bit_count() for x in lost) / total if total else 0.0


def align(a, b, reach=4):
    """Picture b moved onto picture a. Each is framed by its own print's outline, which differs by the width of a line."""
    p, q = details(a)[::3], details(b)
    get = lambda y: q[y] if 0 <= y < len(q) else 0
    move = lambda v, d: v << d if d >= 0 else v >> -d
    score = lambda dx, dy: sum((x & move(get(3 * i - dy), dx)).bit_count() for i, x in enumerate(p))
    dx, dy = max(((x, y) for x in range(-reach, reach + 1) for y in range(-reach, reach + 1)), key=lambda d: (score(*d), -abs(d[0]) - abs(d[1])))
    return (a[0], a[1], [r.replace(GAP, EMPTY) if GAP in r else r for r in crop(b, -dx, -dy, a[0], a[1])]) if dx or dy or b[:2] != a[:2] else b


def spots(a, b, n, size=200, lost=()):
    """The n areas (x, y) where two pictures differ most, without overlap, and the share of all pixels that differ.
    Pixels of missing detail (`lost`, from missing()) count far more than a different shade."""
    W, H = max(a[0], b[0]), max(a[1], b[1])
    half, count, total = size // 2, {}, 0
    for y, bits in enumerate(lost):
        while bits:
            x = bits.bit_length() - 1; bits ^= 1 << x
            k = (x // half, y // half); count[k] = count.get(k, 0) + 50
    for y in range(min(a[1], b[1])):
        p, q = a[2][y], b[2][y]
        if p == q:
            continue
        for x in range(0, min(len(p), len(q)), 3):
            if other(p[x:x + 3], q[x:x + 3]):
                total += 1
                k = (x // 3 // half, y // half); count[k] = count.get(k, 0) + 1
    windows = {(i, j): sum(count.get((i + u, j + v), 0) for u in (0, 1) for v in (0, 1)) for i in range(max(1, W // half)) for j in range(max(1, H // half))}
    out = []
    for (i, j), c in sorted(windows.items(), key=lambda kv: (-kv[1], kv[0])):
        if c and len(out) < n and all(abs(i - u) > 1 or abs(j - v) > 1 for u, v in out):
            out.append((i, j))
    return [(i * half, j * half) for i, j in out], total / (W * H)


def draw(path, work, name, plate):
    """Top view of a .gcode, a .gcode.3mf or a project."""
    d = os.path.join(work, name); os.makedirs(d)
    if not os.path.exists(path):
        raise Failed(f'no such file: {path}')
    g = path
    if not path.lower().endswith(('.3mf', '.gcode')):
        raise Failed(f'{path}: only .gcode and .3mf files can be drawn')
    if path.lower().endswith('.3mf'):
        with zipfile.ZipFile(path) as z:
            inside = f'Metadata/plate_{plate}.gcode'
            if inside not in z.namelist() and 'Metadata/project_settings.config' not in z.namelist():
                raise Failed(f'{path}: neither a print nor a Bambu Studio project (or it has no plate {plate})')
            if inside in z.namelist():
                g = os.path.join(d, 'print.gcode')
                with open(g, 'wb') as f:
                    f.write(z.read(inside))
            else:
                p = os.path.join(d, 'in.3mf'); make_3mf(path, p, {'enable_prime_tower': '0', 'post_process': []})
                g = slice_project(p, d, plate)
    png = os.path.join(d, 'top.png')
    gbench(g, os.path.join(d, 'g.json'), '--raster', '--png', png)
    return read_png(png)


def main():
    if {'-h', '--help'} & set(sys.argv):
        print(__doc__); return
    ap = argparse.ArgumentParser(add_help=False, usage='python3 scripts/look.py LEFT RIGHT [options]; --help explains them')
    ap.add_argument('left'); ap.add_argument('right', nargs='?'); ap.add_argument('--out'); ap.add_argument('--crop', action='append', default=[])
    ap.add_argument('--spots', type=int, default=3); ap.add_argument('--plate', type=int, default=1)
    a = ap.parse_args()
    out = a.out or os.path.join(ROOT, 'runs', 'look', re.sub(r'(\.gcode)?(\.3mf)?$', '', os.path.basename(a.right or a.left)))
    work = tempfile.mkdtemp(prefix='look_')
    try:
        areas = [[round(float(v) / CELL) for v in c.split(',')] for c in a.crop]
        if any(len(c) != 4 or min(c[2:]) < 1 for c in areas):
            raise Failed('--crop takes X,Y,W,H in mm')
        if not a.right:
            img = draw(a.left, work, 'one', a.plate); os.makedirs(out, exist_ok=True)
            files = [os.path.join(out, 'whole.png')]; write_png(files[0], img[2])
            for i, box in enumerate(areas, 1):
                files.append(os.path.join(out, f'crop_{i}.png')); write_png(files[-1], enlarge(crop(img, *box), 4))
            print(f'size {img[0] * CELL:.1f} x {img[1] * CELL:.1f} mm\nlook at: ' + ' '.join(files)); return
        left, right = (draw(p, work, n, a.plate) for p, n in ((a.left, 'left'), (a.right, 'right')))
        sizes = ' and '.join(f'{p[0] * CELL:.1f} x {p[1] * CELL:.1f} mm' for p in (left, right))
        if abs(left[0] - right[0]) < 30 and abs(left[1] - right[1]) < 30:
            right = align(left, right)
        os.makedirs(out, exist_ok=True)
        for f in os.listdir(out):       # pictures of an earlier run would be taken for this one
            if re.fullmatch(r'(whole|(spot|crop)_\d+)\.png', f):
                os.remove(os.path.join(out, f))
        w, h = max(left[0], right[0]), max(left[1], right[1])
        a_, b_ = crop(left, 0, 0, w, h), crop(right, 0, 0, w, h)
        files = [os.path.join(out, 'whole.png')]
        write_png(files[0], a_ + [GAP * w] * 12 + b_ if w > h else beside(a_, b_))
        lost, part = missing(left, right)
        where, share = spots(left, right, a.spots, lost=lost)
        for kind, boxes in (('spot', [(x, y, 200, 200) for x, y in where]), ('crop', areas)):
            for i, box in enumerate(boxes, 1):
                files.append(os.path.join(out, f'{kind}_{i}.png'))
                write_png(files[-1], beside(enlarge(crop(left, *box), 4), enlarge(crop(right, *box), 4), 24))
                print(f"{kind}_{i}.png: {box[2] * CELL:g} x {box[3] * CELL:g} mm from {box[0] * CELL:g}, {box[1] * CELL:g} mm")
        print(f'size {sizes}; {share:.1%} of the area differs; {part:.2%} of the coloured detail is missing')
        print('look at: ' + ' '.join(files))
    except (Failed, ValueError, zipfile.BadZipFile) as e:
        sys.exit(str(e))
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    main()
