"""The algorithms that can make a print faster. Each one has a name, so compare.py can turn it on or off.

An algorithm changes the slicer settings or the G-code (none changes the model yet). It stays in Bambu's profile: gbench
compares each result with the limits of the unchanged print. To add one, add it to ALGORITHMS. Increase its `version` when
its result changes, because the record of compare.py names the version.
"""
import re
from collections import namedtuple

# idea: number in docs/SIMULATOR_SPEC.md 11.4. shortens: the activity of section 11.1. changes: 'settings' or 'gcode'.
# work: for settings, project settings -> (new settings, None) or (None, why it cannot help); for G-code, what it does to the options of gopt.
Algorithm = namedtuple('Algorithm', 'name idea version shortens changes what work')

HIDDEN = ('sparse_infill', 'internal_solid_infill')     # beads that nobody sees


def numbers(v):
    """The numbers of a setting. A percentage or an empty value is not a number."""
    vals = v if isinstance(v, list) else re.split('[,;]', str(v))
    return [float(x) for x in vals if re.fullmatch(r'\s*\d+(\.\d+)?\s*', str(x))]


def first(cfg, key, default=0.0):
    return (numbers(cfg.get(key, '')) or [default])[0]


def wide_infill(cfg):
    """As wide as the widest bead that the project's own profile already prints."""
    widths = {k: first(cfg, k) for k in cfg if k.endswith('line_width') and not k.startswith('support')}
    widest = max(widths.values(), default=0)
    new = {f'{k}_line_width': f'{widest:g}' for k in HIDDEN if 0 < widths.get(f'{k}_line_width', 0) < widest}
    return (new, None) if new else (None, 'the hidden beads already have the largest width of the profile')


def fast_infill(cfg):
    """As fast as the machine permits. The slicer then keeps each bead at the flow limit of its filament."""
    top = min(first(cfg, 'machine_max_speed_x'), first(cfg, 'machine_max_speed_y'))      # the second number is for silent mode
    flow = max(numbers(cfg.get('filament_max_volumetric_speed', '')), default=0)
    h = first(cfg, 'layer_height')
    new = {}
    for k in HIDDEN:
        was, width = first(cfg, f'{k}_speed'), first(cfg, f'{k}_line_width')
        area = h * (width - h * (1 - 3.14159 / 4))          # Bambu Studio's bead: a rectangle with round ends
        if 0 < was < top and (area <= 0 or was * area < flow):
            new[f'{k}_speed'] = f'{top:g}'
    return (new, None) if new else (None, 'the filament or the machine already limits the speed of the hidden beads')


ALGORITHMS = {a.name: a for a in (
    Algorithm('colour-order', 'A1', 1, 'changes', 'gcode', 'prints more of one filament before each filament change',
              lambda options: options - {'--keep-order'}),
    Algorithm('no-lift', 'A9', 1, 'travel', 'gcode', 'does not lift the nozzle where it crosses no plastic',
              lambda options: options | {'--smart-hop'}),
    Algorithm('wide-infill', 'A4', 1, 'beads', 'settings', 'makes the hidden beads as wide as the widest bead of the profile', wide_infill),
    Algorithm('fast-infill', 'A5', 1, 'beads', 'settings', 'prints the hidden beads at the flow limit of the filament', fast_infill),
)}


def gopt_options(names):
    """All G-code algorithms go into one run of gopt. Returns its options, or None if it has nothing to do."""
    work = [ALGORITHMS[n].work for n in sorted(names) if ALGORITHMS[n].changes == 'gcode']
    options = {'--keep-order'}
    for f in work:
        options = f(options)
    return ' '.join(sorted(options)) if work else None


def select(only='', skip=''):
    """Names from two comma lists, in the order of ALGORITHMS."""
    lists = [[n.strip() for n in s.split(',') if n.strip()] for s in (only, skip)]
    bad = [n for l in lists for n in l if n not in ALGORITHMS]
    if bad:
        raise ValueError(f"no algorithm '{bad[0]}'; there are: {', '.join(ALGORITHMS)}")
    return [n for n in ALGORITHMS if (n in lists[0] or not lists[0]) and n not in lists[1]]
