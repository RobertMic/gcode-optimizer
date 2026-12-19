"""Reorder the G-code Bambu Studio has just sliced, in place. Bambu Studio runs this itself after "Slice plate".

Set it once in Bambu Studio: Prepare > Process > Others > Post-processing scripts, one line:
  /opt/homebrew/bin/python3 /path/to/gcode-optimizer/scripts/bambu_hook.py     (the full path of this folder)

Bambu Studio appends the path of the sliced G-code, reloads the result into Preview, and sends that file
to the printer. It asks for permission the first time. If nothing can be gained, or any check fails, the
file is left exactly as Bambu Studio wrote it. What happened is added to runs/bambu_hook.log.

usage, by hand: python3 bambu_hook.py FILE.gcode        (changes FILE.gcode)
"""
import datetime, os, shutil, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_print import Failed, reorder

LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'runs', 'bambu_hook.log')


def main():
    path = sys.argv[-1]
    if len(sys.argv) < 2 or path in ('-h', '--help'):
        print(__doc__); return
    work = tempfile.mkdtemp(prefix='bambu_hook_')
    try:
        src = os.path.join(work, 'in.gcode')
        shutil.copyfile(path, src)
        final, rep, base, why = reorder(src, work, log=lambda s: None)
        if why:
            msg = f'unchanged: {why}'
        else:
            shutil.copyfile(final, path)
            msg = f"reordered: {base['report']['total_s'] / 60:.1f} -> {rep['total_s'] / 60:.1f} min, {base['report']['counts']['filament_changes']} -> {rep['counts']['filament_changes']} filament changes"
    except (Failed, OSError, ValueError, KeyError) as e:
        msg = f'unchanged: {e}'
    finally:
        shutil.rmtree(work, ignore_errors=True)
    try:
        open(LOG, 'a').write(f'{datetime.datetime.now():%Y-%m-%d %H:%M:%S}  {path}  {msg}\n')
    except OSError:
        pass


if __name__ == '__main__':
    main()
