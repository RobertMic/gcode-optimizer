"""Small prints made from nothing, and prints with one fault on purpose. A fault must get `fail` from its check.

base() is a good print with two objects and two filaments. FAULTS has the prints with a fault (docs/SIMULATOR_SPEC.md, 13.1).
The functions that take lines also work on a file from Bambu Studio. They are the same for both: test_samples.py uses them.
"""
import math, re

CONFIG = {
    'bed_exclude_area': '0x0,18x0,18x28,0x28', 'printable_area': '0x0,256x0,256x256,0x256', 'printable_height': '250',
    'extruder_clearance_dist_to_rod': '33', 'extruder_clearance_height_to_lid': '90', 'extruder_clearance_height_to_rod': '34',
    'extruder_clearance_max_radius': '68', 'nozzle_height': '4.2', 'nozzle_diameter': '0.4', 'min_layer_height': '0.08',
    'max_layer_height': '0.28', 'filament_diameter': '1.75,1.75', 'filament_max_volumetric_speed': '21,21',
    'filament_colour': '#F7F7F5;#171717', 'filament_type': 'PLA;PLA', 'nozzle_temperature': '220,220',
    'filament_settings_id': '"Bambu PLA Basic @BBL X1C";"Bambu PLA Basic @BBL X1C"',
    'nozzle_temperature_range_low': '190,190', 'nozzle_temperature_range_high': '240,240', 'slow_down_layer_time': '4,4',
    'machine_max_acceleration_x': '20000', 'machine_max_acceleration_y': '20000', 'machine_max_acceleration_z': '500',
    'machine_max_acceleration_e': '5000', 'machine_max_acceleration_extruding': '20000', 'machine_max_acceleration_retracting': '5000',
    'machine_max_acceleration_travel': '9000', 'machine_max_speed_x': '500', 'machine_max_speed_y': '500', 'machine_max_speed_z': '20',
    'machine_max_speed_e': '30', 'machine_max_jerk_x': '9', 'machine_max_jerk_y': '9', 'machine_max_jerk_z': '3', 'machine_max_jerk_e': '2.5',
}
WIDTH, HEIGHT = 0.42, 0.2
BEAD = ((WIDTH - HEIGHT) * HEIGHT + math.pi * (HEIGHT / 2) ** 2) / (math.pi * (1.75 / 2) ** 2)     # mm of filament for each mm


