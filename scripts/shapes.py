"""The places of `--region`: a range of heights, or any closed 3D shape. How each one finds its lines and goes into a project."""
import base64, functools, json, math, os, re, struct, zipfile, zlib
from xml.sax.saxutils import quoteattr

from make_print import Failed
import models

TOP = 1000.0        # above every print
TIE = 0.001         # mm: a shape that starts at the middle of a layer has that layer, one that ends there does not
FORMS = ('LOW:HIGH, box:X0,Y0,Z0,X1,Y1,Z1, cylinder:X,Y,RADIUS,Z0,Z1, or a closed mesh in a .stl or .3mf file')
SIDES = 128         # of a cylinder
NEAR = 1.5          # mm: a surface so close outside a shape was probably meant to be in it
# Bambu Studio prints the walls of two regions without a cut only if these are equal (Layer::has_compatible_layer_regions)
JOINED = '''wall_loops inner_wall_speed outer_wall_speed gap_infill_speed bridge_speed detect_overhang_wall filter_out_gap_fill
inner_wall_line_width outer_wall_line_width detect_thin_wall infill_wall_overlap seam_slope_type'''.split()


def zrange(text):
    """'3:12', '3:' or ':12' in mm above the plate."""
    m = re.fullmatch(r'\s*([\d.]*)\s*:\s*([\d.]*)\s*', text)
    try:
        lo, hi = float(m[1] or 0), float(m[2] or TOP)
        if not m[1] and not m[2] or lo >= hi:
            raise ValueError
        return lo, hi
    except (TypeError, ValueError):
        raise Failed(f'"{text}" is not a range of Z: write LOW:HIGH in mm, for example 3:12 or 3:') from None


def mm(band):
    return f'{band[0]:g} mm to ' + ('the top' if band[1] >= TOP else f'{band[1]:g} mm')


def prism(outline, z0, z1):
    """A closed mesh: a convex outline, anticlockwise from above, from z0 to z1."""
    n = len(outline)
    verts = [(x, y, z) for z in (z0, z1) for x, y in outline]
    faces = [f for k in range(1, n - 1) for f in ((0, k + 1, k), (n, n + k, n + k + 1))]
    return verts, faces + [f for a in range(n) for b in [(a + 1) % n] for f in ((a, b, n + b), (a, n + b, n + a))]


def read(text):
    """The place that the user wrote: a range (low, high) in mm above the plate, or a Shape in the coordinates of the model."""
    kind, _, rest = text.strip().partition(':')
    kind = kind.lower()
    if kind in ('box', 'cylinder'):
        try:
            v = [float(x) for x in rest.split(',')]
            if not all(map(math.isfinite, v)):
                raise ValueError
            if kind == 'box':
                x0, y0, z0, x1, y1, z1 = v
                outline = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            else:
                x, y, r, z0, z1 = v
                x0, x1, y0, y1 = 0, r, 0, r
                outline = [(x + r * math.cos(a), y + r * math.sin(a)) for a in (math.tau * k / SIDES for k in range(SIDES))]
            if not (x0 < x1 and y0 < y1 and z0 < z1):
                raise ValueError
        except ValueError:
            raise Failed(f'"{text}" is not a shape: write {FORMS}. The first corner of a box is the low one') from None
        return Shape(text.strip(), *prism(outline, z0, z1))
    if text.strip().lower().endswith(('.stl', '.3mf')):
        return mesh(text.strip())
    if not re.fullmatch(r'[\d.\s]*:[\d.\s]*', text):
        raise Failed(f'"{text}" is not a place in the model: write {FORMS}')
    return zrange(text)


def mesh(path):
    try:
        parts = [(os.path.basename(path), None, *models.read_stl(path))] if path.lower().endswith('.stl') else models.read_plain_3mf(path)[0]
    except (OSError, zipfile.BadZipFile) as e:
        raise Failed(f'{path}: {e}') from None
    verts, faces = [], []
    for name, _, vs, fs in parts:
        if n := models.open_edges(fs):
            raise Failed(f'{path}: "{name}" is not a closed shape ({n} open edges), so nobody can say what is inside it')
        turned, n = models.volume(vs, fs) < 0, len(verts)
        verts += vs
        faces += [tuple(n + i for i in (f[::-1] if turned else f)) for f in fs]
    return Shape(os.path.basename(path), verts, faces)


