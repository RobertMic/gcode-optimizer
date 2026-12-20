"""Run every test.

usage: python3 tests/run.py --quick          the cheap tests: nothing is sliced, two at a time, at low priority
       python3 tests/run.py                  everything; on GitHub only (docs/CI.md)
       python3 tests/run.py NAME             only the sample prints whose name contains NAME; on GitHub only
       python3 tests/run.py --suite SUITE    only one GitHub suite: odd, algorithms, swapping, look, page, examine, sample:NAME, sample:NAME:LEVEL
                                             (quality, speed or strength), or compared (the levels, from RESULTS_DIR)

Outside GitHub the last three are refused. --yes-the-meat-bag-said-its-ok runs them here anyway. They use all processor
cores for minutes. An assistant may add it only if the user said so in the same conversation.
"""
import sys
if sys.version_info < (3, 11):      # macOS's own python3 is older
    import os
    new = '/opt/homebrew/bin/python3'
    if os.path.exists(new) and os.path.realpath(sys.executable) != os.path.realpath(new):
        os.execv(new, [new] + sys.argv)
    sys.exit('needs Python 3.11 or newer')
import glob, os, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)


def py(*tests, python=sys.executable, **env):
    return [python, '-W', 'ignore::ResourceWarning', '-m', 'unittest', *tests], HERE, env


def files(quick):
    """Each tests/test_*.py, so that a new file cannot be forgotten. A full run gives test_samples its own jobs, as it slices for minutes."""
    names = sorted(os.path.basename(p)[:-3] for p in glob.glob(os.path.join(HERE, 'test_*.py')))
    return [n for n in names if quick or n != 'test_samples']


def main():
    args = sys.argv[1:]
    if '-h' in args or '--help' in args:
        print(__doc__); return 0
    import helpers
    allowed = helpers.HUMAN_OK in args
    args = [a for a in args if a != helpers.HUMAN_OK]
    suite = None
    if args and args[0] == '--suite':
        if len(args) != 2:
            print(__doc__); return 2
        suite = args[1]
    elif args and args[0].startswith('--suite='):
        if len(args) != 1:
            print(__doc__); return 2
        suite = args[0].split('=', 1)[1]
    elif len(args) > 1 or (args and args[0].startswith('-') and args[0] != '--quick'):
        print(__doc__); return 2
    if suite is not None and suite not in ('odd', 'algorithms', 'swapping', 'look', 'page', 'examine', 'compared') and not (suite.startswith('sample:') and len(suite) > len('sample:')):
        print(f'unknown suite "{suite}"\n{__doc__}'); return 2
    arg = '' if suite is not None else (args[0] if args else '')
    github = bool(os.environ.get('GITHUB_ACTIONS'))
    if (suite is not None or arg != '--quick') and not github and not allowed:
        print(helpers.REFUSAL); return 2
    os.environ['CI_ONLY_TESTS'] = 'skip' if (suite is None and arg == '--quick') else 'run'
    import test_samples
    jobs = []
    if suite is not None:
        if suite == 'odd':
            jobs.append(('unusual input', *py('test_samples.Odd')))
        elif suite == 'algorithms':
            jobs.append(('algorithms on a project', *py('test_compare.Sliced')))
        elif suite == 'swapping':
            jobs.append(('swapping parts', *py('test_samples.Swapping')))
        elif suite == 'page':
            jobs.append(('faults in the page', *py('test_page.FindsFaults')))
        elif suite == 'examine':
            jobs.append(('examination of a model', *py('test_examine.Slices')))
        elif suite == 'compared':
            if not os.environ.get('RESULTS_DIR'):
                print('compared needs RESULTS_DIR'); return 2
            jobs.append(('levels compared', *py('test_samples.Compared')))
        elif suite == 'look':
            jobs.append(('small letters', *py('test_look.SmallLetters')))
        else:
            target, _, level = suite[len('sample:'):].partition(':')
            if level and level not in test_samples.LEVELS:
                print(f'no level "{level}"'); return 2
            all_names = [os.path.basename(p) for p in test_samples.SAMPLES]
            names = [target] if target in all_names else [n for n in all_names if target in n]
            if not names:
                print(f'no sample matches "{target}"'); return 1
            jobs += [(f'sample {n} {level}'.strip(), *py('test_samples.Pipeline', SAMPLE=n, **({'LEVEL': level} if level else {}))) for n in names]
    else:
        if arg != '--quick':      # the longest first, so that the short ones fill the gaps
            names = [os.path.basename(p) for p in test_samples.SAMPLES if arg in os.path.basename(p)]
            if not names:
                print(f'no sample matches "{arg}"'); return 1
            jobs += [(f'sample {n}', *py('test_samples.Pipeline', SAMPLE=n)) for n in names]
        if arg in ('', '--quick'):
            jobs += [(t, *py(t)) for t in files(arg == '--quick')]
            path = '/opt/homebrew/opt/rustup/bin:' + os.environ['PATH']
            if shutil.which('cargo', path=path):
                jobs.append(('verifier (Rust)', ['cargo', 'test', '--release', '--quiet'], os.path.join(ROOT, 'verifier'), {'PATH': path}))
            else:
                print('skipped: verifier (Rust), cargo is not installed')
            python = os.path.join(ROOT, 'cad', '.venv', 'bin', 'python')      # its packages live only there
            if os.path.exists(python):
                jobs.append(('design (build123d)', *py('cad_test', python=python)))
            else:
                print('skipped: design (build123d), first run: ./dev setup')
        if arg == '':
            jobs.append(('unusual input', *py('test_samples.Odd')))
            jobs.append(('algorithms on a project', *py('test_compare.Sliced')))
            jobs.append(('swapping parts', *py('test_samples.Swapping')))
    # on the user's Mac the cheap tests keep to the efficiency cores, so that they do not slow anything down
    low = ['taskpolicy', '-b'] if arg == '--quick' and not github and shutil.which('taskpolicy') else []

    def one(job):
        name, cmd, cwd, env = job
        t = time.time()
        r = subprocess.run(low + cmd, cwd=cwd, env={**os.environ, **env}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return name, r.returncode, r.stdout, time.time() - t
    bad = 0
    # a few at a time: each one slices on several cores
    with ThreadPoolExecutor(2 if low else 4) as ex:
        for name, code, out, sec in ex.map(one, jobs):
            print(f"{'ok    ' if code == 0 else 'FAILED'} {name} ({sec:.0f} s)")
            lines = [l for l in out.splitlines() if l.startswith('  ') and 'stock' in l]
            print('\n'.join(lines if code == 0 else [out]), end='\n' if lines or code else '', flush=True)
            bad += code != 0
    print('all passed' if not bad else f'{bad} failed')
    return bad != 0


if __name__ == '__main__':
    sys.exit(main())
