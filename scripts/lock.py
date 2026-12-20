"""Keep the settings that decide a fit the same from one print to the next.

usage: python3 lock.py save PRINT LOCK.json [--region PLACE] [--plate N]
       python3 lock.py compare PRINT PRINT --region PLACE [--region PLACE] [--plate N]
       python3 lock.py show LOCK.json

save      copies the settings of a finished print into a small file, the lock. Use it in the next print with
          autoprint.py MODEL --region PLACE=LOCK.json. The region of the next model gets these settings. The sliders
          decide the rest. If PRINT has regions itself, save copies the settings of the region that PLACE is in.
compare   shows what is different in the region: real layer height, line width, speed, acceleration, fan and layer time.
          With two --region, the second one is for the second print.
show      prints a lock in a short form.

PRINT     a finished .gcode.3mf or a .gcode from Bambu Studio.
--region  a place in the print. For save, it is the place of the fit surface. The lock then also holds what the G-code
          really does there. --z is the same option. PLACE is one of these:
          LOW:HIGH                   all from LOW to HIGH mm above the plate. 3: is all above 3 mm
          box:X0,Y0,Z0,X1,Y1,Z1      a box, from its low corner to its high corner
          cylinder:X,Y,RADIUS,Z0,Z1  a cylinder that stands up
          FILE.stl or FILE.3mf       any closed mesh
          X and Y are mm on the plate, from its front left corner
--plate N plate of a multi-plate file (default 1)

What a lock holds, and where it applies: docs/REGIONS_SPEC.md, section 3. A lock of a private model is private too.
Contacts nothing and slices nothing. Exit code 0, or 1 with a message.
"""
import environment
environment.newer_python()
import argparse, copy, json, math, os, re, sys, tempfile, zipfile
import xml.etree.ElementTree as ET

from make_print import Failed, gbench
import measure
import shapes
from shapes import TOP, mm, zrange

VERSION = 1
MARK = '; fit_lock = '
MESH = '; fit_lock_shape = '       # after a MARK: the mesh of its shape, in parts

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
    """The regions that a print was made with: [{'z', 'lock', 'shape' (its name) and 'mesh', if it is not a range of Z}].
    The later one wins where two overlap."""
    out = []
    for l in lines:
        if l.startswith(MARK):
            out.append(json.loads(l[len(MARK):]))
        if l.startswith(MESH):
            out[-1]['mesh'] = out[-1].get('mesh', '') + l[len(MESH):].strip()
        if l.startswith('; CHANGE_LAYER'):
            break
    return out


def where(mark):
    """The place of a region from `embedded`."""
    return shapes.Shape.unpack(mark['shape'], mark['mesh']) if 'mesh' in mark else shapes.Range(mark['z'])


def brim(lines):
    """True if the print has a brim. It does not change the size of a wall, but it keeps a part flat."""
    return any(l.startswith('; FEATURE: Brim') for l in lines)


def whole(lines, c):
    """A lock with everything that the header of the G-code says."""
    return {'fit_lock': VERSION, 'slicer': version(lines), 'hotend': num(c['nozzle_diameter']), 'plate': c.get('curr_bed_type'),
            'filaments': spools(lines, c), 'region': {k: c[k] for k in BAND if k in c},
            'acceleration': {k: c[k] for k in ACCEL if k in c}, 'first_layer': {k: c[k] for k in FIRST if k in c},
            'whole_print': {k: c[k] for k in WHOLE if k in c}, 'brim': brim(lines)}


