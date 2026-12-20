"""Filaments: which Bambu preset a spool means on a given hot end, whether it can be used there at all, and
which spool should stand in for each colour of the model. A spool is a dict as printer.slots() returns it;
spool() makes one from an inventory entry of config.toml.

Matching keeps different colours apart rather than only looking for the closest one: grey text on a white
base goes to black if no grey is loaded, not to white, where it would vanish. Filaments of different kinds
(PLA and ABS) are never mixed in one print.
"""
import functools, glob, itertools, json, os, re, zipfile

import printers
import purge
import represet
from config import HARDNESS, ROOT

PROFILES = os.path.join(ROOT, 'profiles')
LIKE = {'PLA': 0, 'PETG': 4, 'PCTG': 4, 'ABS': 10, 'ASA': 10}     # preference when the model does not care
CLEAR = '#E6E6E6'          # what clear filament roughly looks like in a thick part
SEE_THROUGH = CLEAR + '00'          # the wish for clear filament, as against a light grey
# What a colour word stands for: mid-tones, so that the usual filament of that name is near enough
NAMED = {'white': '#FFFFFF', 'black': '#000000', 'grey': '#8E9089', 'silver': '#A2A5A8', 'red': '#C8202C', 'burgundy': '#7A2433',
         'orange': '#FF6A13', 'yellow': '#F4DE2A', 'gold': '#DDB04A', 'green': '#3F9A43', 'olive': '#7A8B45', 'blue': '#1468C4',
         'navy': '#1B2A5C', 'purple': '#6A3FA0', 'pink': '#F27AA8', 'brown': '#8B5A2B', 'bronze': '#84684A', 'beige': '#F0E0CC',
         'clear': SEE_THROUGH}
ALSO = {'gray': 'grey', 'transparent': 'clear', 'natural': 'clear', 'cream': 'beige', 'dark blue': 'navy', 'violet': 'purple', 'maroon': 'burgundy'}
SPECIAL = re.compile(r'\b(Silk|Marble|Sparkle|Galaxy|Metal|Wood|Glow|Aero|Dynamic|Starlight)\b|[-+ ](CF|GF)\b', re.I)      # does not look like plain plastic
BED = {'Cool Plate': 'cool_plate_temp', 'Engineering Plate': 'eng_plate_temp', 'High Temp Plate': 'hot_plate_temp',
       'Textured PEI Plate': 'textured_plate_temp', 'Supertack Plate': 'supertack_plate_temp'}
CLEARLY_APART = 30          # CIEDE2000 distance at which two colours are easy to tell apart
WRONG_COLOUR = 25          # mismatch() above which a filament is simply another colour: never suggested, and reported if it is all there is
WRONG_COST = 100          # what one part in the wrong colour costs, on top of the mismatch itself
NOTICED = 14          # ... above which the difference is worth a word
WRONG_KIND, FIRMLY_WRONG_KIND = 25, 60      # cost of printing in another kind than the project's, or than --material asked for


class NoFilament(Exception):
    pass


def machine(nozzle):
    return printers.now().machine(nozzle)


def family(name):
    """'PolySonic PLA @BBL X1C 0.2 nozzle' -> 'PolySonic PLA'"""
    return re.sub(r'(_\d+)?\(.*\)$', '', name).split(' @')[0].strip()


def kind(t):
    """Filaments of one kind may share a print: PLA, PLA-CF and PLA Silk are 'PLA'. Support filaments are their own kind."""
    t = (t or '').upper()
    return t if t.endswith('-S') or t in ('PVA', 'BVOH', 'HIPS') else re.split(r'[-+ ]', t)[0]


@functools.lru_cache(None)
def index():
    """{printer preset: {filament family: preset name}} and {printer preset: {filament id: [preset names]}}"""
    fam, ids = {}, {}
    ours = {p.machine(n) for p in printers.known().values() for n in p.sizes}
    for f in sorted(glob.glob(os.path.join(represet.ROOT, 'filament', '*.json'))) + sorted(glob.glob(os.path.join(PROFILES, '*.json'))):
        d = json.load(open(f))
        if d.get('instantiation') != 'true':
            continue
        own = f.startswith(PROFILES)
        for m in d.get('compatible_printers') or []:
            if m not in ours:
                continue
            fam.setdefault(m, {})[family(d['name'])] = d['name']
            if not own:
                ids.setdefault(m, {}).setdefault(represet.filament_id(d['name']), []).append(d['name'])
    return fam, ids


