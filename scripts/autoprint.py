"""One command from a model to a file you review in Bambu Studio and print.

usage: python3 autoprint.py MODEL [MODEL ...] [options]

MODEL    a Bambu Studio project (.3mf), a plain .3mf, or .stl files. Append a colour to an STL to say what it
         should be printed in: box.stl:white. Several STLs are parts of one print in shared coordinates:
         base.stl:white text.stl:#171717.
         In a plain .3mf every object is one part; its base material's displaycolor is its colour.

what matters (defaults are in config.toml)
  --speed N --quality N --strength N     0 to 100 each; only the balance between them counts
  --want quality,speed                   shortcut: the one or two that matter most, the rest low
  --body auto|standard|functional|solid  auto uses solid for --want strength, functional for strength plus one
  --supports auto|project|off|plate|everywhere
                     auto adds build-plate support for clear overhangs and preserves existing supports.
                     project reports overhangs without adding supports. Review bridges in Preview.

copies
  --copies WHAT      4            that many copies of the model on one plate
                     gold,white   one copy for each colour, whole in that colour; gold,gold,white makes two in gold
                     Each copy is an object of its own, so its brim has its colour. For .stl and plain .3mf files. The run
                     stops if the copies do not fit on the plate

colours (the default is in config.toml)
  --colours WHAT     match   the colours of the model matter: a spool in a wrong colour is never suggested, and the
                             report says so if what is loaded has no right one
                     any     they do not: pick spools by speed, quality and strength. Parts drawn in different colours
                             still come out different if possible
                     white   this colour, or one per colour of the model in its order: white,black,any
                             Words (white, navy, clear, ...) or codes (F7F7F5)

what is on the printer, and swaps
  The print is always prepared for what is loaded now: [loaded] in config.toml, and what the printer reports.
  If another hot end, spool or plate from the inventory would make it clearly better, the report holds a
  `question` to put to the user, with the command to run for each answer.
  --use PARTS        prepare it as if these were on the printer: hotend=0.4,A4=pla-jade-white,plate="Cool Plate"
                     (the user agreed to swap them)
  --decline WHAT     do not suggest swapping these: all, hotend, plate, filament, a slot (A4), a filament id or a
                     hot end size
  --material KIND    the user needs this kind of plastic, e.g. TPU or ABS
  --filaments WHAT   printer   what is loaded (default)
                     project   the filaments the project was made with, loaded or not
  --filament NAME    one Bambu Studio preset for everything, loaded or not, e.g. "PolySonic PLA"
  --region PLACE=SOURCE
                     own settings for a part of the model: walls, infill, line widths, speeds, acceleration. Use it one
                     time for each region. The sliders above decide the rest. PLACE is one of these, in mm:
                     box:X0,Y0,Z0,X1,Y1,Z1       a box, from its low corner to its high corner
                     cylinder:X,Y,RADIUS,Z0,Z1   a cylinder that stands up
                     SHAPE.stl or SHAPE.3mf      any closed mesh
                     LOW:HIGH                    all of the model between two heights (3: is all above 3 mm)
                     A shape uses the coordinates of the model file. In a Bambu Studio project, these are mm on the
                     plate, from its front left corner. A later shape wins over an earlier one, and over a LOW:HIGH.
                     All of a layer has one height. A lock sets it at all heights of its region. A shape with sliders
                     takes the height that the layers have there. SOURCE is one of these:
                     FILE.json       a lock from lock.py save: the exact settings of an earlier print, so that it fits
                                     the same. A different hot end or filament stops the run
                     quality         what matters in this region, as for --want: one or two of speed, quality, strength
                     quality=100,strength=40   sliders for this region. The ones not named are the same as for the rest
  --keep KEYS        Bambu Studio settings of the project to leave alone, e.g. wall_loops,layer_height

how wet the filament is
  --humidity VALUE   relative humidity (%) where the spools were kept: 0 to 100, or dry (10), normal (50), wet (90).
                     A4=VALUE is for one slot. Without it: what the AMS measures, else 50 with a warning.
                     Wet filament makes weaker parts, so this changes the strength score

other
  --out DIR          output folder (default: prints/<model name>)
  --plate N          plate of a multi-plate project (default 1)
  --tries N          how many settings to slice and time (default 45, and as many again for possible swaps)
  --time-limit SEC   stop looking for better settings after this long (default 90). A --region with sliders adds as much
  --open             open the result in Bambu Studio, unless there is a question to answer first or a colour is wrong

writes
  <name>.gcode.3mf     optimized G-code: opens in Bambu Studio's Preview with the Print button active
  <name>_project.3mf   the model with the chosen settings, to edit (slicing it again loses the reordering
                       unless scripts/bambu_hook.py is set as a post-processing script)
  report.md/.json      what was chosen and why, other options, warnings

The last line of output is the report as one line of JSON; every field is explained in docs/CLI.md. If it fails, that
line is {"error": ..., "warnings": [...]} and the exit code 1. Nothing is sent to the printer except the question what
is loaded in it.
"""
import environment
environment.newer_python()
import argparse, glob, hashlib, json, os, re, shlex, shutil, struct, subprocess, sys, tempfile, time, zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from xml.sax.saxutils import quoteattr

import config
import filaments
import lock
import models
import overhangs
import printer
import printers
import purge
import represet
import shapes
import swaps
import tradeoff
from make_print import BAMBU, BIN, COLLISIONS, SLICE_TIMEOUT, Failed, build, failed, gbench, reorder, run_slicer, slice_project, slicer_result, tip_for, violations
from models import open_edges, read_plain_3mf, read_stl, volume
from sweep import make_3mf

ROOT = config.ROOT
CACHE = os.path.join(ROOT, 'runs', 'cache')
COLORS = ['#F7F7F5', '#171717', '#D8292F', '#777C80', '#2F6FD8', '#F2C230', '#3C9A4B', '#E07B2A']
MAX_COLOURS = len(COLORS)


def say(msg):
    print(msg, flush=True)


def nums(v):
    return [float(str(x).rstrip('%')) for x in (v if isinstance(v, list) else [v])]


def hm(s):
    s = int(round(s)); return f'{s // 3600}h{s % 3600 // 60:02d}m' if s >= 3600 else f'{s // 60}m{s % 60:02d}s'


# ---------------------------------------------------------------- plain models -> project

