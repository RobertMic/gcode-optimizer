"""Ask the printer what is loaded: AMS slots, colours, how much is left, and which hot end is fitted.

usage: python3 printer.py            show what is loaded
       python3 printer.py --json     the same as JSON
       python3 printer.py --save     and write the Bambu spools and empty slots into [loaded]

The printer knows a Bambu spool by its RFID tag, and an empty slot by its sensor. What else is in a slot, only [loaded] says.

Bambu Studio's command line cannot do this, so this talks to the printer itself over the local network, the
way Bambu Studio does (MQTT over TLS, port 8883). It only ever sends one request, "send me your full status".
It cannot start, stop or change anything: no other message exists in this file.

The printer wants its access code as the password. `access_code_from` in config.toml says where to get it:
  keychain       the macOS keychain, service "gcode-optimizer", account "printer-access-code". The user saves
                 it once, in Terminal, with:
                 security add-generic-password -U -s gcode-optimizer -a printer-access-code -w
                 (it asks for the code; the code is on the printer's screen under Settings > WLAN)
  bambu-studio   the copy Bambu Studio keeps on this Mac
  env            the environment variable BAMBU_ACCESS_CODE
  off            never contact the printer; use [loaded] in config.toml
The code is sent only after the printer has proved, with a certificate signed by Bambu Lab, that it is one.

The printer's IP address is kept in the macOS keychain too, account "printer-address", so it is in no file. It is
saved by itself when the printer is found. If it cannot be found and nothing is saved, running this in a terminal
asks for it, or the user saves it with:
  security add-generic-password -U -s gcode-optimizer -a printer-address -w
"""
import environment
environment.newer_python()
import errno, json, os, re, select, socket, ssl, struct, subprocess, sys, time
import config
import filaments

CA = os.path.join(environment.RESOURCES, 'cert/printer.cer')
CONF = environment.CONF
PRIVATE = re.compile(r'(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)')


SAVE_CODE = f'security add-generic-password -U -s {environment.KEYCHAIN} -a printer-access-code -w'
SAVE_ADDRESS = f'security add-generic-password -U -s {environment.KEYCHAIN} -a printer-address -w'


class PrinterError(Exception):
    pass


class CodeProblem(PrinterError):
    """The access code is missing or wrong. Only the user can put that right; see setup()."""


class AddressProblem(PrinterError):
    """No printer was found and no address is saved. See address_setup()."""


def setup(source='keychain'):
    """What the user has to do so that the printer can be read. Nobody else should handle the code."""
    return ('The printer can only be asked what is loaded with its access code. The user saves it once, themselves:\n'
            "1. Read the access code on the printer's screen, under Settings > WLAN.\n"
            f'2. Run this in Terminal. It asks for the code twice and shows nothing while typing:\n   {SAVE_CODE}\n'
            + (f'3. Set access_code_from = "keychain" in config.toml (it is "{source}" now).\n' if source != 'keychain' else '')
            + 'Then `python3 scripts/printer.py` shows the slots. Never paste the code into a chat or a file.')


def address_setup():
    """What the user has to do when the printer cannot be found by itself."""
    return ('No printer was found on the network. If it is on, the user saves its address once, themselves:\n'
            "1. Read the IP address on the printer's screen, under Settings > WLAN.\n"
            f'2. Run this in Terminal. It asks for the address twice and shows nothing while typing:\n   {SAVE_ADDRESS}\n'
            'Or run `python3 scripts/printer.py` in Terminal, which asks for it.')


# ---------------------------------------------------------------- the macOS keychain

def keychain(account):
    """A value saved under the name of this project, or None."""
    try:
        r = subprocess.run(['security', 'find-generic-password', '-s', environment.KEYCHAIN, '-a', account, '-w'],
                           capture_output=True, text=True)
    except OSError:     # no `security`: not a Mac
        return None
    return r.stdout.strip() or None


def remember(ip):
    """Keep the printer's address for next time."""
    if ip != keychain('printer-address'):
        try:
            subprocess.run(['security', 'add-generic-password', '-U', '-s', environment.KEYCHAIN, '-a', 'printer-address', '-w', ip],
                           capture_output=True, text=True)
        except OSError:
            pass


def ask_address(ask=input):
    """Ask in the terminal for the address and save it. True if one was saved."""
    try:
        ip = ask("Printer's IP address (on its screen under Settings > WLAN), or Enter to skip: ").strip()
    except (EOFError, KeyboardInterrupt):
        return False
    if not ip:
        return False
    if not (re.fullmatch(r'(\d{1,3}\.){3}\d{1,3}', ip) and PRIVATE.match(ip)):
        print('not saved: that is not an address on a home network, such as 192.168.1.50')
        return False
    remember(ip)
    return True