@functools.lru_cache(None)
def preset(name):
    """(settings, Bambu system preset it is based on) of a profiles/ or system preset."""
    own = os.path.join(PROFILES, name + '.json')
    if os.path.exists(own):
        d = json.load(open(own)); base = d['inherits']
        vals = {k: v for k, v in d.items() if k not in represet.META}
    else:
        base, vals = name, {}
    if not os.path.exists(represet.path('filament', base)):
        raise NoFilament(f'no filament preset called "{name}" in profiles/ or in Bambu Studio')
    v = represet.load('filament', base)
    v.update(vals); v['filament_settings_id'] = [name]
    return v, base


def type_of(name):
    """Filament type of a preset family, on whichever hot end has it: 'Bambu PLA Silk' -> 'PLA'. None if unknown."""
    hit = next((f[family(name)] for f in index()[0].values() if family(name) in f), None)
    if not hit:
        return None
    v = preset(hit)[0]
    t = first(v['filament_type'])
    return t + '-S' if first(v.get('filament_is_support', '0')) == '1' and not t.endswith('-S') else t


def spool(item, slot):
    """An inventory entry of config.toml as if the printer reported it in this slot."""
    t = type_of(item['name']) or next((x for x in ('PETG', 'PLA', 'ABS', 'ASA', 'TPU', 'PC', 'PVA', 'PA') if re.search(rf'\b{x}\b', item['name'], re.I)), None)
    return {'slot': slot, 'id': item['id'], 'type': t, 'name': item['name'], 'color': item['color'], 'preset': item['name'], 'filament_id': '',
            'colour': item['hex'][0], 'colours': item['hex'], 'clear': item['clear'], 'remain': -1, 'weight': item['grams'], 'note': item.get('note')}


def title(s):
    """'Bambu PLA Basic, Jade White' for people to read."""
    return f"{s['name']}, {s['color']}" if s.get('color') else f"{s['name']} {'clear' if s['clear'] else s['colour']}"


def find(slot, nozzle):
    """(preset name, note or None) for a spool on this hot end; raises NoFilament if Bambu has none for it."""
    fam, ids = (x.get(machine(nozzle), {}) for x in index())
    if slot.get('preset') and family(slot['preset']) in fam:
        return fam[family(slot['preset'])], None
    hits = ids.get(slot['filament_id']) or []
    if hits:
        return min(hits, key=lambda n: (printers.now().short not in n, len(n))), None
    if family(slot['name']) in fam:
        return fam[family(slot['name'])], None
    # Bambu knows this very filament, just not on this hot end
    known = type_of(slot.get('preset') or slot['name']) or any(slot['filament_id'] in x for x in index()[1].values())
    t = slot['type'] or ''
    g = fam.get(f'Generic {t}')
    if g and not known:
        return g, f"{slot['slot']} ({slot['name']}) has no preset of its own for the {nozzle:g} mm hot end; using \"{g}\""
    raise NoFilament(f"{slot['name']} cannot be printed with the {nozzle:g} mm hot end: Bambu has no settings for that")


def makeshift(slot, nozzle):
    """(preset name, flow limit in mm³/s, note) for a spool Bambu has no settings for on this hot end: those of the
    nearest hot end that has some, slowed down as much as Bambu slows its own PLA between the two."""
    for n in sorted((x for x in (0.2, 0.4, 0.6, 0.8) if x != nozzle), key=lambda x: abs(x - nozzle)):
        try:
            name = find(slot, n)[0]
        except NoFilament:
            continue
        cap = lambda p: float(first(preset(p)[0]['filament_max_volumetric_speed']))
        pla = {'name': 'Bambu PLA Basic', 'filament_id': 'GFA00', 'type': 'PLA', 'slot': ''}
        flow = round(cap(name) * min(1, cap(find(pla, nozzle)[0]) / cap(find(pla, n)[0])), 2)
        return name, flow, (f"Bambu has no settings for {slot['name']} on the {nozzle:g} mm hot end. This uses the {n:g} mm ones, slowed to {flow:g} mm³/s. "
                            'Expect a very slow print that may clog')
    raise NoFilament(f"Bambu has no settings for {slot['name']} on any hot end")


def first(v):
    return v[0] if isinstance(v, list) else v


def hard_enough(p, hotend, nozzle):
    """Abrasive filaments (carbon fibre, glow) need a hard nozzle."""
    mat = hotend.get('material') or first(represet.load('machine', machine(nozzle)).get('nozzle_type', 'hardened_steel'))
    return HARDNESS.get(mat, 55) >= float(first(p.get('required_nozzle_HRC', 3)) or 3)


def plate_ok(p, plate):
    """Bambu gives a bed temperature of 0 for plates a filament must not be used on."""
    return not plate or plate not in BED or float(first(p.get(BED[plate], 1)) or 0) > 0


