"""PolySonic PLA (Polymaker) filament profiles for the X1C, plus the sweep variants that use them.

Polymaker's published values (wiki.polymaker.com, PolySonic PLA):
  nozzle 190-230 C; bed 25-60 C; fan on; up to 300 mm/s;
  maximum flow 24 mm3/s at 230 C (0.4 mm nozzle, flow still >= 95% of requested).
Polymaker gives no 0.2 mm nozzle figure, and Bambu caps every PLA profile on the X1C 0.2 nozzle,
including its own "Generic PLA High Speed", at 2 mm3/s, so the 0.2 profile keeps 2 mm3/s.

usage: python3 polysonic.py

Writes
  profiles/PolySonic PLA @BBL X1C.json              (Bambu Studio user preset, 0.4 and 0.6 nozzle)
  profiles/PolySonic PLA @BBL X1C 0.2 nozzle.json   (Bambu Studio user preset, 0.2 nozzle)
  scripts/variants_polysonic.json                   (setting overrides for sweep.py)
"""
import json, os, sys
import printers

X1C = printers.find('Bambu Lab X1 Carbon')     # the measurements are of this printer
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, '..')

PS04 = {'filament_max_volumetric_speed': '24', 'nozzle_temperature': '230', 'nozzle_temperature_initial_layer': '220',
        'nozzle_temperature_range_low': '190', 'nozzle_temperature_range_high': '230',
        'filament_vendor': 'Polymaker', 'filament_settings_id': 'PolySonic PLA @BBL X1C'}
PS02 = {'filament_max_volumetric_speed': '2', 'nozzle_temperature': '220', 'nozzle_temperature_initial_layer': '220',
        'nozzle_temperature_range_low': '190', 'nozzle_temperature_range_high': '230',
        'filament_vendor': 'Polymaker', 'filament_settings_id': 'PolySonic PLA @BBL X1C 0.2 nozzle'}


def preset(name, inherits, vals, printers):
    d = {'type': 'filament', 'name': name, 'inherits': inherits, 'from': 'User', 'instantiation': 'true',
         'filament_settings_id': [name], 'filament_vendor': ['Polymaker'],
         'compatible_printers': printers}
    for k, v in vals.items():
        if k in ('filament_settings_id', 'filament_vendor'):
            continue
        d[k] = [v, v] if k in ('filament_max_volumetric_speed', 'nozzle_temperature', 'nozzle_temperature_initial_layer') else [v]
    return d


def ranges(*rs):
    body = ''.join(f'  <range min_z="{lo}" max_z="{hi}">\n   <option opt_key="extruder">0</option>\n'
                   f'   <option opt_key="layer_height">{h}</option>\n  </range>\n' for lo, hi, h in rs)
    return f'<?xml version="1.0" encoding="utf-8"?>\n<objects>\n <object id="1">\n{body} </object>\n</objects>\n'


def main():
    if sys.argv[1:]:
        print(__doc__); return
    os.makedirs(os.path.join(ROOT, 'profiles'), exist_ok=True)
    p04 = [X1C.machine(0.4), X1C.machine(0.6)]      # a wider nozzle melts at least as much
    p02 = [X1C.machine(0.2)]
    json.dump(preset('PolySonic PLA @BBL X1C', 'Generic PLA High Speed @BBL X1C', PS04, p04),
              open(os.path.join(ROOT, 'profiles', 'PolySonic PLA @BBL X1C.json'), 'w'), indent=4)
    json.dump(preset('PolySonic PLA @BBL X1C 0.2 nozzle', 'Generic PLA High Speed @BBL X1C 0.2 nozzle', PS02, p02),
              open(os.path.join(ROOT, 'profiles', 'PolySonic PLA @BBL X1C 0.2 nozzle.json'), 'w'), indent=4)

    to04 = json.load(open(os.path.join(HERE, 'to_04_nozzle.json')))
    off = {'enable_prime_tower': '0'}
    thin = {'min_bead_width': '85%',       # at 50% the slicer drops whole strokes of some letters, see docs/findings/small-details.md
            'min_feature_size': '10%', 'outer_wall_line_width': '0.38'}
    lean04 = {'top_shell_layers': '3', 'top_shell_thickness': '0', 'bottom_shell_layers': '2', 'bottom_shell_thickness': '0',
              'sparse_infill_density': '10%', 'sparse_infill_pattern': 'lightning', 'wall_loops': '2'}
    # faster motion, still inside the X1C's machine limits (500 mm/s, 20000 mm/s2)
    fast04 = {'top_surface_acceleration': '10000', 'top_surface_speed': '250', 'internal_solid_infill_speed': '300',
              'sparse_infill_speed': '300', 'inner_wall_speed': '300', 'bridge_speed': '100',
              'sparse_infill_density': '15%', 'sparse_infill_pattern': 'grid'}
    top01 = {'__files': {'Metadata/layer_config_ranges.xml': ranges((1.8, 2.4, 0.1))}}
    top15 = {'__files': {'Metadata/layer_config_ranges.xml': ranges((1.8, 2.4, 0.15))}}
    thick15 = {'initial_layer_print_height': '0.24',
               '__files': {'Metadata/layer_config_ranges.xml': ranges((0.24, 1.8, 0.26), (1.8, 2.4, 0.15))}}
    b04 = {**to04, **off, **thin, **PS04}
    v = {
        'ps04_lean': {**b04, **lean04, **top01},
        'ps04_lean_c15': {**b04, **lean04, **top15},
        'ps04_fast': {**b04, **lean04, **fast04, **top15},
        'ps04_fast_thick': {**b04, **lean04, **fast04, **thick15},
        'ps04_solid_thick': {**b04, **lean04, **fast04, **thick15, 'top_shell_layers': '4', 'bottom_shell_layers': '3'},
        'ps04_fast_thick_ow10k': {**b04, **lean04, **fast04, **thick15, 'outer_wall_acceleration': '10000'},
    }
    lean02 = {'top_shell_layers': '4', 'top_shell_thickness': '0', 'bottom_shell_layers': '3', 'bottom_shell_thickness': '0',
              'sparse_infill_density': '10%', 'sparse_infill_pattern': 'lightning', 'wall_loops': '2'}
    fast02 = {'top_surface_acceleration': '10000', 'bridge_speed': '90', 'sparse_infill_density': '15%', 'sparse_infill_pattern': 'grid'}
    b02 = {**off, **PS02}
    v.update({
        'ps02_lean': {**b02, **lean02},
        'ps02_fast': {**b02, **lean02, **fast02},
        'ps02_fast_thick': {**b02, **lean02, **fast02, 'initial_layer_print_height': '0.12',
                            '__files': {'Metadata/layer_config_ranges.xml': ranges((0.12, 1.8, 0.14), (1.8, 2.4, 0.1))}},
    })
    json.dump(v, open(os.path.join(HERE, 'variants_polysonic.json'), 'w'), indent=1)
    print('wrote profiles/ and scripts/variants_polysonic.json:', ', '.join(v))


if __name__ == '__main__':
    main()
