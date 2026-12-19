"""Run every test.

usage: python3 tests/run.py            everything (about three minutes)
       python3 tests/run.py --quick    without the sample prints (under a minute)
       python3 tests/run.py NAME       only the sample prints whose name contains NAME
"""
import sys
if sys.version_info < (3, 11):      # macOS's own python3 is older
    import os
    new = '/opt/homebrew/bin/python3'
    if os.path.exists(new) and os.path.realpath(sys.executable) != os.path.realpath(new):
        os.execv(new, [new] + sys.argv)
    sys.exit('needs Python 3.11 or newer')
import os, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)


def py(*tests, **env):
    return [sys.executable, '-W', 'ignore::ResourceWarning', '-m', 'unittest', *tests], HERE, env


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else ''
    if arg in ('-h', '--help'):
        print(__doc__); return 0
    import test_samples
    jobs = []
    if arg != '--quick':      # the longest first, so that the short ones fill the gaps
        names = [os.path.basename(p) for p in test_samples.SAMPLES if arg in os.path.basename(p)]
        if not names:
            print(f'no sample matches "{arg}"'); return 1
        jobs += [(f'sample {n}', *py('test_samples.Pipeline', SAMPLE=n)) for n in names]
    if arg in ('', '--quick'):
        jobs += [(t, *py(t)) for t in ('test_config', 'test_printer', 'test_filaments', 'test_tradeoff', 'test_swaps', 'test_models', 'test_preparation', 'test_look', 'test_docs')]
        path = '/opt/homebrew/opt/rustup/bin:' + os.environ['PATH']
        if shutil.which('cargo', path=path):
            jobs.append(('verifier (Rust)', ['cargo', 'test', '--release', '--quiet'], os.path.join(ROOT, 'verifier'), {'PATH': path}))
        else:
            print('skipped: verifier (Rust), cargo is not installed')
        jobs.append(('unusual input', *py('test_samples.Odd')))
        jobs.append(('swapping parts', *py('test_samples.Swapping')))

    def one(job):
        name, cmd, cwd, env = job
        t = time.time()
        r = subprocess.run(cmd, cwd=cwd, env={**os.environ, **env}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return name, r.returncode, r.stdout, time.time() - t
    bad = 0
    # a few at a time: each one slices on several cores
    with ThreadPoolExecutor(4) as ex:
        for name, code, out, sec in ex.map(one, jobs):
            print(f"{'ok    ' if code == 0 else 'FAILED'} {name} ({sec:.0f} s)")
            lines = [l for l in out.splitlines() if l.startswith('  ') and 'stock' in l]
            print('\n'.join(lines if code == 0 else [out]), end='\n' if lines or code else '', flush=True)
            bad += code != 0
    print('all passed' if not bad else f'{bad} failed')
    return bad != 0


if __name__ == '__main__':
    sys.exit(main())