def in_ams(slot):
    """Soft TPU jams the AMS (Bambu Studio refuses it there too), except the kind made for it."""
    return kind(slot['type']) != 'TPU' or 'AMS' in f"{slot['type']} {slot['name']}"


def is_support(slot):
    return kind(slot['type']).endswith('-S') or kind(slot['type']) in ('PVA', 'BVOH', 'HIPS')


def usable(slot, hotend, plates=(None,), cautious=True):
    """Preset this spool would use on this hot end and one of these plates. Raises NoFilament with the reason if it cannot."""
    if not slot.get('type'):
        raise NoFilament(f"{slot['slot']}: it is not known what is in it")
    if is_support(slot):
        raise NoFilament(f"{slot['name']} is support material")
    if slot['slot'] not in (None, '', 'EXT') and not in_ams(slot):
        raise NoFilament(f"{slot['name']} must not go through the AMS; it belongs on the external spool holder")
    n = hotend['diameter']
    name = find(slot, n)[0] if cautious else makeshift(slot, n)[0]
    p = preset(name)[0]
    if not hard_enough(p, hotend, n):
        raise NoFilament(f"{slot['name']} would wear out the {n:g} mm hot end")
    if not any(plate_ok(p, x) for x in plates):
        raise NoFilament(f"{slot['name']} must not be printed on the {' or '.join(plates)}")
    return name


# ---------------------------------------------------------------- colours

def look(slot):
    return CLEAR if slot['clear'] else slot['colour']


@functools.lru_cache(None)
def delta(a, b):
    return purge.ciede2000(purge.rgb(a), purge.rgb(b))


@functools.lru_cache(None)
def chroma(c):
    _, a, b = purge.lab(purge.rgb(c)); return (a * a + b * b) ** .5


def mismatch(want, slot):
    """How wrong a filament looks in place of a wanted colour. A gradient is as wrong as its worst part."""
    def one(c):     # a grey or black turned red (or the reverse) looks worse than a darker grey
        return delta(want, c) + 1.0 * abs(chroma(want) - chroma(c)) * (1 if min(chroma(want), chroma(c)) < 8 else 0.3)
    cs = slot.get('colours') or [slot['colour']]
    if want == SEE_THROUGH:
        return 0.0 if slot['clear'] else 40 + max(map(one, cs))
    return max(map(one, [CLEAR] if slot['clear'] else cs)) + (8 if slot['clear'] else 0) + (8 if SPECIAL.search(slot['name']) else 0)


def suits(want, slot):
    """Whether a filament passes for the wanted colour. None: any colour will do. Clear never passes for a colour."""
    return want is None or (slot['clear'] == (want == SEE_THROUGH) and mismatch(want, slot) <= WRONG_COLOUR)


def colour(text):
    """A colour as people write it ('white', 'Light' is not one, '#F7F7F5') as a hex colour; 'any' is None."""
    t = ' '.join(text.lower().split())
    if t == 'any':
        return None
    if re.fullmatch('#?[0-9a-f]{6}', t):
        return '#' + t[-6:].upper()
    t = ALSO.get(t, t)
    if t not in NAMED:
        raise ValueError(f"{text.strip()!r} is not a colour known here. Use {', '.join(NAMED)}, any, or a code such as #F7F7F5")
    return NAMED[t]


@functools.lru_cache(None)
def called(c):
    """A hex colour with the nearest word for it, for people: 'white (#F7F7F5)'."""
    if c == SEE_THROUGH:
        return 'clear'
    word = min((w for w in NAMED if w != 'clear'), key=lambda w: delta(c, NAMED[w]))
    return word if NAMED[word] == c else f'{word} ({c})' if delta(c, NAMED[word]) < 20 else c


def colour_cost(wanted, pick, share, drawn=None):
    """How far a print in these spools (one per wanted colour) is from the model's colours. 0 is perfect; 100 is hopeless.
    `wanted` may hold None: any colour will do. `drawn`: the colours the model has, wanted or not: parts drawn in
    different colours should still come out different."""
    cost, drawn = 0.0, drawn or wanted
    for w, s, part in zip(wanted, pick, share):
        if w:
            cost += mismatch(w, s) * (0.5 + part)
    for i, j in itertools.combinations(range(len(wanted)), 2):
        if drawn[i] and drawn[j]:
            # contrast lost between two colours; against the main colour it costs most, as details disappear;
            # two small details looking alike is a lesser loss
            # (beyond CLEARLY_APART more contrast does not make anything easier to see)
            lost = max(0.0, min(CLEARLY_APART, delta(drawn[i], drawn[j])) - delta(look(pick[i]), look(pick[j])))
            cost += lost * (0.2 + 1.8 * max(share[i], share[j]))
    return cost


