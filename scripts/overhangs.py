"""Estimate where support might be needed, in bed coordinates, before slicing."""
import io
import math
import re
from collections import defaultdict

import models

CELL = 0.5       # mm between vertical probes
ANGLE = 40       # degrees above horizontal, also used for normal(auto)
MIN_GAP = 0.2    # ignore the bed and touching faces in multipart models
MIN_CELLS = 4    # 1 mm² projected area


def _samples(p, q, r, det, xs, ys):
    """Vertical line/triangle intersections over the projected bounding box."""
    ux, uy, uz = (q[i] - p[i] for i in range(3))
    vx, vy, vz = (r[i] - p[i] for i in range(3))
    for j in ys:
        y = (j + 0.5) * CELL - p[1]
        for i in xs:
            x = (i + 0.5) * CELL - p[0]
            u = (x * vy - y * vx) / det
            v = (y * ux - x * uy) / det
            if min(u, v, 1 - u - v) >= -1e-8:
                yield (i, j), p[2] + u * uz + v * vz


def _cells(a, b, c):
    return range(math.floor(min(a, b, c) / CELL), math.ceil(max(a, b, c) / CELL))


def _regions(points, path):
    """Join adjacent unsupported probes. Keep disjoint ends of a part separate."""
    while points:
        (x, y), z = points.popitem()
        pending = [(x, y)]
        x0 = x1 = x
        y0 = y1 = y
        count = 0
        while pending:
            x, y = pending.pop()
            count += 1
            x0, x1 = min(x, x0), max(x, x1)
            y0, y1 = min(y, y0), max(y, y1)
            for key in ((x-1, y), (x+1, y), (x, y-1), (x, y+1)):
                if key in points:
                    pending.append(key)
                    z = min(z, points.pop(key))
        if count >= MIN_CELLS:
            yield dict(path=path, area_mm2=count * CELL**2, underside_z_mm=round(z, 2),
                       bounds_mm=[x0 * CELL, y0 * CELL, (x1+1) * CELL, (y1+1) * CELL])


def scan(parts):
    """Check downward faces against upward faces of *all* parts, including other colours.

    A lower roof can touch the underside, or obstruct a straight support from the bed.
    A gap may also be bridgeable. Leave placement and bridge decisions to the slicer.
    """
    limit = math.cos(math.radians(ANGLE))
    budget = 8_000_000
    hits = 0
    down, up = defaultdict(set), defaultdict(set)
    for _, _, vs, fs in parts:
        orientation = -1 if models.volume(vs, fs) < 0 else 1
        for a, b, c in fs:
            p, q, r = vs[a], vs[b], vs[c]
            ux, uy, uz = (q[i] - p[i] for i in range(3))
            vx, vy, vz = (r[i] - p[i] for i in range(3))
            det = ux * vy - uy * vx
            if abs(det) < 1e-10:
                continue
            bottom = det * orientation < 0
            if bottom and (max(p[2], q[2], r[2]) <= MIN_GAP or
                           abs(det) < limit * math.hypot(uy*vz - uz*vy, uz*vx - ux*vz, det)):
                continue
            xs, ys = _cells(p[0], q[0], r[0]), _cells(p[1], q[1], r[1])
            budget -= len(xs) * len(ys)
            if budget < 0:
                return unavailable('mesh exceeds the support scan budget')
            target = down if bottom else up
            for key, z in _samples(p, q, r, det, xs, ys):
                if z > MIN_GAP:
                    hits += 1
                    if hits > 750_000:
                        return unavailable('too many surface intersections')
                    target[key].add(round(z, 5))
    clear, blocked = {}, {}
    for key, bottoms in down.items():
        for z in sorted(bottoms):
            below = max((h for h in up.get(key, ()) if h <= z + 0.01), default=0)
            if z - below > MIN_GAP:
                (blocked if below else clear).setdefault(key, z)
    areas = [*_regions(clear, 'plate'), *_regions(blocked, 'model')]
    areas.sort(key=lambda a: (-a['area_mm2'], a['bounds_mm']))
    recommendation = 'everywhere' if any(a['path'] == 'model' for a in areas) else 'plate' if areas else 'none'
    return dict(recommendation=recommendation, regions=areas, reason=None)


def unavailable(reason):
    return dict(recommendation='unknown', regions=[], reason=reason)


