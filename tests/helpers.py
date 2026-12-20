"""Shared by the tests: small models, a fake printer, a config."""
import json, os, socket, struct, sys, threading, unittest, zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
import config  # noqa: E402

import environment  # noqa: E402
BAMBU = os.path.exists(environment.BINARY)
PROFILES = os.path.isdir(os.path.join(environment.RESOURCES, 'profiles', 'BBL'))
HUMAN_OK = '--yes-the-meat-bag-said-its-ok'     # tests/run.py takes it; only the user may decide to use it
REFUSAL = f"""This test slices real prints. It uses all processor cores for minutes, so it runs on GitHub only:
    git push, then: gh run watch RUN_ID --exit-status     (docs/CI.md)
Only if the user said in this conversation that it may run here: python3 tests/run.py {HUMAN_OK} [NAME]"""


def ci_only(cls):
    """For each test class that slices. CI_ONLY_TESTS is set by tests/run.py: skip (--quick) or run (the user said yes)."""
    how = os.environ.get('CI_ONLY_TESTS')
    if how == 'skip':
        return unittest.skip('runs on GitHub only')(cls)
    if how != 'run' and not os.environ.get('GITHUB_ACTIONS'):
        def refuse(c):
            raise RuntimeError(REFUSAL)
        cls.setUpClass = classmethod(refuse)
    return cls


def cfg(**kw):
    """A config. hotends, plates and filaments go into its inventory; anything else is a section."""
    inv = {'hotends': [{'diameter': x} for x in (0.2, 0.4, 0.6)], 'plates': ['High Temp Plate'], 'filaments': []}
    inv.update({k: kw.pop(k) for k in list(kw) if k in inv})
    return config.parse({'printer': {'access_code_from': 'off'}, 'inventory': inv, **kw})


def fila(id, name='Bambu PLA Basic', hex='#FFFFFF', **kw):
    return dict(id=id, name=name, hex=hex, **kw)


SHELF = [fila('red', hex='#C12E1F'), fila('black', hex='#000000'), fila('olive', 'Bambu ABS', '#789D4A'), fila('clear', 'PolyLite PLA', clear=True),
         fila('white', color='Jade White'), fila('fast-white', 'PolySonic PLA', note='calibrate me'), fila('yellow', hex='#F4EE2A'), fila('gold', 'Bambu PLA Silk', '#E5B03D'),
         fila('slate', 'Bambu PLA Sparkle', '#8E9089'), fila('carbon', 'Bambu PLA-CF', '#000000', grams=250), fila('flex', 'Bambu TPU 95A HF', '#0072CE'),
         fila('gradient', hex=['#307FE2', '#54FF9B']), fila('support', 'Bambu Support For PLA')]
RACK = {'hotend': 0.6, 'plate': 'High Temp Plate', 'A1': 'red', 'A2': 'black', 'A3': 'olive', 'A4': 'clear'}


def shop(**kw):
    """A config like the user's: a shelf of spools and a printer with four of them. `load` changes what is loaded."""
    return cfg(**{'filaments': SHELF, 'loaded': {**RACK, **kw.pop('load', {})}, **kw})


def slot(label='A1', type='PLA', colour='#FFFFFF', name='Bambu PLA Basic', fid='GFA00', clear=False, remain=-1, weight=0):
    return {'slot': label, 'type': type, 'name': name, 'filament_id': fid, 'colour': colour, 'clear': clear, 'remain': remain, 'weight': weight}


def loaded(*slots, hotend=0.4, plate='High Temp Plate'):
    return {'slots': list(slots), 'hotend': hotend, 'plate': plate, 'source': 'printer', 'warnings': []}


# ---------------------------------------------------------------- models

def box(x0, y0, z0, x1, y1, z1):
    """Vertices and outward-facing triangles of a box."""
    v = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    f = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    return v, f


def write_stl(path, v, f, text=False):
    if text:
        s = 'solid t\n' + ''.join('facet normal 0 0 0\nouter loop\n' + ''.join('vertex {} {} {}\n'.format(*v[i]) for i in t) + 'endloop\nendfacet\n' for t in f) + 'endsolid t\n'
        open(path, 'w').write(s)
    else:
        open(path, 'wb').write(b'\0' * 80 + struct.pack('<I', len(f)) + b''.join(struct.pack('<12fH', 0, 0, 0, *v[a], *v[b], *v[c], 0) for a, b, c in f))
    return path


