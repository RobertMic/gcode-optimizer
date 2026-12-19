"""config.toml: what is on the printer, what else the user owns, and what they prefer.

usage: python3 config.py                             show what is loaded and everything in the inventory
       python3 config.py loaded KEY=VALUE [...]      record what was swapped on the printer, e.g.
                                                     hotend=0.4 plate="High Temp Plate" A4=pla-jade-white EXT=

Every other script reads the file through load().
"""
import sys
if sys.version_info < (3, 11):      # macOS's own python3 is older
    import os
    new = '/opt/homebrew/bin/python3'
    if os.path.exists(new) and os.path.realpath(sys.executable) != os.path.realpath(new):
        os.execv(new, [new] + sys.argv)
    sys.exit('needs Python 3.11 or newer')
import difflib, os, re, tomllib

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
PATH = os.path.join(ROOT, 'config.toml')
SIZES = (0.2, 0.4, 0.6, 0.8)
HARDNESS = {'brass': 2, 'stainless_steel': 20, 'hardened_steel': 55, 'tungsten_carbide': 85}
PLATES = ('Cool Plate', 'Engineering Plate', 'High Temp Plate', 'Textured PEI Plate', 'Supertack Plate')
CODE_SOURCES = ('keychain', 'env', 'bambu-studio', 'off')
SLIDERS = ('speed', 'quality', 'strength')
COLOURS = ('match', 'any')
MINUTES = {'hotend': 10, 'filament': 2, 'plate': 1}
SIMULATOR_MINUTES = 30      # limit for one run of the accurate mode
SLOT = re.compile(r'[A-Z][1-4]|HT-[A-H]|EXT')
FILAMENT_KEYS = {'id', 'name', 'color', 'hex', 'clear', 'grams', 'spools', 'code', 'note'}


class ConfigError(Exception):
    pass


