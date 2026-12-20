"""Read STL and 3MF meshes."""
import math, re, struct, zipfile
import xml.etree.ElementTree as ET

from make_print import Failed

CORE = '{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}'
PROD = '{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}'
MAT = '{http://schemas.microsoft.com/3dmanufacturing/material/2015/02}'

SUPPORT_KEYS = ('enable_support', 'support_type', 'support_on_build_plate_only')     # an object's own value wins


def read_stl(path):
    b = open(path, 'rb').read()
    tris = []
    n = struct.unpack('<I', b[80:84])[0] if len(b) >= 84 else 0
    if len(b) == 84 + 50 * n and n:
        for i in range(n):
            f = struct.unpack('<9f', b[84 + 50 * i + 12:84 + 50 * i + 48])
            tris.append((f[:3], f[3:6], f[6:9]))
    else:
        v = [tuple(map(float, m)) for m in re.findall(r'vertex\s+(\S+)\s+(\S+)\s+(\S+)', b.decode(errors='replace'))]
        tris = [tuple(v[i:i + 3]) for i in range(0, len(v) - 2, 3)]
    if not tris:
        raise Failed(f'{path}: no triangles')
    idx, verts, faces = {}, [], []
    for t in tris:
        f = []
        for p in t:
            if p not in idx:
                idx[p] = len(verts); verts.append(p)
            f.append(idx[p])
        if len(set(f)) == 3:
            faces.append(tuple(f))
    return verts, faces


def mul(a, b):
    """3MF 4x3 row-vector transforms: apply a, then b."""
    def row(i, v):
        return [sum(a[i * 3 + k] * b[k * 3 + j] for k in range(3)) + (b[9 + j] if v else 0) for j in range(3)]
    return row(0, 0) + row(1, 0) + row(2, 0) + row(3, 1)


IDENT = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]


def apply(m, p):
    return tuple(p[0] * m[j] + p[1] * m[3 + j] + p[2] * m[6 + j] + m[9 + j] for j in range(3))


def inverse(m):
    """The transform that takes back m."""
    a, b, c, d, e, f, g, h, i, *t = m
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    r = [x / det for x in (e * i - f * h, c * h - b * i, b * f - c * e, f * g - d * i, a * i - c * g, c * d - a * f, d * h - e * g, b * g - a * h, a * e - b * d)]
    return r + [-v for v in apply(r + [0, 0, 0], t)]


def read_plain_3mf(path, pick=None):
    """Parts [(name, colour or None, verts, faces)] of a standard 3MF, in world coordinates (mm), and warnings.

    pick(object id, n) selects the n-th copy of an object in the build (from 0). It returns None to leave the copy out,
    or (the ids of its parts to leave out, a list that gets one entry for each part it adds, the entry)."""
    z = zipfile.ZipFile(path)
    names = {n.lstrip('/').lower(): n for n in z.namelist()}
    docs, warn = {}, []

    def doc(p):
        p = p.lstrip('/').lower()
        if p not in docs:
            if p not in names:
                raise Failed(f'{path}: missing {p}')
            r = ET.fromstring(z.read(names[p]))
            col, obj = {}, {}
            for g in r.iter():
                if g.tag == CORE + 'basematerials':
                    col[g.get('id')] = [b.get('displaycolor') for b in g.findall(CORE + 'base')]
                elif g.tag == MAT + 'colorgroup':
                    col[g.get('id')] = [c.get('color') for c in g.findall(MAT + 'color')]
                elif g.tag == CORE + 'object':
                    obj[g.get('id')] = g
            docs[p] = (r, col, obj)
        return docs[p]

    root = next((n for n in names if n.endswith('3d/3dmodel.model')), None) or next((n for n in names if n.endswith('.model')), None)
    if not root:
        raise Failed(f'{path}: no 3D model inside')
    r, _, _ = doc(root)
    unit = {'micron': .001, 'millimeter': 1, 'centimeter': 10, 'inch': 25.4, 'foot': 304.8, 'meter': 1000}[r.get('unit', 'millimeter')]
    parts = []

    def xf(s):
        return [float(v) for v in s.split()] if s else IDENT

    def walk(p, oid, m, name, colour, skip=()):
        if oid in skip:
            return
        _, col, obj = doc(p)
        o = obj.get(oid)
        if o is None:
            raise Failed(f'{path}: object {oid} not found')
        if o.get('type', 'model') not in ('model', 'solidsupport'):
            return
        if o.get('pid') in col:
            c = col[o.get('pid')]
            i = int(o.get('pindex') or 0)
            colour = (c[i] if i < len(c) else None) or colour
        name = o.get('name') or name
        mesh = o.find(CORE + 'mesh')
        if mesh is not None:
            vs = [apply(m, (float(v.get('x')), float(v.get('y')), float(v.get('z')))) for v in mesh.iter(CORE + 'vertex')]
            fs, tri_col = [], set()
            for t in mesh.iter(CORE + 'triangle'):
                fs.append((int(t.get('v1')), int(t.get('v2')), int(t.get('v3'))))
                if t.get('pid') in col and t.get('p1'):
                    tri_col.add((t.get('pid'), t.get('p1')))
            if len(tri_col) > 1:
                warn.append(f'"{name}" colours single triangles; only whole objects get a filament. Make each colour its own object.')
            elif tri_col:
                pid, p1 = tri_col.pop()
                colour = col[pid][int(p1)] or colour
            if fs:
                parts.append((name or f'part {len(parts) + 1}', colour, vs, fs))
        for c in o.iter(CORE + 'component'):
            walk(c.get(PROD + 'path') or p, c.get('objectid'), mul(xf(c.get('transform')), m), name, colour, skip)

    scale = [unit, 0, 0, 0, unit, 0, 0, 0, unit, 0, 0, 0]
    copies = {}
    for it in r.iter(CORE + 'item'):
        oid = it.get('objectid')
        n = copies[oid] = copies.get(oid, -1) + 1
        chosen = pick(oid, n) if pick else ((), [], None)
        if chosen is None or it.get('printable') == '0':
            continue
        skip, owners, entry = chosen
        before = len(parts)
        walk(it.get(PROD + 'path') or root, oid, mul(xf(it.get('transform')), scale), None, None, skip)
        owners += [entry] * (len(parts) - before)
    if not parts:
        raise Failed(f'{path}: nothing to print in its <build>')
    return parts, warn