class Print:
    """Writes G-code in the form that Bambu Studio uses."""
    def __init__(self, config=None):
        self.lines = ['; HEADER_BLOCK_START', '; HEADER_BLOCK_END', '; CONFIG_BLOCK_START'] + [
            f'; {k} = {v}' for k, v in {**CONFIG, **(config or {})}.items()] + ['; CONFIG_BLOCK_END', '; EXECUTABLE_BLOCK_START',
            'M83', 'G90', 'M140 S55', 'M104 S220', 'M109 S220', 'M106 S255', 'T0', 'G1 Z0.8 F1200', 'G1 X60 Y30 F6000',
            'G1 X90 E12 F600', 'G1 E-.8 F1800', 'G1 Z3 F1200', 'G1 X90 Y50 F6000', '; MACHINE_START_GCODE_END']
        self.tool, self.top, self.back = 0, 0.0, 0.8      # filament in use, highest plastic, filament pulled back (mm)

    def add(self, *lines):
        self.lines += lines

    def layer(self, z, height=HEIGHT):
        self.add('; CHANGE_LAYER', f'; Z_HEIGHT: {z:g}', f'; LAYER_HEIGHT: {height:g}')

    def use(self, tool):
        if tool != self.tool:
            self.add('; filament end gcode', 'G17', f'G3 Z{self.top + 0.4:.3f} I1.217 J0 P1 F30000', f'G1 Z{self.top + 3:.3f} F1200', f'T{tool}',
                     '; FLUSH_START', 'G1 E20 F300', '; FLUSH_END', 'G1 E-2 F1800', '; filament start gcode')
            self.tool, self.back = tool, 2

    def square(self, obj, x, y, size, z, lift=0.4, role='Solid infill'):
        """One layer of a square part: a wall, then lines inside it. The nozzle goes up before it goes there."""
        self.top = max(self.top, z)
        self.add(f'; OBJECT_ID: {obj}', f'G1 Z{self.top + lift:.3f} F1200', f'G1 X{x:.3f} Y{y:.3f} F30000', f'G1 Z{z:.3f} F1200', f'G1 E{self.back:g} F1800',
                 '; FEATURE: Outer wall', f'; LINE_WIDTH: {WIDTH}', 'G1 F6000')
        for a, b in ((x + size, y), (x + size, y + size), (x, y + size), (x, y)):
            self.add(f'G1 X{a:.3f} Y{b:.3f} E{size * BEAD:.5f}')
        self.add(f'; FEATURE: {role}')
        n = int((size - WIDTH) / WIDTH)
        inside = size - 2 * WIDTH
        self.add(f'G1 X{x + WIDTH:.3f} Y{y + WIDTH:.3f} F30000', 'G1 F6000')
        along_x = round(z / HEIGHT) % 2
        for i in range(n):
            across, end = WIDTH * (i + 1), WIDTH + inside * (i % 2 == 0)
            a, b = (end, across) if along_x else (across, end)
            self.add(f'G1 X{x + a:.3f} Y{y + b:.3f} E{inside * BEAD:.5f}')
            if i < n - 1:
                a, b = (end, across + WIDTH) if along_x else (across + WIDTH, end)
                self.add(f'G1 X{x + a:.3f} Y{y + b:.3f} E{WIDTH * BEAD:.5f}')
        self.add('G1 E-.8 F1800')
        self.back = 0.8

    def text(self):
        return '\n'.join(self.lines + ['; MACHINE_END_GCODE_START', f'G1 Z{min(self.top + 10, 250):.3f} F1200', 'M104 S0', 'M106 S0',
                                       '; EXECUTABLE_BLOCK_END', ''])


def base(config=None, layers=12):
    """Two squares of 12 mm. The top two layers have the second filament."""
    p = Print(config)
    for i in range(1, layers + 1):
        z = i * HEIGHT
        p.layer(z)
        p.use(int(i > layers - 2))
        p.square(1, 100, 100, 12, z)
        p.square(2, 130, 100, 12, z)
    return p.text()


def neighbours(gap, layers=20):
    """Two squares, `gap` mm between the centres of their nearest beads. Each has its own filament, in each layer."""
    p = Print()
    for i in range(1, layers + 1):
        p.layer(i * HEIGHT)
        for obj in (0, 1) if i % 2 else (1, 0):
            p.use(obj)
            p.square(obj + 1, 100 + obj * (8 + gap), 100, 8, i * HEIGHT)
    return p.text()


def towers(height, dx, dy, one_by_one):
    """Two thin towers. One by one, the second one starts when the first one is complete."""
    p = Print()
    n = round(height / HEIGHT)
    order = [(o, i) for o in (0, 1) for i in range(1, (n if o == 0 else 5) + 1)]
    if not one_by_one:
        order.sort(key=lambda t: (t[1], t[0]))
    for k, (o, i) in enumerate(order):
        p.layer(i * HEIGHT)
        p.square(o + 1, 60 + dx * o, 60 + dy * o, 4, i * HEIGHT)
    return p.text()


# ---------------------------------------------------------------- faults in a list of lines

