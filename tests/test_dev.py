"""./dev with real git repositories in a temporary folder and a pretend GitHub. No network, no Rust."""
import contextlib, importlib.machinery, importlib.util, io, json, os, re, shutil, subprocess, tempfile, unittest, zipfile
from unittest import mock
import helpers

loader = importlib.machinery.SourceFileLoader('dev', os.path.join(helpers.ROOT, 'dev'))
dev = importlib.util.module_from_spec(importlib.util.spec_from_loader('dev', loader))
with mock.patch('sys.dont_write_bytecode', True):
    loader.exec_module(dev)

SETUP = dev.setup       # the other tests replace it
ENV = {'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_SYSTEM': os.devnull, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't'}


class Dev(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """The repositories are made once; each test gets a copy."""
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.first = os.path.realpath(tmp.name)
        with mock.patch.dict(os.environ, ENV):
            self, main = cls(), os.path.join(cls.first, 'main')
            self.git(cls.first, 'init', '-q', '--bare', '-b', 'main', 'github.git')
            self.git(cls.first, 'clone', '-q', os.path.join(cls.first, 'github.git'), 'main')
            self.git(main, 'switch', '-q', '-c', 'main')
            for tracked in ('verifier/Cargo.toml', 'cad/pyproject.toml'):
                os.mkdir(os.path.join(main, os.path.dirname(tracked)))
                with open(os.path.join(main, tracked), 'w'):
                    pass
            self.commit(main, '.gitignore', '/.claude/worktrees/\n/projects/\n/verifier/target/\n/cad/.venv/\n__pycache__/\n')
            self.git(main, 'push', '-q', '-u', 'origin', 'main')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = os.path.realpath(tmp.name)
        self.github, self.main = os.path.join(self.top, 'github.git'), os.path.join(self.top, 'main')
        shutil.copytree(self.first, self.top, dirs_exist_ok=True)
        config = os.path.join(self.main, '.git', 'config')
        with open(config) as f:
            text = f.read()
        with open(config, 'w') as f:
            f.write(text.replace(self.first, self.top))
        self.runs, self.result, self.during, self.started, self.jobs = [], 'success', None, [], []
        self.built, self.secret, self.files = [], None, {}
        for p in (mock.patch.dict(os.environ, ENV), mock.patch.multiple(dev, REPO=self.main, POLL=0, APPEAR=0, gh=self.gh, setup=self.built.append), mock.patch('time.sleep')):
            p.start()
            self.addCleanup(p.stop)

    def git(self, cwd, *args):
        return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, folder, name, text='x\n'):
        with open(os.path.join(folder, name), 'w') as f:
            f.write(text)
        self.git(folder, 'add', '.')
        self.git(folder, 'commit', '-q', '-m', name)
        return self.git(folder, 'rev-parse', 'HEAD')

    def gh(self, *args, limit=60, data=None):
        """The answers of GitHub. A run starts with `workflow run` only: here no push starts one."""
        if args[:3] == ('workflow', 'run', 'job.yml'):
            branch, inputs = args[4], dict(a.split('=', 1) for a in args[6::2])
            self.jobs.append(inputs)
            self.sent = self.git(self.github, 'ls-tree', '-r', '--name-only', branch).split()
            if 'job/1.enc' in self.sent:
                self.sealed = subprocess.run(['git', 'show', f'{branch}:job/1.enc'], cwd=self.github, check=True, capture_output=True).stdout
            self.runs.insert(0, {'databaseId': len(self.runs) + 1, 'headSha': '', 'status': 'completed', 'conclusion': self.result, 'displayTitle': f"job {inputs['id']}", 'headBranch': branch})
            return f'https://example.com/runs/{len(self.runs)}'
        if args[:2] == ('run', 'download'):
            for m in json.loads(self.jobs[-1]['machines']):
                os.mkdir(os.path.join(args[4], f'out-{m}'))
                with open(os.path.join(args[4], f'out-{m}', 'job.json'), 'w') as f:
                    json.dump({'exit': 0, 'seconds': 5}, f)
                for n, text in self.files.items():
                    with open(os.path.join(args[4], f'out-{m}', n), 'w') as f:
                        f.write(text)
                if self.jobs[-1]['command'] == dev.SEALED:
                    self.run_sealed(os.path.join(args[4], f'out-{m}'), str(m))
            return ''
        if args[:2] == ('secret', 'list'):
            return 'JOB_KEY\t2026-01-01T00:00:00Z' if self.secret else ''
        if args[:2] == ('secret', 'set'):
            self.assertNotIn(data, args)
            self.secret = data
            return ''
        if args[0] == 'cache':
            return ''
        if args[:2] == ('workflow', 'run'):
            branch, only = args[4], args[6].removeprefix('only=')
            self.started.append(only)
            self.runs.insert(0, {'databaseId': len(self.runs) + 1, 'headSha': self.git(self.github, 'rev-parse', branch), 'status': 'completed', 'conclusion': self.result, 'displayTitle': f'tests: {only} @ {branch}'})
            return f'https://example.com/runs/{len(self.runs)}'
        if args[:2] == ('run', 'list'):
            sha = args[args.index('--commit') + 1] if '--commit' in args else None
            return json.dumps([r for r in self.runs if sha in (None, r['headSha'])])
        if '--log-failed' in args:
            return 'test\tstep\t2026-01-01T00:00:00.0Z the reason'
        if self.during:
            self.during, do = None, self.during
            do()
        run = next(r for r in self.runs if str(r['databaseId']) == args[2])
        return json.dumps({'status': run['status'], 'conclusion': run['conclusion'], 'url': 'URL', 'headBranch': run.get('headBranch', 'change')})

    def run_sealed(self, out, machine):
        """What GitHub does: the real script, with the secret."""
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, '1.enc'), 'wb') as f:
                f.write(self.sealed)
            r = subprocess.run(['bash', os.path.join(helpers.ROOT, '.github', 'sealed-job.sh')], cwd=d, capture_output=True, text=True,
                               env={**os.environ, 'COPYFILE_DISABLE': '1', 'IN': d, 'OUT': out, 'JOB_KEY': self.secret, 'MACHINE': machine})
        self.public = r.stdout + r.stderr

    def keychain(self):
        """A stand-in for `security`, which keeps one key in a file. The real keychain is never touched."""
        tools, self.kept = os.path.join(self.top, 'tools'), os.path.join(self.top, 'kept')
        os.mkdir(tools)
        with open(os.path.join(tools, 'security'), 'w') as f:
            f.write(f'#!/bin/sh\nif [ "$1" = -i ]; then sed "s/.* //" > "{self.kept}"; else cat "{self.kept}" 2>/dev/null || exit 44; fi\n')
        os.chmod(os.path.join(tools, 'security'), 0o755)
        p = mock.patch.dict(os.environ, {'PATH': tools + os.pathsep + os.environ['PATH']})
        p.start()
        self.addCleanup(p.stop)

    def key(self):
        with open(self.kept) as f:
            return f.read().strip()

    def test_setup_installs_everything(self):
        tools, log = os.path.join(self.top, 'bin'), os.path.join(self.top, 'log')
        os.mkdir(tools)
        for name in ('cargo', 'uv'):
            with open(os.path.join(tools, name), 'w') as f:
                f.write(f'#!/bin/sh\necho "$(basename "$PWD"): {name} $*" >> "{log}"\nexit ${{FAIL_{name}:-0}}\n')
            os.chmod(os.path.join(tools, name), 0o755)

        def ran(error=None, **env):
            open(log, 'w').close()
            with mock.patch.multiple(dev.environment, TOOLS=''), mock.patch.dict(os.environ, {'PATH': tools + ':/usr/bin:/bin', **env}), contextlib.redirect_stdout(io.StringIO()):
                if error:
                    self.assertRaisesRegex(dev.Stop, error, SETUP, self.main)
                else:
                    SETUP(self.main)
            with open(log) as f:
                return sorted(f.read().splitlines())
        both = ['cad: uv sync --locked --quiet', 'verifier: cargo build --release --quiet']
        self.assertEqual(ran(), both)
        self.assertEqual(ran('the design packages failed', FAIL_uv='1'), both)
        self.assertEqual(ran('Rust tools failed; the design packages failed', FAIL_uv='1', FAIL_cargo='1'), both)
        os.remove(os.path.join(tools, 'uv'))
        self.assertEqual(ran('uv is not installed'), both[1:])
        os.remove(os.path.join(self.main, 'cad', 'pyproject.toml'))
        self.assertEqual(ran(), both[1:])

    def test_test_sets_up_first(self):
        folder = self.new()
        self.built.clear()
        with mock.patch.object(dev.subprocess, 'run', return_value=mock.Mock(returncode=0, stdout='', stderr='')) as run, mock.patch.object(dev, 'pick', return_value=(folder, 'change')):
            run.side_effect = lambda *a, **k: self.assertEqual(self.built, [folder]) or mock.Mock(returncode=0)
            self.run_dev('test', 'change')
        self.assertEqual(run.call_args[0][0][1:], [os.path.join(folder, 'tests', 'run.py'), '--quick'])

    def run_dev(self, *args, code=0):
        out = io.StringIO()
        with mock.patch('sys.argv', ['dev', *args]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            got = dev.main()
        self.assertEqual(got or 0, code, out.getvalue())
        return out.getvalue()

    def new(self, name='change', file='a'):
        self.run_dev('new', name)
        folder = os.path.join(self.main, '.claude', 'worktrees', name)
        if file:
            self.commit(folder, file)
        return folder

    def on_github(self, branch):
        return subprocess.run(['git', 'rev-parse', '-q', '--verify', f'refs/heads/{branch}'], cwd=self.github, capture_output=True, text=True).stdout.strip()

    def someone_merges(self, name='other', text='x\n'):
        other = os.path.join(self.top, 'other')
        if not os.path.exists(other):
            self.git(self.top, 'clone', '-q', self.github, other)
        sha = self.commit(other, name, text)
        self.git(other, 'push', '-q', 'origin', 'main')
        return sha

    def test_new(self):
        self.someone_merges()
        folder = self.new(file=None)
        self.assertTrue(os.path.exists(os.path.join(folder, 'other')))      # from the latest main, not from the old checkout
        self.assertEqual(self.built, [folder])
        self.assertIn('exists already', self.run_dev('new', 'change', code=1))
        for bad in ('main', '../x', 'a b'):
            self.run_dev('new', bad, code=1)

    def test_merge_then_clean(self):
        folder = self.new()
        sha = self.git(folder, 'rev-parse', 'HEAD')
        self.run_dev('merge', 'change')
        self.assertEqual((self.on_github('main'), self.git(self.main, 'rev-parse', 'HEAD')), (sha, sha))
        self.assertEqual(self.built, [folder, self.main])
        self.assertFalse(os.path.exists(folder))
        self.assertEqual(self.git(self.main, 'branch', '--format=%(refname:short)'), 'main')
        self.assertEqual(self.on_github('change'), '')

    def test_merge_keeps_the_folder_you_are_in(self):
        folder = self.new()
        with contextlib.chdir(folder):
            self.assertIn('./dev clean change', self.run_dev('merge'))
        self.assertTrue(os.path.exists(folder))
        self.run_dev('clean', 'change')

    def test_merge_tests_again_if_main_moved(self):
        self.new()
        self.during = self.someone_merges
        self.run_dev('merge', 'change', '--keep')
        self.assertEqual(self.started, ['all', 'all'])
        self.assertEqual(self.git(self.github, 'log', '--format=%s', 'main').split(), ['a', 'other', '.gitignore'])
        self.assertEqual(self.runs[0]['headSha'], self.on_github('main'))

    def test_failed_tests_do_not_merge(self):
        self.new()
        self.result, before = 'failure', self.on_github('main')
        self.assertIn('the reason', self.run_dev('merge', 'change', code=1))
        self.run_dev('merge', 'change', code=1)
        self.assertEqual((self.on_github('main'), self.started), (before, ['all']))     # the second time it knew the result
        self.result = 'success'
        self.run_dev('ci', 'change', '--again')
        self.run_dev('merge', 'change')

    def test_a_partial_run_does_not_count(self):
        self.new()
        self.run_dev('ci', 'change', '--only', 'quick')
        self.assertEqual(self.started, ['quick'])
        self.run_dev('ci', 'change')
        self.assertEqual(self.started, ['quick', 'all'])

    def test_a_conflict_leaves_the_branch_as_it_was(self):
        folder = self.new(file='same')
        sha = self.git(folder, 'rev-parse', 'HEAD')
        self.someone_merges('same', 'y\n')
        self.assertIn('conflicts in same', self.run_dev('merge', 'change', code=1))
        self.assertEqual((self.git(folder, 'rev-parse', 'HEAD'), self.git(folder, 'status', '--porcelain')), (sha, ''))

    def test_a_refusal_of_github_stops_the_merge(self):
        self.new()
        hook = os.path.join(self.github, 'hooks', 'update')
        with open(hook, 'w') as f:
            f.write('#!/bin/sh\n[ "$1" != refs/heads/main ] || { echo "gate is expected"; exit 1; }\n')
        os.chmod(hook, 0o755)
        self.assertIn('gate is expected', self.run_dev('merge', 'change', code=1))
        self.assertEqual(self.started, ['all'])

    def test_nothing_private_or_uncommitted_is_pushed(self):
        folder = self.new()
        with open(os.path.join(folder, 'new'), 'w'):
            pass
        self.assertIn('uncommitted', self.run_dev('ci', 'change', code=1))
        os.remove(os.path.join(folder, 'new'))
        os.mkdir(os.path.join(folder, 'prints'))
        self.commit(folder, 'prints/x')
        self.assertIn('prints/x', self.run_dev('ci', 'change', code=1))
        self.git(folder, 'rm', '-q', 'prints/x')
        self.git(folder, 'commit', '-q', '-m', 'delete it: the first commit still has it')
        self.assertIn('prints/x', self.run_dev('ci', 'change', code=1))
        self.assertEqual(self.on_github('change'), '')

    def test_clean_never_loses_work(self):
        folder = self.new()
        self.assertIn('not in main', self.run_dev('clean', 'change', code=1))
        self.run_dev('merge', 'change', '--keep')
        for place, kept in (('verifier/target', False), ('cad/.venv', False), ('projects', True)):
            os.makedirs(os.path.join(folder, place))
            with open(os.path.join(folder, place, 'x'), 'w'):
                pass
            if kept:
                self.assertIn('projects/', self.run_dev('clean', 'change', code=1))
                os.remove(os.path.join(folder, place, 'x'))
        with contextlib.chdir(folder):
            self.assertIn('you are in', self.run_dev('clean', 'change', code=1))
        self.run_dev('clean', 'change')
        self.assertFalse(os.path.exists(folder))

    def test_clean_force(self):
        """--force deletes files that Git ignores, but no commit and no change that is in no commit."""
        folder = self.new()
        self.assertIn('not in main', self.run_dev('clean', 'change', '--force', code=1))
        self.run_dev('merge', 'change', '--keep')
        os.makedirs(os.path.join(folder, 'projects'))
        new = os.path.join(folder, 'new.txt')
        for path in (os.path.join(folder, 'projects', 'x'), new):
            with open(path, 'w'):
                pass
        self.assertIn('new.txt', self.run_dev('clean', 'change', '--force', code=1))
        os.remove(new)
        self.assertIn('--force', self.run_dev('clean', 'change', code=1))
        self.assertTrue(os.path.exists(os.path.join(folder, 'projects', 'x')))
        self.assertIn('projects/', self.run_dev('clean', 'change', '--force'))
        self.assertFalse(os.path.exists(folder))

    def test_the_main_checkout_is_not_a_change(self):
        with contextlib.chdir(self.main):
            self.run_dev('merge', code=1)
        self.run_dev('clean', 'main', code=1)

    def test_job(self):
        """A job sends the last commit and clean copies, starts no test, and leaves nothing on GitHub."""
        folder = self.new()
        before = self.git(folder, 'rev-parse', 'HEAD')
        model = os.path.join(helpers.ROOT, 'tests', 'samples', 'sign.3mf')
        out = self.run_dev('job', 'change', '--machines', '2', '--send', os.path.relpath(model), '--', 'cat "$IN/1.3mf" > "$OUT/x"')
        self.assertIn('out-1: exit 0, 5 s', out)
        self.assertEqual(self.jobs[0]['command'], 'cat "$IN/1.3mf" > "$OUT/x"')
        self.assertEqual(json.loads(self.jobs[0]['machines']), [0, 1])
        self.assertEqual(self.sent, ['.gitignore', 'a', 'cad/pyproject.toml', 'job/1.3mf', 'verifier/Cargo.toml'])
        self.assertEqual(self.started, [])
        self.assertTrue(os.path.exists(os.path.join(self.main, 'runs', 'jobs', self.jobs[0]['id'], 'out-0', 'job.json')))
        self.assertEqual(self.git(self.github, 'branch', '--format=%(refname:short)'), 'main')
        self.assertEqual((self.git(folder, 'rev-parse', 'HEAD'), self.git(folder, 'status', '--porcelain')), (before, ''))

    def test_job_later_and_failed(self):
        self.result = 'failure'
        out = self.run_dev('job', '--no-wait', '--', 'python3', 'x.py', 'a b')      # no worktree: the main checkout
        self.assertEqual(self.jobs[0]['command'], "python3 x.py 'a b'")
        self.assertIn('--get 1', out)
        self.assertTrue(self.on_github(f"job/{self.jobs[0]['id']}"))
        self.assertIn('results:', self.run_dev('job', '--get', '1', code=1))
        self.assertFalse(self.on_github(f"job/{self.jobs[0]['id']}"))

    def test_job_sends_nothing_private(self):
        secret = os.path.join(self.top, 'secret.enc')
        with open(secret, 'wb') as f:
            f.write(b'plain text')
        for args in (['--', 'cat projects/x.3mf'], ['--', 'cat ./runs/x'], ['--', f'ls {os.path.expanduser("~")}/x'], ['--send', secret, '--', 'true'],
                     ['--send', __file__, '--', 'true'], ['--send', secret, '--', 'cat secret.enc']):
            self.run_dev('job', *args, code=1)
        self.assertEqual((self.jobs, self.git(self.github, 'branch', '--format=%(refname:short)')), ([], 'main'))
        with open(secret, 'wb') as f:
            f.write(b'Salted__12345678')
        self.run_dev('job', '--send', secret, '--', 'true')
        self.assertIn('job/1.enc', self.sent)
        for args in ([], ['--get', '1', '--', 'true']):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.run_dev('job', *args)

    def test_examine(self):
        """It sends one model, shows the report of the job, also after a failed check, and says what changed."""
        self.new()
        model = os.path.join(helpers.ROOT, 'tests', 'samples', 'cup.stl')
        report = {'made_from': 'model', 'mode': 'fast', 'checks': {'failed': {}}, 'speed': {'seconds': 60}, 'setup': {}}
        old = os.path.join(self.top, 'old.json')
        with open(old, 'w') as f:
            json.dump(report, f)
        self.files = {'page.html': '<html>', 'examination.md': 'the report', 'examination.json': json.dumps({**report, 'speed': {'seconds': 90}})}
        self.result = 'failure'
        out = self.run_dev('examine', 'change', model, '--accurate', '--ref', old, '--', '--filament', 'Bambu ABS', code=1)
        self.assertEqual(self.jobs[0]['command'], """python3 scripts/examine.py "$IN/1.stl" --out "$OUT" --accurate -- --filament 'Bambu ABS'""")
        self.assertIn('job/1.stl', self.sent)
        self.assertIn('the report', out)
        page = re.search('page for a browser: (.*)', out)[1]
        self.assertTrue(os.path.exists(page), page)
        self.assertIn('time: 1m00s -> 1m30s (+50%)', out)

    def test_examine_sends_no_gcode(self):
        """G-code cannot be cleaned, so it goes only with --private. A file that is missing stops it before anything is sent."""
        sliced = os.path.join(self.top, 'a.gcode.3mf')
        with zipfile.ZipFile(sliced, 'w') as z:
            z.writestr('Metadata/plate_1.gcode', 'G1')
        self.assertIn('--private', self.run_dev('examine', sliced, code=1))
        self.assertIn('--private', self.run_dev('job', '--send', sliced, '--', 'true', code=1))
        self.run_dev('examine', os.path.join(helpers.ROOT, 'tests', 'samples', 'cup.stl'), '--ref', 'nothing', code=1)
        self.assertEqual(self.jobs, [])
        self.keychain()
        self.run_dev('key', '--new')
        self.run_dev('examine', '--private', '--no-wait', sliced)
        self.assertEqual((self.jobs[0]['command'], [f for f in self.sent if f.startswith('job/')]), ('.github/sealed-job.sh', ['job/1.enc']))

    def test_key(self):
        """The key goes to the keychain and to GitHub, and is never shown."""
        self.keychain()
        self.assertIn('keychain: no\nGitHub: no', self.run_dev('key', code=1))
        out = self.run_dev('key', '--new')
        first = self.key()
        self.assertRegex(first, '^[0-9a-f]{64}$')
        self.assertEqual(self.secret, first)
        self.run_dev('key', '--new', code=1)
        self.assertEqual(self.key(), first)
        out += self.run_dev('key', '--replace') + self.run_dev('key')
        self.assertNotEqual(self.key(), first)
        self.assertEqual(self.secret, self.key())
        for k in (first, self.key()):
            self.assertNotIn(k, out)

    def test_private_job(self):
        """Nothing of the files, the command and the results is public, and the results come back open."""
        self.keychain()
        note = os.path.join(self.top, 'Secret name.txt')
        with open(note, 'w') as f:
            f.write('secret words')
        job = ['job', '--private', '--machines', '2', '--send', note, '--', 'cat "$IN/1.txt" | tee "$OUT/copy-$MACHINE"; echo "key:$JOB_KEY:"']
        self.assertIn('./dev key', self.run_dev(*job, code=1))
        self.assertEqual(self.jobs, [])
        self.run_dev('key', '--new')
        out = self.run_dev(*job)
        self.assertEqual((self.jobs[0]['command'], self.sent), ('.github/sealed-job.sh', ['.gitignore', 'cad/pyproject.toml', 'job/1.enc', 'verifier/Cargo.toml']))
        self.assertTrue(self.sealed.startswith(b'Salted__'))
        self.assertEqual(self.public, '')
        self.assertNotIn(self.key(), out)
        folder = os.path.join(self.main, 'runs', 'jobs', self.jobs[0]['id'], 'out-1')
        self.assertEqual(sorted(os.listdir(folder)), ['copy-1', 'job.json', 'log.txt'])
        with open(os.path.join(folder, 'log.txt')) as f:
            self.assertEqual(f.read(), 'secret wordskey::\n')

    def test_private_job_with_another_key(self):
        self.keychain()
        self.run_dev('key', '--new')
        with mock.patch.object(dev.time, 'strftime', return_value='1'):
            self.run_dev('job', '--private', '--no-wait', '--', 'true')
        with open(self.kept, 'w') as f:
            f.write('other')
        self.assertIn('does not open result.enc of out-0', self.run_dev('job', '--get', '1', code=1))
        self.assertTrue(os.path.exists(os.path.join(self.main, 'runs', 'jobs', '1', 'out-0', 'result.enc')))

    def test_list(self):
        self.assertIn('no worktrees', self.run_dev('list'))
        self.new()
        self.assertIn('change: 1 commits, 0 behind main, 0 uncommitted files, GitHub: not tested', self.run_dev('list'))


if __name__ == '__main__':
    unittest.main()
