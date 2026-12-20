"""Keep the settings that decide a fit the same from one print to the next.

usage: python3 lock.py save PRINT LOCK.json [--z LOW:HIGH] [--plate N]
       python3 lock.py compare PRINT PRINT --z LOW:HIGH [--z LOW:HIGH] [--plate N]
       python3 lock.py show LOCK.json

save      copies the settings of a finished print into a small file, the lock. Use it in the next print with
          autoprint.py MODEL --region LOW:HIGH=LOCK.json. The region of the next model gets these settings. The
          sliders decide the rest. If PRINT has regions itself, save copies the settings of the region that --z is in.
compare   shows what is different in the region: real layer height, line width, speed, acceleration, fan and layer time.
          With two --z, the second one is for the second print.
show      prints a lock in a short form.

PRINT     a finished .gcode.3mf or a .gcode from Bambu Studio.
--z       the region in mm above the plate. An empty side has no limit, for example --z 3: is all above 3 mm. For save, it
          is the place of the fit surface in PRINT. The lock then also holds what the G-code really does there.
--plate N plate of a multi-plate file (default 1)

What a lock holds, and where it applies: docs/REGIONS_SPEC.md, section 3. A lock of a private model is private too.
Contacts nothing and slices nothing. Exit code 0, or 1 with a message.
"""
import environment
environment.newer_python()
import argparse, json, math, os, re, sys, tempfile, zipfile
import xml.etree.ElementTree as ET

from make_print import Failed, gbench
import measure

VERSION = 1
MARK = '; fit_lock = '
TOP = 1000.0        # above every print

# Bambu Studio keeps these for each region, so a range of Z can have its own
BAND = '''layer_height wall_loops detect_thin_wall outer_wall_line_width inner_wall_line_width sparse_infill_line_width
internal_solid_infill_line_width top_surface_line_width outer_wall_speed inner_wall_speed sparse_infill_speed
internal_solid_infill_speed top_surface_speed gap_infill_speed bridge_speed small_perimeter_speed small_perimeter_threshold
vertical_shell_speed detect_overhang_wall enable_overhang_speed overhang_1_4_speed overhang_2_4_speed overhang_3_4_speed
overhang_4_4_speed overhang_totally_speed smooth_speed_discontinuity_area smooth_coefficient enable_height_slowdown
sparse_infill_density sparse_infill_pattern infill_direction infill_wall_overlap infill_combination
internal_solid_infill_pattern top_surface_pattern bottom_surface_pattern top_surface_density bottom_surface_density
top_shell_layers top_shell_thickness bottom_shell_layers bottom_shell_thickness ensure_vertical_shell_thickness
minimum_sparse_infill_area bridge_flow print_flow_ratio top_solid_infill_flow_ratio filter_out_gap_fill precise_outer_wall
alternate_extra_wall embedding_wall_into_infill ironing_type fuzzy_skin seam_slope_type'''.split()
# one value for the full print in Bambu Studio; `rewrite` changes them in the G-code of the region only
ACCEL = '''default_acceleration outer_wall_acceleration inner_wall_acceleration top_surface_acceleration
sparse_infill_acceleration'''.split()
# one value for the full print, and no way around that
WHOLE = '''line_width wall_generator wall_sequence wall_transition_length wall_transition_filter_deviation wall_transition_angle
wall_distribution_count min_feature_size min_bead_width top_one_wall_type top_area_threshold xy_hole_compensation
xy_contour_compensation enable_circle_compensation circle_compensation_manual_offset elefant_foot_compensation
slice_closing_radius slicing_mode precise_z_height seam_position seam_gap wipe_speed role_base_wipe_speed
detect_narrow_internal_solid_infill resolution enable_arc_fitting'''.split()
# the first layer; only if the region includes it
FIRST = '''initial_layer_print_height initial_layer_line_width initial_layer_speed initial_layer_infill_speed
initial_layer_acceleration initial_layer_flow_ratio'''.split()
# never changed by a lock: they come with the filament, and must be equal
FILAMENT = '''filament_settings_id filament_type nozzle_temperature filament_flow_ratio filament_max_volumetric_speed
filament_shrink fan_min_speed fan_max_speed overhang_fan_speed overhang_fan_threshold fan_cooling_layer_time
slow_down_for_layer_cooling slow_down_layer_time slow_down_min_speed no_slow_down_for_cooling_on_outwalls
additional_cooling_fan_speed enable_pressure_advance pressure_advance'''.split()
NOT_WALLS_OR_FILL = 'Custom', 'Prime tower', 'Brim', 'Skirt', 'Flush'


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


