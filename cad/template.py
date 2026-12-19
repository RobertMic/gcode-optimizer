"""Example for design.py: a tray with a round seat for a cup, and a drain hole. Copy it to projects/NAME.py and change it."""
from build123d import Axis, Box, Cylinder, Pos, chamfer, fillet

from design import guess      # noqa: F401  guess(72, 'what to measure') marks a value that nobody measured

PARAMS = dict(
    width=80, depth=70, height=8,
    cup_d=50, cup_h=60,         # the real cup
    clear=0.4,                  # gap around the cup, on each side
    seat=5,                     # how deep the cup sits
    drain_d=6,
)
SECTIONS = [('x', 0)]


def build(p):
    tray = Pos(0, 0, p.height / 2) * Box(p.width, p.depth, p.height)
    tray = fillet(tray.edges().filter_by(Axis.Z), 8)
    tray -= Pos(0, 0, p.height - p.seat / 2) * Cylinder(p.cup_d / 2 + p.clear, p.seat)
    tray = chamfer(tray.faces().sort_by(Axis.Z)[-1].edges(), 0.8)
    tray -= Cylinder(p.drain_d / 2, 4 * p.height)
    return {'tray': tray}


def others(p):
    return {'cup': Pos(0, 0, p.height - p.seat + p.cup_h / 2) * Cylinder(p.cup_d / 2, p.cup_h)}


def checks(p, parts, others, c):
    floor = p.height - p.seat
    c.size('outer size', parts.tray, p.width, p.depth, p.height)
    c.gap('cup rests on the seat', parts.tray, others.cup, at_most=0.01)
    c.moves('cup lifts out', others.cup, [parts.tray], [(0, 0, 0), (0, 0, p.seat + 5)])
    c.overlaps('cup cannot slide', Pos(2 * p.clear, 0, 0) * others.cup, parts.tray)
    c.empty_at('drain goes through', parts.tray, (0, 0, 0.1), (0, 0, floor - 0.1))
    c.solid_at('floor under the cup', parts.tray, (p.cup_d / 3, 0, floor / 2))