def save(lines, at=None):
    """The lock of a finished print. `at`: where its fit surface is, as a range of Z or a shape."""
    old, at = embedded(lines), at and shapes.place(at)
    if at:
        places, found = [where(o) for o in old], set()
        for _, _, p, inside in moves(lines, [at] + places, kind):
            if inside(0, p):
                found.add(next((n for n in reversed(range(len(old))) if inside(n + 1, p)), None))
    else:
        found = set(range(len(old)))
    if len(found) > 1:
        raise Failed(f"this print has regions with their own settings, {' and '.join(where(o).name for o in old)}. "
                     'Give a place inside one of them, or outside all of them, with --region')
    n = found.pop() if found else None
    if n is not None:
        lock, at = old[n]['lock'], at or where(old[n])
    else:
        lock = whole(lines, header(lines))
        if at:
            h, real = num(lock['region']['layer_height']), seen(lines, at).get('Outer wall')
            if real and abs(real['layer_height'] - h) > 0.005:
                raise Failed(f"the layers there are {real['layer_height']:g} mm and not the {h:g} mm of the settings. "
                             'This print has its own layer heights in some parts, which a lock cannot copy')
    return dict(lock, measured=seen(lines, at, layer_times(lines)) if at else None)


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
    """One region of this model, and the lock that applies to it.

    `z`: its range of Z. `shape`: a shapes.Shape, if the region is not all of the model there.
    `follow(layer height)`: gives the lock of a shape that takes the layer height that the print has there anyway.
    `region`: whatever the caller wants to find again."""

    def __init__(self, lock, z, name='the lock', shape=None, follow=None, region=None):
        self.lock, self.z, self.name, self.shape, self.follow, self.region = lock, shape.z if shape else z, name, shape, follow, region
        self.height = None if follow else num(lock['region']['layer_height'])

    def at(self, height):
        """The same region in a print with layers of `height` outside the regions."""
        f = copy.copy(self)
        if f.follow:
            f.lock = f.follow(height)
        return f

    def place(self, z=None):
        return self.shape or shapes.Range(z or self.z)

    def key(self):
        """What the result depends on, for the cache."""
        return [{k: v for k, v in self.lock.items() if k != 'measured'}, self.z] + ([self.shape.key()] if self.shape else [])

    def refuse(self, nozzle, presets):
        """Why this hot end and these filament presets cannot give the same fit, or None."""
        if abs(nozzle - self.lock['hotend']) > 1e-6:
            return f"{self.name} is for the {self.lock['hotend']:g} mm hot end"
        known = [f['filament_settings_id'] for f in self.lock['filaments']]
        for p in presets:
            if known and p not in known:
                return f"{self.name} is for {' and '.join(known)}, not for {p}"


def apart(fits):
    """The regions in the order in which they apply, the last one on top: ranges of Z from low to high, then shapes as the user
    gave them. Raises Failed if two of them cannot be in one print."""
    ranges = sorted((f for f in fits if not f.shape), key=lambda f: f.z)
    for a, b in zip(ranges, ranges[1:]):
        if b.z[0] < a.z[1] - 1e-6:
            raise Failed(f'the regions {mm(a.z)} and {mm(b.z)} overlap. Ranges must be at different heights. Use a shape for a part of a layer')
    return ranges + [f for f in fits if f.shape]