def header(lines):
    """The settings that Bambu Studio writes into its G-code."""
    c, on = {}, False
    for l in lines:
        if l.startswith('; CONFIG_BLOCK_START'):
            on = True
        elif l.startswith('; CONFIG_BLOCK_END'):
            return c
        elif on and (m := re.match(r'; (\w+) = (.*)', l)):
            c[m[1]] = m[2].strip()
    raise Failed('no settings found: this reads only G-code from Bambu Studio')


def version(lines):
    return next((l[14:].strip() for l in lines[:10] if l.startswith('; BambuStudio ')), '?')


def items(value):
    """A setting with one value for each filament, as a list."""
    return [x.strip('" ') for x in value.split(';' if ';' in value or '"' in value else ',')]


def spools(lines, c):
    """The settings of each filament that the print uses."""
    used = next((l for l in lines[:60] if re.match(r'; filament: [\d, ]+$', l)), None)
    n = len(items(c['filament_settings_id']))
    used = [int(x) - 1 for x in used.split(':')[1].split(',')] if used else range(n)
    at = lambda v, i: v[i] if i < len(v) else v[0]
    return [{k: at(items(c[k]), i) for k in FILAMENT if k in c} for i in used]


def num(v):
    """The first value of a setting, from a project (perhaps a list) or from G-code (text)."""
    return float(str(v[0] if isinstance(v, list) else v).split(',')[0].rstrip('%'))


def embedded(lines):
    """The regions that a print was made with, lowest first: [{'z', 'lock'}]."""
    out = []
    for l in lines:
        if l.startswith(MARK):
            out.append(json.loads(l[len(MARK):]))
        if l.startswith('; CHANGE_LAYER'):
            break
    return out


def brim(lines):
    """True if the print has a brim. It does not change the size of a wall, but it keeps a part flat."""
    return any(l.startswith('; FEATURE: Brim') for l in lines)


def whole(lines, c):
    """A lock with everything that the header of the G-code says."""
    return {'fit_lock': VERSION, 'slicer': version(lines), 'hotend': num(c['nozzle_diameter']), 'plate': c.get('curr_bed_type'),
            'filaments': spools(lines, c), 'region': {k: c[k] for k in BAND if k in c},
            'acceleration': {k: c[k] for k in ACCEL if k in c}, 'first_layer': {k: c[k] for k in FIRST if k in c},
            'whole_print': {k: c[k] for k in WHOLE if k in c}, 'brim': brim(lines)}


def save(lines, z=None):
    """The lock of a finished print. `z`: where its fit surface is."""
    old = embedded(lines)
    if z:
        old = [o for o in old if o['z'][0] < z[1] - 1e-6 and z[0] < o['z'][1] - 1e-6]
    if len(old) > 1 or old and z and not old[0]['z'][0] - 1e-6 <= z[0] < z[1] <= old[0]['z'][1] + 1e-6:
        raise Failed(f"this print has regions with their own settings, {' and '.join(mm(o['z']) for o in old)}. Give a range inside one of them with --z")
    if old:
        lock, z = old[0]['lock'], z or tuple(old[0]['z'])
    else:
        lock = whole(lines, header(lines))
        if z:
            h, real = num(lock['region']['layer_height']), seen(lines, z).get('Outer wall')
            if real and abs(real['layer_height'] - h) > 0.005:
                raise Failed(f"the layers there are {real['layer_height']:g} mm and not the {h:g} mm of the settings. "
                             'This print has its own layer heights in some parts, which a lock cannot copy')
    return dict(lock, measured=seen(lines, z, layer_times(lines)) if z else None)


