"""Reorder a window of multi-color layers so each color prints all of its layers in one go,
instead of cycling through every color on every layer. Cuts color changes.

Only safe when the colors in the window are separate raised islands sitting on a finished
surface (e.g. raised text/logos on a card): the nozzle later goes back down next to islands
that are already full height. Travels that pass near a finished island are lifted to SAFE_Z.

Usage: reorder.py in.gcode out.gcode FIRST_LAYER LAST_LAYER SAFE_Z [CLEARANCE_MM] [PASSES]
PASSES groups tools into passes, e.g. "1|2,3": all of T1 first, then T2 and T3 together
layer by layer (use this when two colors touch). Default: every tool is its own pass.
Built for Bambu Studio 2.x output for X1-series, prime tower OFF."""
import re, sys, math

src, dst, A, B, SAFE = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), float(sys.argv[5])
CLEAR = float(sys.argv[6]) if len(sys.argv) > 6 else 1.2   # nozzle tip radius + margin
BLOCK_RETRACT = 2.0      # Bambu X1 change blocks start/end with the filament 2.0 mm retracted
CELL = 0.25

L = open(src).read().split('\n')
if any(l.startswith('; FEATURE: Prime tower') for l in L):
    sys.exit('This file has a prime tower; slice with the prime tower off.')
starts = [i for i, l in enumerate(L) if l.startswith('; CHANGE_LAYER')]
ls = lambda n: starts[n - 1]
pre, post = L[:ls(A)], L[ls(B + 1):]
TOOL = re.compile(r'^T(\d+)\s*$')

def tool_in(lines):
    t = None
    for l in lines:
        m = TOOL.match(l)
        if m and int(m.group(1)) < 200: t = int(m.group(1))
    return t

tool = tool_in(pre)
layers = {}
for n in range(A, B + 1):
    body = L[ls(n):ls(n + 1)]
    h = next(i for i, l in enumerate(body) if l.startswith('M991'))
    header, rest = body[:h + 1], body[h + 1:]
    segs, cur, blk, t, i = [], [], None, tool, 0
    while i < len(rest):
        if rest[i].startswith('; filament end gcode'):
            segs.append([t, blk, cur])
            j = next(k for k in range(i, len(rest)) if rest[k].startswith('; filament start gcode'))
            blk = rest[i:j + 1]; t = tool_in(blk); cur = []; i = j + 1
            continue
        cur.append(rest[i]); i += 1
    segs.append([t, blk, cur])
    tool = t
    layers[n] = (header, float(next(x for x in header if x.startswith('; Z_HEIGHT')).split(':')[1]), segs)
end_tool = tool

def is_print(s): return bool(re.match(r'^G[123] .*[XY].*E[\d.]', s))
def has_print(lines): return any(is_print(l.split(';')[0].strip()) for l in lines)

order = []
for n in range(A, B + 1):
    for t, _, c in layers[n][2]:
        if has_print(c) and t not in order: order.append(t)
order.remove(end_tool); order.append(end_tool)    # keep the change after the window valid
if len(sys.argv) > 7:
    passes = [[int(t) for t in grp.split(',')] for grp in sys.argv[7].split('|')]
    assert sorted(sum(passes, [])) == sorted(order), f'passes must cover tools {order}'
else:
    passes = [[t] for t in order]
fm = next((l.split('=', 1)[1] for l in L if l.startswith('; flush_volumes_matrix')), '')
vals = {v.strip() for v in fm.split(',') if v.strip() not in ('0', '')}
if len(vals) > 1:
    print('WARNING: flush volumes differ between color pairs; reused change blocks keep their '
          'original flush amount, which may be wrong for the new color pair.')

# blocks available per target tool (first one seen in the window)
blocks = {}
for n in range(A, B + 1):
    for t, b, _ in layers[n][2]:
        if b is not None and t not in blocks: blocks[t] = b

# --- obstacle map of finished islands ---
obst = set(); R = int(CLEAR / CELL) + 1
def ext_points(lines):
    x = y = None; pts = []
    for l in lines:
        s = l.split(';')[0].strip()
        if not re.match(r'^G[123] ', s): continue
        mx, my, me = (re.search(k + r'([-\d.]+)', s) for k in 'XYE')
        nx = float(mx.group(1)) if mx else x; ny = float(my.group(1)) if my else y
        if me and float(me.group(1)) > 0 and None not in (x, nx):
            k = max(1, int(math.dist((x, y), (nx, ny)) / CELL))
            pts += [(x + (nx - x) * i / k, y + (ny - y) * i / k) for i in range(k + 1)]
        x, y = nx, ny
    return pts
