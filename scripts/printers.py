"""What each type of printer can do: printers/*.json, one file for each type. Each group of values names its source.

`[printer] model` in config.toml selects the printer: config.load() does it. Before that, the first file applies, the
Bambu Lab X1 Carbon. verifier/src/printers.rs reads the same files for gbench and gopt.
"""
import functools, glob, json, os, re

FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'printers')
FIRST = 'Bambu Lab X1 Carbon'


class UnknownPrinter(Exception):
    pass


class Printer:
    def __init__(self, data):
        self.data = data
        self.name, self.short = data['name'], data['short']
        self.hotends = {h['diameter']: h for h in data['hotends']['list']}
        self.sizes = tuple(sorted(self.hotends))
        self.plates = tuple(data['plates']['list'])
        self.slot = re.compile(data['slots']['pattern'])
        self.bed = tuple(data['space']['size'][:2])
        self.model_size = tuple(data['space']['model'])     # the largest model that we accept
        self.excluded = tuple(data['space']['excluded'])    # x0, y0, x1, y1: the corner where nothing can be printed
        self.max_speed = min(data['motion']['speed'][:2])
        self.max_accel = min(data['motion']['acceleration'][:2])

    def machine(self, nozzle):
        """The name of the machine profile in Bambu Studio."""
        return self.hotends[nozzle]['machine']

    def process(self, nozzle):
        """The name of the default process profile."""
        return self.hotends[nozzle]['process']

    def fits(self, size):
        return all(a <= b for a, b in zip(size, self.model_size))


@functools.lru_cache(None)
def known():
    """{name: Printer}"""
    found = {}
    for path in sorted(glob.glob(os.path.join(FOLDER, '*.json'))):
        with open(path, encoding='utf-8') as f:
            p = Printer(json.load(f))
        found[p.name] = p
    return found


def find(name):
    """We never use the data of one printer for another one."""
    if name not in known():
        raise UnknownPrinter(f'there is no data for the printer "{name}"; printers/ has: ' + ', '.join(known()))
    return known()[name]


_now = FIRST


def select(name):
    global _now
    _now = find(name).name


def now():
    """The printer that config.toml names."""
    return find(_now)