def block(height=HEIGHT, infill=4, speed=6000, size=20, tall=4.8, skin=0.8):
    """A box with one wall and `infill` mm between the infill lines. Bottom and top are solid for `skin` mm."""
    p = Print()
    bead = ((WIDTH - height) * height + math.pi * (height / 2) ** 2) / (math.pi * (1.75 / 2) ** 2)
    for n in range(1, round(tall / height) + 1):
        z = n * height
        solid = z <= skin + 1e-6 or z > tall - skin + 1e-6
        p.layer(z, height)
        p.add('; OBJECT_ID: 1', f'G1 Z{z + 0.4:.3f} F1200', 'G1 X100 Y100 F30000', f'G1 Z{z:.3f} F1200', '; FEATURE: Outer wall', f'; LINE_WIDTH: {WIDTH}', f'G1 F{speed}')
        for x, y in ((size, 0), (size, size), (0, size), (0, 0)):
            p.add(f'G1 X{100 + x:.3f} Y{100 + y:.3f} E{size * bead:.5f}')
        step, inside = WIDTH if solid else infill, size - 2 * WIDTH
        p.add('; FEATURE: ' + ('Top surface' if n == round(tall / height) else 'Internal solid infill' if solid else 'Sparse infill'))
        at, turn = WIDTH, 0
        while at <= size - WIDTH + 1e-6:
            a, b = (WIDTH, size - WIDTH)[::-1 if turn % 2 else 1]
            first, last = ((a, at), (b, at)) if n % 2 else ((at, a), (at, b))
            p.add(f'G1 X{100 + first[0]:.3f} Y{100 + first[1]:.3f} F30000', 'G1 F6000', f'G1 X{100 + last[0]:.3f} Y{100 + last[1]:.3f} E{inside * bead:.5f}')
            at, turn = at + step, turn + 1
    p.top = tall
    return p.text()


def bridge(span, config=None, role='Bridge'):
    """Two towers of 6 mm, and then three layers that go from one to the other. `span` mm have nothing below them."""
    p = Print(config)
    for i in range(1, 11):
        p.layer(i * HEIGHT)
        for obj in (0, 1):
            p.square(1, 100 + obj * (6 + span), 100, 6, i * HEIGHT)
    for i in range(11, 14):
        z = i * HEIGHT
        p.layer(z)
        p.top = z
        p.add(f'G1 Z{z + 0.4:.3f} F1200', 'G1 X100 Y100.5 F30000', f'G1 Z{z:.3f} F1200', f'G1 E{p.back:g} F1800', f'; FEATURE: {role}', 'G1 F3000')
        for n in range(12):
            x = 100 + (12 + span) * (n % 2 == 0)
            p.add(f'G1 X{x:.3f} Y{100.5 + n * WIDTH:.3f} E{(12 + span) * BEAD:.5f}', f'G1 X{x:.3f} Y{100.5 + (n + 1) * WIDTH:.3f} E{WIDTH * BEAD:.5f}')
        p.add('G1 E-.8 F1800')
        p.back = 0.8
    return p.text()


def print_part(lines):
    """First and last line index of the print itself."""
    return next(i for i, l in enumerate(lines) if l.startswith('; MACHINE_START_GCODE_END')), \
        next((i for i, l in enumerate(lines) if l.startswith('; MACHINE_END_GCODE_START')), len(lines))


def is_bead(l):
    m = re.match(r'G1 X\S+ Y\S+ E(\.?\d\S*)', l) or re.match(r'G1 [XY]\S+ E(\.?\d\S*)', l)
    return bool(m) and float(m.group(1)) > 0


def layer_starts(lines):
    a, b = print_part(lines)
    return [i for i in range(a, b) if lines[i].startswith('; CHANGE_LAYER')] + [b]


def in_layer(lines, part, role=None):
    """Indexes of the beads of the layer at this part of the height (0 to 1), and only of one feature if role is given."""
    starts = layer_starts(lines)
    k = min(int((len(starts) - 1) * part), len(starts) - 2)
    feature, out = '', []
    for i in range(starts[k], starts[k + 1]):
        if lines[i].startswith('; FEATURE: '):
            feature = lines[i][11:].strip()
        elif is_bead(lines[i]) and (role is None or feature == role):
            out.append(i)
    return out


def amount(l):
    return float(re.search(r' E(\S+)', l).group(1))


def z_of(lines, i):
    """Height of the layer that line i is in."""
    return next(float(l.split(':')[1]) for l in reversed(lines[:i]) if l.startswith('; Z_HEIGHT'))


