"""Slice a project, re-schedule it with gopt, check it with gbench, and package a .gcode.3mf that
opens in Bambu Studio ready to print.

usage: python3 make_print.py PROJECT.3mf OUT.gcode.3mf [--plate N] [--gopt "ARGS"] [--tip MM] [--strict]

Steps
  1. Bambu Studio CLI slices PROJECT.3mf and exports a sliced .gcode.3mf *without geometry* (--min-save).
     Bambu Studio only uses the G-code inside a 3MF when the file holds no models; with models in it,
     it opens as an ordinary project and slices again.
  2. gopt re-schedules the multi-colour layers (fewest filament changes, no nozzle collisions).
  3. gbench checks the result against the slicer's own G-code (the hard checks C1 to C10: collisions, machine
     and filament limits, every bead in the same place) and recomputes the M73 progress / time-left lines from its timeline.
  4. The G-code goes back into the package (with its MD5) and the package's time estimate is updated.
If gopt has nothing to gain, or any check fails, the slicer's own G-code is packaged instead
(--strict: stop instead).
"""
import argparse, hashlib, json, os, re, shutil, signal, subprocess, sys, tempfile, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, '..', 'verifier', 'target', 'release')
SLICE_TIMEOUT = 600
from environment import BINARY as BAMBU


class Failed(Exception):
    pass


def slicer_result(outdir, output=None, status=None):
    """Keep actionable parameter errors before the temporary slice directory disappears."""
    try:
        with open(os.path.join(outdir, 'result.json')) as f:
            result = json.load(f)
        if not isinstance(result, dict):
            result = {}
    except (OSError, ValueError):
        result = {}
    if result.get('return_code') == 0 and not status:
        return result
    if output is None:
        with open(os.path.join(outdir, 'log.txt'), errors='replace') as f:
            output = f.read()
    reason = str(result.get('error_string') or f'no usable result.json (process exit {status})').replace('%%', '%')
    details = []
    for line in output.splitlines():
        line = line.strip().replace('%%', '%')
        if re.search(r'password|access[_ -]?code|secret|token|_gcode\b|post_process', line, re.I):
            continue
        if re.match(r'[a-z][a-z_0-9]*:\s+\S', line) or re.search(r'\[error\]|\[fatal\]', line, re.I):
            line = re.split(r'\[(?:error|fatal)\]\s*', line, flags=re.I)[-1][:240]
            if line and line not in details and line not in reason:
                details.append(line)
    # Parameter explanations are more useful than unrelated library warnings.
    details.sort(key=lambda line: not re.match(r'[a-z]+_\w+:', line))
    message = ' '.join([str(reason)[:400], *details[:3]])
    if 'sparse_infill_pattern' in message and '100%' in message:
        message += ' Use alignedrectilinear for 100% infill or lower the density.'
    return dict(result, return_code=result.get('return_code') or status or -1, error_string=message)


def run_slicer(cmd, timeout=SLICE_TIMEOUT, **kw):
    """Run Bambu Studio with a hard timeout. On Linux a script starts it, so there its whole group is stopped.
    On the Mac it stays in our own group: Ctrl-C must reach it, also when a worker thread waits for it."""
    group = sys.platform.startswith('linux')
    p = subprocess.Popen(cmd, start_new_session=group, **kw)
    try:
        stdout, stderr = p.communicate(timeout=timeout)
    except BaseException:       # also Ctrl-C: nothing may go on slicing
        if group:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            p.kill()
        p.communicate()
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, stdout, stderr)


def slice_project(project, outdir, plate=1, export=None, timeout=SLICE_TIMEOUT):
    """Slice one plate with the Bambu Studio CLI; returns the path of its G-code."""
    cmd = [BAMBU, '--slice', str(plate), '--outputdir', outdir]
    if export:
        cmd += ['--min-save', '--export-3mf', export]
    with open(os.path.join(outdir, 'log.txt'), 'w') as log:
        try:
            run = run_slicer(cmd + [os.path.abspath(project)], timeout=timeout, stdout=log, stderr=subprocess.STDOUT)
        except subprocess.TimeoutExpired:
            raise Failed(f'Bambu Studio timed out after {timeout} s (plate {plate})')
    r = slicer_result(outdir, status=run.returncode)
    g = os.path.join(outdir, f'plate_{plate}.gcode')
    if r.get('return_code') != 0 or not os.path.exists(g):
        reason = r['error_string'] if r['return_code'] else f'no G-code generated for plate {plate}'
        raise Failed(f'Bambu Studio could not slice it (plate {plate}): {reason}')
    return g