class Range:
    """All of the model between two heights."""

    def __init__(self, z):
        self.z, self.name = tuple(z), mm(z)

    def cut(self, top, height):
        return self if self.z[0] + 1e-3 < top <= self.z[1] + 1e-3 else None

    def has(self, x, y):
        return True


class Shape:
    """A closed mesh, in mm. Its normals point out."""

    def __init__(self, name, verts, faces):
        self.name, self.verts, self.faces = name, verts, faces
        self.low, self.high = ([f(v[i] for v in verts) for i in range(3)] for f in (min, max))
        self.z = max(0.0, self.low[2]), self.high[2]
        if min(h - l for l, h in zip(self.low, self.high)) < 1e-6:
            raise Failed(f'{name} has no volume')
        self.slabs, self.by = None, (0, 0, 0)

    def moved(self, by):
        s = Shape(self.name, [tuple(a + b for a, b in zip(v, by)) for v in self.verts], self.faces)
        s.by = tuple(a + b for a, b in zip(self.by, by))
        return s

    def key(self):
        return [self.verts, self.faces]

    def pack(self):
        """The mesh as text, to 0.001 mm."""
        b = struct.pack(f'<2I{3 * len(self.verts)}i{3 * len(self.faces)}I', len(self.verts), len(self.faces),
                        *(round(1000 * c) for v in self.verts for c in v), *(i for f in self.faces for i in f))
        return base64.b64encode(zlib.compress(b, 9)).decode()

    @classmethod
    def unpack(cls, name, text):
        b = zlib.decompress(base64.b64decode(text))
        n, m = struct.unpack_from('<2I', b)
        v, f = struct.unpack_from(f'<{3 * n}i', b, 8), struct.unpack_from(f'<{3 * m}I', b, 8 + 12 * n)
        three = lambda a: list(zip(*[iter(a)] * 3))
        return cls(name, [tuple(c / 1000 for c in p) for p in three(v)], three(f))

    def cut(self, top, height):
        """The outline where Bambu Studio cuts this layer, in its middle, or None if the shape is not there."""
        z = top - height / 2 + TIE / 2
        if not self.low[2] <= z < self.high[2]:
            return None
        if self.slabs is None:          # the triangles of each mm of height
            self.slabs = {}
            for f in self.faces:
                zs = [self.verts[i][2] for i in f]
                for k in range(math.floor(min(zs)), math.floor(max(zs)) + 1):
                    self.slabs.setdefault(k, []).append(f)
        lines = []
        for f in self.slabs.get(math.floor(z), ()):
            p = [self.verts[i] for i in f]
            up = down = None
            for a, b in zip(p, p[1:] + p[:1]):
                if (a[2] <= z) != (b[2] <= z):
                    t = (z - a[2]) / (b[2] - a[2])
                    at = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
                    if a[2] <= z: up = at
                    else: down = at
            if up:
                lines.append((up, down))
        return Outline(lines) if lines else None


class Outline:
    """A shape cut at one height: lines (start, end), with the inside always on the same side."""

    def __init__(self, lines):
        self.lines, self.rows = lines, {}       # rows: the lines of each mm of Y
        for a, b in lines:
            if a[1] != b[1]:
                for k in range(math.floor(min(a[1], b[1])), math.floor(max(a[1], b[1])) + 1):
                    self.rows.setdefault(k, []).append((a, b))

    def has(self, x, y):
        """True if the point is inside. Bodies that overlap count as one."""
        turns = 0
        for (x0, y0), (x1, y1) in self.rows.get(math.floor(y), ()):
            if (y0 <= y) != (y1 <= y) and x0 + (y - y0) / (y1 - y0) * (x1 - x0) > x:
                turns += 1 if y0 <= y else -1
        return turns != 0


def place(where):
    return where if isinstance(where, (Range, Shape)) else Range(where)


def bounds(low, high):
    return ', '.join(f'{n} {a:g} to {b:g}' for n, a, b in zip('XYZ', *([round(v, 2) for v in x] for x in (low, high))))


def touch(a, b):
    return all(l < h for l, h in zip(map(max, a[0], b[0]), map(min, a[1], b[1])))


def bed(cfg):
    """(width, depth) of the plate of a project."""
    corners = [[float(v) for v in p.split('x')] for p in cfg.get('printable_area') or ()]
    return tuple(max(c[i] for c in corners) for i in (0, 1)) if corners else (256.0, 256.0)