def goal(settings, cfg, nozzle):
    """A lock for settings that the search found, and that no print has used yet. It asks only for what one region can have."""
    text = lambda v: ','.join(map(str, v)) if isinstance(v, list) else str(v)
    c = {**cfg, **settings}
    return {'fit_lock': VERSION, 'hotend': nozzle, 'filaments': [], 'first_layer': {}, 'whole_print': {},
            'region': {k: text(c[k]) for k in BAND if k in c}, 'acceleration': {k: text(c[k]) for k in ACCEL if k in c}}


def load(path):
    try:
        with open(path) as f:
            lock = json.load(f)
        if lock.get('fit_lock') != VERSION:
            raise ValueError(f'version {lock.get("fit_lock")}, this tool reads version {VERSION}')
        for k in 'hotend', 'filaments', 'region', 'acceleration', 'first_layer', 'whole_print':
            lock[k]
        num(lock['region']['layer_height'])
        return lock
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as e:
        raise Failed(f'{path} is not a lock that this tool can use: {e}') from None


def spread(distance, height, least):
    """Layers that fill `distance` exactly: [(number, height)]. The last ones are thinner if it is not a multiple of `height`."""
    n = math.floor(distance / height + 1e-6)
    rest = distance - n * height
    if rest < 1e-4:
        return [(n, height)] if n else []
    for m in range(2, n + 2):       # share the rest over as few layers as possible, but at least two
        h = ((m - 1) * height + rest) / m
        if h >= least - 1e-6:
            return ([(n - m + 1, height)] if n - m + 1 else []) + [(m, h)]
    return None


def bands(regions, rest, first, least):
    """Ranges of Z with one layer height each: [(low, high, layer height, number of the region or None)], from the plate to the
    last region. `regions`: [(low, high, layer height)], lowest first. Layers end exactly at the start of each region, if thinner
    layers before it can do that. A region can become larger than asked for: down to the plate or to the region before it,
    and up to the end of its last layer. `rest`: layer height outside the regions. `first`: height of the first layer."""
    out, at = [], 0.0
    for i, (lo, hi, height) in enumerate(regions):
        gap = lo - (at or first)
        for n, h in (spread(gap, rest, least) or []) if gap > 1e-6 else []:
            end = (at or first) + n * h
            out.append((at, end, h, None))
            at = end
        start = at or first
        if i and hi <= start + 1e-6:
            raise Failed(f'the region from {mm((lo, hi))} has no place: the last layer of the region before it ends at {start:g} mm')
        if hi < TOP:
            hi = start + max(0, math.ceil((hi - start) / height - 1e-6)) * height
        out.append((at, hi, height, i))
        at = hi
    return [tuple(round(x, 5) for x in b[:3]) + (b[3],) for b in out]


class Fit:
    """One region of this model, and the lock that applies to it."""

    def __init__(self, lock, z, name='the lock'):
        self.lock, self.z, self.name = lock, z, name
        self.height = num(lock['region']['layer_height'])

    def key(self):
        """What the result depends on, for the cache."""
        return [{k: v for k, v in self.lock.items() if k != 'measured'}, self.z]

    def refuse(self, nozzle, presets):
        """Why this hot end and these filament presets cannot give the same fit, or None."""
        if abs(nozzle - self.lock['hotend']) > 1e-6:
            return f"{self.name} is for the {self.lock['hotend']:g} mm hot end"
        known = [f['filament_settings_id'] for f in self.lock['filaments']]
        for p in presets:
            if known and p not in known:
                return f"{self.name} is for {' and '.join(known)}, not for {p}"


def apart(fits):
    """The regions from low to high. Raises Failed if two of them cannot be in one print."""
    fits = sorted(fits, key=lambda f: f.z)
    for a, b in zip(fits, fits[1:]):
        if b.z[0] < a.z[1] - 1e-6:
            raise Failed(f'the regions {mm(a.z)} and {mm(b.z)} overlap. Regions must be at different heights')
    return fits


def agree(fits):
    """Raises Failed if two locks need different values of a setting that the slicer has only once."""
    has = {}
    for f in fits:
        for k, v in {**f.lock['whole_print'], 'hotend': f.lock['hotend']}.items():
            name, other = has.setdefault(k, (f.name, v))
            if not same(v, other):
                raise Failed(f'{name} needs {k} = {other}, and {f.name} needs {v}. There is only one value for the full print')