def gbench(gcode, js, *args):
    p = subprocess.run([os.path.join(BIN, 'gbench'), gcode, '--json', js, *args], capture_output=True, text=True)
    if p.returncode not in (0, 1) or not os.path.exists(js):
        raise Failed(f'gbench failed on {gcode}: {p.stderr.strip()[-400:]}')
    return json.load(open(js)), p.stdout


def violations(report, base=None):
    """Broken limits; with `base`, only those that are new or more frequent than in the slicer's own file."""
    old = base['violation_counts'] if base else {}
    return {k: v for k, v in report['violation_counts'].items() if not k.endswith('clamped_by_firmware') and v > old.get(k, 0)}


COLLISIONS = ('C1', 'C2', 'C3', 'C4', 'C5', 'C6')     # these need no reference: nothing can excuse them


def failed(j, only=None):
    """The hard checks of a gbench result that failed, as {'C1 nozzle touches plastic': 'first position'}."""
    out = {}
    for c in j['checks']['checks']:
        if c['result'] == 'fail' and (only is None or c['check'] in only):
            f = next((x for x in c['findings'] if x['result'] == 'fail'), None)
            out[f"{c['check']} {c['name']}"] = f"{c['fails']} times" + (
                f", first in line {f['line']}, layer {f['layer']}: {f['kind']} {f['value']:.2f}, limit {f['limit']:.2f}" if f else '')
    return out


def tool_sequence(gcode):
    """Filaments in the order they are used (1-based), from the print's T commands."""
    seq, on = [], False
    for l in open(gcode, errors='replace'):
        on = on or l.startswith('; CHANGE_LAYER')
        m = re.match(r'T(\d+)\s*(;.*)?$', l.strip())
        if m and int(m.group(1)) < 64:
            t = int(m.group(1)) + 1
            if not seq or seq[-1] != t:
                seq.append(t)
    return seq


def tip_for(nozzle):
    return round(nozzle / 2 + 0.3, 2)