def slider(name, v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 100:
        raise ConfigError(f'{name} must be a number from 0 to 100, not {v!r}')
    return float(v)


def _only(d, known, where):
    if not isinstance(d, dict):
        raise ConfigError(f'{where} should be a section')
    bad = sorted(set(d) - set(known))
    if bad:
        raise ConfigError(f'unknown setting in {where}: ' + ', '.join(bad))
    return d


def _hotends(rows):
    ends, seen = [], set()
    for h in rows:
        _only(h, ('diameter', 'material'), 'a hot end')
        n = h.get('diameter')
        if n not in SIZES:
            raise ConfigError(f'hot end diameter {n!r} is not one of {", ".join(map(str, SIZES))}')
        if n in seen:
            raise ConfigError(f'the {n} mm hot end is listed twice')
        m = h.get('material')
        if m is not None and m not in HARDNESS:
            raise ConfigError(f'hot end material "{m}" is not one of: ' + ', '.join(HARDNESS))
        seen.add(n); ends.append({'diameter': n, 'material': m})
    if not ends:
        raise ConfigError('the inventory in config.toml lists no hotends')
    return sorted(ends, key=lambda h: h['diameter'])


def _filaments(rows):
    out = {}
    for f in rows:
        _only(f, FILAMENT_KEYS, f'filament "{f.get("id", "?")}"' if isinstance(f, dict) else 'a filament')
        i = f.get('id')
        if not isinstance(i, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]*', i):
            raise ConfigError(f'every filament needs an id of small letters, digits and dashes, not {i!r}')
        if i in out:
            raise ConfigError(f'the filament id "{i}" is used twice')
        if not f.get('name'):
            raise ConfigError(f'filament "{i}" needs a name, as Bambu Studio calls it')
        hexes = f.get('hex') if isinstance(f.get('hex'), list) else [f.get('hex')]
        if not hexes or not all(isinstance(h, str) and re.fullmatch(r'#[0-9A-Fa-f]{6}', h) for h in hexes):
            raise ConfigError(f'filament "{i}" needs a hex colour like "#C12E1F"')
        g, n = f.get('grams', 1000), f.get('spools', 1)
        if isinstance(g, bool) or not isinstance(g, (int, float)) or g <= 0 or isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise ConfigError(f'filament "{i}": grams and spools must be numbers above 0')
        out[i] = {'id': i, 'name': f['name'], 'color': f.get('color', ''), 'hex': [h.upper() for h in hexes], 'clear': bool(f.get('clear')),
                  'grams': g, 'spools': n, 'code': f.get('code'), 'note': f.get('note')}
    return out


def unknown_id(i, ids):
    near = difflib.get_close_matches(str(i), ids, 3, 0.4)
    return f'there is no filament "{i}" in the inventory' + (f'; did you mean {" or ".join(near)}?' if near else '')


def _loaded(d, hotends, plates, filaments):
    sizes = [h['diameter'] for h in hotends]
    out = {'hotend': d.get('hotend'), 'plate': d.get('plate') or None, 'slots': {}}
    if out['hotend'] is not None and out['hotend'] not in sizes:
        raise ConfigError(f'the loaded hot end ({out["hotend"]!r}) is not in the inventory, which has ' + ', '.join(f'{s:g}' for s in sizes))
    if out['plate'] and out['plate'] not in plates:
        raise ConfigError(f'the loaded plate "{out["plate"]}" is not in the inventory, which has ' + (', '.join(plates) or 'none'))
    for k, v in d.items():
        if k in ('hotend', 'plate'):
            continue
        s = k.upper()
        if not SLOT.fullmatch(s):
            raise ConfigError(f'"{k}" in [loaded] is not hotend, plate or a slot (A1 to A4, EXT)')
        if v and v not in filaments:
            raise ConfigError(f'{s}: ' + unknown_id(v, filaments))
        out['slots'][s] = v or None
    return out


def parse(d):
    """Check a decoded config.toml and fill in defaults."""
    if {'hotends', 'slots'} & set(d) or isinstance(d.get('loaded'), list):
        raise ConfigError('config.toml has the old layout: hot ends, plates and filaments now belong in [inventory], and [loaded] says which are on the printer')
    _only(d, ('printer', 'defaults', 'loaded', 'inventory', 'swap_minutes', 'simulator'), 'config.toml')
    p = d.get('printer', {})
    if 'access_code' in p:
        raise ConfigError('do not write the access code in config.toml; other programs read this file. See access_code_from')
    if 'plate' in p:
        raise ConfigError('the plate now belongs in [loaded]')
    if 'address' in p:
        raise ConfigError("remove address from config.toml; the printer's address now belongs in the Mac keychain: "
                          'security add-generic-password -U -s gcode-optimizer -a printer-address -w')
    _only(p, ('model', 'access_code_from'), '[printer]')
    out = {'model': p.get('model', 'Bambu Lab X1 Carbon'), 'access_code_from': p.get('access_code_from', 'keychain')}
    if out['access_code_from'] not in CODE_SOURCES:
        raise ConfigError('access_code_from must be one of: ' + ', '.join(CODE_SOURCES))
    inv = _only(d.get('inventory', {}), ('hotends', 'plates', 'filaments'), '[inventory]')
    out['hotends'] = _hotends(inv.get('hotends', []))
    out['plates'] = list(inv.get('plates', []))
    for x in out['plates']:
        if x not in PLATES:
            raise ConfigError(f'plate "{x}" is not one of: ' + ', '.join(PLATES))
    out['filaments'] = _filaments(inv.get('filaments', []))
    out['loaded'] = _loaded(_only(d.get('loaded', {}), d.get('loaded', {}), '[loaded]'), out['hotends'], out['plates'], out['filaments'])
    df = _only(d.get('defaults', {}), SLIDERS + ('colours',), '[defaults]')
    out['defaults'] = {k: slider(k, df.get(k, 50)) for k in SLIDERS}
    out['colours'] = df.get('colours', 'match')
    if out['colours'] not in COLOURS:
        raise ConfigError(f"colours in [defaults] must be \"match\" (the model's colours matter) or \"any\", not {out['colours']!r}. "
                          "A colour for one print goes on the command line: --colours white")
    sm = _only(d.get('swap_minutes', {}), MINUTES, '[swap_minutes]')
    for k, v in sm.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
            raise ConfigError(f'swap_minutes {k} must be a number of minutes')
    out['swap_minutes'] = {**MINUTES, **sm}
    m = _only(d.get('simulator', {}), ('minutes',), '[simulator]').get('minutes', SIMULATOR_MINUTES)
    if isinstance(m, bool) or not isinstance(m, (int, float)) or not 0 < m <= 360:
        raise ConfigError('simulator minutes must be a number above 0, at most 360')
    out['simulator'] = {'minutes': m}
    return out


def load(path=None):
    path = path or PATH
    if not os.path.exists(path):
        raise ConfigError(f'{path} is missing')
    try:
        with open(path, 'rb') as f:
            return parse(tomllib.load(f))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f'{path}: {e}')


# ---------------------------------------------------------------- recording a swap