def add_obstacles(pts):
    for px, py in pts:
        cx, cy = int(px // CELL), int(py // CELL)
        for dx in range(-R, R + 1):
            for dy in range(-R, R + 1):
                if (dx * dx + dy * dy) * CELL * CELL <= CLEAR * CLEAR: obst.add((cx + dx, cy + dy))
def hits(x0, y0, x1, y1):
    if not obst: return False
    if x0 is None: return True
    k = max(1, int(math.dist((x0, y0), (x1, y1)) / CELL))
    return any((int((x0 + (x1 - x0) * i / k) // CELL), int((y0 + (y1 - y0) * i / k) // CELL)) in obst for i in range(k + 1))

stats = dict(lifts=0, travels=0, kept=0, dropped=0)
def safe_travel(lines, z_layer):
    out = []; z = z_layer; x = y = None
    for l in lines:
        s = l.split(';')[0].strip()
        mx, my = re.search(r'X([-\d.]+)', s), re.search(r'Y([-\d.]+)', s)
        nx = float(mx.group(1)) if mx else x; ny = float(my.group(1)) if my else y
        travel = re.match(r'^G1 (?=.*[XY])(?!.*E)', s)
        if obst and re.match(r'^G[23] Z', s):       # spiral lift circles ~1 mm: make it straight
            z = max(z, SAFE); out.append(f'G1 Z{z:.3f} F1200 ; reorder: straight lift')
        elif travel and z < SAFE and hits(x, y, nx, ny):
            mz = re.search(r'Z([-\d.]+)', s)
            out += [f'G1 Z{SAFE:.3f} F1200 ; reorder: lift over finished island', re.sub(r'\s*Z[-\d.]+', '', s)]
            z = float(mz.group(1)) if mz else z_layer
            out.append(f'G1 Z{z:.3f} F1200 ; reorder: drop'); stats['lifts'] += 1
        else:
            if travel: stats['travels'] += 1
            mz = re.search(r'Z([-\d.]+)', s) if re.match(r'^G[0-3] ', s) else None
            if mz: z = float(mz.group(1))
            out.append(l)
        x, y = nx, ny
    return out

# --- retraction bookkeeping ---
state = {'R': 0.0}           # how far the filament is currently retracted (mm)
def track(lines):
    for l in lines:
        s = l.split(';')[0].strip()
        if not re.match(r'^G[0-3] ', s): continue
        me = re.search(r'E([-\d.]+)', s)
        if not me: continue
        e = float(me.group(1))
        if re.search(r'[XY]', s):
            if e < 0: state['R'] -= e         # wipe
            elif state['R'] <= 0.005: state['R'] = 0.0
            elif state['R'] > 0.005: sys.exit(f'extruding while retracted {state["R"]:.3f}: {l}')
        else:
            state['R'] = max(0.0, state['R'] - e)
def set_retract(target, out, why):
    d = round(target - state['R'], 5)
    if abs(d) > 1e-5:
        out.append(f'G1 E{-d:.5f} F1800 ; reorder: {why}')
        state['R'] = target
def leading_unretract(lines):
    u = 0.0
    for l in lines:
        s = l.split(';')[0].strip()
        if is_print(s): break
        me = re.match(r'^G1 E([-\d.]+)', s)
        if me: u += float(me.group(1))
    return u

out = list(pre); track(L[ls(A - 1):ls(A)])   # the layer before the window starts unretracted
seen, first, active = set(), True, tool_in(pre)
def layer_plan(P, n, is_last):
    here = [sg for sg in layers[n][2] if sg[0] in P and has_print(sg[2])]
    here.sort(key=lambda sg: (sg[0] != active, ))           # keep the loaded color first
    if is_last and n == B:
        here.sort(key=lambda sg: sg[0] == end_tool)          # finish on the original last color
    return here
for pi, P in enumerate(passes):
    pass_pts = []
    for n in range(A, B + 1):
        header, zl, segs = layers[n]
        for st, blk, content in layer_plan(P, n, pi == len(passes) - 1):
            t = st
            if n not in seen:
                seen.add(n)
                h = header if first else [x for x in header if not x.startswith('G1')]
                out += h; track(h); first = False
            out.append(f'; reorder: T{t} layer {n}')
            if t != active:
                b = blk if blk is not None else blocks[t]
                set_retract(BLOCK_RETRACT, out, 'retract before change')
                out += b; state['R'] = BLOCK_RETRACT; active = t; stats['kept'] += 1
            elif blk is not None:
                stats['dropped'] += 1
            set_retract(leading_unretract(content), out, 'match segment start')
            c = safe_travel(content, zl); out += c; track(c)
            pass_pts += ext_points(content)
    add_obstacles(pass_pts)
out += post; track(post[:next(i for i, l in enumerate(post) if l.startswith('; filament end gcode'))] if any(l.startswith('; filament end gcode') for l in post) else post[:200])
open(dst, 'w').write('\n'.join(out))
print(f"passes {passes}  changes kept {stats['kept']}  dropped {stats['dropped']}  "
      f"lifts added {stats['lifts']}  travels untouched {stats['travels']}  final retract {state['R']:.3f}")