def blank_settings(nozzle, colours):
    """Bambu Studio's own complete settings for a project with this many filaments: (settings, its name and version)."""
    filament = filaments.index()[0][filaments.machine(nozzle)]['Generic PLA']
    work = tempfile.mkdtemp(prefix='autoprint_')
    try:
        def dump(kind, name, vals, fn):
            vals = dict(vals, type=kind, name=name, inherits='', instantiation='true', **{'from': 'system'})
            if kind != 'machine':
                vals['compatible_printers'] = [filaments.machine(nozzle)]
            vals[{'machine': 'printer_settings_id', 'process': 'print_settings_id', 'filament': 'filament_settings_id'}[kind]] = [name] if kind == 'filament' else name
            json.dump(vals, open(os.path.join(work, fn), 'w'))
            return os.path.join(work, fn)
        fvals, base = filaments.preset(filament)
        m = dump('machine', filaments.machine(nozzle), represet.load('machine', filaments.machine(nozzle)), 'm.json')
        p = dump('process', printers.now().process(nozzle), represet.load('process', printers.now().process(nozzle)), 'p.json')
        f = dump('filament', filament, fvals, 'f.json')
        # a 20 x 30 x 15 mm block, only to have Bambu Studio write a complete project_settings.config
        # (its STL reader takes a file for text unless some early byte is > 127, so not just any size works)
        cv = [(x, y, z) for x in (0, 20) for y in (0, 30) for z in (0, 15)]
        cf = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
        open(os.path.join(work, 'block.stl'), 'wb').write(b'\0' * 80 + struct.pack('<I', 12) + b''.join(
            struct.pack('<12fH', 0, 0, 0, *cv[a], *cv[b], *cv[c], 0) for a, b, c in cf))
        out = os.path.join(work, 'out'); os.makedirs(out)
        try:
            r = run_slicer([BAMBU, '--load-settings', f'{m};{p}', '--load-filaments', ';'.join([f] * colours), '--ensure-on-bed', '--arrange', '1',
                            '--export-3mf', 'p.3mf', '--outputdir', out, os.path.join(work, 'block.stl')],
                           timeout=SLICE_TIMEOUT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except subprocess.TimeoutExpired:
            raise Failed(f'Bambu Studio timed out after {SLICE_TIMEOUT} s while creating the project')
        if not os.path.exists(os.path.join(out, 'p.3mf')):
            msg = slicer_result(out, r.stdout + '\n' + r.stderr, r.returncode).get('error_string') or 'no project generated'
            raise Failed(f'Bambu Studio could not create the project: {msg}')
        z = zipfile.ZipFile(os.path.join(out, 'p.3mf'))
        cfg = json.loads(z.read('Metadata/project_settings.config'))
        app = re.search(r'name="Application">([^<]+)<', z.read('3D/3dmodel.model').decode()).group(1)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    cfg['filament_ids'] = [represet.filament_id(base)] * colours
    return cfg, app


GAP = 12        # mm between copies: two brims of 5 mm, and a little air


def places(size, n):
    """Where the centres of n copies of this size go on the bed, in rows with GAP between them. None: they do not fit."""
    to = printers.now()
    if n == 1:
        return [(to.bed[0] / 2, to.bed[1] / 2)]
    best = None
    x0, y0, x1, y1 = to.excluded
    for cols in range(1, n + 1):
        rows = -(-n // cols)
        w, d = cols * (size[0] + GAP), rows * (size[1] + GAP)       # with half a gap on each side, so a brim fits too
        if w > to.bed[0] or d > to.bed[1]:
            continue
        left, front = (to.bed[0] - w) / 2, (to.bed[1] - d) / 2
        # in the middle, or moved to the right or to the back of the corner where nothing can be printed
        for x, y in ((left, front), (max(left, x1), front), (left, max(front, y1))):
            # from the back right, so that a place that stays empty is at the front left
            at = [(x + w - (i % cols + .5) * w / cols, y + d - (i // cols + .5) * d / rows) for i in range(n)]
            if x + w <= to.bed[0] and y + d <= to.bed[1] and not any(
                    cx - w / cols / 2 < x1 and cx + w / cols / 2 > x0 and cy - d / rows / 2 < y1 and cy + d / rows / 2 > y0 for cx, cy in at):
                break
        else:
            continue
        if best is None or max(w, d) < best[0]:
            best = max(w, d), at
    return best and best[1]


def copy_colours(own, colours):
    """The colour to draw each copy in, for --copies gold,white: {colour or None (any): '#RRGGBB'}. `own`: the colours in the
    model. Each wish gets a code of its own, or two of them would be one filament, and the number of copies for each colour would change."""
    own = list(dict.fromkeys(c[:7].upper() for c in own if c))
    if len(own) > 1:
        raise Failed(f"--copies with colours is for a model of one colour, but this one has {len(own)}: {', '.join(map(filaments.called, own))}. "
                     'Give a number, such as --copies 2, and each copy gets the colours of the model')
    wishes, drawn = list(dict.fromkeys(colours)), {}
    if len(wishes) > MAX_COLOURS:
        raise Failed(f'--copies names {len(wishes)} colours; at most {MAX_COLOURS} are supported')
    for c in sorted(wishes, key=lambda c: c is None or len(c) > 7):     # plain colours first: they keep their code
        taken = set(drawn.values()) | {w[:7].upper() for w in wishes if w and len(w) == 7}
        drawn[c] = c[:7].upper() if c and (len(c) == 7 or c[:7].upper() not in taken) else next(x for x in COLORS if x not in taken)
    return drawn


def fresh_project(parts, nozzle, dst, title, warn, copies=(None,)):
    """Write a Bambu Studio project: one object per copy, one part per model part, one filament per colour.
    The filaments are placeholders; what is loaded in the printer replaces them later.
    copies: for each copy, the colour of all of it, or None for the colours of the model. Bambu Studio prints the brim in
    the filament of the object, so copies in one object would all get the brim of the first one."""
    tint = lambda c, whole: (whole or c or COLORS[0])[:7].upper()
    cols = list(dict.fromkeys(tint(c, whole) for whole in copies for _, c, _, _ in parts))
    if len(cols) > MAX_COLOURS:
        raise Failed(f'{len(cols)} colours; at most {MAX_COLOURS} are supported')
    lo = [min(v[i] for _, _, vs, _ in parts for v in vs) for i in range(3)]
    hi = [max(v[i] for _, _, vs, _ in parts for v in vs) for i in range(3)]
    size = [hi[i] - lo[i] for i in range(3)]
    to = printers.now()
    if not to.fits(size):
        raise Failed('the model is {:.0f} x {:.0f} x {:.0f} mm; the {} prints up to {:g} x {:g} x {:g} mm'.format(*size, to.short, *to.model_size))
    if max(size) < 2:
        warn.append('the model is only {:.2f} x {:.2f} x {:.2f} mm: check its units'.format(*size))
    centres = places(size, len(copies))
    if not centres:
        most = next(n for n in range(min(len(copies) - 1, 999), 0, -1) if places(size, n))
        raise Failed(f'{len(copies)} copies of {size[0]:.0f} x {size[1]:.0f} mm do not fit on the plate with {GAP} mm between them: '
                     f'at most {most} {"fits" if most == 1 else "fit"}. Print the others in another run')
    cfg, app = blank_settings(nozzle, len(cols))
    cfg['filament_colour'] = cols
    cfg['enable_prime_tower'] = '1' if len(cols) > 1 else '0'
    cfg['flush_volumes_matrix'] = purge.matrix(cfg)
    cfg['flush_volumes_vector'] = ['140'] * (2 * len(cols))
    sound = []
    for name, c, vs, fs in parts:
        if volume(vs, fs) < 0:
            fs = [(a, d, b) for a, b, d in fs]
            warn.append(f'"{name}" was inside out; flipped')
        if open_edges(fs):
            warn.append(f'"{name}" is not watertight ({open_edges(fs)} open edges); check the preview for gaps')
        mesh = ('   <mesh>\n    <vertices>\n' + ''.join(
            f'     <vertex x="{x:.6g}" y="{y:.6g}" z="{z_:.6g}"/>\n' for x, y, z_ in vs) + '    </vertices>\n    <triangles>\n' + ''.join(
            f'     <triangle v1="{a}" v2="{b}" v3="{d}"/>\n' for a, b, d in fs) + '    </triangles>\n   </mesh>\n')
        sound.append((name, c, mesh))
    res, items, objects, instances, n = [], [], [], [], 0
    for k, (whole, (x, y)) in enumerate(zip(copies, centres), 1):
        comp, ps, exts = [], [], []
        for name, c, mesh in sound:
            n += 1
            exts.append(cols.index(tint(c, whole)) + 1)
            res.append(f'  <object id="{n}" type="model">\n{mesh}  </object>\n')
            comp.append(f'    <component objectid="{n}"/>\n')
            ps.append(f'    <part id="{n}" subtype="normal_part">\n      <metadata key="name" value={quoteattr(name)}/>\n'
                      f'      <metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>\n      <metadata key="extruder" value="{exts[-1]}"/>\n    </part>\n')
        n += 1
        move = (x - (lo[0] + hi[0]) / 2, y - (lo[1] + hi[1]) / 2, -lo[2])
        res.append(f'  <object id="{n}" type="model">\n   <components>\n' + ''.join(comp) + '   </components>\n  </object>\n')
        items.append(f'  <item objectid="{n}" transform="1 0 0 0 1 0 0 0 1 {move[0]:.6g} {move[1]:.6g} {move[2]:.6g}" printable="1"/>\n')
        label = title if len(copies) == 1 else f'{title} {k}'
        objects.append(f'  <object id="{n}">\n    <metadata key="name" value={quoteattr(label)}/>\n    <metadata key="extruder" value="{exts[0]}"/>\n' + ''.join(ps) + '  </object>\n')
        instances.append(f'    <model_instance>\n      <metadata key="object_id" value="{n}"/>\n      <metadata key="instance_id" value="0"/>\n      <metadata key="identify_id" value="{100 + n}"/>\n    </model_instance>\n')
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
             'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021">\n'
             f' <metadata name="Application">{app}</metadata>\n <metadata name="BambuStudio:3mfVersion">1</metadata>\n <metadata name="Title">{title.replace("&", "&amp;").replace("<", "&lt;")}</metadata>\n'
             ' <resources>\n' + ''.join(res) + ' </resources>\n <build>\n' + ''.join(items) + ' </build>\n</model>\n')
    ms = ('<?xml version="1.0" encoding="UTF-8"?>\n<config>\n' + ''.join(objects)
          + '  <plate>\n    <metadata key="plater_id" value="1"/>\n    <metadata key="plater_name" value=""/>\n    <metadata key="locked" value="false"/>\n'
          + ''.join(instances) + '  </plate>\n</config>\n')
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as o:
        o.writestr('[Content_Types].xml', '<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n <Default Extension="png" ContentType="image/png"/>\n <Default Extension="gcode" ContentType="text/x.gcode"/>\n</Types>')
        o.writestr('_rels/.rels', '<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n</Relationships>')
        o.writestr('3D/3dmodel.model', model)
        o.writestr('Metadata/model_settings.config', ms)
        o.writestr('Metadata/project_settings.config', json.dumps(cfg, indent=1))


# ---------------------------------------------------------------- existing projects

def read_cfg(project):
    return json.loads(zipfile.ZipFile(project).read('Metadata/project_settings.config'))


def sanitise(cfg, warn):
    """Overrides that put machine limits and printer G-code back to Bambu's factory preset, and drop scripts."""
    over = {}
    try:
        fac = represet.load('machine', cfg['printer_settings_id'])
    except (OSError, KeyError, TypeError):
        raise Failed(f"printer preset \"{cfg.get('printer_settings_id')}\" is not one of Bambu Studio's own; open it in Bambu Studio, choose a Bambu printer and save it again")
    reset = []
    for k, v in fac.items():
        if k in cfg and (k.startswith('machine_max_') or k.endswith('_gcode')) and cfg[k] != represet.fit(v, cfg[k]):
            over[k] = represet.fit(v, cfg[k]); reset.append(k)
    if reset:
        warn.append('printer settings in the project differed from Bambu\'s factory preset and were put back: ' + ', '.join(sorted(reset)))
    if any(s.strip() for s in (cfg.get('post_process') or []) if isinstance(s, str)):
        over['post_process'] = []
        warn.append('the project carried a post-processing script (a command Bambu Studio would run on this Mac); removed')
    # flow and temperature: never above the filament preset (a calibrated value belongs in profiles/)
    names, capped = cfg.get('filament_settings_id', []), {}
    for i, name in enumerate(names):
        try:
            v, _ = filaments.preset(name)
        except filaments.NoFilament:
            warn.append(f'filament {i + 1} uses the unknown preset "{name}": its flow and temperatures were not checked')
            continue
        hot = max(nums(v['nozzle_temperature_range_high']))
        for k, cap in (('filament_max_volumetric_speed', max(nums(v['filament_max_volumetric_speed']))), ('nozzle_temperature_range_high', hot),
                       ('nozzle_temperature', hot), ('nozzle_temperature_initial_layer', hot)):
            vals = over.get(k) or list(cfg.get(k) or [])
            step = max(1, len(vals) // max(1, len(names)))
            for j in range(i * step, min((i + 1) * step, len(vals))):
                if nums(vals[j])[0] > cap + 1e-6:
                    capped[f'{k} {vals[j]} -> {cap:g} (filament {i + 1})'] = 1
                    vals[j] = f'{cap:g}'; over[k] = vals
    if capped:
        warn.append('above the filament preset, so capped: ' + ', '.join(capped))
    return over


def layer_heights(nozzle):
    """The layer heights Bambu ships presets for on this hot end, finest first."""
    tail = printers.now().process(nozzle).split('@BBL ')[1]
    hs = {float(m.group(1)) for f in glob.glob(os.path.join(represet.ROOT, 'process', f'*@BBL {tail}.json')) if (m := re.match(r'([\d.]+)mm ', os.path.basename(f)))}
    m = represet.load('machine', filaments.machine(nozzle))
    lo, hi = nums(m['min_layer_height'])[0], nums(m['max_layer_height'])[0]
    return sorted(h for h in hs if lo <= h <= hi)


def on_hotend(src, dst, cfg, nozzle, names, colours, plate, warn, slow=None, keep=()):
    """Write `src` as a project for this hot end with these filament presets, at that preset's settings.
    `slow`: {filament index: flow limit} below the preset's own."""
    own = nums(cfg['nozzle_diameter'])[0]
    over = {}
    if cfg.get('printer_settings_id') != filaments.machine(nozzle):
        over, kept = represet.overrides(cfg, filaments.machine(nozzle), printers.now().process(nozzle), filaments.preset(names[0])[1])
        if nozzle > own:
            # lines a little narrower than the nozzle keep small letters. Not with a min_bead_width of 50%: the slicer then
            # drops whole strokes (see docs/findings/small-details.md)
            lw = f'{0.95 * nozzle:.3g}'
            over.update(min_bead_width='85%', min_feature_size='10%', outer_wall_line_width=lw, top_surface_line_width=lw)
        # A nozzle change can also replace process defaults before the search sees --keep.
        process = represet.load('process', printers.now().process(nozzle))
        for k in set(keep).intersection(process):
            over.pop(k, None)
        for k in ('brim_type', 'brim_width', 'enable_support', 'support_type', 'support_threshold_angle',
                  'support_remove_small_overhang', 'support_on_build_plate_only'):
            over.pop(k, None)
    merged = dict(cfg, **over)
    over.update(filaments.overrides(merged, names, colours))
    if plate:
        over['curr_bed_type'] = plate
    merged = dict(cfg, **over)
    over.update(sanitise(merged, warn))
    merged = dict(cfg, **over)
    for i, cap in (slow or {}).items():
        v = over['filament_max_volumetric_speed'] = list(merged['filament_max_volumetric_speed'])
        step = max(1, len(v) // len(names))
        v[i * step:(i + 1) * step] = [f'{cap:g}'] * step
        merged = dict(cfg, **over)
    if len(names) > 1:
        over['flush_volumes_matrix'] = purge.matrix(merged)
    make_3mf(src, dst, over)


def fingerprint(project):
    """Same for two 3MF files with the same content."""
    h = hashlib.sha256()
    with zipfile.ZipFile(project) as z:
        for n in sorted(z.namelist()):
            h.update(n.encode()); h.update(z.read(n))
    for b in ('gopt', 'gbench'):
        h.update(str(os.path.getmtime(os.path.join(BIN, b))).encode())
    return h.hexdigest()


def cache_key(*parts):
    """Short stable key for one cached result."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:32]


def cache_write(dst, src=None, data=None):
    """Write a cached file or JSON object atomically inside CACHE."""
    os.makedirs(CACHE, exist_ok=True)
    mode = 'wb' if src is not None else 'w'
    with tempfile.NamedTemporaryFile(mode=mode, dir=CACHE, delete=False) as tmp:
        if src is not None:
            with open(src, 'rb') as f:
                shutil.copyfileobj(f, tmp)
        else:
            json.dump(data, tmp)
        name = tmp.name
    os.replace(name, dst)


def cache_hit(*paths):
    """True if all of them are there. Marks them as used, see cache_prune."""
    if not all(os.path.exists(p) for p in paths):
        return False
    for p in paths:
        os.utime(p)
    return True


def cache_prune(days=14):
    """Remove the G-code and drawings that no run used for so long. They are large; the small results stay."""
    for p in glob.glob(os.path.join(CACHE, 'stock_*.gcode')) + glob.glob(os.path.join(CACHE, 'ref_*.gcode*')):
        if time.time() - os.path.getmtime(p) > days * 86400:
            os.remove(p)


class Bench:
    """Slices, reorders, checks and times settings. Results are kept in runs/cache, so trying other sliders is quick."""

    def __init__(self, work, plate, colours, keep=(), about=lambda nozzle: {}, body='standard', aids=None):
        """`about(nozzle)`: what the spools and swaps of this setup add to a score (see tradeoff.Result)."""
        self.work, self.plate, self.colours, self.keep, self.about = work, plate, colours, set(keep), about
        self.projects, self.prints, self.cfg = {}, {}, {}
        self.body, self.aids = body, aids or {}
        self.limits, self.base, self.ref, self.ref_key = {}, {}, None, ''
        self.rough = set()      # hot ends where losing much of the model's detail is put up with, as nothing better is fitted
        self.humidity = []      # arguments for gbench
        self.plans = {}         # {hot end: lock.Plan}: the regions of the model with their own settings

    def add(self, nozzle, project):
        self.projects[nozzle], self.prints[nozzle], self.cfg[nozzle] = project, fingerprint(project), read_cfg(project)

    def settings(self, p, body=None):
        """`body`: this body preset, and the full model without regions."""
        c = self.cfg[p.nozzle]
        lw = lambda k: float(c[k]) if re.fullmatch(r'[\d.]+', str(c.get(k))) and float(c[k]) > 0 else 1.08 * p.nozzle
        s = tradeoff.settings(p, lw('outer_wall_line_width'), lw('inner_wall_line_width'), min(nums(c['machine_max_speed_x'])), min(nums(c['machine_max_acceleration_x'])), body or self.body)
        s.update(self.aids)
        if 'sparse_infill_density' in self.keep:
            if c['sparse_infill_density'] == '100%':
                s['sparse_infill_pattern'] = 'alignedrectilinear'
            else:
                s.pop('sparse_infill_pattern', None)
        s = {k: v for k, v in s.items() if k not in self.keep and k in c}
        if not body and (plan := self.plan(p)):
            s.update(plan.settings(self.projects[p.nozzle], {**c, **s}, p.layer, self.plate))
        return s

    def plan(self, p):
        """The regions as they are at this point of the search, or None."""
        return self.plans[p.nozzle].at(p.layer) if p.nozzle in self.plans else None

    def result(self, p, s, quality, strength, **v):
        if v.get('lost') and p.nozzle not in self.rough:
            v.update(ok=False, why=v['lost'])
        return tradeoff.Result(p, settings=s, **v, **self.about(p.nozzle)).score(quality, strength)

    def slice(self, name, project, over):
        d = os.path.join(self.work, name); os.makedirs(d)
        p = os.path.join(d, 'in.3mf'); make_3mf(project, p, over)
        return slice_project(p, d, self.plate)

    def prepare(self, nozzle):
        """The hot end's stock settings: their limits are the ones everything else is held to."""
        key = cache_key('stock', 2, self.prints[nozzle], self.plate, tip_for(nozzle))
        cg = os.path.join(CACHE, f'stock_{key}.gcode')
        cj = os.path.join(CACHE, f'stock_{key}.json')
        if cache_hit(cg, cj):
            with open(cj) as f:
                self.base[nozzle] = json.load(f)
            self.limits[nozzle] = cg
            return
        name = f'stock_{nozzle:g}'
        try:
            g = self.slice(name, self.projects[nozzle], {})
        except Failed:          # a prime tower that does not fit on the plate is no reason to give up: prints here have none
            name += '_no_tower'
            g = self.slice(name, self.projects[nozzle], {'enable_prime_tower': '0'})
        self.base[nozzle] = gbench(g, os.path.join(self.work, name, 'gbench.json'), '--raster', '--tip', str(tip_for(nozzle)))[0]['report']
        cache_write(cj, data=self.base[nozzle])
        cache_write(cg, src=g)
        self.limits[nozzle] = cg

    def reference(self, nozzle, project, over):
        """The look everything is compared with: this hot end, without the prime tower."""
        self.ref_nozzle = nozzle
        # Compare like with like. A brim only on the candidate looks like a changed footprint.
        over = {**over, **self.aids, 'enable_prime_tower': '0'}
        self.ref_key = fingerprint(project) + json.dumps(over, sort_keys=True)
        key = cache_key('ref', 2, self.ref_key, self.plate)
        cg = os.path.join(CACHE, f'ref_{key}.gcode')
        cgrid = cg + '.grid'
        if cache_hit(cg, cgrid):
            self.ref = cg
            return
        ref = self.slice('reference', project, over)
        gbench(ref, ref + '.json', '--ref', ref, '--ref-cache', ref + '.grid')     # draw it once, for everyone
        cache_write(cgrid, src=ref + '.grid')
        cache_write(cg, src=ref)
        self.ref = cg

    def one(self, p, body=None):
        """Slice and measure one point. `body`: see `settings`."""
        try:
            plan = None if body else self.plan(p)
            s = self.settings(p, body)
        except Failed as e:         # the regions do not go with this hot end or layer height
            return tradeoff.Result(p, ok=False, why=str(e))
        key = cache_key(7, self.prints[p.nozzle], self.ref_key, s, self.plate, self.humidity, *([plan.key()] if plan else []))
        cached = os.path.join(CACHE, key + '.json')
        if os.path.exists(cached):
            with open(cached) as f:
                return self.result(p, s, **json.load(f))
        name = f'n{p.nozzle:g}_h{p.layer:g}_f{p.finish}_b{p.body}'
        d = os.path.join(self.work, name)
        shutil.rmtree(d, ignore_errors=True)        # a search for a region may have failed at the same point
        try:
            g = self.slice(name, self.projects[p.nozzle], s)
            if plan:
                plan.rewrite(g)
            look = ('--limits', self.limits[p.nozzle], '--ref', self.ref, '--ref-cache', self.ref + '.grid', '--raster', '--tip', str(tip_for(p.nozzle)), *self.humidity)
            if self.colours > 1:
                g, rep, _, _ = reorder(g, d, tip_for(p.nozzle), log=lambda x: None)
            j = gbench(g, os.path.join(d, 'look.json'), *look)[0]
            if self.colours == 1:
                rep = j['report']
        except Failed as e:
            return tradeoff.Result(p, ok=False, why=str(e), settings=s)
        bad = violations(rep, self.base[p.nozzle]) or violations(j['report'], self.base[p.nozzle])
        hit = failed(j, COLLISIONS)
        eq = j['compare']['equivalence']
        if 'strokes' not in eq.get('model', {}):
            raise Failed('Rebuild verifier with cargo build --release for model-only detail comparisons')
        eq = eq['model']
        why = f'breaks limits: {bad}' if bad else f'fails the checks: {hit}' if hit else None
        lost = None
        if eq['footprint_agreement'] < 0.95:
            lost = f"the model outlines differ (top-view overlap {eq['footprint_agreement']:.1%})"
        elif eq['detail_kept'] < 0.5:
            lost = f"most of the model's detail is lost (only {eq['detail_kept']:.0%} survives)"
        v = {'seconds': round(rep['total_s'], 1), 'kept': round(eq['detail_kept_worst'], 4), 'ok': not why, 'why': why, 'lost': lost,
             'quality': j['scores']['quality']['score'], 'strength': j['scores']['strength']['score'],
             'extra': {'changes': rep['counts']['filament_changes'], 'regions': eq['detail_regions'], 'strokes': eq['strokes']}}
        cache_write(cached, data=v)
        shutil.rmtree(d, ignore_errors=True)
        return self.result(p, s, **v)


def filament_use(report, n):
    """Share of the model's plastic per filament of the project, from a gbench report."""
    v = (report['volume_by_tool_mm3'] + [0] * n)[:n]
    return [x / max(sum(v), 1e-9) for x in v]


def simulated(gcode, work, tip, humidity, picks, warn):
    """What gbench says about the filaments and the risks of the finished file. picks: {filament number: slot}.
    Returns ({filament number: {'humidity', 'humidity_from'}}, the risks it found). A risk never stops a print."""
    path = os.path.join(work, 'finished.gcode')
    with open(path, 'wb') as f:
        f.write(gcode)
    j = gbench(path, path + '.json', '--tip', str(tip), *humidity)[0]
    used = [m for m in j['materials'] if m['filament'] in picks]
    where = lambda n: picks[n]['slot'] or filaments.title(picks[n])
    unknown = [where(m['filament']) for m in used if m['humidity']['source'] == 'assumed']
    if unknown:
        warn.append(f"the humidity of {', '.join(unknown)} is not known, so the strength estimate uses 50%. If the spool was in humid or dry air, add --humidity")
    risks = []
    for r in j['risks']:
        for f in r['findings']:
            if f['kind'] == 'wet_filament' and f['filament'] in picks:
                warn.append(f"dry the filament in {where(f['filament'])} before you print: at {f['value']:g}% humidity the part becomes weaker")
        for f in r['findings'][:3]:
            risks.append({'risk': r['risk'], 'name': r['name'], 'count': r['count'],
                          **{k: f[k] for k in ('kind', 'confidence', 'layer', 'position', 'object', 'filament', 'value', 'limit', 'unit')}})
    return {m['filament']: {'humidity': m['humidity']['value'], 'humidity_from': m['humidity']['source']} for m in used}, risks


def enough_left(package, plate, picks, warn):
    """Warn if a spool the printer can weigh holds less than the print needs. picks: {filament number: slot}"""
    x = zipfile.ZipFile(package).read('Metadata/slice_info.config').decode()
    need = {}
    for m in re.finditer(r'<filament ([^>]*)/?>', x):
        a = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
        s = picks.get(int(a.get('id', 0)))
        if s:
            need.setdefault(s['slot'], [0.0, s])[0] += float(a.get('used_g') or 0)
    for slot, (g, s) in need.items():
        left = s['remain'] / 100 * (s['weight'] or 1000)
        if s['remain'] >= 0 and g > left:
            warn.append(f'{slot} has about {left:.0f} g left and the print needs {g:.0f} g')
        elif s['remain'] < 0 and s['weight'] and g > s['weight']:
            warn.append(f"the print needs {g:.0f} g from {slot}, more than a full spool of {filaments.title(s)} holds ({s['weight']:.0f} g)")


def open_project(path):
    """Settings of a Bambu Studio project, or None for a plain model."""
    if not path.lower().endswith('.3mf'):
        return None
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise Failed(f'{path} is not a valid 3MF file')
    if 'Metadata/project_settings.config' not in z.namelist():
        return None
    try:
        cfg = json.loads(z.read('Metadata/project_settings.config'))
    except ValueError:
        raise Failed(f'{path}: its project settings cannot be read')
    if not any(n.endswith('.model') and b'<triangle' in z.read(n) for n in z.namelist()):
        raise Failed(f'{path} holds sliced G-code but no model; use the project file instead')
    if len(cfg.get('nozzle_diameter', [])) != 1:
        raise Failed(f'the project was made for a printer with two nozzles; choose the {printers.now().name} in Bambu Studio and save it again')
    return cfg


def read_model(a, files, name, n0, src, work, warn):
    """Write the model as a Bambu Studio project to `src`. Returns (its settings, colour per filament (None: the
    model does not say), types or None, the support scan, how far the model moved on the plate).
    n0: the hot end to set up a plain model for."""
    pcfg = open_project(files[0][0]) if len(files) == 1 else None
    if pcfg:
        if a.copies not in (None, 1):
            raise Failed('--copies is for .stl and plain .3mf files, and this is a Bambu Studio project. Make the copies in Bambu Studio, or give the model as .stl or plain .3mf')
        shutil.copy(files[0][0], src)
        with zipfile.ZipFile(src) as z:
            metadata = z.read('Metadata/model_settings.config').decode() if 'Metadata/model_settings.config' in z.namelist() else ''
            plates = len(re.findall(r'<plate\b', metadata)) or 1
        if not 1 <= a.plate <= plates:
            raise Failed(f'the project has {plates} plate(s); there is no plate {a.plate}')
        if plates > 1:
            warn.append(f'the project has {plates} plates; only plate {a.plate} was prepared')
        try:
            bed = [max(float(p.split('x')[i]) for p in pcfg.get('printable_area', ['{:g}x{:g}'.format(*printers.now().bed)])) for i in (0, 1)]
            scan = overhangs.scan(*models.read_plate(src, a.plate, bed))
        except Failed as e:
            scan = overhangs.unavailable(str(e))
        except Exception:           # only for the support scan; an unusual file must not stop the print
            scan = overhangs.unavailable('the model could not be read')
        return pcfg, [c[:7].upper() for c in pcfg['filament_colour']], pcfg.get('filament_type'), scan, (0, 0, 0)
    parts, plain = [], []
    for f, c in files:
        if f.lower().endswith('.stl'):
            parts.append((os.path.splitext(os.path.basename(f))[0], c or (COLORS[min(len(parts), MAX_COLOURS - 1)] if len(files) > 1 else None), *read_stl(f)))
        elif f.lower().endswith('.3mf'):
            ps, w = read_plain_3mf(f); parts += ps; warn += w; plain += [p[1] for p in ps]
        else:
            raise Failed(f'{f}: only .3mf and .stl files are supported')
    # colours that only tell the parts apart are nobody's wish
    said = [c for f, c in files if f.lower().endswith('.stl')] + plain
    if isinstance(a.copies, list):
        drawn = copy_colours(said, a.copies)
        told, copies = {d: c for c, d in drawn.items()}, [drawn[c] for c in a.copies]
    else:
        told, copies = {c[:7].upper(): c for c in said if c}, [None] * (a.copies or 1)
    fresh_project(parts, n0, src, name, warn, copies)
    pcfg = read_cfg(src)
    wanted = [told.get(c[:7].upper()) for c in pcfg['filament_colour']]
    # Use the transformed build coordinates, including the move down to the plate.
    placed = read_plain_3mf(src)[0]
    move = [min(v[i] for p in placed for v in p[2]) - min(v[i] for p in parts for v in p[2]) for i in range(3)]
    return pcfg, wanted, None, overhangs.scan(placed), move


def wishes(a, cfg, files, own, drawn, used):
    """The colour each filament of the model should come out in (None: any will do), and the colours to keep apart.
    own: the model's colours, None where it does not say; drawn: the same with a stand-in there; used: which are printed."""
    if isinstance(a.colours, list):
        if len(a.colours) != len(used):
            raise Failed(f"--colours names {len(a.colours)}, but the model has {len(used)}: {', '.join(filaments.called(drawn[i]) for i in used)}. "
                         'Give one for each, in this order; "any" where it does not matter. For one copy in each colour, use --copies')
        named = dict(zip(used, a.colours))
        return [named.get(i) for i in range(len(own))], [(named.get(i) or c)[:7] for i, c in enumerate(drawn)]
    if a.colours == 'any':
        return [None] * len(own), drawn
    if (a.colours or cfg['colours']) == 'any':      # only the default: a colour given with the file still counts
        told = {c for _, c in files if c} | set(a.copies if isinstance(a.copies, list) else ())
        return [c if c in told else None for c in own], drawn
    return own, drawn


class Job:
    """What stays the same whatever is on the printer."""

    def __init__(self, a, cfg, work, src, pcfg, ex, scan):
        self.a, self.cfg, self.work, self.src, self.pcfg, self.ex = a, cfg, work, src, pcfg, ex
        self.n, self.own = len(pcfg['filament_settings_id']), nums(pcfg['nozzle_diameter'])[0]
        self.hotends = {h['diameter']: h for h in cfg['hotends']}
        self.racks, self.as_loaded_s, self.rough = 0, None, set()
        self.scan = scan
        self.support = overhangs.settings(scan, a.supports, pcfg, a.keep)
        # which filaments the plate really uses, and how much of each
        self.share = [1 / self.n] * self.n
        if self.n > 1:
            key = cache_key('share', 1, fingerprint(src), a.plate, self.n)
            cached = os.path.join(CACHE, f'share_{key}.json')
            if os.path.exists(cached):
                with open(cached) as f:
                    self.share = json.load(f)['share']
            else:
                try:
                    d = os.path.join(work, 'use'); os.makedirs(d)
                    p = os.path.join(d, 'in.3mf'); make_3mf(src, p, {'enable_prime_tower': '0', 'post_process': []})
                    self.share = filament_use(gbench(slice_project(p, d, a.plate), os.path.join(d, 'g.json'))[0]['report'], self.n)
                    cache_write(cached, data={'share': self.share})
                except Failed as e:
                    a.warnings.append(f'Assuming all filaments are used because the original slice failed. {e}')
        self.used = [i for i, s in enumerate(self.share) if s > 0]


def humidity_args(slot_of, mapping, given):
    """What gbench has to know: the user's values, then what the AMS measured. `given`: see config.humidity."""
    out = ['--rh', f'{given[None]:g}'] if None in given else []
    for i, s in slot_of.items():
        if i + 1 in mapping:
            continue
        if s['slot'] in given:
            out += ['--rh', f"{i + 1}={given[s['slot']]:g}"]
        elif s.get('humidity') is not None:
            out += ['--ams-rh', f"{i + 1}={s['humidity']:g}"]
    return out


class Rack:
    """One choice of spools and plate: the project with them in place, ready for any hot end that can print them."""

    def __init__(self, job, pick, plate, model, loaded, makeshift=False):
        self.job, self.pick, self.plate, self.model, self.loaded, self.makeshift = job, pick, plate, model, loaded, makeshift
        self.heights, self.why, self.warn = {}, {}, []
        self.slot_of = dict(zip(job.used, pick))
        # two colours from one slot are one filament; otherwise the printer would unload and reload the same spool
        firsts, self.mapping = {}, {}
        for i, s in self.slot_of.items():
            if s['slot'] and firsts.setdefault(s['slot'], i) != i:
                self.mapping[i + 1] = firsts[s['slot']] + 1
        job.racks += 1
        self.work = os.path.join(job.work, f'rack{job.racks}'); os.makedirs(self.work)
        self.src, self.pcfg = job.src, job.pcfg
        if self.mapping:
            self.src = os.path.join(self.work, 'merged.3mf'); filaments.merge(job.src, self.src, self.mapping); self.pcfg = read_cfg(self.src)
        self.colour, self.misfit, self.wrong = swaps.colour_score(model, pick), swaps.misfit(model, pick), swaps.wrong(model, pick)
        aids = dict(job.support)
        if job.a.body != 'standard' and self.pcfg.get('brim_type') == 'auto_brim' and 'brim_type' not in job.a.keep:
            if job.a.body == 'solid' or any(filaments.kind(s['type']) in ('ABS', 'ASA') for s in pick):
                aids['brim_type'] = 'outer_only'
                if 'brim_width' not in job.a.keep:
                    aids['brim_width'] = '5'
        self.bench = Bench(self.work, job.a.plate, len(job.used) - len(self.mapping), job.a.keep, self.about,
                           job.a.body, aids)
        self.bench.rough = job.rough
        self.coarse = False     # much of the model was lost in the search for a region
        self.goals = {}         # {(region, hot end): the best Result for the sliders of that region}
        self.bench.humidity = humidity_args(self.slot_of, self.mapping, job.a.humidity)

    def spool(self, i):
        return self.slot_of.get(i, self.pick[0])

    def colours(self):
        return [self.spool(i)['colour'] for i in range(self.job.n)]

    def changes(self, n):
        return swaps.changes(self.pick, n, self.plate, self.loaded, self.job.cfg['swap_minutes'])

    def about(self, n):
        c = self.changes(n)
        return {'colour': self.colour, 'misfit': self.misfit, 'bond': swaps.bond_score(self.model, self.pick, self.job.hotends[n]),
                'swaps': len(c), 'swap_s': 60 * sum(x['minutes'] for x in c), 'against': self.job.as_loaded_s}

    def project(self, n):
        """Write the project for hot end n. Raises NoFilament if these spools do not go with it."""
        names, slow = [], {}
        for i in range(self.job.n):
            s = self.spool(i)
            try:
                name, note = filaments.find(s, n)
            except filaments.NoFilament:
                if not self.makeshift:
                    raise
                name, slow[i], note = filaments.makeshift(s, n)
            if not filaments.hard_enough(filaments.preset(name)[0], self.job.hotends[n], n):
                raise filaments.NoFilament(f'{name} would wear out the {n:g} mm hot end')
            if not filaments.plate_ok(filaments.preset(name)[0], self.plate):
                raise filaments.NoFilament(f'{name} must not be printed on the {self.plate}')
            if note and i in self.slot_of and note not in self.warn:
                self.warn.append(note)
            names.append(name)
        for g in self.job.a.regions:
            if g.lock and (why := lock.Fit(g.lock, g.z, g.name, g.shape).refuse(n, [names[i] for i in self.slot_of])):
                raise filaments.NoFilament(why)
        hs = layer_heights(n)
        if 'layer_height' in self.job.a.keep:
            k = float(self.pcfg['layer_height'])
            if not hs[0] <= k <= hs[-1]:
                raise filaments.NoFilament(f'{k:g} mm layers do not suit the {n:g} mm hot end')
            hs = [k]
        p = os.path.join(self.work, f'on_{n:g}.3mf')
        on_hotend(self.src, p, self.pcfg, n, names, self.colours(), self.plate, self.warn, slow, self.job.a.keep)
        self.bench.add(n, p)
        return hs

    def ready(self, sizes):
        """Prepare these hot ends. Returns the ones that can be used; the others are in self.why."""
        new = [n for n in sizes if n not in self.heights and n not in self.why]
        for n in new:
            try:
                self.heights[n] = self.project(n)
            except filaments.NoFilament as e:
                self.why[n] = str(e)
        new = [n for n in new if n in self.heights]

        need_ref = bool(self.heights or new) and not self.bench.ref
        if need_ref:
            # the look to compare with: the finest hot end in the inventory. Only drawn, never printed, so the plastic does not matter
            ref_n = min(self.job.hotends)
            ref_p = os.path.join(self.work, 'look.3mf')
            on_hotend(self.src, ref_p, self.pcfg, ref_n, [filaments.find({'slot': '', 'name': 'Generic PLA', 'type': 'PLA', 'filament_id': ''}, ref_n)[0]] * self.job.n, self.colours(), 'High Temp Plate', [])
            hs = layer_heights(ref_n)
            ref_over = {} if ref_n == self.job.own else {'layer_height': f'{hs[len(hs) // 2]:g}'}

        def stock(n):
            try:
                self.bench.prepare(n)
            except Failed as e:
                return str(e)

        def ref():
            try:
                self.bench.reference(ref_n, ref_p, ref_over)
            except Exception as e:
                return e

        stock_futs = [(n, self.job.ex.submit(stock, n)) for n in new]
        ref_fut = self.job.ex.submit(ref) if need_ref else None
        for n, fut in stock_futs:
            err = fut.result()
            if err:
                self.why[n] = err; del self.heights[n]
        ref_err = ref_fut.result() if ref_fut else None
        if self.heights and ref_err is not None:
            raise ref_err
        return [n for n in sizes if n in self.heights]

    def plan(self, sizes, tries, until):
        """Give each hot end its regions. For a region with sliders, search as if the full model had them, and take the settings
        of the best result. Returns the hot ends that have settings for all regions."""
        regions = self.job.a.regions
        new = [n for n in sizes if n not in self.bench.plans] if regions else []
        left = [g for g in regions if not g.lock]
        for i, g in enumerate(left if new else []):
            say(f'  {g.name}:')
            body, stop = tradeoff.body_preset(g.sliders, 'auto'), time.time() + (until - time.time()) / (len(left) - i + 1)
            # a lock at the same height decides the height of the layers
            fixed = sorted({h.height for h in regions if h.height and h.z[0] < g.z[1] and g.z[0] < h.z[1]}) if not g.shape else []
            if len(fixed) > 1:
                raise Failed(f"{g.name} from {lock.mm(g.z)} has locks with different layer heights in it ({', '.join(f'{h:g}' for h in fixed)} mm). Make one region for each height")
            rs = tradeoff.search(g.sliders, {n: fixed or self.heights[n] for n in new}, lambda ps: list(self.job.ex.map(lambda p: self.bench.one(p, body), ps)),
                                 tries, lambda: time.time() > stop, lambda s: say('    ' + s))
            for n in new:
                self.goals[g, n] = tradeoff.best([r for r in rs if r.point.nozzle == n], g.sliders)
                if not self.goals[g, n]:
                    self.coarse |= any(r.lost for r in rs if r.point.nozzle == n)
                    self.why[n] = f'{g.name}: ' + ('; '.join(sorted({r.why for r in rs if r.point.nozzle == n and r.why})[:3]) or 'no settings passed the checks')
            new = [n for n in new if self.goals[g, n]]
        for n in new:
            self.bench.plans[n] = lock.Plan([self.fit(g, n) for g in regions])
        return [n for n in sizes if not regions or n in self.bench.plans]

    def fit(self, g, n):
        """What region g gets on hot end n."""
        if g.lock:
            return lock.Fit(g.lock, g.z, g.name, g.shape, region=g)
        best, cfg = self.goals[g, n], self.bench.cfg[n]
        if not g.shape:
            return lock.Fit(lock.goal(best.settings, cfg, n), g.z, g.name, region=g)
        body = tradeoff.body_preset(g.sliders, 'auto')      # the layers around the shape have their own height
        return lock.Fit(None, g.z, g.name, g.shape, lambda h: lock.goal(self.bench.settings(replace(best.point, layer=h), body), cfg, n), g)

    def search(self, sizes, tries, until, first=None, floor=float('-inf')):
        sizes = self.ready(sizes)
        sizes = self.plan(sizes, tries, until) if sizes else []
        if not sizes:
            return []
        heights = {n: self.heights[n] for n in sizes}
        first = [p for p in first or [] if p.nozzle in heights and p.layer in heights[p.nozzle]]
        first += [p for p in tradeoff.start(self.job.a.sliders, heights) if first and p.nozzle not in {q.nozzle for q in first}]
        rs = tradeoff.search(self.job.a.sliders, heights, lambda ps: list(self.job.ex.map(self.bench.one, ps)), tries, lambda: time.time() > until, lambda s: say('  ' + s), first, floor)
        for r in rs:
            r.rack = self
        return rs


def swapped_in(loaded, use, cfg):
    """The printer's parts with what --use names put in place."""
    if not use:
        return loaded
    slots = {s['slot']: s for s in loaded['slots']}
    for k, v in use.items():
        if k not in ('hotend', 'plate'):
            slots.pop(k, None)
            if v:
                slots[k] = filaments.spool(cfg['filaments'][v], k)
    return dict(loaded, slots=sorted(slots.values(), key=lambda s: s['slot']), hotend=use.get('hotend', loaded['hotend']), plate=use.get('plate', loaded['plate']))


def spool_notes(pick):
    return list(dict.fromkeys(f"{filaments.title(s)}: {s['note']}" for s in pick if s.get('note')))


def brief(r):
    return {'time': hm(r.seconds), 'seconds': round(r.seconds), 'hotend': r.point.nozzle, 'layer_height': r.point.layer, 'quality': round(100 * r.q), 'strength': round(100 * r.t), 'colours': round(100 * r.colour)}


def winner(results, sliders):
    """The best result. Whatever draws the model properly beats what does not, and then the right colours beat wrong ones."""
    tier = lambda r: (bool(r.lost), len(r.rack.wrong))
    ok = [r for r in results if r.ok]
    return tradeoff.best([r for r in ok if tier(r) == min(map(tier, ok))], sliders)


def remarks(model, rack, n):
    """What a person should know about this choice of spools on hot end n."""
    why = swaps.why_not_asked(model, rack.loaded['slots'], rack.job.hotends[n], rack.plate) if model.firm else ()
    return filaments.remarks(model.wanted, rack.pick, model.asked, model.drawn, model.firm, why)


def wrong_colours(model, rack, used, loaded, cfg):
    """The parts that do not come out in the colour that is wanted, and the spool that would do it, if there is one."""
    out = []
    for k in rack.wrong if rack else []:
        s, fits = swaps.nearest(model.wanted[k], cfg, loaded)
        out.append({'filament': used[k] + 1, 'wanted': filaments.called(model.wanted[k]), 'slot': rack.pick[k]['slot'], 'printed_in': filaments.title(rack.pick[k]),
                    'owned': filaments.title(s) if fits else None})
    return out


def not_owned(model, loaded, cfg):
    """A note for every wanted colour that no spool passes for."""
    notes = []
    for c in dict.fromkeys(c for c in model.wanted if c):
        s, fits = swaps.nearest(c, cfg, loaded)
        if not fits:
            notes.append(f'there is no {filaments.called(c)} filament in the inventory' + (f'; the nearest is {filaments.title(s)}' if s else ''))
    return notes


def ask(a, model, base, win, results, loaded, why_not, pick, wrong=()):
    """The question to put to the user: swap these parts, or print with what is loaded?"""
    rack, n, sliders = win.rack, win.point.nozzle, a.sliders
    parts = rack.changes(n)
    say_ = lambda x: f"{hm(x.seconds)}, quality {100 * x.q:.0f}, strength {100 * x.t:.0f}"
    for c in parts:
        key = c['use'].partition('=')[0]
        if key == 'hotend':
            # with the same spools on the hot end that is fitted now
            old = tradeoff.best([r for r in results if r.rack is rack and r.point.nozzle == loaded['hotend']], sliders) or (base if base and base.rack is rack else None)
            c['why'] = (f'{old.lost}; ' if old.lost else '') + f"from {say_(old)} to {say_(win)}" if old else rack.why.get(loaded['hotend']) or why_not or 'what is fitted cannot print this'
        elif key == 'plate':
            c['why'] = f"{filaments.title(rack.pick[0])} must not be printed on the {c['from']}"
        else:
            c['why'] = swaps.why_spool(key, model, rack.pick, pick, rack.job.hotends[n])
    use = [f'{k}={v:g}' if k == 'hotend' else f'{k}={v}' for k, v in a.use.items()] + [c['use'] for c in parts]
    off = ' and '.join(dict.fromkeys(f"{x['wanted']} would be printed in {x['printed_in']}" for x in wrong))
    then = ' and '.join(dict.fromkeys(f"{filaments.called(model.wanted[k])} would be {filaments.title(win.rack.pick[k])}" for k in win.rack.wrong))
    return {
        'ask': ('Nothing can be printed with what is loaded. ' if not base else f'As loaded, {off}. ' if off else '') + (f'Even with the swap, {then}. ' if then and off else '') + 'Swap ' + ' and '.join(f"{c['part']} ({c['from']} -> {c['to']})" for c in parts) + '?',
        'required': not base, 'swaps': parts, 'minutes': sum(c['minutes'] for c in parts),
        'as_loaded': brief(base) if base else None, 'as_loaded_problem': '; '.join(x for x in (why_not, off) if x) or None, 'with_swaps': brief(win),
        'still_to_know': remarks(model, rack, n) + rack.warn + spool_notes(rack.pick),
        'if_yes': swaps.command(a.argv, use),
        'if_only_some': 'run the if_yes command with only the accepted parts in --use',
        'if_no': ('nothing more to prepare, the print file is ready for what is loaded' + (f', but {off}' if off else '')) if base else 'it cannot be printed',
        'after_swapping': 'python3 scripts/config.py loaded ' + shlex.join(c['use'] for c in parts),
    }


def detail_report(base, reference, scan, warn, cfg):
    """Match gbench's differing top-view tiles to overhangs in the same bed coordinates."""
    labels = {'missing': 'narrower or missing outline', 'extra': 'wider outline',
              'height': 'height step or curved surface', 'colour': 'filament boundary'}
    regions = []
    delta = overhangs.offset(cfg)
    for raw in base.extra.get('regions', []):
        x, y, u, v = bounds = [round(k + shift, 2) for k, shift in zip(raw['bounds_mm'], delta * 2)]
        kind = max(labels, key=raw.get)
        description = labels[kind]
        if any(x < x1 and u > x0 and y < y1 and v > y0
               for x0, y0, x1, y1 in (r['bounds_mm'] for r in scan['regions'])):
            description += ' near a detected overhang'
        regions.append(dict(raw, bounds_mm=bounds, description=description))
    if base.kept < 0.9 or base.lost:
        areas = ' / '.join(f"{d['description']} at {overhangs.location(d)}" for d in regions[:3])
        warn.append(f"Top-view detail score {base.kept:.0%} in the worst areas compared with the "
                    f"{reference:g} mm nozzle. Check {areas or 'the model outline and fine features'} in Preview.")
    return regions


def lost_strokes(base, reference, warn, cfg):
    """Whole strokes of the fine-nozzle reference that this print does not have: thin letters, lines and codes."""
    found = base.extra.get('strokes')
    if not found:
        return None
    delta = overhangs.offset(cfg)
    largest = [dict(x, bounds_mm=[round(k + shift, 2) for k, shift in zip(x['bounds_mm'], delta * 2)]) for x in found['largest']]
    if found['lost_count']:
        places = ' / '.join(overhangs.location(x) for x in largest[:3])
        warn.append(f"{found['lost_count']} fine strokes that the {reference:g} mm nozzle prints are lost "
                    f"({found['lost_mm2']:.2g} mm² in top view), the largest at {places}. Look at them with look.py.")
    return dict(found, largest=largest)


def run(a, cfg, loaded=None):
    """The whole job. `loaded`: what is on the printer, as printer.loaded() returns it (default: find out)."""
    files = []
    for m in a.model:
        g = re.match(r'(.*\.stl):([^:/]+)$', m, re.I)
        try:
            files.append((g.group(1), filaments.colour(g.group(2))) if g else (m, None))
        except ValueError as e:
            raise Failed(f'{m}: {e}')
    for f, _ in files:
        if not os.path.exists(f):
            raise Failed(f'no such file: {f}')
    t0 = time.time()
    name = re.sub(r'(\.gcode)?\.(3mf|stl)$', '', os.path.basename(files[0][0]), flags=re.I)
    out, warn, sliders = a.out or os.path.join(ROOT, 'prints', name), a.warnings, a.sliders
    try:
        no = swaps.Declined(a.decline, cfg); config.apply(cfg, a.use)       # refuses parts that are not in the inventory
    except config.ConfigError as e:
        raise Failed(str(e))
    now = loaded or printer.loaded(cfg)         # as it is
    warn += now['warnings']
    loaded = swapped_in(now, a.use, cfg)        # as the user agreed it will be
    unknown = [u for u in now.get('unknown', []) if u['slot'] not in (a.use or {})]
    if unknown and not a.filament and a.filaments != 'project':
        raise Failed(printer.ask_about(unknown))
    sizes = [h['diameter'] for h in cfg['hotends']]
    fitted = [loaded['hotend']] if loaded['hotend'] else sizes      # nobody said which one is fitted: any will do
    by_size = {h['diameter']: h for h in cfg['hotends']}
    cache_prune()
    work = tempfile.mkdtemp(prefix='autoprint_')
    ex = ThreadPoolExecutor(environment.workers())
    try:
        # ---- 1. the model as a Bambu Studio project
        src = os.path.join(work, 'source.3mf')
        pcfg, own, types, scan, move = read_model(a, files, name, min(sizes, key=lambda d: abs(d - 0.4)), src, work, warn)
        for g in a.regions:
            if g.shape:
                g.shape = g.shape.moved(move); g.z = g.shape.z
        if inside := tuple(g.shape for g in a.regions if g.shape):      # say now if one is not in the model
            shapes.placed(src, a.plate, shapes.bed(pcfg), inside)
            warn += [shapes.missed_text(s, m) for s in inside if (m := shapes.missed(src, a.plate, shapes.bed(pcfg), s))]
        job = Job(a, cfg, work, src, pcfg, ex, scan)
        used = job.used
        wanted, drawn = wishes(a, cfg, files, own, [c[:7].upper() for c in pcfg['filament_colour']], used)
        model = swaps.Model([wanted[i] for i in used], [job.share[i] for i in used], [a.material] if a.material else [types[i] for i in used] if types else [], bool(a.material),
                            [drawn[i] for i in used])

        # ---- 2. the spools to use without swapping anything
        source, makeshift, why_not, pick = loaded['source'], False, None, None
        ends = [by_size[n] for n in fitted]
        if a.filament or a.filaments == 'project':
            source = 'command line' if a.filament else 'project'
            given = lambda i: {'slot': None, 'name': a.filament or pcfg['filament_settings_id'][i], 'preset': a.filament, 'filament_id': '', 'colour': (wanted[i] or drawn[i])[:7], 'clear': wanted[i] == filaments.SEE_THROUGH,
                               'type': filaments.type_of(a.filament or pcfg['filament_settings_id'][i]) or (types or ['PLA'] * job.n)[i], 'remain': -1, 'weight': 0}
            if a.filament and not filaments.type_of(a.filament):
                raise Failed(f'there is no filament preset called "{a.filament}" in profiles/ or in Bambu Studio')
            pick = [given(i) for i in used]
            if why := swaps.wrong_plate(pick, ends, loaded['plate'], cfg['plates']):
                raise Failed('WRONG PLATE: ' + why)
            no.words.add('filament')
            model.types, model.asked = [], {filaments.kind(pick[0]['type'])}
        else:
            if not loaded['slots'] and (no.filament() or not cfg['filaments']):
                raise Failed('do not know which filaments are loaded: fill in [loaded] in config.toml, or use --filaments project or --filament NAME')
            try:
                ch, makeshift = swaps.loaded_pick(model, loaded['slots'], ends, loaded['plate'], sliders)
                pick = ch['pick']
            except filaments.NoFilament as e:
                why_not = str(e)
            try:        # the spools to use if the plate did not matter
                free = swaps.loaded_pick(model, loaded['slots'], ends, None, sliders)[0]['pick']
                if why := swaps.wrong_plate(free, ends, loaded['plate'], cfg['plates']):
                    why_not = why_not and why
                    used_spools = ' and '.join(dict.fromkeys(f"{filaments.title(s)} ({s['slot']})" for s in pick or ()))
                    warn.append('WRONG PLATE: ' + why + (f'. This file uses {used_spools} instead' if pick else ''))
            except filaments.NoFilament:
                pass
        if loaded['plate'] and types and pcfg.get('curr_bed_type') not in (None, loaded['plate']):
            warn.append(f"the project was set to the {pcfg['curr_bed_type']}; changed to the {loaded['plate']} that is on the printer, which sets the bed temperature")

        if source not in ('command line', 'project'):
            warn += not_owned(model, loaded, cfg)

        # ---- 3. the best settings for what is loaded
        say(f"{name}: speed {sliders['speed']:g}, quality {sliders['quality']:g}, strength {sliders['strength']:g}")
        base, rack, results, left = None, None, [], lambda share: t0 + a.time_limit * share * (1 + sum(not g.lock for g in a.regions))
        if pick:
            rack = Rack(job, pick, loaded['plate'], model, loaded, makeshift)
            rack.ready(dict.fromkeys(fitted + [job.own] if job.own in by_size else fitted))
            results = rack.search(fitted, a.tries, left(0.55))
            base = tradeoff.best(results, sliders)
            if not base and (rack.coarse or any(r.lost for r in results)):
                # sound, but this hot end is too coarse for the model. It is what is fitted, so make the best of it
                say('  much of the detail is lost on this hot end; looking for the best it can do')
                job.rough.update(fitted)
                results = rack.search(fitted, a.tries, left(0.6))
                base = tradeoff.best(results, sliders)
                if base and base.lost:
                    why_not = base.lost
                    warn.append(f'the {base.point.nozzle:g} mm hot end is too coarse for this model: {base.lost}')
            if not base:
                whys = [rack.why[n] for n in fitted if n in rack.why] + sorted({r.why for r in results if r.why})
                why_not = '; '.join(whys[:3]) or 'no settings passed the checks'
        shown, floor = results, float('-inf')
        if base:
            # a print in a wrong colour is not one that other spools have to beat
            job.as_loaded_s, floor = base.seconds, tradeoff.total(base, sliders) if not base.lost and not rack.wrong else floor
        wrong = wrong_colours(model, rack, used, loaded, cfg)

        # ---- 4. would other parts from the inventory be better?
        others = [n for n in sizes if n not in fitted and not no.hotend(n)]
        if rack and others:
            say('  other hot ends:')
            results = results + rack.search(others, a.tries, left(0.8), floor=floor)
        if not no.filament():
            racks = {}
            best_at = lambda n: tradeoff.best([x for x in results if x.point.nozzle == n], sliders)
            # about the most that better spools can add
            gain = float('inf') if rack and rack.wrong else max(sliders.values()) / 100 * (tradeoff.COLOUR * (1 - rack.colour) + rack.misfit + 0.1) if rack else 0
            for n in fitted + others:
                if base and n in others and (not (r := best_at(n)) or tradeoff.total(r, sliders) + gain < floor):
                    continue        # this hot end is too far behind for spools to save it
                b = swaps.best_pick(model, loaded, cfg, by_size[n], sliders, no, pick, base.seconds if base else 3600.0)
                if b and (any(s['new'] for s in b[0]) or b[1] != loaded['plate'] or not base):
                    racks.setdefault((b[1], tuple((s['slot'], s.get('id')) for s in b[0])), (b, []))[1].append(n)
            for (p, plate), ns in racks.values():
                say('  other spools: ' + ', '.join(dict.fromkeys(filaments.title(s) for s in p if s['new'])))
                r2 = Rack(job, p, plate, model, loaded)
                starts = [r.point for n in sizes if (r := best_at(n))]
                results = results + r2.search(list(dict.fromkeys(ns + fitted)), max(3, a.tries * 2 // 3) if base else a.tries, left(1.0), starts, floor)
        win = winner(results, sliders)
        if not win:
            missing = not_owned(model, loaded, cfg)
            raise Failed(f'this cannot be printed with what is loaded: {why_not}' + (
                f". {'; '.join(missing)}. Name another colour with --colours, or --colours any if it does not matter" if missing else '' if no.words or '--use' in why_not else ', and nothing in the inventory would change that'))
        others = [dict(brief(r), use=','.join([f'{k}={v:g}' if k == 'hotend' else f'{k}={v}' for k, v in a.use.items() if k != 'hotend'] + [c['use'] for c in r.rack.changes(n)]),
                       swaps=[f"{c['part']}: {c['from']} -> {c['to']}" for c in r.rack.changes(n)])
                  for n in others if base and (r := winner([x for x in results if x.point.nozzle == n], sliders)) and r is not win]
        question = ask(a, model, base, win, results, loaded, why_not, pick, wrong) if win.rack.changes(win.point.nozzle) and win is not base else None
        todo = swaps.steps(changes_from(now, loaded, a.use, cfg))
        matching = 'match' if any(model.wanted) else 'any'
        if not base:
            rep = {'print_file': None, 'question': question, 'setup': now.get('setup'), 'before_printing': todo, 'sliders': sliders, 'colour_matching': matching, 'wrong_colours': wrong, 'warnings': warn, 'seconds_taken': round(time.time() - t0)}
            os.makedirs(out, exist_ok=True)
            for f in (name + '.gcode.3mf', name + '_project.3mf'):      # an older file must not be taken for this one
                if os.path.exists(os.path.join(out, f)):
                    os.remove(os.path.join(out, f))
            with open(os.path.join(out, 'report.json'), 'w') as f:
                json.dump(rep, f, indent=1)
            with open(os.path.join(out, 'report.md'), 'w') as f:
                f.write(f'# {name}\n\nNot prepared yet: {why_not}\n\n' + question_md(question))
            return rep
        warn += remarks(model, rack, base.point.nozzle) + [w for w in rack.warn if w not in warn]
        warn += spool_notes(pick)
        bad = violations(rack.bench.base[base.point.nozzle])
        if bad:
            warn.append(f"with Bambu's own settings on the {base.point.nozzle:g} mm hot end, the print is already outside a limit: {bad}")
        if not loaded['hotend']:
            todo.append(f'Fit the {base.point.nozzle:g} mm hot end')
        if any(s['slot'] == 'EXT' for s in pick):
            todo.append('In the print window, choose the external spool')

        # ---- 5. reorder, verify, package
        bench, slot_of, mapping = rack.bench, rack.slot_of, rack.mapping
        os.makedirs(out, exist_ok=True)
        proj = os.path.join(work, 'final.3mf'); make_3mf(bench.projects[base.point.nozzle], proj, base.settings)
        dst, plan = os.path.join(out, name + '.gcode.3mf'), bench.plan(base.point)
        r = build(proj, dst, a.plate, log=lambda s: None, edit=plan and plan.rewrite)
        bad = violations(r['report'], bench.base[base.point.nozzle])
        if bad:
            os.remove(dst)
            raise Failed(f'the finished file breaks limits: {bad}')
        if any(c[:2] in COLLISIONS for c in r['failed']):
            os.remove(dst)
            raise Failed(f"the finished file fails the checks: {r['failed']}")
        for check, where in r['failed'].items():
            warn.append(f'the file fails the check {check} ({where}): look at this place in the preview before you print')
        shutil.copy(proj, os.path.join(out, name + '_project.3mf'))
        with zipfile.ZipFile(dst) as z:
            if f'Metadata/plate_{a.plate}.png' in z.namelist():
                with open(os.path.join(out, 'preview.png'), 'wb') as f:
                    f.write(z.read(f'Metadata/plate_{a.plate}.png'))
        enough_left(dst, a.plate, {i + 1: s for i, s in slot_of.items() if s['slot'] and i + 1 not in mapping}, warn)
        c = read_cfg(proj)
        own_settings = plan and region_report(rack, plan, base.point.nozzle, r, warn)
        support = overhangs.report(scan, a.supports, c, r['report']['roles'], warn, r['gcode'])
        wet, risks = simulated(r['gcode'], work, tip_for(base.point.nozzle), bench.humidity, {i + 1: s for i, s in slot_of.items() if i + 1 not in mapping}, warn)
        regions = detail_report(base, bench.ref_nozzle, scan, warn, c)
        strokes = lost_strokes(base, bench.ref_nozzle, warn, c)
        stock_n = job.own if job.own in bench.base else base.point.nozzle
        row = lambda x: {**brief(x), 'walls': int(x.settings.get('wall_loops', c['wall_loops'])), 'infill': x.settings.get('sparse_infill_density', c['sparse_infill_density']), 'chosen': x is base}
        rep = {
            'print_file': os.path.abspath(dst), 'question': question, 'setup': now.get('setup'), 'other_hotends': others, 'before_printing': todo,
            'project_file': os.path.abspath(os.path.join(out, name + '_project.3mf')),
            'sliders': sliders, 'colour_matching': matching, 'wrong_colours': wrong, 'estimated_seconds': r['seconds'], 'with_heating_seconds': r['seconds_with_heating'], 'estimated': hm(r['seconds']), 'with_heating': hm(r['seconds_with_heating']),
            'copies': len(a.copies) if isinstance(a.copies, list) else a.copies or 1, 'regions': own_settings, 'body': a.body, 'support': support, 'detail_regions': regions, 'risks': risks, 'lost_strokes': strokes,
            'brim_type': c.get('brim_type'), 'brim_width': c.get('brim_width'),
            'stock': hm(bench.base[stock_n]['total_s']), 'stock_means': f'{"the project" if stock_n == job.own else "Bambu"}\'s own settings on the {stock_n:g} mm hot end and the same filaments',
            'saved_percent': round(100 * (1 - r['seconds'] / bench.base[stock_n]['total_s']), 1),
            'hotend': base.point.nozzle, 'quality_score': round(100 * base.q), 'strength_score': round(100 * base.t), 'colour_score': round(100 * base.colour), 'detail_kept': base.kept, 'detail_compared_with': bench.ref_nozzle,
            'printer': c['printer_settings_id'], 'plate_type': c.get('curr_bed_type'), 'layer_height': c['layer_height'], 'walls': c['wall_loops'], 'infill': c['sparse_infill_density'],
            'filament_source': source,
            'filaments': [{'filament': i + 1, 'slot': s['slot'], 'name': filaments.title(s), 'id': s.get('id'), 'preset': c['filament_settings_id'][i], 'colour': s['colour'], 'model_colour': own[i] and own[i][:7], 'wanted': wanted[i] and filaments.called(wanted[i]), **wet.get(i + 1, {'humidity': None, 'humidity_from': None})}
                          for i, s in slot_of.items() if i + 1 not in mapping],
            'filament_changes': r['changes'], 'reordered': r['reordered'], 'reorder_note': r['why_not'],
            'settings_changed': {k: {'from': bench.cfg[base.point.nozzle].get(k), 'to': c.get(k)} for k in base.settings if filaments.first(bench.cfg[base.point.nozzle].get(k)) != filaments.first(c.get(k))},
            'tried': len(results), 'rejected': sum(not x.ok for x in results), 'alternatives': [row(x) for x in spread(tradeoff.front(shown), base)], 'warnings': warn,
        }
        with open(os.path.join(out, 'report.json'), 'w') as f:
            json.dump(rep, f, indent=1)
        with open(os.path.join(out, 'report.md'), 'w') as f:
            f.write(markdown(rep, name))
        rep['seconds_taken'] = round(time.time() - t0)
        return rep
    except filaments.NoFilament as e:
        raise Failed(str(e))
    finally:
        ex.shutdown()
        shutil.rmtree(work, ignore_errors=True)


def region_report(rack, plan, n, r, warn):
    """Where each region is, its settings, what the locks changed in the rest of the print, and how well they match."""
    cfg = rack.bench.cfg[n]
    lines = r['gcode'].decode('utf-8', 'replace').splitlines()
    made, head, has_brim = lock.embedded(lines), lock.header(lines), lock.brim(lines)
    warn += plan.overrides(rack.bench.projects[n])
    bands, _ = plan.bands(lock.num(head['layer_height']), lock.num(head['initial_layer_print_height']), lock.num(cfg['min_layer_height']))
    out, whole = [], {}
    for f, m in zip(plan.fits, made):
        g, k, z, place = f.region, f.lock, m['z'], f.place(m['z'])
        if g.lock:
            for key, is_ in ('plate', cfg.get('curr_bed_type')), ('slicer', lock.version(lines)):
                if k.get(key) != is_:
                    warn.append(f"{f.name} was made with {k.get(key)}, this print with {is_}: the fit can be different")
            if k.get('brim') and not has_brim:
                warn.append(f"the print of {f.name} had a brim, this one has none. If a corner lifts, the fit changes. For a brim use --body functional (ABS, ASA) or --body solid")
            whole.update({**k['whole_print'], **(k['first_layer'] if z[0] == 0 else {})})
        if z[0] > f.z[0] + 1e-3 or z[0] < f.z[0] - 1e-3 and f.z[0] > lock.num(head['initial_layer_print_height']):
            warn.append(f'{f.name} starts at {z[0]:g} mm and not at {f.z[0]:g} mm: no layers fit exactly between it and what is below')
        now, goal = lock.seen(lines, place, r['report']['layer_times_s']), rack.goals.get((g, n))
        around = [head] + [{**head, **o.lock['region']} for o in plan.fits if not o.shape and o.z[0] < z[1] and z[0] < o.z[1]]
        border = [x for x in shapes.JOINED if x in k['region'] and any(x in o and not lock.same(o[x], k['region'][x]) for o in around)] if f.shape else None
        out.append({'name': f.name, 'place': place.name, 'border': border, 'source': 'lock' if g.lock else 'sliders', 'sliders': g.sliders, 'asked_z': f.z, 'z': z,
                    'settings': {x: k['region'].get(x) for x in ('layer_height', 'wall_loops', 'sparse_infill_density', 'outer_wall_speed')},
                    'quality_score': goal and round(100 * goal.q), 'strength_score': goal and round(100 * goal.t),
                    'measured': now, 'differences': lock.differences(k['measured'], now) if k.get('measured') else None})
    return {'regions': out, 'layer_height': lock.num(head['layer_height']), 'bands': [{'from': b[0], 'to': b[1], 'layer_height': b[2], 'region': b[3],
                                                                                 'shape': b[3] is None and any(lo < b[1] and b[0] < hi for lo, hi, _ in plan.heights)} for b in bands],
            'whole_print': {k: {'from': filaments.first(cfg[k]), 'to': v} for k, v in whole.items() if k in cfg and not lock.same(filaments.first(cfg[k]), v)}}


def region_md(k):
    """The regions, for the report."""
    o = ['## Regions with their own settings', '', 'The sliders of the print decide the rest.', '']
    for g in k['regions']:
        s = g['settings']
        o += [f"### {g['place']}: {g['name']}", '', f"{s['layer_height']} mm layers, {s['wall_loops']} walls, {s['sparse_infill_density']} infill. In the G-code:", '',
              lock.text(g['measured']).replace('  ', '- '), '']
        if g['border']:
            o += [f"The slicer closes the walls on each side of the border of this shape, because these settings are different from the rest: {', '.join(g['border'])}. "
                  'Where the border goes through the model, you can see a line there, and the part is weaker across it.', '']
        elif g['border'] is not None:
            o += ['The walls go through the border of this shape without a cut.', '']
        if g['source'] == 'sliders':
            o += [f"If the full model had these settings: quality {g['quality_score']}, strength {g['strength_score']}.", '']
        elif g['differences'] is None:
            o += ['The lock does not say what its print really did (save it with --region), so nothing is compared.', '']
        else:
            o += ['Different from the print that the lock came from:', ''] + [f'- {d}' for d in g['differences']] + [''] if g['differences'] else ['The region does the same as the print that the lock came from.', '']
    o += [f"The layers from {b['from']:g} to {b['to']:g} mm are {b['layer_height']:g} mm over the full width, because a shape there has a lock with this height. A layer has the same height everywhere."
          for b in k['bands'] if b['shape']] + [''] * any(b['shape'] for b in k['bands'])
    odd = [b for b in k['bands'] if b['region'] is None and not b['shape'] and not lock.same(b['layer_height'], k['layer_height'])]
    o += [f"The layers from {b['from']:g} to {b['to']:g} mm are {b['layer_height']:g} mm, so that a layer ends exactly where the region starts." for b in odd] + [''] * bool(odd)
    if k['whole_print']:
        o += ['Bambu Studio has only one value for these, so they apply to the full print: ' + ', '.join(f"{n} {v['to']} (was {v['from']})" for n, v in k['whole_print'].items()) + '.', '']
    return o + ['Print the G-code file. If you slice the project file again, the regions lose their accelerations.', '']


def changes_from(now, loaded, use, cfg):
    """What the user agreed to swap and still has to do."""
    was = {s['slot']: s for s in now['slots']}
    pick = [dict(s, new=True, replaces=filaments.title(was[s['slot']]) if s['slot'] in was else None) for s in loaded['slots']
            if s['slot'] in use and s.get('id') != was.get(s['slot'], {}).get('id')]
    return swaps.changes(pick, loaded['hotend'], loaded['plate'], now, cfg['swap_minutes'])


def question_md(q):
    """The question, for the report."""
    o = ['## Swap something first?', '', q['ask'], '']
    o += [f"- **{c['part']}**: {c['from']} → {c['to']} (about {c['minutes']:g} min). {c['why'][:1].upper() + c['why'][1:]}." for c in q['swaps']] + ['']
    if q['as_loaded']:
        if q['as_loaded_problem']:
            o += [f"With what is loaded, {q['as_loaded_problem']}.", '']
        o += ['| | Time | Quality | Strength | Colours |', '|---|---|---|---|---|'] + [f"| {n} | {x['time']} | {x['quality']} | {x['strength']} | {x['colours']} |" for n, x in (('As loaded', q['as_loaded']), ('With the swaps', q['with_swaps']))] + ['']
    if q['still_to_know']:
        o += ['With the swaps, note:', ''] + [f'- {w}' for w in q['still_to_know']] + ['']
    o += ['If yes:', '', '```bash', q['if_yes'], '```', '', f"If no, {q['if_no']}.", '']
    return '\n'.join(o)


def spread(front, win, n=7):
    """A handful of options from fastest to slowest, always with the chosen one."""
    if len(front) > n:
        front = [front[round(i * (len(front) - 1) / (n - 1))] for i in range(n)]
    return sorted([x for x in front if x is not win] + [win], key=lambda x: x.seconds)


HUMIDITY_FROM = {'option': '{:g}% (given)', 'ams': '{:g}% (AMS)', 'assumed': '{:g}% (assumed)', None: '-'}


def markdown(r, name):
    show = lambda v: ', '.join(dict.fromkeys(map(str, v))) if isinstance(v, list) else str(v)
    s = r['sliders']
    o = [f'# {name}', ''] + ([question_md(r['question']), '## As loaded', ''] if r['question'] else []) + [f"**{r['estimated']}** (about {r['with_heating']} with heating). With {r['stock_means']}: {r['stock']}.", '',
         f"Asked for: speed {s['speed']:g}, quality {s['quality']:g}, strength {s['strength']:g}. "
         + ('Colours: as wanted.' if not r['wrong_colours'] else '**Wrong colours**, see the warnings.') * (r['colour_matching'] == 'match') + 'Colours: any.' * (r['colour_matching'] == 'any'), '',
         f"- Hot end: {r['hotend']:g} mm",
         f"- Plate: {r['plate_type']}", f"- {r['layer_height']} mm layers, {r['walls']} walls, {r['infill']} infill",
         f"- Body preset: {r['body']}. Brim: {r['brim_type']} (width setting {r['brim_width']} mm)",
         f"- Scores: quality {r['quality_score']}, strength {r['strength_score']} out of 100 (estimates, for comparing settings of this model)",
         f"- Filament changes: {r['filament_changes']}" + (' (reordered by gopt)' if r['reordered'] else f" (slicer order kept: {r['reorder_note']})"), '',
         f"## Filaments (from: {r['filament_source']})", '', '| Slot | Filament | Colour | Wanted | Humidity |', '|---|---|---|---|---|']
    o += [f"| {f['slot'] or '-'} | {f['name']} | {f['colour']} | {f['wanted'] or 'any'} | {HUMIDITY_FROM[f['humidity_from']].format(f['humidity'])} |" for f in r['filaments']] + ['']
    support = r['support']
    where = 'plate only' if support['plate_only'] else 'everywhere'
    active = f"{support['type']} ({where})" if support['enabled'] else 'off'
    if r['regions']:
        o += region_md(r['regions'])
    o += ['## Supports', '', f"Scan recommendation: {support['recommendation']}. Setting: {active}. "
          f"Support in the sliced paths: {support['volume_mm3']:g} mm³.", '']
    for region in support['regions'][:8]:
        z = region['support_z_mm']
        evidence = f'support path at Z{z:g} mm' if z is not None else 'nearby support unconfirmed'
        o.append(f"- {overhangs.location(region)}, underside from Z{region['underside_z_mm']:g} mm, "
                 f"{region['area_mm2']:g} mm² projected over the {region['path']}, {evidence}"
                 + (f", held at both ends over {region['bridge_mm']:g} mm" if region['bridge_mm'] else '')
                 + {'closed': ', no straight way out for support', 'narrow': ', narrow way out for support'}.get(region['removal'], ''))
    if r['detail_regions']:
        o += ['', '## Detail differences', '', 'Bed coordinates in top view, compared with the '
              f"{r['detail_compared_with']:g} mm nozzle. These are areas to inspect, not measured defects.", '']
        o += [f"- {overhangs.location(d)} — {d['description']}" for d in r['detail_regions']]
    if (r.get('lost_strokes') or {}).get('lost_count'):
        lost = r['lost_strokes']
        o += ['', '## Lost strokes', '', f"The {r['detail_compared_with']:g} mm nozzle prints {lost['lost_count']} fine strokes "
              f"that this file does not have ({lost['lost_mm2']:.2g} mm² in top view). The largest:", '']
        o += [f"- {overhangs.location(x)}, {x['area_mm2']:.2g} mm²" for x in lost['largest']]
    o.append('')
    if r['before_printing']:
        o += ['## Before printing', ''] + [f'{i}. {x}' for i, x in enumerate(r['before_printing'], 1)] + ['']
    if r['warnings']:
        o += ['## Check these', ''] + [f'- {w}' for w in r['warnings']] + ['']
    if r['risks']:
        o += ['## Possible problems', '', 'Estimates, not measured on test prints. Look at these places in the preview.', '']
        o += [f"- {x['name']} ({x['kind'].replace('_', ' ')}): " + (f"layer {x['layer']}, " if x['layer'] is not None else '')
              + f"{x['value']:g} {x['unit']}, limit {x['limit']:g}. Confidence: {x['confidence']}. Found {x['count']} times." for x in r['risks']] + ['']
    if r['other_hotends']:
        o += ['## Other hot ends', '', 'Not suggested at these sliders, but possible:', '', '| Hot end | Time | Quality | Strength | Swap |', '|---|---|---|---|---|']
        o += [f"| {x['hotend']:g} mm | {x['time']} | {x['quality']} | {x['strength']} | {'; '.join(x['swaps'])} |" for x in r['other_hotends']] + ['']
    o += ['## Other settings', '', 'The best of the settings tried with what is loaded, fastest first. Move the sliders to get one of these.', '',
          '| | Time | Hot end | Layers | Walls | Infill | Quality | Strength |', '|---|---|---|---|---|---|---|---|']
    for x in r['alternatives']:
        o.append(f"| {'**chosen**' if x['chosen'] else ''} | {x['time']} | {x['hotend']:g} | {x['layer_height']:g} | {x['walls']} | {x['infill']} | {x['quality']} | {x['strength']} |")
    o += ['', '## Settings changed', '']
    o += ['| Setting | From | To |', '|---|---|---|'] + [f"| {k} | {show(v['from'])} | {show(v['to'])} |" for k, v in r['settings_changed'].items()] if r['settings_changed'] else ['None.']
    return '\n'.join(o) + '\n'


@dataclass(eq=False)
class Region:
    """A part of the model with its own settings: from a lock, or from sliders."""
    z: tuple
    name: str
    lock: dict = None
    sliders: dict = None
    shape: shapes.Shape = None      # None: all of the model in z

    @property
    def height(self):
        """Its layer height, if it is known before the search."""
        return lock.num(self.lock['region']['layer_height']) if self.lock else None


def region(text, sliders):
    """'PLACE=FILE.json', 'PLACE=quality' or 'PLACE=quality=100,speed=0'. `sliders`: of the print, for the ones not named."""
    place, _, source = text.partition('=')
    place, source = shapes.read(place), source.strip()
    z, shape = (place, None) if isinstance(place, tuple) else (place.z, place)
    if source.lower().endswith('.json'):
        return Region(z, f'the lock {os.path.basename(source)}', lock=lock.load(source), shape=shape)
    try:
        if '=' not in source:
            own = tradeoff.want(source)
        else:
            own = {k.strip().lower(): v for k, _, v in (x.partition('=') for x in source.split(','))}
            if bad := [k for k in own if k not in tradeoff.SLIDERS]:
                raise ValueError(f"{', '.join(bad)} is not a slider; pick from {', '.join(tradeoff.SLIDERS)}")
            own = {**sliders, **{k: config.slider(k, float(v)) for k, v in own.items()}}
    except (ValueError, config.ConfigError) as e:
        raise Failed(f'--region {text}: {e}. Write PLACE=FILE.json, PLACE=quality or PLACE=quality=100,strength=40') from None
    if max(own.values()) == 0:
        raise Failed(f'--region {text}: all three sliders are 0; say what matters')
    return Region(z, 'the region for ' + ', '.join(f'{k} {v:g}' for k, v in own.items()), sliders=own, shape=shape)


def copies_wanted(text):
    """--copies: a number, or the colour of each copy as a list. A code of six digits such as 171717 is a colour."""
    if text is None:
        return None
    t = text.strip()
    if re.fullmatch(r'-?\d{1,5}', t):
        if int(t) < 1:
            raise ValueError(f'--copies {t}: give at least 1')
        return int(t)
    return [filaments.colour(c) for c in t.split(',')]


def arguments(argv, cfg):
    ap = argparse.ArgumentParser(add_help=False, usage='python3 scripts/autoprint.py MODEL [options]; --help explains them')
    ap.add_argument('model', nargs='+'); ap.add_argument('--out')
    for s in tradeoff.SLIDERS:
        ap.add_argument('--' + s, type=float)
    ap.add_argument('--want'); ap.add_argument('--use', action='append', default=[]); ap.add_argument('--decline', action='append', default=[])
    ap.add_argument('--colours', '--colour', '--colors', '--color'); ap.add_argument('--copies')
    ap.add_argument('--material'); ap.add_argument('--filament')
    ap.add_argument('--body', choices=['auto', 'standard', 'functional', 'solid'], default='auto')
    ap.add_argument('--supports', choices=['auto', 'project', 'off', 'plate', 'everywhere'], default='auto')
    ap.add_argument('--filaments', choices=['printer', 'project'], default='printer')
    ap.add_argument('--humidity', action='append', default=[])
    ap.add_argument('--keep', default=''); ap.add_argument('--plate', type=int, default=1)
    ap.add_argument('--tries', type=int, default=45); ap.add_argument('--time-limit', type=float, default=90, help='stop looking for better settings after this many seconds')
    ap.add_argument('--open', action='store_true'); ap.add_argument('--region', action='append', default=[])
    a = ap.parse_args(argv)
    a.argv = list(argv)
    a.keep = [k.strip() for k in a.keep.split(',') if k.strip()]
    a.warnings = []
    try:
        a.use = config.changes(a.use)
        a.humidity = config.humidity(a.humidity)
        if a.colours and a.colours.strip().lower() in config.COLOURS:
            a.colours = a.colours.strip().lower()
        elif a.colours is not None:
            a.colours = [filaments.colour(c) for c in a.colours.split(',')]
        a.copies = copies_wanted(a.copies)
        a.sliders = tradeoff.want(a.want) if a.want else dict(cfg['defaults'])
        for s in tradeoff.SLIDERS:
            if getattr(a, s) is not None:
                a.sliders[s] = config.slider(s, getattr(a, s))
    except (ValueError, config.ConfigError) as e:
        raise Failed(str(e))
    if isinstance(a.copies, list) and a.colours and a.colours != 'match':
        raise Failed('--copies already names a colour for each copy; leave out --colours')
    if max(a.sliders.values()) == 0:
        raise Failed('all three sliders are 0; say what matters')
    a.body = tradeoff.body_preset(a.sliders, a.body)
    a.regions = [region(t, a.sliders) for t in a.region]
    lock.apart(a.regions); lock.heights(a.regions)
    lock.agree([g for g in a.regions if g.lock])
    if (len(a.copies) if isinstance(a.copies, list) else a.copies or 1) > 1 and (inside := [g.name for g in a.regions if g.shape]):
        raise Failed(f"{' and '.join(inside)} {'has' if len(inside) == 1 else 'have'} a shape, and a shape is for one copy only. With --copies, "
                     'give the region as a range of heights (LOW:HIGH), which applies to all copies, or print the copy with the shape alone')
    return a


def main():
    if {'-h', '--help'} & set(sys.argv[1:]):
        print(__doc__); return
    warn = []
    try:
        cfg = config.load()
        a = arguments(sys.argv[1:], cfg); warn = a.warnings
        rep = run(a, cfg)
    except (Failed, config.ConfigError) as e:
        print(json.dumps({'error': str(e), 'warnings': warn})); sys.exit(1)
    if rep['print_file']:
        say(f"{rep['estimated']} on the {rep['hotend']:g} mm hot end, quality {rep['quality_score']}, strength {rep['strength_score']}")
    for x in rep['wrong_colours'] if rep['print_file'] else []:
        say(f"WRONG COLOUR in the file: {x['wanted']} is printed in {x['printed_in']}" + ('' if x['owned'] else '; there is no such spool in the inventory'))
    if rep['question']:
        say('QUESTION FOR THE USER: ' + rep['question']['ask'] + (' (not opened in Bambu Studio until this is answered)' if a.open else ''))
    elif a.open and rep['wrong_colours'] and not a.decline:
        say('not opened in Bambu Studio because of the wrong colour; add --decline filament or --colours any if that is fine')
    elif a.open:
        subprocess.run(['open', '-a', 'BambuStudio', rep['print_file']])
    print(json.dumps(rep))


if __name__ == '__main__':
    main()