# ---------------------------------------------------------------- MQTT 3.1.1, only what is needed

def _str(s):
    b = s.encode(); return struct.pack('>H', len(b)) + b


def packet(kind, body):
    n, size = len(body), b''
    while True:
        n, d = divmod(n, 128)
        size += bytes([d | (128 if n else 0)])
        if not n:
            return bytes([kind]) + size + body


def read_packet(recv):
    """(type byte, body); recv(n) returns exactly n bytes."""
    kind, n, shift = recv(1)[0], 0, 0
    while True:
        b = recv(1)[0]
        n |= (b & 127) << shift; shift += 7
        if not b & 128:
            break
        if shift > 21:
            raise PrinterError('the printer sent a malformed message')
    return kind, recv(n) if n else b''


def fetch_status(sock, serial, code, timeout=15):
    """Log in on an open connection, ask for the full status, return the `print` object that holds the AMS."""
    end = time.monotonic() + timeout

    def recv(n):
        buf = b''
        while len(buf) < n:
            left = end - time.monotonic()
            if left <= 0:
                raise PrinterError('the printer did not send its status in time')
            sock.settimeout(left)
            try:
                d = sock.recv(n - len(buf))
            except (TimeoutError, socket.timeout):
                continue
            if not d:
                raise PrinterError('the printer closed the connection')
            buf += d
        return buf
    sock.sendall(packet(0x10, _str('MQTT') + bytes([4, 0xC2]) + struct.pack('>H', 60) + _str(f'gcode-optimizer-{os.getpid()}') + _str('bblp') + _str(code)))
    kind, body = read_packet(recv)
    if kind != 0x20 or len(body) < 2:
        raise PrinterError('the printer did not answer the login')
    if body[1] != 0:
        if body[1] in (4, 5):
            raise CodeProblem('the printer refused the access code; it may have changed')
        raise PrinterError(f'the printer refused the login (code {body[1]})')
    sock.sendall(packet(0x82, struct.pack('>H', 1) + _str(f'device/{serial}/report') + b'\0'))
    sock.sendall(packet(0x30, _str(f'device/{serial}/request') + json.dumps({'pushing': {'sequence_id': '0', 'command': 'pushall'}}).encode()))
    while True:
        kind, body = read_packet(recv)
        if kind >> 4 != 3:
            continue
        n = struct.unpack('>H', body[:2])[0]
        payload = body[2 + n + (2 if kind & 6 else 0):]
        try:
            msg = json.loads(payload)
        except ValueError:
            continue
        p = msg.get('print') if isinstance(msg, dict) else None
        if isinstance(p, dict) and isinstance(p.get('ams'), dict) and 'ams' in p['ams']:
            sock.sendall(packet(0xE0, b''))
            return p


# ---------------------------------------------------------------- what the status means

def in_slot(status, ams, tray):
    """Is there filament in this AMS slot? The slot has a sensor. None: the printer did not say."""
    bits = str((status.get('ams') or {}).get('tray_exist_bits') or '')
    return bool(int(bits, 16) >> (4 * ams + tray) & 1) if ams < 4 and re.fullmatch(r'[0-9A-Fa-f]{1,8}', bits) else None


def empty(status):
    """The AMS slots that hold nothing, going by their sensors."""
    n = sorted({int(a.get('id', 0)) for a in (status.get('ams') or {}).get('ams') or []})
    return [f'{chr(65 + a)}{t + 1}' for a in n if a < 4 for t in range(4) if in_slot(status, a, t) is False]


