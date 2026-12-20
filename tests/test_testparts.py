"""The test parts are closed bodies of the right size, and each test file runs."""
import glob, os, tempfile, unittest
import helpers
import models
import run
import testparts


class Parts(unittest.TestCase):
    def test_each_part_is_closed_and_has_its_size(self):
        size = {'card': (180, 65, 0.8), 'tower': (5, 5, 10), 'sag': (93.4, 32, 11.2), 'strings': (58, 12, 20), 'bar': (100, 20, 14)}
        self.assertEqual(set(size), set(testparts.PARTS))
        with tempfile.TemporaryDirectory() as d:
            for name, (make, _) in testparts.PARTS.items():
                path = os.path.join(d, name + '.stl')
                with open(path, 'wb') as f:
                    f.write(testparts.stl(make()))
                vs, fs = models.read_stl(path)[:2]
                self.assertEqual(models.open_edges(fs), 0, name)
                for i in range(3):
                    self.assertAlmostEqual(max(v[i] for v in vs) - min(v[i] for v in vs), size[name][i], 1, name)

    def test_the_faces_point_out(self):
        def volume(ts):
            return sum(a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0]) for a, b, c in ts) / 6
        self.assertAlmostEqual(volume(testparts.box(0, 0, 0, 2, 3, 4)), 24)
        self.assertAlmostEqual(volume(testparts.lean(0, 0, 12, 0, 8, 4, 45)), 384)
        self.assertAlmostEqual(volume(testparts.holed(0, 0, 20, 10, 0, 6)), 6 * (400 - 78.4), delta=2)


class Files(unittest.TestCase):
    def test_each_test_file_runs(self):
        there = {os.path.basename(p)[:-3] for p in glob.glob(os.path.join(helpers.ROOT, 'tests', 'test_*.py'))}
        self.assertEqual(set(run.files()) | set(run.ONLY_SUITES), there)
        self.assertIn('test_testparts', run.files())
        with open(os.path.join(helpers.ROOT, '.github', 'workflows', 'tests.yml'), encoding='utf-8') as f:
            workflow = f.read()
        for name in run.ONLY_SUITES:       # these have their own jobs
            self.assertEqual(name, 'test_samples')
            self.assertIn('--suite "sample:', workflow)


if __name__ == '__main__':
    unittest.main()