def wide(shape, low, high):
    """The mesh of a shape with two needles of 0.01 mm beside the model (low, high), at opposite corners. Bambu Studio moves the box
    of each part to 0,0 before it looks whether a modifier touches the model. With ranges of heights, it then ignores a small shape
    that is away from the middle (PrintApply.cpp, trafo_for_bbox). The needles make the box of the shape larger than the model."""
    verts, faces = list(shape.verts), list(shape.faces)
    far = 1 + 2 * max(h[i] - l[i] for l, h in ((low, high), (shape.low, shape.high)) for i in (0, 1))
    x, y = ((l + h) / 2 for l, h in zip(shape.low[:2], shape.high[:2]))
    for d in (-1, 1):
        a, b, t = x + d * far, y + d * far, d * 0.01
        vs, fs = prism([(a, b), (a - t, b), (a, b - t)], shape.low[2], shape.high[2])
        faces += [tuple(i + len(verts) for i in f) for f in fs]
        verts += vs
    return verts, faces


def dots(lines, step=0.25):
    """Points along the lines: (x, y, direction x, direction y, length for which it stands)."""
    for (x0, y0), (x1, y1) in lines:
        if long := math.hypot(x1 - x0, y1 - y0):
            n = math.ceil(long / step)
            for k in range(n):
                t = (k + 0.5) / n
                yield x0 + t * (x1 - x0), y0 + t * (y1 - y0), (x1 - x0) / long, (y1 - y0) / long, long / n


def missed(project, plate, size, shape, levels=9):
    """Surface of the model that is just outside a shape and parallel to its side: the strip between them gets the settings of the
    rest, and its own walls. Returns None, or (how far outside in mm, mm along the side, low corner, high corner) in mm on the plate."""
    solid = lambda vs, fs: Shape('part', vs, [f[::-1] for f in fs] if models.volume(vs, fs) < 0 else fs)
    flat = lambda vs: min(max(v[i] for v in vs) - min(v[i] for v in vs) for i in range(3)) < 1e-6
    parts = [solid(vs, fs) for _, _, vs, fs in models.on_plate(project, plate, size)[2] if not flat(vs)]
    parts = [p for p in parts if touch(([v - NEAR for v in p.low], [v + NEAR for v in p.high]), (shape.low, shape.high))]
    z0, z1 = max(shape.z[0], min((p.low[2] for p in parts), default=0)), min(shape.z[1], max((p.high[2] for p in parts), default=0))
    cell = lambda x, y: (math.floor(x / NEAR), math.floor(y / NEAR))
    found, most, far = [], 0.0, 0.0
    for k in range(levels):
        z = z0 + (k + 0.5) / levels * (z1 - z0)
        side, cuts = shape.cut(z, 0), [c for p in parts if (c := p.cut(z, 0))]
        if not side:
            continue
        near, along = {}, 0.0
        for x, y, dx, dy, _ in dots(side.lines):
            near.setdefault(cell(x, y), []).append((x, y, dx, dy))
        for c in cuts:
            for x, y, dx, dy, long in dots(c.lines):
                if not all(l - NEAR < v < h + NEAR for l, v, h in zip(shape.low, (x, y), shape.high)):
                    continue
                i, j = cell(x, y)
                d, way, off = min(((math.hypot(x - q[0], y - q[1]), q[2] * dx + q[3] * dy, abs((x - q[0]) * q[3] - (y - q[1]) * q[2])) for a in (-1, 0, 1) for b in (-1, 0, 1)
                              for q in near.get((i + a, j + b), ())), default=(NEAR, 0, 0))
                # 0.02: a side that is on the surface is right
                if 0.02 < off and d < NEAR and way > 0.9 and not side.has(x, y) and not any(o is not c and o.has(x, y) for o in cuts):
                    along += long; far = max(far, off); found.append((x, y, z))
        most = max(most, along)
    return (far, most, *([f(v[i] for v in found) for i in range(3)] for f in (min, max))) if most > 2 else None