def slots(status):
    """[{slot, type, name, filament_id, colour, clear, tag, remain, weight, humidity}] for every slot that holds something.
    `tag`: the spool has Bambu's RFID tag, so the printer knows what it is. Without one, type, name and colour are only what
    somebody picked on the printer's screen, and type is '' if nobody did. The tag's number is private and stays here.
    `humidity` is the relative humidity (%) in the AMS that holds the spool. It is None for the external spool, and for an
    AMS that sends only its index from 1 to 5."""
    out = []

    def tray(label, t, humidity=None, there=None):
        if not isinstance(t, dict) or there is False or not (there or t.get('tray_type')):
            return
        c = re.sub(r'[^0-9A-Fa-f]', '', str(t.get('tray_color') or '')).upper().ljust(8, 'F')
        num = lambda k, d: int(float(t.get(k))) if re.fullmatch(r'-?\d+(\.\d+)?', str(t.get(k, ''))) else d
        out.append({'slot': label, 'type': t.get('tray_type') or '', 'name': t.get('tray_sub_brands') or t.get('tray_type') or '', 'tag': bool(str(t.get('tag_uid') or '').strip('0')), 'filament_id': t.get('tray_info_idx') or '',
                    'colour': '#' + c[:6], 'clear': int(c[6:8], 16) < 128, 'remain': num('remain', -1), 'weight': num('tray_weight', 0), 'humidity': humidity})
    for a in (status.get('ams') or {}).get('ams') or []:
        n = int(a.get('id', 0))
        raw = str(a.get('humidity_raw', ''))
        rh = float(raw) if re.fullmatch(r'\d{1,3}(\.\d+)?', raw) and 0 < float(raw) <= 100 else None
        for t in a.get('tray') or []:
            tray(f'{chr(65 + n)}{int(t.get("id", 0)) + 1}' if n < 26 else f'HT-{chr(65 + n - 128)}', t, rh, in_slot(status, n, int(t.get('id', 0))))
    ext = status.get('vir_slot') if isinstance(status.get('vir_slot'), list) else [status.get('vt_tray')]
    for i, t in enumerate(ext):
        tray('EXT' if i == 0 else f'EXT{i + 1}', t)
    return out


def heat(status):
    """Temperatures (°C) and fans (%) that the printer reports now. `layer` is None if it does not print."""
    def number(key):
        try:
            return float(status[key])
        except (KeyError, TypeError, ValueError):
            return None
    fan = lambda key: None if number(key) is None else round(number(key) / 15 * 100)      # the printer sends 0 to 15
    return {'chamber': number('chamber_temper'), 'plate': number('bed_temper'), 'nozzle': number('nozzle_temper'),
            'part_fan': fan('cooling_fan_speed'), 'aux_fan': fan('big_fan1_speed'), 'chamber_fan': fan('big_fan2_speed'),
            'layer': status.get('layer_num') if status.get('gcode_state') == 'RUNNING' else None}


def reading(status):
    d = re.fullmatch(r'\d+(\.\d+)?', str(status.get('nozzle_diameter', '')))
    return {'slots': slots(status), 'empty': empty(status), 'hotend': float(d.group()) if d else None, 'hotend_material': status.get('nozzle_type') or None,
            'state': status.get('gcode_state') or None, 'heat': heat(status)}


# ---------------------------------------------------------------- finding and reaching the printer

def access_code(source, serial, conf=CONF):
    if source == 'env':
        c = os.environ.get('BAMBU_ACCESS_CODE')
    elif source == 'keychain':
        c = keychain('printer-access-code')
    elif source == 'bambu-studio':
        try:
            with open(conf) as f:
                t = f.read()
            d = json.loads(t[:t.rfind('}') + 1])
        except (OSError, ValueError):
            d = {}
        c = next((d[k][serial] for k in ('user_access_code', 'access_code') if d.get(k, {}).get(serial)), None)
    else:
        c = None
    if not c:
        raise CodeProblem('its access code is not in the Mac keychain' if source == 'keychain' else f'its access code was not found; access_code_from is "{source}"')
    return c


def addresses(listen=6):
    """Where the printer may be: Bambu Studio's own connection, then the keychain, then its network announcement."""
    seen = set()
    out = subprocess.run(['lsof', '-nP', '-a', '-c', 'BambuStud', '-iTCP:8883', '-sTCP:ESTABLISHED'], capture_output=True, text=True).stdout
    for ip in re.findall(r'->([\d.]+):8883', out):
        if PRIVATE.match(ip) and ip not in seen:
            seen.add(ip); yield ip
    last = keychain('printer-address')
    if last and last not in seen:
        seen.add(last); yield last
    socks = []
    for port in (2021, 1990):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        try:
            s.bind(('', port))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton('239.255.255.250') + socket.inet_aton('0.0.0.0'))
            socks.append(s)
        except OSError:
            s.close()
    end = time.monotonic() + listen
    while socks and time.monotonic() < end:
        for s in select.select(socks, [], [], 0.5)[0]:
            b, a = s.recvfrom(4096)
            if b'bambulab' in b and a[0] not in seen:
                seen.add(a[0]); yield a[0]
    for s in socks:
        s.close()