def assign(wanted, spools, share=None, extra=None, drawn=None):
    """[index into spools for every wanted colour], cost. `extra(indices)` adds to the cost, None rules a choice out."""
    n = len(wanted)
    share = share or [1 / n] * n
    def cost(pick):
        x = extra(pick) if extra else 0
        return float('inf') if x is None else x + colour_cost(wanted, [spools[i] for i in pick], share, drawn)
    if len(spools) ** n <= 5000:
        picks = itertools.product(range(len(spools)), repeat=n)
        best = min(((cost(p), p) for p in picks), default=(float('inf'), ()))
        return list(best[1]), best[0]
    # too many to try them all: improve one or two colours at a time, from the closest match and from each single spool
    near = tuple(min(range(len(spools)), key=lambda i: mismatch(w, spools[i]) if w else 0) for w in wanted)
    best = None
    for p in [near] + [(i,) * n for i in range(len(spools))]:
        c = cost(p)
        while True:
            tries = [p[:i] + (k,) + p[i + 1:] for i in range(n) for k in range(len(spools)) if k != p[i]]
            c2, p2 = min((cost(q), q) for q in tries)
            if c2 >= c - 1e-9:
                break
            c, p = c2, p2
        if best is None or c < best[0] - 1e-9:
            best = (c, p)
    return list(best[1]), best[0]


def kind_cost(k, asked, firm=False):
    """Cost of printing in kind k. `asked`: the kinds the model was made for; firm: the user insisted."""
    like = LIKE.get(k, 20)
    return 0 if k in asked else (FIRMLY_WRONG_KIND if firm else WRONG_KIND) + like / 10 if asked else like


def choose(wanted, spools, types=None, share=None, flow=None, firm=False, drawn=None, merit=None):
    """Pick one kind of filament and a spool per colour. `types`: the filament types the model was made for.
    `flow(spool)` settles ties; `merit(spool)` is how much better it prints, on the scale of colour_cost.
    Returns {'pick': [spool], 'kind', 'colour_cost', 'kind_cost', 'notes'}."""
    n = len(wanted)
    share = share or [1 / n] * n
    ok = [s for s in spools if s.get('type') and not is_support(s) and (s['slot'].startswith('EXT') or in_ams(s))]
    if n > 1:
        ok = [s for s in ok if not s['slot'].startswith('EXT')]     # the external spool cannot take part in colour changes
    if not ok:
        raise NoFilament('none of the loaded filaments can be used' + (' for several colours' if n > 1 and spools else ''))
    asked = {kind(t) for t in types or [] if t}
    best = None
    for k in sorted({kind(s['type']) for s in ok}):
        group = sorted((s for s in ok if kind(s['type']) == k), key=lambda s: (s['slot'].startswith('EXT'), -(flow(s) if flow else 0)))
        good = [merit(s) if merit else 0.0 for s in group]
        extra = lambda p: sum(0 if suits(c, group[i]) else WRONG_COST for i, c in zip(p, wanted)) - sum(good[i] * (part + 0.01) for i, part in zip(p, share))
        pick, cost = assign(wanted, group, share, extra, drawn)
        kc = kind_cost(k, asked, firm)
        if best is None or cost + kc < best[0]:
            best = (cost + kc, [group[i] for i in pick], k, cost - extra(pick), kc)
    _, pick, k, cc, kc = best
    return {'pick': pick, 'kind': k, 'colour_cost': cc, 'kind_cost': kc, 'notes': remarks(wanted, pick, asked, drawn)}