def changes(pairs):
    """['hotend=0.4', 'a4=pla-red'] -> {'hotend': 0.4, 'A4': 'pla-red'}. Commas work too."""
    out = {}
    for p in (x.strip() for s in pairs for x in s.split(',')):
        if not p:
            continue
        k, eq, v = p.partition('=')
        k, v = k.strip(), v.strip().strip('"')
        k = k.lower() if k.lower() in ('hotend', 'plate') else k.upper()
        if not eq or (k not in ('hotend', 'plate') and not SLOT.fullmatch(k)):
            raise ConfigError(f'"{p}" is not hotend=SIZE, plate=NAME or SLOT=FILAMENT (such as A4=pla-red)')
        if k == 'hotend':
            try:
                v = float(v)
            except ValueError:
                raise ConfigError(f'"{v}" is not a hot end size')
        out[k] = v
    return out


HUMIDITY = {'dry': 10.0, 'normal': 50.0, 'wet': 90.0}


def humidity(pairs):
    """['50', 'a4=wet'] -> {None: 50.0, 'A4': 90.0}, in % relative humidity. Commas work too. None means all slots."""
    out = {}
    for p in (x.strip() for s in pairs for x in s.split(',')):
        if not p:
            continue
        k, eq, v = p.rpartition('=')
        k, v = k.strip().upper(), v.strip().lower()
        if eq and not SLOT.fullmatch(k):
            raise ConfigError(f'"{k}" is not a slot (such as A4 or EXT)')
        try:
            n = HUMIDITY[v] if v in HUMIDITY else float(v)
        except ValueError:
            n = -1
        if not 0 <= n <= 100:
            raise ConfigError(f'"{v}" is not a humidity: use dry, normal, wet or 0 to 100')
        out[k or None] = n
    return out


def apply(cfg, new):
    """A copy of the config as if `new` (from changes()) were on the printer."""
    d = {'hotend': cfg['loaded']['hotend'], 'plate': cfg['loaded']['plate'], **cfg['loaded']['slots'], **new}
    return dict(cfg, loaded=_loaded(d, cfg['hotends'], cfg['plates'], cfg['filaments']))


def record(new, path=None):
    """Write `new` into the [loaded] section, leaving the rest of the file (and its comments) as it is."""
    path = path or PATH
    apply(load(path), new)                  # refuses anything that is not in the inventory
    with open(path, encoding='utf-8') as f:
        lines = f.read().split('\n')
    start = next((i for i, l in enumerate(lines) if re.match(r'\s*\[loaded\]', l)), None)
    if start is None:
        lines = ['[loaded]', ''] + lines; start = 0
    end = next((i for i in range(start + 1, len(lines)) if re.match(r'\s*\[', lines[i])), len(lines))
    for k, v in new.items():
        val = f'{v:g}' if k == 'hotend' else f'"{v}"'
        for i in range(start + 1, end):
            m = re.match(rf'(\s*{re.escape(k)}\s*=\s*)("[^"]*"|[^\s#]+)(.*)$', lines[i], re.I)
            if m:
                lines[i] = m.group(1) + val + m.group(3); break
        else:
            at = max([start] + [i for i in range(start + 1, end) if re.match(r'\s*\w[\w-]*\s*=', lines[i])]) + 1
            lines.insert(at, f'{k} = {val}'); end += 1
    text = '\n'.join(lines)
    cfg = parse(tomllib.loads(text))
    tmp = path + '.new'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(tmp, path)
    return cfg


def describe(f):
    """'Bambu PLA Basic, Jade White'"""
    return f['name'] + (f", {f['color']}" if f['color'] else '')


def main():
    args = sys.argv[1:]
    try:
        if args and args[0] == 'loaded' and len(args) > 1:
            cfg = record(changes(args[1:]))
        elif args:
            print(__doc__); sys.exit(0 if args[0] in ('-h', '--help') else 2)
        else:
            cfg = load()
    except ConfigError as e:
        sys.exit(str(e))
    l, f = cfg['loaded'], cfg['filaments']
    print('On the printer')
    print(f"  hot end  {l['hotend'] or '?'} mm\n  plate    {l['plate'] or '?'}")
    for s, i in l['slots'].items():
        print(f"  {s:8s} " + (f'{describe(f[i])} ({i})' if i else 'empty'))
    if args:
        return
    print('\nInventory\n  hot ends ' + ', '.join(f"{h['diameter']:g} mm" for h in cfg['hotends']) + '\n  plates   ' + ', '.join(cfg['plates']))
    for i, x in f.items():
        print(f"  {i:20s} {describe(x):40s} {' to '.join(x['hex'])}{' clear' if x['clear'] else ''}" + (f"  x{x['spools']}" if x['spools'] > 1 else ''))


if __name__ == '__main__':
    main()