def plate_origin(n, plates, width, depth):
    """Where Bambu Studio puts plate n (from 1) of a project: rows of plates, a fifth of a plate apart."""
    cols = math.ceil(math.sqrt(plates))
    return (n - 1) % cols * width * 1.2, -((n - 1) // cols) * depth * 1.2


def read_plate(path, plate, bed):
    """What Bambu Studio prints on one plate: (parts in bed coordinates, the support settings of each part's object).

    bed: its (width, depth). Raises Failed for what the meshes alone cannot show."""
    _, _, parts, owners = on_plate(path, plate, bed)
    if odd := sorted({k for _, _, kinds in owners for k in kinds} - {'normal part', 'modifier part'}):
        raise Failed('the model has a ' + ' and a '.join(odd))
    return parts, [own for _, own, _ in owners]


def on_plate(path, plate, bed):
    """(function(object id, number of the copy): is it on this plate, where the plate starts, parts in bed coordinates,
    (object id, support settings, kinds of parts in that object) of each part)"""
    with zipfile.ZipFile(path) as z:
        name = 'Metadata/model_settings.config'
        root = ET.fromstring(z.read(name)) if name in z.namelist() else ET.Element('config')
    meta = lambda e: {m.get('key'): m.get('value') for m in e.findall('metadata')}
    plates = [(meta(p).get('plater_id'), [meta(i) for i in p.findall('model_instance')]) for p in root.findall('plate')]
    objects = {}
    for o in root.findall('object'):
        kinds = {p.get('id'): p.get('subtype', 'normal_part') for p in o.findall('part')}
        own = {k: v for k, v in meta(o).items() if k in SUPPORT_KEYS}
        objects[o.get('id')] = (kinds, own)
    here = next((inst for n, inst in plates if n == str(plate)), None)
    if len(plates) > 1 and here is None:
        raise Failed(f'plate {plate} is not listed in the project')
    listed = {(i.get('object_id'), int(i.get('instance_id') or 0)) for i in here or ()}
    owners = []
    here = lambda oid, n: (oid, n) in listed or not listed and len(plates) <= 1

    def pick(oid, n):
        if not here(oid, n):
            return None
        kinds, own = objects.get(oid, ({}, {}))
        return {i for i, k in kinds.items() if k == 'modifier_part'}, owners, (oid, own, {k.replace('_', ' ') for k in kinds.values()})
    parts = read_plain_3mf(path, pick)[0]
    x0, y0 = plate_origin(plate, len(plates), *bed) if len(plates) > 1 else (0, 0)
    if len(plates) > 1:
        parts = [(n, c, [(x - x0, y - y0, z) for x, y, z in vs], fs) for n, c, vs, fs in parts]
        if not all(-1 <= x <= bed[0] + 1 and -1 <= y <= bed[1] + 1 for p in parts for x, y, _ in p[2]):
            raise Failed(f'the place of plate {plate} is not where it should be')
    return here, (x0, y0), parts, owners


def volume(vs, fs):
    v = 0.0
    for a, b, c in fs:
        (x1, y1, z1), (x2, y2, z2), (x3, y3, z3) = vs[a], vs[b], vs[c]
        v += x1 * (y2 * z3 - y3 * z2) - y1 * (x2 * z3 - x3 * z2) + z1 * (x2 * y3 - x3 * y2)
    return v / 6


def open_edges(fs):
    n = {}
    for f in fs:
        for a, b in ((f[0], f[1]), (f[1], f[2]), (f[2], f[0])):
            n[(a, b)] = n.get((a, b), 0) + 1
    return sum(1 for (a, b), k in n.items() if n.get((b, a), 0) != k)