@functools.lru_cache(maxsize=8)         # the search asks for the same one again and again
def placed(project, plate, size, shapes):
    """Put shapes, in mm on the plate, into a project as Bambu Studio's modifiers. `size`: of the plate.
    Returns (text of the model file, {object id: [(part id, number of the shape)]}), to finish with `settings`."""
    with zipfile.ZipFile(project) as z:
        text = z.read('3D/3dmodel.model').decode('utf-8')
        ids = [int(i) for n in z.namelist() if n.lower().endswith('.model')
               for i in re.findall(r'<object\b[^>]*?\bid="(\d+)"', z.read(n).decode('utf-8', 'replace'))]
    here, origin, parts, owners = models.on_plate(project, plate, size)
    places = {}
    for (_, _, vs, _), (oid, *_) in zip(parts, owners):
        places.setdefault(oid, []).extend(vs)
    box = lambda vs: ([min(v[i] for v in vs) for i in range(3)], [max(v[i] for v in vs) for i in range(3)])
    places = {oid: box(vs) for oid, vs in places.items()}
    copies = {}
    for m in re.finditer(r'<item\b[^>]*>', text):
        oid = re.search(r'\bobjectid="([^"]+)"', m[0])[1]
        at = re.search(r'\btransform="([^"]+)"', m[0])
        copies.setdefault(oid, []).append(None if 'printable="0"' in m[0] else [float(v) for v in at[1].split()] if at else models.IDENT)
    added, new, used = {}, [], max(ids)
    for n, s in enumerate(shapes):
        owners = [oid for oid, b in places.items() if touch(b, (s.low, s.high))]
        if not owners:
            back = lambda b: bounds(*([x - d for x, d in zip(v, s.by)] for v in b))
            raise Failed(f'the region {s.name} does not touch the model. In mm, in the coordinates of the model, the region is at '
                         f'{back((s.low, s.high))}, and the model at {back(box([v for b in places.values() for v in b]))}')
        for oid in owners:
            mine = [m for k, m in enumerate(copies[oid]) if m and here(oid, k)]
            if len(mine) != 1:
                raise Failed(f'the region {s.name} is on an object that is {len(mine)} times on the plate. Bambu Studio gives all copies the same '
                             'settings, so make a separate object of the one with the region')
            used += 1
            back = models.mul([1, 0, 0, 0, 1, 0, 0, 0, 1, *origin, 0], models.inverse(mine[0]))
            vs, fs = wide(s, *places[oid])
            vs = [models.apply(back, (x, y, z - TIE)) for x, y, z in vs]
            fs = [f[::-1] for f in fs] if models.volume(vs, fs) < 0 else fs
            new.append(f'<object id="{used}" type="model"><mesh><vertices>' + ''.join('<vertex x="%.6f" y="%.6f" z="%.6f"/>' % v for v in vs)
                       + '</vertices><triangles>' + ''.join('<triangle v1="%d" v2="%d" v3="%d"/>' % tuple(f) for f in fs) + '</triangles></mesh></object>\n')
            added.setdefault(oid, []).append((used, n))
    for oid, parts in added.items():
        o = re.search(rf'<object\b[^>]*?\bid="{oid}".*?</object>', text, re.S)
        end = o[0].rfind('</components>')
        if end < 0:
            raise Failed('the model file has an object without parts. Open the project in Bambu Studio and save it again')
        at = o.start() + end
        text = text[:at] + ''.join(f'<component objectid="{i}"/>' for i, _ in parts) + text[at:]
    first = re.search(r'<object\b', text).start()
    return text[:first] + ''.join(new) + text[first:], added


def missed_text(shape, found):
    """The warning for what `missed` found, in the coordinates that the user wrote."""
    far, along, *box = found
    at = bounds(*([a - b for a, b in zip(v, shape.by)] for v in box))
    return (f'the region {shape.name} ends inside the model, up to {far:.1f} mm before a surface that goes along its side for {along:.0f} mm '
            f'(at {at}). This thin strip gets the settings of the rest and its own walls, so it is weak and the surface does not have the '
            'settings of the region. Make the region larger there, at least 0.5 mm past the surface')


def settings(project, added, names, values):
    """The text of model_settings.config with the settings of each modifier. `names`, `values`: of each shape."""
    with zipfile.ZipFile(project) as z:
        text = z.read('Metadata/model_settings.config').decode('utf-8')
    for oid, parts in added.items():
        o = re.search(rf'<object id="{oid}".*?(?=</object>)', text, re.S)
        if not o:
            raise Failed(f'the project says nothing about its object {oid}. Open it in Bambu Studio and save it again')
        meta = lambda k, v: f'<metadata key="{k}" value={quoteattr(str(v))}/>'
        text = text[:o.end()] + ''.join(
            f'<part id="{i}" subtype="modifier_part">' + meta('name', 'region ' + names[n]) + meta('matrix', '1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1')
            + ''.join(meta(k, v) for k, v in values[n].items()) + '</part>\n' for i, n in parts) + text[o.end():]
    return text
