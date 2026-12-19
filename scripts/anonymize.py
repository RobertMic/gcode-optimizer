#!/usr/bin/env python3
"""Make a copy of a model without names, texts, pictures and dates, for a machine that others can see (./dev job).

  anonymize.py IN.3mf|IN.stl OUT

What stays: the shape, the place on the plate, the settings and the names of the presets. A person can still know the shape, or read
letters that are part of it. No program can find this: look at the model, and encrypt the file if you are not sure (the run-remote-job skill).

Exit: 0 written, 2 nothing is written, as the file still has private text or is of another type.
"""
import json, os, re, sys, zipfile

KEEP = re.compile(r'\[Content_Types\]\.xml|(.*/)?_rels/[^/]*\.rels|3D/.*\.model|Metadata/(project_settings\.config|model_settings\.config|'
                  r'custom_gcode_per_layer\.xml|layer_config_ranges\.xml|filament_sequence\.json|cut_information\.xml)')
NOTES = ('filament_notes', 'printer_notes', 'process_notes', 'notes', 'post_process', 'print_host', 'print_host_webui', 'printhost_apikey',
         'printhost_user', 'printhost_password', 'printhost_cafile')
PRIVATE = re.compile(rb'/Users/|/home/|\\Users\\|[\w.+-]+@[\w-]+\.[a-z]{2,}\b|\b00M[0-9A-Z]{12}\b')


class Private(Exception):
    pass


def xml(data):
    """The 3MF model and the settings of its objects, without the texts that people write."""
    data = re.sub(rb'<!--.*?-->', b'', data, flags=re.S)
    data = re.sub(rb'(<metadata\b[^>]*\bname="(?!Application"|BambuStudio:)[^"]*"[^>/]*>)[^<]*(</metadata>)', rb'\1\2', data)
    data = re.sub(rb'(<(?:\w+:)?object\b[^>]*?\s(?:name|partnumber)=")[^"]*', rb'\1', data)
    data = re.sub(rb'\s*<metadata key="(?:thumbnail|thumbnail_no_light|top|pick|gcode|pattern_bbox)_file" [^>]*/>', b'', data)
    data = re.sub(rb'(<metadata key="(?:name|source_file|plater_name)" value=")[^"]*', rb'\1', data)
    return re.sub(rb'(\s(?:text|filepath|filepath3mf)=")[^"]*', rb'\1', data)


def settings(data):
    cfg = json.loads(data)
    for k in NOTES:
        if k in cfg:
            cfg[k] = [] if isinstance(cfg[k], list) else ''
    return json.dumps(cfg, indent=4, ensure_ascii=False).encode()


def links(data, names):
    """Without the links to files that are not in the copy."""
    gone = lambda m: m[0] if m[1].decode().lstrip('/') in names else b''
    return re.sub(rb'<Relationship\b[^>]*\bTarget="([^"]*)"[^>]*/>', gone, data)


def clean_3mf(src):
    with zipfile.ZipFile(src) as z:
        names = [n for n in z.namelist() if KEEP.fullmatch(n)]
        files = {n: z.read(n) for n in names}
    for n, data in files.items():
        if n.endswith('project_settings.config'):
            files[n] = settings(data)
        elif n.endswith('.rels'):
            files[n] = links(data, files)
        elif n.endswith(('.model', 'model_settings.config', '.xml')):
            files[n] = xml(data)
    return files


def clean_stl(data):
    if len(data) >= 84 and len(data) == 84 + 50 * int.from_bytes(data[80:84], 'little'):
        return bytes(80) + data[80:]
    return re.sub(rb'(?m)^([ \t]*(?:end)?solid)\b[^\r\n]*', rb'\1', data)


def anonymize(src, dst):
    kind = os.path.splitext(src)[1].lower()
    if kind == '.3mf':
        files = clean_3mf(src)
    elif kind == '.stl':
        with open(src, 'rb') as f:
            files = {'': clean_stl(f.read())}
    else:
        raise Private(f'"{kind}" files cannot be cleaned, only .3mf and .stl')
    for n, data in files.items():
        if (kind == '.3mf' or not data.startswith(bytes(80))) and PRIVATE.search(data):
            raise Private(f'{n or "the file"} still has a path of a user, a mail address or a serial number')
    if kind == '.stl':
        with open(dst, 'wb') as f:
            f.write(files[''])
        return
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as z:
        for n, data in files.items():
            z.writestr(zipfile.ZipInfo(n), data, zipfile.ZIP_DEFLATED)       # ZipInfo: the date is 1980


def main():
    if len(sys.argv) != 3 or sys.argv[1].startswith('-'):
        print(__doc__)
        return 0 if sys.argv[1:] in (['-h'], ['--help']) else 2
    try:
        anonymize(*sys.argv[1:])
    except (Private, OSError, ValueError, zipfile.BadZipFile) as e:
        print(f'not clean: {e}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