def reorder(src, work, tip=None, gopt='--smart-hop', log=print):
    """gopt, then every check. Returns (G-code to use, its report, gbench's result for the slicer's file, why not reordered or None)."""
    drawn = os.path.join(work, 'base.grid')     # the slicer's print, drawn once: the second gbench compares with it
    # The slicer's file is its own reference: a thin or cold place that Bambu Studio made is 'baseline', a collision is not.
    base, _ = gbench(src, os.path.join(work, 'base.json'), '--ref', src, '--ref-cache', drawn, *(('--tip', str(tip)) if tip else ()))
    if tip is None:
        nd = re.search(r'^; nozzle_diameter = ([\d.]+)', open(src, errors='replace').read(), re.M)
        tip = tip_for(float(nd.group(1)) if nd else 0.4)
    opt, final, js = (os.path.join(work, n) for n in ('opt.gcode', 'final.gcode', 'gbench.json'))
    try:
        g = subprocess.run([os.path.join(BIN, 'gopt'), src, opt, '--tip', str(tip)] + gopt.split(), capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return src, base['report'], base, 'the reordering search took too long'
    log(g.stderr.strip())
    if g.returncode != 0:
        os.remove(drawn)                        # large, and not needed without a second gbench
        return src, base['report'], base, (g.stderr.strip().splitlines() or ['gopt stopped'])[-1]
    j, text = gbench(opt, js, '--ref', src, '--ref-cache', drawn, '--limits', src, '--tip', str(tip), '--m73', final)
    os.remove(drawn)
    log(text.strip())
    bad = violations(j['report'], base['report']) or failed(j)
    if bad:
        why = f'reordered G-code failed the checks: {bad}'
    elif 'top colour 100.00%' not in text or any(float(x) > 0.05 for x in re.findall(r'misplaced ([0-9.]+)%', text)):
        why = 'reordered G-code does not place every bead where the slicer did'
    elif j['report']['total_s'] >= base['report']['total_s']:
        why = 'reordering did not save time'
    else:
        return final, j['report'], base, None
    return src, base['report'], base, why


def build(project, out, plate=1, gopt='--smart-hop', tip=None, strict=False, log=print, edit=None):
    """`edit(path)`: changes the slicer's G-code before everything else, see lock.py. Returns {'seconds', 'seconds_with_heating', 'slicer_seconds', 'reordered', 'why_not', 'changes', 'report', 'failed', 'gcode'}."""
    work = tempfile.mkdtemp(prefix='make_print_')
    try:
        src = slice_project(project, work, plate, 'sliced.gcode.3mf')
        if edit:
            edit(src)
        skel = os.path.join(work, 'sliced.gcode.3mf')
        final, rep, base, why = reorder(src, work, tip, gopt, log)
        hit = failed(base) if why else {}       # a reordered file passed every check; the slicer's own can still fail
        if why and strict:
            raise Failed(f'not packaged: {why}')
        data = open(final, 'rb').read()
        secs = int(round(rep['total_s']))
        heated = int(round(rep.get('total_with_heating_s', secs)))
        seq = tool_sequence(final)
        with zipfile.ZipFile(skel) as zi, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zo:
            if f'Metadata/plate_{plate}.gcode' not in zi.namelist():
                raise Failed('the sliced package holds no G-code')
            for it in zi.infolist():
                d = zi.read(it.filename)
                if it.filename == f'Metadata/plate_{plate}.gcode':
                    d = data
                elif it.filename == f'Metadata/plate_{plate}.gcode.md5':
                    d = hashlib.md5(data).hexdigest().upper().encode()
                elif it.filename == 'Metadata/slice_info.config' and not why:
                    # Bambu's own figure includes heating
                    d = re.sub(rb'(key="prediction" value=")\d+(")', rb'\g<1>' + str(heated).encode() + rb'\g<2>', d)
                elif it.filename == 'Metadata/filament_sequence.json' and not why:
                    fs = json.loads(d)
                    p = fs.get(f'plate_{plate}')
                    if p and 'sequence' in p:
                        p['sequence'] = seq
                        p['nozzle_sequence'] = [0] * len(seq)
                        d = json.dumps(fs, separators=(',', ':')).encode()
                zo.writestr(it, d)
        return {'seconds': secs, 'seconds_with_heating': heated,
                'slicer_seconds': int(round(base['report']['total_s'])), 'reordered': not why, 'why_not': why,
                'changes': max(0, len(seq) - 1), 'report': rep, 'failed': hit, 'gcode': data}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('project'); ap.add_argument('out')
    ap.add_argument('--plate', type=int, default=1)
    ap.add_argument('--gopt', default='--smart-hop', help='extra gopt arguments')
    ap.add_argument('--tip', help='nozzle tip radius for the collision check (default: from the nozzle size)')
    ap.add_argument('--strict', action='store_true', help='stop instead of packaging the slicer output when a check fails')
    a = ap.parse_args()
    try:
        r = build(a.project, a.out, a.plate, a.gopt, a.tip, a.strict)
    except Failed as e:
        sys.exit(str(e))
    open(re.sub(r'(\.gcode)?\.3mf$', '', a.out) + '.gcode', 'wb').write(r['gcode'])
    s = r['seconds']
    for check, where in r['failed'].items():
        print(f'WARNING: the file fails the check {check} ({where})', file=sys.stderr)
    print(f"wrote {a.out} (estimated {s // 3600}h{s % 3600 // 60:02d}m" + ('' if r['reordered'] else f"; slicer order kept: {r['why_not']}") + ')')


if __name__ == '__main__':
    main()