def write_3mf(path, parts, unit='millimeter', extra=''):
    """A plain 3MF. parts: [(name, '#RRGGBB' or None, vertices, triangles)]"""
    cols = [c for _, c, _, _ in parts if c]
    res = '<basematerials id="1">' + ''.join(f'<base name="m{i}" displaycolor="{c}"/>' for i, c in enumerate(cols)) + '</basematerials>' if cols else ''
    items, k = '', 0
    for n, (name, c, v, f) in enumerate(parts, 10):
        pid = f' pid="1" pindex="{k}"' if c else ''
        k += bool(c)
        res += (f'<object id="{n}" name="{name}" type="model"{pid}><mesh><vertices>' + ''.join('<vertex x="{}" y="{}" z="{}"/>'.format(*p) for p in v) +
                '</vertices><triangles>' + ''.join('<triangle v1="{}" v2="{}" v3="{}"/>'.format(*t) for t in f) + '</triangles></mesh></object>')
        items += f'<item objectid="{n}"/>'
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr('3D/3dmodel.model', f'<model unit="{unit}" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>{res}{extra}</resources><build>{items}</build></model>')
    return path


# ---------------------------------------------------------------- a printer made of a socket pair

TAG = '0123456789ABCDEF'        # made up
STATUS = {'ams': {'ams': [{'id': '0', 'tray': [
    {'id': '0', 'tray_type': 'PLA', 'tray_sub_brands': 'PLA Basic', 'tray_info_idx': 'GFA00', 'tray_color': 'C12E1FFF', 'remain': 40, 'tray_weight': '1000', 'tag_uid': TAG},
    {'id': '1', 'tray_type': 'PLA', 'tray_sub_brands': 'PLA Basic', 'tray_info_idx': 'GFA00', 'tray_color': '000000FF', 'remain': -1, 'tray_weight': '0', 'tag_uid': TAG},
    {'id': '2'},
    {'id': '3', 'tray_type': 'PLA', 'tray_sub_brands': '', 'tray_info_idx': 'GFL00', 'tray_color': 'FFFFFF00', 'tag_uid': '0' * 16}]}]},
    'vt_tray': {'id': '254', 'tray_type': '', 'tray_color': '00000000'}, 'nozzle_diameter': '0.4', 'nozzle_type': 'hardened_steel', 'gcode_state': 'IDLE'}


class FakePrinter:
    """Speaks just enough MQTT. Records what it is sent."""

    def __init__(self, code='12345678', replies=(STATUS,), silent=False):
        import printer
        self.sock, self.mine = socket.socketpair()
        self.code, self.replies, self.silent, self.sent, self.seen_code = code, replies, silent, [], None
        self.p = printer
        self.thread = threading.Thread(target=self.serve, daemon=True); self.thread.start()

    def recv(self, n):
        b = b''
        while len(b) < n:
            d = self.mine.recv(n - len(b))
            if not d:
                raise EOFError
            b += d
        return b

    def publish(self, obj, raw=None):
        t = b'device/X/report'
        self.mine.sendall(self.p.packet(0x30, struct.pack('>H', len(t)) + t + (raw if raw is not None else json.dumps(obj).encode())))

    def serve(self):
        try:
            while True:
                kind, body = self.p.read_packet(self.recv)
                self.sent.append((kind, body))
                if kind == 0x10:
                    fields, i = [], 10
                    while i < len(body):
                        n = struct.unpack('>H', body[i:i + 2])[0]; fields.append(body[i + 2:i + 2 + n].decode()); i += 2 + n
                    self.seen_code = fields[2]
                    self.mine.sendall(self.p.packet(0x20, bytes([0, 0 if fields[1] == 'bblp' and fields[2] == self.code else 5])))
                elif kind == 0x82:
                    self.mine.sendall(self.p.packet(0x90, body[:2] + b'\0'))
                elif kind >> 4 == 3 and not self.silent:
                    for r in self.replies:
                        self.publish({'print': r} if isinstance(r, dict) else None, None if isinstance(r, dict) else r)
        except (EOFError, OSError):
            pass