def heights(fits):
    """Where the regions need their own layer height: [(low, high, layer height)], lowest first. A layer has one height everywhere."""
    out, names = [], []
    for f in sorted((f for f in fits if f.height), key=lambda f: f.z):
        if out and f.z[0] < out[-1][1] - 1e-6:
            lo, hi, h = out[-1]
            if abs(h - f.height) > 1e-6:
                raise Failed(f'{names[-1]} needs {h:g} mm layers, and {f.name} needs {f.height:g} mm layers, from {mm((f.z[0], min(hi, f.z[1])))}. '
                             'A layer has the same height everywhere, so these regions must be at different heights')
            out[-1] = lo, max(hi, f.z[1]), h
        else:
            out.append((*f.z, f.height)); names.append(f.name)
    return out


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
        self.fits = apart(fits); agree([f for f in self.fits if f.lock])
        self.heights = heights(self.fits)

    def at(self, height):
        """The same plan for a print with layers of `height` outside the regions."""
        there = lambda f: next((h for lo, hi, h in self.heights if lo - 1e-6 <= f.z[0] and f.z[1] <= hi + 1e-6), height)
        return Plan([f.at(there(f)) for f in self.fits])

    def key(self):
        return [f.key() for f in self.fits]

    def refuse(self, nozzle, presets):
        return next((why for f in self.fits if (why := f.refuse(nozzle, presets))), None)

    def bands(self, rest, first, least):
        """(ranges of Z, each with one layer height: [(low, high, layer height, number of the region that is a range, or None)],
        {number of the region: its real range of Z}). Layers end at the start of each region that needs its own layer height."""
        out, real, done = [], {}, 0.0
        for lo, hi, h, n in bands(self.heights, rest, first, least):
            if n is None:
                out.append((lo, hi, h, None)); continue
            z0, z1, _ = self.heights[n]
            start = lo or first                                             # a layer ends here
            snap = lambda z, way: round(start + max(0, way((z - start) / h)) * h, 5)
            at = lo
            for i, f in enumerate(self.fits):
                if f.height and z0 - 1e-6 <= f.z[0] and f.z[1] <= z1 + 1e-6:
                    a = lo if f.z[0] <= max(z0, start) + 1e-6 else max(at, snap(f.z[0], round))
                    b = hi if f.z[1] >= z1 - 1e-6 else min(hi, snap(f.z[1], lambda v: math.ceil(v - 1e-6)))
                    real[i] = a, b
                    if not f.shape:
                        out += [(at, a, h, None)] * (a > at + 1e-6) + [(a, b, h, i)]
                        at = b
            out += [(at, hi, h, None)] * (hi > at + 1e-6)
        return out, {**{i: f.z for i, f in enumerate(self.fits)}, **real}

    def first_layer(self, real):
        """First layer settings of the regions that are on the plate. `real`: from `bands`. They apply to the full first layer."""
        out = {}
        for n, f in enumerate(self.fits):
            for k, v in f.lock['first_layer'].items() if f.height and real[n][0] == 0 else ():
                name, other = out.setdefault(k, (f.name, v))
                if not same(v, other):
                    raise Failed(f'{name} needs {k} = {other}, and {f.name} needs {v}. There is only one value for the first layer')
        return {k: v for k, (_, v) in out.items()}

    def settings(self, project, cfg, rest, plate=1):
        """What to change in a project with layers of `rest` mm outside the regions, as `make_3mf` takes it."""
        least, most = num(cfg['min_layer_height']), num(cfg['max_layer_height'])
        over, files = {}, {}
        for f in self.fits:
            if f.height and not least - 1e-6 <= f.height <= most + 1e-6:
                raise Failed(f'the {f.height:g} mm layers of {f.name} are outside the limits of the hot end, {least:g} to {most:g} mm')
            over.update((k, v) for k, v in f.lock['whole_print'].items() if k in cfg)
        first = num(cfg['initial_layer_print_height'])
        b, real = self.bands(rest, first, least)
        if low := {k: v for k, v in self.first_layer(real).items() if k in cfg}:
            over.update(low)
            b, real = self.bands(rest, num(over.get('initial_layer_print_height', first)), least)
        own = lambda n: {k: v for k, v in self.fits[n].lock['region'].items() if k in cfg and k != 'layer_height'}
        if b:
            if num(cfg.get('raft_layers', 0)):
                raise Failed('regions with their own layer height do not work with a raft, because the raft moves the model up')
            with zipfile.ZipFile(project) as f:
                for n, what in ('Metadata/layer_config_ranges.xml', b'<range'), ('Metadata/layer_heights_profile.txt', b'|'):
                    if n in f.namelist() and what in f.read(n):
                        raise Failed('the project has its own layer heights for some parts of the model. Remove them to use --region')
                model = f.read('3D/3dmodel.model').decode('utf-8', 'replace')
            root = ET.Element('objects')
            for i in range(len(set(re.findall(r'<item\b[^>]*\bobjectid="(\d+)"', model))) or 1):
                o = ET.SubElement(root, 'object', id=str(i + 1))
                for lo, hi, height, n in b:
                    r = ET.SubElement(o, 'range', min_z=f'{lo:.5f}', max_z=f'{hi:.5f}')
                    for k, v in {'extruder': '0', **(own(n) if n is not None else {}), 'layer_height': f'{height:.5g}'}.items():
                        ET.SubElement(r, 'option', opt_key=k).text = v
            files['Metadata/layer_config_ranges.xml'] = '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding='unicode')
        inside = [n for n, f in enumerate(self.fits) if f.shape]
        if inside:
            if num(cfg.get('raft_layers', 0)):
                raise Failed('regions with a shape do not work with a raft, because the raft moves the model up')
            files['3D/3dmodel.model'], added = shapes.placed(project, plate, shapes.bed(cfg), tuple(self.fits[n].shape for n in inside))
            files['Metadata/model_settings.config'] = shapes.settings(project, added, [self.fits[n].shape.name for n in inside], [own(n) for n in inside])
        over['__files'] = files
        return over

    def overrides(self, project):
        """Warnings about parts of the model with their own values, which win over the regions. Shapes win over the parts."""
        whole = {k for f in self.fits for k in f.lock['whole_print']}
        band = {k for f in self.fits if not f.shape for k in f.lock['region']}
        out, own = set(), []
        with zipfile.ZipFile(project) as f:
            if 'Metadata/model_settings.config' not in f.namelist():
                return []
            root = ET.fromstring(f.read('Metadata/model_settings.config'))
        for o in root.iter('object'):
            out |= {m.get('key') for m in o.findall('metadata')} & whole
            if len(self.fits) > sum(bool(f.shape) for f in self.fits) and any(p.get('subtype') == 'modifier_part' for p in o.iter('part')):
                own.append('the model has its own modifiers. With regions from one height to another, Bambu Studio can ignore those that are '
                           'small and not in the middle: look at them in the preview')
            for p in o.iter('part'):
                out |= {m.get('key') for m in p.findall('metadata')} & (whole | band)
        return own + [f"a part of the model has its own {', '.join(sorted(out))}, which wins over {' and '.join(f.name for f in self.fits if not f.shape or whole)}" for _ in (1,) if out]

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
        _, real = self.bands(num(c['layer_height']), num(c['initial_layer_print_height']), num(c['min_layer_height']))
        low = self.first_layer(real)
        for k, v in low.items():
            if k in c and not same(c[k], v):
                return lines, f'the print has {k} = {c[k]}, but the regions on the plate need {v}'
        for f in self.fits:
            for k, v in f.lock['whole_print'].items():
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
        now, marks = [], []         # for each region the accelerations it must have
        for n, f in enumerate(self.fits):
            new = {k: of({**f.lock['acceleration'], **low}, k) for k in (True, False)}
            if max(v for d in new.values() for v in d.values()) > most:
                return lines, f'{f.name} has an acceleration above the {most:g} mm/s² of the printer'
            now.append(new)
            full = {**whole(lines, c), **{k: v for k, v in f.lock.items() if v and k != 'measured'}}    # a goal does not say everything
            mark = {'z': list(real[n]), 'lock': full, **({'shape': f.shape.name} if f.shape else {})}
            marks.append(MARK + json.dumps(mark, separators=(',', ':')))
            mesh = f.shape.pack() if f.shape else ''
            marks += [MESH + mesh[k:k + 1000] for k in range(0, len(mesh), 1000)]

        places = [f.place(real[n]) for n, f in enumerate(self.fits)]
        dx, dy = offset(lines)
        out, first, feature, role, used = [], True, '', '', [0] * len(now)
        slicer = given = None       # acceleration that the slicer wants now, and the one in our file
        height = layers = 0
        x = y = z = 0.0
        wipe = None                 # (the slicer's acceleration, ours) of the last printed line. A wipe goes back over it
        here = []                   # the regions in this layer, the one on top first: [(number, place in this layer)]
        # Bambu Studio gives a wall exactly the width that its region asks for, unless the place is too thin for it
        asked = [num(f.lock['region'].get('outer_wall_line_width', 0)) for f in self.fits]
        others = {num(c.get('outer_wall_line_width', 0)), *asked}
        widths, width = [{} for _ in now], 0.0      # of each region: mm of outer wall with each width
        for l in lines:
            if l.startswith(';'):
                if l.startswith('; CHANGE_LAYER'):
                    layers += 1; first = layers == 1
                elif l.startswith('; Z_HEIGHT:'):
                    z = float(l[11:])
                elif l.startswith('; LAYER_HEIGHT:'):
                    height = float(l[15:])
                    here = [(n, cut) for n, p in reversed(list(enumerate(places))) if (cut := p.cut(z, height))]    # see `moves`
                elif l.startswith('; FEATURE:'):
                    feature = l[10:].strip(); role = kind(feature)
                elif l.startswith('; LINE_WIDTH:'):
                    width = float(l[13:])
                elif l.startswith('; CONFIG_BLOCK_END'):
                    l = '\n'.join([l] + marks)
                out.append(l)
                continue
            if m := re.match(r'M204 S([\d.]+)', l):
                slicer = float(m[1])
                if here:
                    continue        # written again before the next move, with the value it must have
                given = slicer
            elif re.match(r'G[0123] .*[XY]', l):
                w = {p[0]: float(p[1:]) for p in l.split(';')[0].split()[1:] if p[0] in 'XYIJE' and len(p) > 1}
                nx, ny, want = w.get('X', x), w.get('Y', y), slicer
                if w.get('E', 0) < 0 and wipe and wipe[0] == slicer:
                    want = wipe[1]
                elif here and role and w.get('E', 0) > 0:
                    p = centre(measure.points(x, y, nx, ny, w.get('I', 0.0), w.get('J', 0.0), {'G2': -1, 'G3': 1}.get(l[:2], 0)), dx, dy)
                    n = next((n for n, cut in here if cut.has(*p)), None)
                    if n is not None:
                        f = self.fits[n]
                        if slicer == was[first][role]:
                            want = now[n][first][role]
                        used[n] += f.shape is not None or feature == 'Outer wall'
                        if f.shape and feature == 'Outer wall' and not first:
                            near = min(others, key=lambda o: abs(o - width))
                            widths[n][near] = widths[n].get(near, 0) + math.dist((x, y), (nx, ny))
                        if feature == 'Outer wall' and f.height and not first and abs(height - f.height) > 0.002:
                            return lines, f'the slicer made a layer of {height:g} mm at {z:g} mm, but {f.name} needs {f.height:g} mm'
                x, y = nx, ny
                if w.get('E', 0) > 0:
                    wipe = slicer, want
                if want != given and not l.startswith('G0'):
                    out.append(f'M204 S{want:g}'); given = want
            out.append(l)
        empty = next((n for n, count in enumerate(used) if not count), None)
        if empty is None:
            for n, found in enumerate(widths):
                if found and asked[n] and found.get(asked[n], 0) < 0.1 * sum(found.values()):
                    return lines, (f'Bambu Studio did not use the settings of {self.fits[n].name}: its outer walls are '
                                   f'{max(found, key=found.get):g} mm wide, not {asked[n]:g} mm')
            return out, None
        return out, (f'nothing of the model is printed in the shape {places[empty].name}' if self.fits[empty].shape
                     else f'the model has no walls from {places[empty].name}') + f', where {self.fits[empty].name} must apply'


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