def too_much_plastic(lines):
    i = max(in_layer(lines, 0.5), key=lambda i: amount(lines[i]))
    lines[i] = re.sub(r' E\S+', f' E{amount(lines[i]) * 4:.5f}', lines[i])


def bead_in_the_air(lines):
    """A bead 0.8 mm above the part, and the nozzle comes back."""
    i = max(in_layer(lines, 0.5), key=lambda i: amount(lines[i]))
    z = z_of(lines, i)
    lines[i:i + 1] = [f'G1 Z{z + 0.8:.3f} F1200', 'G1 F6000', lines[i], f'G1 Z{z:.3f} F1200', 'G1 F6000']


def outside(lines):
    i = in_layer(lines, 0.5)[0]
    lines.insert(i, 'G1 X400 F30000')


def no_plastic(lines, part):
    """The middle third of the beads of one layer stay travels."""
    beads = in_layer(lines, part)
    for i in beads[len(beads) // 3:2 * len(beads) // 3]:
        lines[i] = re.sub(r' E\S+', '', lines[i])


def heater_off(lines):
    lines.insert(in_layer(lines, 0.3)[0], 'M104 S0')


def too_hot(lines):
    lines.insert(in_layer(lines, 0.3)[0], 'M109 S260')


def low_travel(lines, depth=0.12):
    """After a layer is complete, the nozzle goes back through it at a lower height."""
    i = in_layer(lines, 0.6)[-1]
    z = z_of(lines, i)
    back = [l for l in lines[:i] if re.match(r'G1 X\S+ Y\S+', l)]
    lines[i + 1:i + 1] = [f'G1 Z{z - depth:.3f} F1200', ' '.join(back[-40].split()[:3]) + ' F30000', f'G1 Z{z + 0.4:.3f} F1200',
                          ' '.join(lines[i].split()[:3]) + ' F30000', f'G1 Z{z:.3f} F1200']


def plastic_in_the_corner(lines):
    a = layer_starts(lines)[1]
    lines[a:a] = ['G1 Z0.800 F1200', 'G1 X10 Y10 F30000', 'G1 Z0.200 F1200', 'G1 F3000', 'G1 X14 Y10 E.13', 'G1 Z0.800 F1200']


def fan_off(lines):
    lines.insert(in_layer(lines, 0.5)[0], 'M106 S0')


def no_retraction(lines):
    """The filament is not pulled back before a travel. It stays in the nozzle and drips."""
    a = layer_starts(lines)[0]
    first = next(i for i in range(a, len(lines)) if lines[i] == 'G1 E-.8 F1800')
    lines[first:] = [l for l in lines[first:] if l not in ('G1 E-.8 F1800', 'G1 E0.8 F1800')]


def broken(text, fault, *args):
    lines = text.split('\n')
    fault(lines, *args)
    return '\n'.join(lines)


# name: (check, kind of the finding, the fault)
FAULTS = {
    'too much plastic': ('C8', 'flow_above_cap', too_much_plastic),
    'too hot': ('C8', 'nozzle_temp_out_of_range', too_hot),
    'bead in the air': ('C9', 'bead_in_the_air', bead_in_the_air),
    'nozzle to X400': ('C5', 'outside_volume', outside),
    'no plastic inside': ('C10', 'plastic_missing', lambda l: no_plastic(l, 0.5)),
    'no plastic in a colour': ('C10', 'plastic_missing', lambda l: no_plastic(l, 0.99)),
    'heater off': ('C7', 'nozzle_too_cold', heater_off),
    'nozzle through the part': ('C1', 'nozzle', low_travel),
    'plastic in the corner': ('C6', 'excluded_corner', plastic_in_the_corner),
}
# the same plastic in another sequence: height, distance in X and Y
COLLISIONS = {
    'toolhead': ('C2', 'toolhead', (12, 30, 0)),
    'rods': ('C3', 'rods', (40, 100, 10)),
    'lid': ('C4', 'lid', (96, 100, 100)),
}
