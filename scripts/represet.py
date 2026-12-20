"""Build setting overrides that move a Bambu project from one set of system presets to another,
e.g. from the X1C 0.2 nozzle to the stock 0.4 nozzle.

usage: python3 represet.py PROJECT.3mf MACHINE PROCESS FILAMENT > overrides.json

Presets are resolved through their `inherits` chains (and machine `include` templates) from the
Bambu Studio app bundle. A key is overridden only when the project still holds the value of its
own current system preset, so user customisations are kept (and reported on stderr).
"""
import ast, functools, glob, json, os, sys, zipfile
import environment

ROOT = os.path.join(environment.RESOURCES, 'profiles/BBL')
META = {'type', 'name', 'inherits', 'from', 'setting_id', 'instantiation', 'include', 'version', 'description',
        'compatible_printers', 'compatible_printers_condition', 'compatible_prints', 'compatible_prints_condition',
        'upward_compatible_machine', 'renamed_from', 'filament_id'}


@functools.lru_cache(None)
def _by_name(kind):
    return {json.load(open(f)).get('name'): f for f in glob.glob(os.path.join(ROOT, kind, '*.json'))}


def path(kind, name):
    """File of a system preset. A few names differ from their file names (a '/' cannot be in one)."""
    p = os.path.join(ROOT, kind, name + '.json')
    return p if os.path.exists(p) else _by_name(kind).get(name, p)


def load(kind, name):
    d = json.load(open(path(kind, name)))
    out = {}
    if 'inherits' in d and d['inherits']:
        out.update(load(kind, d['inherits']))
    inc = d.get('include')
    if inc:
        incs = inc if isinstance(inc, list) else ast.literal_eval(inc)
        for n in incs:
            out.update({k: v for k, v in json.load(open(os.path.join(ROOT, kind, n + '.json'))).items() if k not in META})
    out.update({k: v for k, v in d.items() if k not in META})
    return out


def fit(new, old):
    """Shape a preset value like the project's value."""
    if isinstance(old, list):
        new = new if isinstance(new, list) else [new]
        if len(new) == len(old):
            return new
        return [new[0]] * len(old)
    return new[0] if isinstance(new, list) else new


def filament_id(name):
    """Bambu's material id (e.g. GFL95), found along the preset's inherits chain."""
    while name:
        d = json.load(open(path('filament', name)))
        if d.get('filament_id'):
            return d['filament_id']
        name = d.get('inherits')
    return ''


def overrides(cfg, machine, process, filament):
    """(settings to change, project customisations kept) to move `cfg` to other system presets."""
    def known(kind, name):      # a preset that is not Bambu's own has no defaults to compare with
        try:
            return load(kind, name)
        except (OSError, TypeError):
            return {}
    cur = {}
    cur.update(known('machine', cfg.get('printer_settings_id')))
    cur.update(known('process', cfg.get('print_settings_id')))
    fil_ids = cfg['filament_settings_id']
    cur_f = known('filament', fil_ids[0])
    new = {}
    new.update(load('machine', machine))
    new.update(load('process', process))
    new_f = load('filament', filament)
    over, kept = {}, []
    for src_old, src_new in ((cur, new), (cur_f, new_f)):
        for k, v in src_new.items():
            if k not in cfg:
                continue
            old_sys = src_old.get(k)
            pv = cfg[k]
            if old_sys is not None and pv != fit(old_sys, pv):
                kept.append(k)
                continue
            nv = fit(v, pv)
            if nv != pv:
                over[k] = nv
    over['printer_settings_id'] = machine
    over['print_settings_id'] = process
    over['filament_settings_id'] = [filament] * len(fil_ids)
    over['print_compatible_printers'] = [machine]
    return over, sorted(kept)


def main():
    if len(sys.argv) != 5 or sys.argv[1] in ('-h', '--help'):
        print(__doc__); sys.exit(2 if len(sys.argv) != 2 else 0)
    proj, machine, process, filament = sys.argv[1:5]
    cfg = json.loads(zipfile.ZipFile(proj).read('Metadata/project_settings.config'))
    over, kept = overrides(cfg, machine, process, filament)
    if kept:
        print('kept project customisations: ' + ', '.join(kept), file=sys.stderr)
    print(f'{len(over)} settings changed', file=sys.stderr)
    json.dump(over, sys.stdout, indent=1)


if __name__ == '__main__':
    main()