def moves(lines, places, wanted):
    """Each printed line of the types that `wanted(type)` takes, in the layers where one of the places is:
    (number of the layer, {'layer_height', 'line_width', 'speed', 'acceleration', 'fan', 'role'}, points, inside).
    inside(n, points) tells if the middle of the line is in place n."""
    layer, x, y, cuts, top, ok = 0, 0.0, 0.0, None, None, False
    now = {'layer_height': 0.0, 'line_width': 0.0, 'speed': 0.0, 'acceleration': 0.0, 'fan': 0.0, 'role': ''}
    dx, dy = offset(lines)
    def inside(n, p):
        return bool(cuts[n]) and cuts[n].has(*centre(p, dx, dy))
    for l in lines:
        if l.startswith(';'):
            key, _, v = l[1:].partition(':')
            key = key.strip()
            if key == 'CHANGE_LAYER':
                layer += 1
            elif key == 'Z_HEIGHT':
                top = float(v)
            elif key == 'LAYER_HEIGHT':
                # a layer with support only can be between two layers of the model. Then the first height is the distance to the
                # layer below, and the real one comes after the type of line
                now['layer_height'] = float(v); cuts = [p.cut(top, float(v)) for p in places]
            elif key == 'LINE_WIDTH':
                now['line_width'] = float(v)
            elif key == 'FEATURE':
                now['role'] = v.strip(); ok = wanted(now['role'])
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
            if ok and cuts and any(cuts) and w.get('E', 0) > 0 and (nx, ny) != (x, y):
                yield layer, now, measure.points(x, y, nx, ny, w.get('I', 0.0), w.get('J', 0.0), {'G2': -1, 'G3': 1}.get(l[:2], 0)), inside
            x, y = nx, ny