def remarks(wanted, pick, asked=(), drawn=None, firm=False, why=()):
    """What a person should know about printing the wanted colours with these spools. One line per spool and problem.
    `firm`: the user asked for this kind of plastic; `why`: the reasons why a loaded spool of that kind cannot be used."""
    notes, k = [], kind(pick[0]['type'])
    if asked and k not in asked and firm:
        want = '/'.join(sorted(asked))
        notes.append(f"WRONG MATERIAL: {want} was asked for, but this file is for {k}. " + ('; '.join(why) or f'No loaded {want} can be used') + '. Do not print it with another plastic')
    elif asked and k not in asked:
        notes.append(f"the model was made for {'/'.join(sorted(asked))} but will be printed in {k}; it may behave differently")
    listed = lambda w: w[0] if len(w) == 1 else f"{', '.join(w[:-1])} and {w[-1]}"
    drawn = drawn or wanted
    for s in {id(s): s for s in pick}.values():      # each spool that is used
        here = [i for i, x in enumerate(pick) if x is s]
        wrong = list(dict.fromkeys(called(wanted[i]) for i in here if not suits(wanted[i], s)))
        if wrong:
            one = len(wrong) == 1
            notes.append(f"WRONG COLOUR: {listed(wrong)} {'is' if one else 'are'} wanted, but {'comes' if one else 'come'} out of {s['slot']}, {title(s)}")
        notes += [f"{called(wanted[i])} is printed with {s['slot']}, {title(s)}: close, not the same"
                  for i in here if wanted[i] and suits(wanted[i], s) and mismatch(wanted[i], s) > NOTICED]
        colours = [drawn[i] for i in here if drawn[i]]
        merged = [c for c in dict.fromkeys(colours) if any(delta(c, o) > 5 for o in colours)]
        if merged:
            notes.append(f"{listed([called(c) for c in merged])} will {'both' if len(merged) == 2 else 'all'} come out of {s['slot']}: details between them will not show")
    return notes


# ---------------------------------------------------------------- writing it into a project

def per_filament(old, values):
    """Lay out one preset value per filament the way a project stores it (a filament can have several variants)."""
    step = max(1, len(old) // len(values))
    out = []
    for v in values:
        v = v if isinstance(v, list) else [v]
        out += (v if len(v) == step else [v[0]] * step)
    return out


def overrides(cfg, names, colours):
    """Project settings that put preset names[i] and colours[i] on filament i."""
    n = len(cfg['filament_settings_id'])
    vals = [preset(x) for x in names]
    over = {}
    for k in set().union(*(v for v, _ in vals)):
        if k in cfg and k != 'filament_settings_id' and isinstance(cfg[k], list) and all(k in v for v, _ in vals):
            nv = per_filament(cfg[k], [v[k] for v, _ in vals])
            if nv != cfg[k]:
                over[k] = nv
    over['filament_settings_id'] = list(names)
    over['filament_ids'] = [represet.filament_id(b) for _, b in vals]
    if colours:
        over['filament_colour'] = list(colours)
        if 'filament_multi_colour' in cfg:
            over['filament_multi_colour'] = list(colours)
    assert len(names) == n
    return over


def repaint(code, remap):
    """Change filament numbers inside a painted triangle (Bambu's `paint_color` string: nibbles, last one first)."""
    src, out, pos = [int(c, 16) for c in reversed(code)], [], 0

    def node():
        nonlocal pos
        n = src[pos]; pos += 1
        if n & 3:                                    # split into (n & 3) + 1 smaller triangles
            out.append(n)
            for _ in range((n & 3) + 1):
                node()
            return
        state = n >> 2
        if state == 3:
            state = 3 + src[pos]; pos += 1
        state = remap.get(state, state)
        out.extend([state << 2] if state < 3 else [12, state - 3])
    node()
    return ''.join(f'{x:X}' for x in reversed(out))


FILAMENT_KEYS = ('wall_filament', 'sparse_infill_filament', 'solid_infill_filament', 'support_filament', 'support_interface_filament', 'wipe_tower_filament')


def merge(src, dst, remap):
    """Copy a project, moving everything printed with filament a to filament b for every {a: b}."""
    r = lambda m: m.group(1) + str(remap.get(int(m.group(2)), int(m.group(2)))).encode() + m.group(3)
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zo:
        for it in zi.infolist():
            d = zi.read(it.filename)
            if it.filename == 'Metadata/model_settings.config':
                d = re.sub(rb'(key="extruder" value=")(\d+)(")', r, d)
            elif it.filename == 'Metadata/layer_config_ranges.xml':
                d = re.sub(rb'(opt_key="extruder">)(\d+)(<)', r, d)
            elif it.filename == 'Metadata/custom_gcode_per_layer.xml':
                d = re.sub(rb'(extruder=")(\d+)(")', r, d)
            elif it.filename == 'Metadata/project_settings.config':
                cfg = json.loads(d)
                for k in FILAMENT_KEYS:
                    if str(cfg.get(k, '')).isdigit():
                        cfg[k] = str(remap.get(int(cfg[k]), int(cfg[k])))
                d = json.dumps(cfg, indent=1).encode()
            elif it.filename.endswith('.model') and b'paint_color="' in d:
                d = re.sub(rb'(paint_color=")([0-9A-Fa-f]+)(")', lambda m: m.group(1) + repaint(m.group(2).decode(), remap).encode() + m.group(3), d)
            zo.writestr(it, d)
