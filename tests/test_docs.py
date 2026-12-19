"""The docs and skills must keep up with the code, and hold nothing private."""
import glob, os, re, unittest
import helpers
import printer
import run
import test_samples


def read(*p):
    with open(os.path.join(helpers.ROOT, *p), encoding='utf-8') as f:
        return f.read()


DOCS = sorted(os.path.relpath(p, helpers.ROOT) for pattern in ('*.md', 'docs/*.md', 'docs/findings/*.md', '.agents/skills/*/SKILL.md') for p in glob.glob(os.path.join(helpers.ROOT, pattern)))
SCRIPTS = sorted(os.path.basename(p) for p in glob.glob(os.path.join(helpers.ROOT, 'scripts', '*.py')))
CAD = sorted(os.path.basename(p) for p in glob.glob(os.path.join(helpers.ROOT, 'cad', '*.py')))


class Docs(unittest.TestCase):
    def test_every_option_is_in_the_cli_reference(self):
        cli = read('docs', 'CLI.md')
        for name in ['scripts/' + n for n in SCRIPTS] + ['cad/' + n for n in CAD] + ['dev']:
            for option in re.findall(r"add_argument\(\s*'(--[a-z][a-z0-9-]*)'", read(name)):
                self.assertIn(option, cli, f'{name} has {option}')

    def test_every_script_is_in_the_readme(self):
        readme = read('README.md')
        for name in SCRIPTS + CAD:
            self.assertIn(name, readme)

    def test_links_lead_somewhere(self):
        for doc in DOCS:
            for target in re.findall(r'\]\(([^)\s#]+)(?:#[^)]*)?\)', read(doc)):
                if '://' not in target:
                    self.assertTrue(os.path.exists(os.path.join(helpers.ROOT, os.path.dirname(doc), target)), f'{doc} links to {target}')

    def test_all_skills_are_found_by_both_kinds_of_assistant(self):
        for skill in ('optimize-3d-print', 'develop-gcode-optimizer', 'delegate-work', 'run-remote-job', 'design-3d-model'):
            self.assertTrue(os.path.samefile(os.path.join(helpers.ROOT, '.agents', 'skills', skill, 'SKILL.md'), os.path.join(helpers.ROOT, '.claude', 'skills', skill, 'SKILL.md')))

    def test_the_keychain_commands_are_the_ones_the_script_prints(self):
        for doc in DOCS:
            for command in re.findall(r'security add-generic-password[^\n`]*', read(doc)):
                self.assertIn(command.strip(), (printer.SAVE_CODE, printer.SAVE_ADDRESS), doc)
        self.assertIn(printer.SAVE_CODE, read('docs', 'CLI.md'))

    def test_every_class_that_slices_runs_on_github_only(self):
        for path in glob.glob(os.path.join(helpers.ROOT, 'tests', 'test_*.py')):
            with open(path, encoding='utf-8') as f:
                before = re.findall(r'(.*)\n@unittest\.skipUnless\(helpers\.BAMBU,', f.read())
            self.assertEqual(set(before) - {'@helpers.ci_only'}, set(), path)

    def test_each_test_file_runs(self):
        """tests/run.py finds test_*.py. Another name needs a job of its own there, or its tests never run."""
        self.assertIn('test_docs', run.files(False))
        for path in glob.glob(os.path.join(helpers.ROOT, 'tests', '**', '*.py'), recursive=True):
            name = os.path.relpath(path, os.path.join(helpers.ROOT, 'tests'))[:-3]
            with open(path, encoding='utf-8') as f:
                if re.search(r'^class \w+\(.*TestCase\)', f.read(), re.M) and name not in run.files(True):
                    self.assertIn(f"py('{name}", read('tests', 'run.py'), f'{name} does not run: name it test_*.py')

    def test_a_new_sample_needs_only_its_file(self):
        """CI finds tests/samples/*.3mf and *.stl. It would not see another type, and two with one name would write the same result."""
        names = [n for n in os.listdir(os.path.join(helpers.ROOT, 'tests', 'samples')) if not n.startswith('.')]
        for n in names:
            self.assertRegex(n, r'^[\w-]+\.(3mf|stl)$')
            self.assertEqual(sum(os.path.splitext(m)[0] == os.path.splitext(n)[0] for m in names), 1, f'two samples have the name of {n}')
            self.assertEqual([os.path.basename(p) for p in test_samples.samples(n)], [n])

    def test_jobs_by_hand_use_the_same_slicer(self):
        slicer = [re.findall(r'^  (BAMBU_\w+): (\S+)', read('.github', 'workflows', f), re.M) for f in ('tests.yml', 'job.yml')]
        self.assertEqual(len(slicer[0]), 3)
        self.assertEqual(*slicer)

    def test_each_slicing_class_has_a_job(self):
        """The full run is split into jobs: a class that no job runs would be left out without an error."""
        runner, workflow = read('tests', 'run.py'), read('.github', 'workflows', 'tests.yml')
        suites = dict(re.findall(r"suite == '(\w+)':\n(?:.*\n){0,2}?\s+jobs\.append\(\('[^']*', \*py\('([\w.]+)'", runner))
        suites = {c: s for s, c in suites.items()}
        jobs = re.search(r'suite: \[(.*)\]', workflow).group(1).split(', ')
        for path in glob.glob(os.path.join(helpers.ROOT, 'tests', 'test_*.py')):
            with open(path, encoding='utf-8') as f:
                for c in re.findall(r'@helpers\.ci_only\n(?:@.*\n)*class (\w+)', f.read()):
                    name = os.path.basename(path)[:-3] + '.' + c
                    if name != 'test_samples.Pipeline':         # one job per sample and level
                        self.assertIn(suites.get(name), jobs, f'{name} has no job in tests.yml')

    def test_nothing_private(self):
        """No mail address, home network address or printer serial number: the folder may be published."""
        private = re.compile(r'[\w.+-]+@[\w-]+\.[a-z]{2,}\b|\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b|\b00M[0-9A-Z]{12}\b')
        for doc in DOCS + ['config.toml', 'dev'] + ['scripts/' + n for n in SCRIPTS] + ['cad/' + n for n in CAD]:
            found = private.search(read(doc).replace('192.168.1.50', 'EXAMPLE'))      # the example in printer.py
            self.assertIsNone(found, f'{doc}: {found and found.group()[:3]}...')


if __name__ == '__main__':
    unittest.main()