def settings(scan, mode, cfg, keep):
    """Auto may add removable bed supports. Never silently fill cavities with support."""
    if mode == 'project' or 'enable_support' in keep:
        return {}
    if mode == 'off':
        return {'enable_support': '0'}
    if mode == 'auto':
        if cfg.get('enable_support') == '1' or 'manual' in cfg.get('support_type', ''):
            return {}
        if not any(r['path'] == 'plate' for r in scan['regions']):
            return {}
        mode = 'plate'
    opts = dict(enable_support='1', support_type='normal(auto)',
                support_on_build_plate_only='1' if mode == 'plate' else '0',
                support_threshold_angle=str(ANGLE), support_remove_small_overhang='0')
    return {k: v for k, v in opts.items() if k not in keep}


def location(region):
    x, y, u, v = region['bounds_mm']
    return f'X{x:.1f}–{u:.1f}, Y{y:.1f}–{v:.1f} mm'


def offset(cfg):
    """Bambu emits carriage positions, e.g. X1C '0x2' puts Y 2 mm below the bed coordinate."""
    value = cfg.get('extruder_offset', ['0x0'])
    value = value[0] if isinstance(value, list) and value else value
    match = re.fullmatch(r'(-?[\d.]+)x(-?[\d.]+)', str(value))
    return tuple(map(float, match.groups())) if match else (0, 0)


def _crosses(start, end, bounds):
    """Clip the segment to each XY interval. Interface lines often extend past both edges."""
    lo, hi = 0.0, 1.0
    for p, q, a, b in zip(start, end, bounds[:2], bounds[2:]):
        if p == q:
            if not a <= p <= b:
                return False
        else:
            u, v = (a - p) / (q - p), (b - p) / (q - p)
            lo, hi = max(lo, min(u, v)), min(hi, max(u, v))
    return lo <= hi


def check_paths(regions, gcode, cfg):
    """Look for support extrusion below each of the largest eight patches.

    This checks for nearby material, not complete coverage. Bambu labels each feature
    and uses absolute XY, relative E. Ignore travels, wipes and priming moves.
    """
    dx, dy = offset(cfg)
    ceiling = max(area['underside_z_mm'] for area in regions)
    z = None
    support = False
    pos = None
    for area in regions:
        area['support_z_mm'] = None
    for line in io.BytesIO(gcode):
        if line.startswith(b'; Z_HEIGHT:'):
            z = float(line.split(b':')[1])
            support = False
            pos = None
        elif line.startswith(b'; FEATURE:'):
            support = line.startswith(b'; FEATURE: Support')
        elif z is not None and line.startswith((b'G0 ', b'G1 ', b'G2 ', b'G3 ')):
            if z > ceiling:
                continue
            fields = dict(re.findall(rb' ([XYE])(-?[\d.]+)', line.partition(b';')[0]))
            if b'X' not in fields and b'Y' not in fields:
                continue
            if pos is None and (b'X' not in fields or b'Y' not in fields):
                continue
            prev = pos
            pos = (float(fields[b'X']) + dx if b'X' in fields else prev[0],
                   float(fields[b'Y']) + dy if b'Y' in fields else prev[1])
            if not support or float(fields.get(b'E', 0)) <= 0 or pos == prev:
                continue
            start = prev if prev and line.startswith((b'G0 ', b'G1 ')) else pos
            for area in regions:
                if 0 < area['underside_z_mm'] - z <= 1 and _crosses(start, pos, area['bounds_mm']):
                    area['support_z_mm'] = max(area['support_z_mm'] or 0, z)


def report(scan, mode, cfg, roles, warnings, gcode):
    enabled = cfg.get('enable_support') == '1'
    plate = cfg.get('support_on_build_plate_only') == '1'
    volume = sum(v['volume_mm3'] for k, v in roles.items() if k.lower().startswith('support'))
    if scan['reason']:
        warnings.append(f"Support scan unavailable ({scan['reason']}). Check overhangs in Preview.")
    checked = scan['regions'][:8]
    if checked:
        check_paths(checked, gcode, cfg)
        where = ' / '.join(location(r) for r in scan['regions'][:3])
        warnings.append(f"Possible overhangs near {where}. Check for bridges and removable support in Preview.")
        if not volume:
            warnings.append("No support extrusion detected. Review the overhangs before printing.")
        elif missing := [location(r) for r in checked if r['support_z_mm'] is None]:
            warnings.append("Could not confirm support close below " + ' / '.join(missing[:3]) + ". Inspect those areas.")
        if scan['recommendation'] == 'everywhere' and (not enabled or plate):
            warnings.append("Some overhangs sit above the model. Consider --supports everywhere only if support can be removed.")
    return dict(scan, mode=mode, enabled=enabled, plate_only=plate, type=cfg.get('support_type'),
                volume_mm3=round(volume, 3))