def connect(ip, ca=CA, port=8883, tries=4):
    """(TLS socket, serial number). Fails unless the certificate is signed by Bambu Lab."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False          # the certificate names the serial number, not an address
    ctx.load_verify_locations(ca)
    for i in range(tries):              # the printer's Wi-Fi sleeps; the first packets often get lost
        try:
            raw = socket.create_connection((ip, port), 4); break
        except OSError as e:
            if i == tries - 1:
                why = f'no answer from the printer ({e.strerror or e})'
                if sys.platform == 'darwin' and e.errno == errno.EHOSTUNREACH:
                    why += ('. Check macOS System Settings > Privacy & Security > Local Network '
                            'for the app running the script, such as ChatGPT or Terminal')
                raise PrinterError(why)
            time.sleep(1)
    try:
        s = ctx.wrap_socket(raw)
    except (ssl.SSLError, OSError) as e:
        raw.close()
        raise PrinterError(f'what answered is not a Bambu Lab printer: {getattr(e, "verify_message", "") or e}')
    cn = next((v for rdn in s.getpeercert()['subject'] for k, v in rdn if k == 'commonName'), '')
    if not re.fullmatch(r'[0-9A-Za-z]{10,20}', cn):
        s.close(); raise PrinterError('the printer\'s certificate holds no serial number')
    return s, cn


def live(cfg, timeout=15):
    if cfg['access_code_from'] == 'off':
        raise PrinterError('reading the printer is turned off in config.toml')
    why = None
    for ip in addresses():
        try:
            s, serial = connect(ip)
        except PrinterError as e:
            why = str(e); continue
        remember(ip)        # it has proved it is a Bambu Lab printer
        with s:
            r = reading(fetch_status(s, serial, access_code(cfg['access_code_from'], serial), timeout))
        return r
    if why:
        raise PrinterError(why)
    raise AddressProblem('no printer found on this network, and no address is saved in the Mac keychain; is it on?')


def same(s, item, near=6):
    """Could this spool with a Bambu tag be this one from the inventory? `near`: how far apart the two colours may be."""
    if filaments.kind(s['type']) != filaments.kind(item['type']) or s['clear'] != item['clear']:
        return False
    if filaments.family(s['name']).removeprefix('Bambu ').lower() != filaments.family(item['name']).removeprefix('Bambu ').lower():
        return False
    if s['clear']:      # the printer gives transparent filament a meaningless colour, often black
        return True
    return min(filaments.delta(s['colour'], c) for c in item['colours']) < (20 if len(item['colours']) > 1 else near)


def ask_about(unknown):
    """What to ask the user about the slots in loaded()['unknown'], and how to note the answer."""
    k = unknown[0]['slot']
    return ('ask the user which filament is in ' + ', '.join(f"{u['slot']} ({u['why']})" for u in unknown) + '. There is no Bambu tag there, so the printer cannot know. '
            f'Then note the answer: python3 scripts/config.py loaded {k}=ID (without loaded and what follows, it lists the ids), or add --use {k}=ID for one print')


def loaded(cfg, read=live):
    """What is on the printer. A spool with Bambu's tag: what the printer says. Any other spool: what [loaded] in config.toml
    says, as the printer cannot know. An empty slot: the printer has a sensor there.
    Returns {'slots', 'unknown', 'hotend', 'plate', 'source', 'warnings', 'setup', 'heat'}. `unknown`: [{slot, why}], filament that only
    the user can name. `setup` is None, or what the user has to do so that the printer can be read. Slots that match the
    inventory carry its id. `heat` is the report of `heat()` or None."""
    mine = {k: filaments.spool(cfg['filaments'][i], k) if i else None for k, i in cfg['loaded']['slots'].items()}
    out = {'hotend': cfg['loaded']['hotend'], 'plate': cfg['loaded']['plate'], 'source': 'config.toml', 'warnings': [], 'setup': None, 'unknown': [], 'heat': None}
    if cfg['access_code_from'] == 'off':
        return dict(out, slots=[s for s in mine.values() if s])
    try:
        r = read(cfg)
    except PrinterError as e:
        out['warnings'].append(f'could not read the printer ({e}), so this relies on [loaded] in config.toml being up to date')
        if isinstance(e, CodeProblem):
            out['setup'] = setup(cfg['access_code_from'])
        elif isinstance(e, AddressProblem):
            out['setup'] = address_setup()
        return dict(out, slots=[s for s in mine.values() if s])
    slots, wrong = [], lambda k, m, but: out['warnings'].append(f'config.toml says {k} holds {filaments.title(m)}, but {but}')
    for s in r['slots']:
        k = s['slot']
        m = mine.pop(k, None)
        if s['tag']:
            match = m if m and same(s, m) else next((x for x in (filaments.spool(i, k) for i in cfg['filaments'].values()) if same(s, x)), None)
            # the tag of Silk Gold says #FFC600 and Bambu's shop #E5B03D, 7.7 apart: believe the config if nothing else fits
            match = match or (m if m and same(s, m, 8) else None)
            if match:       # the inventory knows more about it: the exact product, a note
                s = dict(match, remain=s['remain'], weight=s['weight'] or match['weight'], humidity=s['humidity'])
            if m and match is not m:
                wrong(k, m, f'the printer reports {filaments.title(s)}; used what the printer says')
        elif k.startswith('EXT'):       # nothing reads a tag there, and nothing senses a spool: only the config can know
            if not m:
                out['warnings'].append(f"the printer is set to {s['name']} on {k}, but nothing can check that and config.toml has no entry for it; left out")
                continue
            s = dict(m, humidity=s['humidity'])
        elif not m or m['name'].startswith('Bambu '):
            if m:
                wrong(k, m, 'a Bambu spool has a tag and this one has none')
            out['unknown'].append({'slot': k, 'why': f'set to {filaments.title(s)} on the printer' if s['type'] else 'not set on the printer'})
            continue
        else:
            if s['type'] and filaments.kind(s['type']) != filaments.kind(m['type']):
                out['warnings'].append(f"the printer is set to {s['type']} for {k}, but config.toml says {filaments.title(m)}: change the setting on the printer, or Bambu Studio cannot use the slot")
            s = dict(m, humidity=s['humidity'])
        slots.append(s)
    for k, m in mine.items():
        if m and k in r['empty']:
            wrong(k, m, 'the slot is empty')
        elif m:
            out['warnings'].append(f'the printer does not say if anything is in {k}; took {filaments.title(m)} from config.toml')
            slots.append(m)
    out['empty'] = r['empty']
    if out['hotend'] is None:
        out['hotend'] = r['hotend']
    elif r['hotend'] and r['hotend'] != out['hotend']:
        out['warnings'].append(f"config.toml says the {out['hotend']:g} mm hot end is fitted, but the printer is set to {r['hotend']:g} mm. Used {out['hotend']:g} mm; correct whichever is wrong before printing")
    return dict(out, slots=sorted(slots, key=lambda s: s['slot']), source='printer', heat=r.get('heat'))


def main():
    unknown = [x for x in sys.argv[1:] if x not in ('--json', '--save')]
    if unknown:
        print(__doc__); sys.exit(0 if unknown[0] in ('-h', '--help') else 2)
    try:
        cfg = config.load()
        r = loaded(cfg)
        if SAVE_ADDRESS in (r['setup'] or '') and sys.stdin.isatty() and '--json' not in sys.argv and ask_address():
            r = loaded(cfg)
    except config.ConfigError as e:
        sys.exit(str(e))
    if '--json' in sys.argv:
        print(json.dumps(r, indent=1)); return
    for w in r['warnings']:
        print('!', w)
    for s in r['slots']:
        print(f"{s['slot']:4s} {filaments.title(s):40s} {s['colour']}{' clear' if s['clear'] else ''}" + (f"  {s['remain']}% left" if s['remain'] >= 0 else '') + ('' if s.get('id') else '  (not in the inventory)'))
    print(f"hot end: {r['hotend'] or '?'} mm, plate: {r['plate'] or '?'}")
    h = r['heat']
    if h and h['chamber'] is not None:
        print(f"air in the printer: {h['chamber']:.0f} °C" + ('' if h['plate'] is None else f", plate {h['plate']:.0f} °C")
              + ('' if h['chamber_fan'] is None else f", chamber fan {h['chamber_fan']}%") + (f", layer {h['layer']}" if h['layer'] else ', no print'))
    if r['unknown']:
        print('\n' + ask_about(r['unknown']))
    if r['setup']:
        print('\n' + r['setup'])
    if '--save' in sys.argv:
        if r['source'] != 'printer':
            sys.exit('not saved: the printer was not read')
        new = {s['slot']: s['id'] for s in r['slots'] if s.get('id')} | {k: '' for k in r['empty'] if cfg['loaded']['slots'].get(k)}
        config.record(new)
        print('saved in config.toml: ' + ', '.join(f'{k} = {v or "empty"}' for k, v in new.items()))


if __name__ == '__main__':
    main()