def offset(lines):
    """What to add to X and Y of the G-code for the place on the plate: Bambu Studio subtracts where the nozzle is in the head."""
    m = next((l for l in lines if l.startswith('; extruder_offset = ')), None)
    return tuple(float(v) for v in m.split('=')[1].split(',')[0].split('x')) if m else (0.0, 0.0)


def centre(p, dx=0.0, dy=0.0):
    """The middle of a line from `measure.points`."""
    a, b = p[(len(p) - 1) // 2], p[len(p) // 2]
    return (a[0] + b[0]) / 2 + dx, (a[1] + b[1]) / 2 + dy


def seen(lines, at, times=None):
    """What the G-code really does in a region (a range of Z or a shape), for each type of wall: the usual value, by length of line."""
    got, time = {}, set()
    for layer, now, p, inside in moves(lines, [shapes.place(at)], ('Outer wall', 'Inner wall').__contains__):
        if inside(0, p):
            length = sum(math.dist(a, b) for a, b in zip(p, p[1:]))
            for k in NAMES:
                d = got.setdefault(now['role'], {}).setdefault(k, {})
                v = round(now[k], 3)
                d[v] = d.get(v, 0) + length
            time.add(layer)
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
    p = argparse.ArgumentParser(add_help=False, usage='lock.py save|compare|show FILE [FILE] [--region PLACE] [--plate N]')
    p.add_argument('do', choices=['save', 'compare', 'show']); p.add_argument('files', nargs='+')
    p.add_argument('--region', '--z', action='append', default=[]); p.add_argument('--plate', type=int, default=1)
    a = p.parse_args(argv)
    if len(a.files) != (1 if a.do == 'show' else 2):
        p.error('wrong number of files')
    at = [shapes.place(shapes.read(t)) for t in a.region]
    if a.do == 'show':
        print(show(load(a.files[0])))
    elif a.do == 'save':
        if len(at) > 1:
            p.error('save takes one --region')
        lock = save(measure.read(a.files[0], a.plate), *at)
        with open(a.files[1], 'w') as f:
            json.dump(lock, f, indent=1)
        print(f'wrote {a.files[1]}\n{show(lock)}')
    else:
        if not 1 <= len(at) <= 2:
            p.error('compare needs --region, once or for each print')
        both = []
        for path, place in zip(a.files, (at * 2)[:2]):
            lines = measure.read(path, a.plate)
            both.append(seen(lines, place, layer_times(lines)))
            if not any(k in both[-1] for k in ('Outer wall', 'Inner wall')):
                raise Failed(f'{path}: no walls in {place.name}')
            print(f'{path}, {place.name}\n{text(both[-1])}')
        d = differences(*both)
        print('\n'.join(['different in the second print:'] + ['  ' + x for x in d]) if d else 'the same in the region')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except Failed as e:
        sys.exit(str(e))