class Plan:
    """All regions of a print that have their own settings."""

    def __init__(self, fits):
        self.fits = apart(fits); agree(self.fits)

    def key(self):
        return [f.key() for f in self.fits]

    def refuse(self, nozzle, presets):
        return next((why for f in self.fits if (why := f.refuse(nozzle, presets))), None)

    def bands(self, rest, first, least):
        return bands([(*f.z, f.height) for f in self.fits], rest, first, least)

    def lowest(self, b):
        """The region that has the first layer, or None. `b`: from `bands`."""
        return None if b[0][3] is None else self.fits[b[0][3]]

    def settings(self, project, cfg, rest):
        """What to change in a project with layers of `rest` mm outside the regions, as `make_3mf` takes it."""
        least, most = num(cfg['min_layer_height']), num(cfg['max_layer_height'])
        over = {}
        for f in self.fits:
            if not least - 1e-6 <= f.height <= most + 1e-6:
                raise Failed(f'the {f.height:g} mm layers of {f.name} are outside the limits of the hot end, {least:g} to {most:g} mm')
            over.update((k, v) for k, v in f.lock['whole_print'].items() if k in cfg)
        if num(cfg.get('raft_layers', 0)):
            raise Failed('regions with their own settings do not work with a raft, because the raft moves the model up')
        first = num(cfg['initial_layer_print_height'])
        b = self.bands(rest, first, least)
        if low := self.lowest(b):
            over.update((k, v) for k, v in low.lock['first_layer'].items() if k in cfg)
            b = self.bands(rest, num(over.get('initial_layer_print_height', first)), least)
        with zipfile.ZipFile(project) as f:
            for n, what in ('Metadata/layer_config_ranges.xml', b'<range'), ('Metadata/layer_heights_profile.txt', b'|'):
                if n in f.namelist() and what in f.read(n):
                    raise Failed('the project has its own layer heights for some parts of the model. Remove them to use --region')
            model = f.read('3D/3dmodel.model').decode('utf-8', 'replace')
        objects = len(set(re.findall(r'<item\b[^>]*\bobjectid="(\d+)"', model))) or 1
        root = ET.Element('objects')
        for i in range(objects):
            o = ET.SubElement(root, 'object', id=str(i + 1))
            for lo, hi, height, n in b:
                r = ET.SubElement(o, 'range', min_z=f'{lo:.5f}', max_z=f'{hi:.5f}')
                own = {k: v for k, v in self.fits[n].lock['region'].items() if k in cfg} if n is not None else {}
                for k, v in {'extruder': '0', **own, 'layer_height': f'{height:.5g}'}.items():
                    ET.SubElement(r, 'option', opt_key=k).text = v
        over['__files'] = {'Metadata/layer_config_ranges.xml': '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding='unicode')}
        return over

    def overrides(self, project):
        """Warnings about parts of the model with their own values, which win over the regions."""
        whole, band = ({k for f in self.fits for k in f.lock[part]} for part in ('whole_print', 'region'))
        out = set()
        with zipfile.ZipFile(project) as f:
            if 'Metadata/model_settings.config' not in f.namelist():
                return []
            root = ET.fromstring(f.read('Metadata/model_settings.config'))
        for o in root.iter('object'):
            out |= {m.get('key') for m in o.findall('metadata')} & whole
            for p in o.iter('part'):
                out |= {m.get('key') for m in p.findall('metadata')} & (whole | band)
        return [f"a part of the model has its own {', '.join(sorted(out))}, which wins over {' and '.join(f.name for f in self.fits)}"] if out else []

    def rewrite(self, path):
        """Set the accelerations of the regions in sliced G-code, and check that the slicer did what the locks say."""
        with open(path, encoding='utf-8', errors='replace', newline='') as f:
            lines = f.read().split('\n')
        out, problem = self.edit(lines)
        if problem:
            raise Failed(problem)
        with open(path, 'w', encoding='utf-8', errors='replace', newline='') as f:
            f.write('\n'.join(out))

    def edit(self, lines):
        """(new lines, what is wrong or None)"""
        c = header(lines)
        b = self.bands(num(c['layer_height']), num(c['initial_layer_print_height']), num(c['min_layer_height']))
        low = self.lowest(b)
        for f in self.fits:
            for k, v in {**f.lock['whole_print'], **(f.lock['first_layer'] if f is low else {})}.items():
                if k in c and not same(c[k], v):
                    return lines, f'the print has {k} = {c[k]}, but {f.name} needs {v}'
            for s in spools(lines, c) if f.lock['filaments'] else []:
                near = [x for x in f.lock['filaments'] if x['filament_settings_id'] == s['filament_settings_id']]
                bad = [{k: (x[k], s[k]) for k in x if k in s and not same(x[k], s[k])} for x in near]
                if not near or all(bad):
                    return lines, f"{s['filament_settings_id']} is not the filament of {f.name}" + (
                        ': ' + ', '.join(f'{k} {b}, not {a}' for k, (a, b) in bad[0].items()) if near else '')
        most = num(c.get('machine_max_acceleration_extruding', 'inf'))
        of = lambda d, first: {r: accel({**c, **d}, r, first) for r in ROLES}
        was = {f: of({}, f) for f in (True, False)}
        now, marks = {}, []         # for each region its range, and the accelerations it must have
        for lo, hi, _, n in (x for x in b if x[3] is not None):
            f = self.fits[n]
            new = {k: of({**f.lock['acceleration'], **(f.lock['first_layer'] if f is low else {})}, k) for k in (True, False)}
            if max(v for d in new.values() for v in d.values()) > most:
                return lines, f'{f.name} has an acceleration above the {most:g} mm/s² of the printer'
            now[n] = (lo, hi, new)
            full = {**whole(lines, c), **{k: v for k, v in f.lock.items() if v and k != 'measured'}}    # a goal does not say everything
            marks.append(MARK + json.dumps({'z': [lo, hi], 'lock': full}, separators=(',', ':')))

        out, first, inside, feature, role, walls = [], True, None, '', '', dict.fromkeys(now, 0)
        slicer = given = None       # acceleration that the slicer wants now, and the one in our file
        height = layers = 0
        for l in lines:
            if l.startswith(';'):
                if l.startswith('; CHANGE_LAYER'):
                    layers += 1; first = layers == 1
                elif l.startswith('; Z_HEIGHT:'):
                    z = float(l[11:])
                    inside = next((n for n, (lo, hi, _) in now.items() if lo + 1e-3 < z <= hi + 1e-3), None)
                elif l.startswith('; LAYER_HEIGHT:'):
                    height = float(l[15:])
                elif l.startswith('; FEATURE:'):
                    feature = l[10:].strip(); role = kind(feature)
                elif l.startswith('; CONFIG_BLOCK_END'):
                    l = '\n'.join([l] + marks)
                out.append(l)
                continue
            if m := re.match(r'M204 S([\d.]+)', l):
                slicer = float(m[1])
                if inside is not None:
                    continue        # written again before the next move, with the value it must have
                given = slicer
            elif slicer is not None and re.match(r'G[123] .*[XY]', l):
                want = slicer
                if inside is not None and role and re.search(r'E-?[.\d]', l) and slicer == was[first][role]:
                    f, want = self.fits[inside], now[inside][2][first][role]
                    if feature == 'Outer wall':
                        walls[inside] += 1
                        if not first and abs(height - f.height) > 0.002:
                            return lines, f'the slicer made a layer of {height:g} mm at {z:g} mm, but {f.name} needs {f.height:g} mm'
                if want != given:
                    out.append(f'M204 S{want:g}'); given = want
            out.append(l)
        empty = next((n for n, count in walls.items() if not count), None)
        return out, None if empty is None else f'the model has no walls from {mm(now[empty][:2])}, where {self.fits[empty].name} must apply'


def same(a, b):
    """Equal as settings: 0.20 is 0.2, and "200,200" is 200."""
    f = lambda v: [x.strip('" ') for x in str(v).split(',')]
    a, b = f(a), f(b)
    n = max(len(a), len(b))
    def eq(x, y):
        try:
            return x.endswith('%') == y.endswith('%') and abs(float(x.rstrip('%')) - float(y.rstrip('%'))) < 1e-6
        except ValueError:
            return x == y
    return all(eq(x, y) for x, y in zip((a * n)[:n], (b * n)[:n]))


ROLES = 'outer', 'inner', 'top', 'sparse', 'other'


def kind(feature):
    """The group of line types that shares one acceleration in Bambu Studio, or '' for what is no part of the model."""
    if feature in NOT_WALLS_OR_FILL or 'upport' in feature:
        return ''
    return {'Outer wall': 'outer', 'Overhang wall': 'outer', 'Inner wall': 'inner', 'Top surface': 'top', 'Sparse infill': 'sparse'}.get(feature, 'other')


def accel(c, role, first):
    """The acceleration that Bambu Studio chooses (GCode::_extrude in version 02.08)."""
    default = num(c['default_acceleration'])
    if first and num(c.get('initial_layer_acceleration', 0)) > 0:
        return num(c['initial_layer_acceleration'])
    v = str(c.get({'outer': 'outer_wall_acceleration', 'inner': 'inner_wall_acceleration', 'top': 'top_surface_acceleration',
                   'sparse': 'sparse_infill_acceleration'}.get(role), 0))
    a = default * num(v) / 100 if v.endswith('%') else num(v)
    return round(a) if a > 0 else default


def layer_times(lines):
    """Seconds of each layer, from gbench. The first number is the time before the first layer."""
    with tempfile.TemporaryDirectory() as d:
        g = os.path.join(d, 'p.gcode')
        with open(g, 'w') as f:
            f.write('\n'.join(lines))
        return gbench(g, g + '.json')[0]['report']['layer_times_s']


def seen(lines, z, times=None):
    """What the G-code really does in the region, for each type of wall: the usual value, by length of line."""
    lo, hi = z
    got, role, layer, inside, x, y, time = {}, '', 0, False, 0.0, 0.0, {}
    now = {'layer_height': 0.0, 'line_width': 0.0, 'speed': 0.0, 'acceleration': 0.0, 'fan': 0.0}
    for l in lines:
        if l.startswith(';'):
            key, _, v = l[1:].partition(':')
            key = key.strip()
            if key == 'CHANGE_LAYER':
                layer += 1
            elif key == 'Z_HEIGHT':
                top = float(v)
                inside = lo + 1e-3 < top <= hi + 1e-3
            elif key == 'LAYER_HEIGHT':
                now['layer_height'] = float(v)
            elif key == 'LINE_WIDTH':
                now['line_width'] = float(v)
            elif key == 'FEATURE':
                role = v.strip()
            continue
        if l.startswith('M204') and (m := re.search(r'S([\d.]+)', l)):
            now['acceleration'] = float(m[1])
        elif re.match(r'M106 (P1 )?S', l):
            now['fan'] = round(float(re.search(r'S([\d.]+)', l)[1]) / 2.55)
        elif l.startswith('M107'):
            now['fan'] = 0.0
        elif re.match(r'G[0123] ', l):
            w = {p[0]: float(p[1:]) for p in l.split(';')[0].split()[1:] if p[0] in 'XYIJEF' and len(p) > 1}
            if 'F' in w:
                now['speed'] = w['F'] / 60
            nx, ny = w.get('X', x), w.get('Y', y)
            if inside and role in ('Outer wall', 'Inner wall') and w.get('E', 0) > 0 and (nx, ny) != (x, y):
                p = measure.points(x, y, nx, ny, w.get('I', 0.0), w.get('J', 0.0), {'G2': -1, 'G3': 1}.get(l[:2], 0))
                length = sum(math.dist(a, b) for a, b in zip(p, p[1:]))
                for k, v in now.items():
                    d = got.setdefault(role, {}).setdefault(k, {})
                    v = round(v, 3)
                    d[v] = d.get(v, 0) + length
                time[layer] = True
            x, y = nx, ny
    out = {r: {k: middle(d) for k, d in v.items()} for r, v in got.items()}
    if times:
        out['layer_time'] = middle({times[n]: 1 for n in time if n < len(times)}) if time else None
    return out


def middle(d):
    """The value in the middle, with a weight for each value."""
    half, total = sum(d.values()) / 2, 0.0
    for v in sorted(d):
        total += d[v]
        if total >= half:
            return round(v, 3)


# how much may differ before it is worth a line
NAMES = {'layer_height': ('layer height', 'mm', 0.003, 0), 'line_width': ('line width', 'mm', 0.011, 0), 'speed': ('speed', 'mm/s', 1, 0.03),
         'acceleration': ('acceleration', 'mm/s²', 1, 0), 'fan': ('fan', '%', 5, 0)}


def differences(a, b):
    """What is different between two results of `seen`, in words. `a` is the one to match."""
    out = []
    for role in 'Outer wall', 'Inner wall':
        if role in a and role not in b:
            out.append(f'{role}: none here')
        for k, (name, unit, least, share) in NAMES.items() if role in a and role in b else ():
            x, y = a[role][k], b[role][k]
            if abs(x - y) > max(least, share * x):
                out.append(f'{role}: {name} {y:g} {unit}, not {x:g} {unit}')
    x, y = a.get('layer_time'), b.get('layer_time')
    if x and y and abs(x - y) > max(3, 0.25 * x):
        out.append(f'time of a layer {y:.0f} s, not {x:.0f} s: the plastic cools for a different time')
    return out


def text(s):
    out = []
    for role in 'Outer wall', 'Inner wall':
        if role in s:
            out.append(f'  {role}: ' + ', '.join(f'{n} {s[role][k]:g} {u}' for k, (n, u, *_) in NAMES.items()))
    if s.get('layer_time'):
        out.append(f"  time of a layer: {s['layer_time']:.0f} s")
    return '\n'.join(out)


def show(lock):
    r, a = lock['region'], lock['acceleration']
    out = [f"{lock['hotend']:g} mm hot end, {lock['plate']}, Bambu Studio {lock['slicer']}", *(f"{f['filament_settings_id']}" for f in lock['filaments']),
           f"{r['layer_height']} mm layers, {r['wall_loops']} walls, {r['sparse_infill_density']} infill",
           f"outer wall {r['outer_wall_speed']} mm/s, {a['outer_wall_acceleration']} mm/s², {r['outer_wall_line_width']} mm wide"]
    return '\n'.join(out + (['in the G-code:', text(lock['measured'])] if lock.get('measured') else []))


def main(argv):
    if not argv or '-h' in argv or '--help' in argv:
        print(__doc__); return 0 if argv else 2
    p = argparse.ArgumentParser(add_help=False, usage='lock.py save|compare|show FILE [FILE] [--z LOW:HIGH] [--plate N]')
    p.add_argument('do', choices=['save', 'compare', 'show']); p.add_argument('files', nargs='+')
    p.add_argument('--z', action='append', default=[]); p.add_argument('--plate', type=int, default=1)
    a = p.parse_args(argv)
    if len(a.files) != (1 if a.do == 'show' else 2):
        p.error('wrong number of files')
    z = [zrange(t) for t in a.z]
    if a.do == 'show':
        print(show(load(a.files[0])))
    elif a.do == 'save':
        if len(z) > 1:
            p.error('save takes one --z')
        lock = save(measure.read(a.files[0], a.plate), *z)
        with open(a.files[1], 'w') as f:
            json.dump(lock, f, indent=1)
        print(f'wrote {a.files[1]}\n{show(lock)}')
    else:
        if not 1 <= len(z) <= 2:
            p.error('compare needs --z, once or for each print')
        both = []
        for path, band in zip(a.files, (z * 2)[:2]):
            lines = measure.read(path, a.plate)
            both.append(seen(lines, band, layer_times(lines)))
            if not any(k in both[-1] for k in ('Outer wall', 'Inner wall')):
                raise Failed(f'{path}: no walls from {mm(band)}')
            print(f'{path}, {mm(band)}\n{text(both[-1])}')
        d = differences(*both)
        print('\n'.join(['different in the second print:'] + ['  ' + x for x in d]) if d else 'the same in the region')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except Failed as e:
        sys.exit(str(e))
