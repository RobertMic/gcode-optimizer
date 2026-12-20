"""Which parts to swap on the printer for a better print, and how to ask for it.

autoprint.py always prepares the print for what is loaded. Then it looks at the rest of the inventory: other hot
ends, other spools, other plates. A swap is only suggested if the print gets better by more than the swap costs:
the minutes it takes (swap_minutes in config.toml) count as print time, and each part swapped has to be worth a
little on top (tradeoff.BOTHER). The user decides; whatever they decline stays as it is.

A spool in the wrong colour (filaments.suits) is never suggested, however well it prints. One that is already loaded
is used only if there is nothing better on the printer, and then the report says so.
"""
import math, re, shlex

import config
import filaments
import printers
from tradeoff import BOTHER, COLOUR

clamp = lambda x, a=0.0, b=1.0: max(a, min(b, x))

TOUGH = 13.8            # impact strength between layers of Bambu PLA Basic in kJ/m2, from its preset: the yardstick


class Declined:
    """What the user does not want to swap: 'all', 'hotend', 'plate', 'filament', a slot (A4), a filament id, a hot end size."""

    def __init__(self, words, cfg):
        self.words = {w.strip().lower() for x in words for w in x.split(',') if w.strip()}
        sizes = {f"{h['diameter']:g}" for h in cfg['hotends']}
        for w in sorted(self.words):
            if not (w in ('all', 'hotend', 'plate', 'filament') or w in sizes or w in cfg['filaments'] or printers.now().slot.fullmatch(w.upper())):
                raise config.ConfigError(f'--decline {w}: say all, hotend, plate, filament, a slot such as A4, a filament id or a hot end size')

    def _any(self, *w):
        return bool(self.words & {'all', *w})

    def hotend(self, size=None):
        return self._any('hotend', *([f'{size:g}'] if size else []))

    def plate(self):
        return self._any('plate')

    def filament(self, i=None):
        return self._any('filament', *([i] if i else []))

    def slot(self, s):
        return self._any('filament', s.lower())


class Model:
    """What the print asks of the filament: a colour per part (None: any), how much of each, the types it was made for.
    `drawn`: the colours the parts have in the model, which should stay apart even if the colours themselves do not matter."""

    def __init__(self, wanted, share, types=(), firm=False, drawn=None):
        self.drawn = list(drawn or wanted)
        self.wanted, self.share, self.types, self.firm = list(wanted), list(share), [t for t in types or [] if t], firm
        self.asked = {filaments.kind(t) for t in self.types}


# ---------------------------------------------------------------- how good a set of spools is

def colour_score(model, pick):
    return clamp(1 - filaments.colour_cost(model.wanted, pick, model.share, model.drawn) / 100)


def wrong(model, pick):
    """Which parts (indices) come out in a colour that does not pass for the one wanted."""
    return [i for i, (w, s) in enumerate(zip(model.wanted, pick)) if not filaments.suits(w, s)]


def merit(flow, bond, w):
    """What a filament's speed and strength are worth, in slider points."""
    return w['strength'] * 0.7 * bond - w['speed'] * 0.5 * math.log2(0.5 + 0.5 * 21 / max(0.1, flow))


def misfit(model, pick):
    return filaments.kind_cost(filaments.kind(pick[0]['type']), model.asked, model.firm) / 100


def _preset(s, hotend):
    try:
        return filaments.preset(filaments.usable(s, hotend))[0]
    except filaments.NoFilament:
        return filaments.preset(filaments.makeshift(s, hotend['diameter'])[0])[0]


def bond_score(model, pick, hotend):
    """How well layers hold together against PLA Basic, going by the impact strength in Bambu's presets."""
    f = lambda s: clamp((float(filaments.first(_preset(s, hotend).get('impact_strength_z', 10))) / TOUGH) ** 0.25, 0.5, 1)
    return sum(p * f(s) for p, s in zip(model.share, pick)) / sum(model.share)


def ams_slots(loaded, cfg):
    """Every AMS slot there is, going by the ones that were mentioned: if there is an A2, there are A1 to A4."""
    seen = {s['slot'] for s in loaded['slots']} | set(cfg['loaded']['slots'])
    return sorted({f'{s[0]}{i}' for s in seen if re.fullmatch('[A-Z][1-4]', s) for i in range(1, 5)} | {s for s in seen if s.startswith('HT-')})


ONE = Model([None], [1.0])


def weights(sliders):
    """(the sliders as weights, the unit that turns a colour cost into slider points as tradeoff.total counts them)"""
    w = {k: max(v, 1) / 100 for k, v in sliders.items()}
    return w, COLOUR * max(w.values()) / 100


def nearest(want, cfg, loaded):
    """The spool closest to a wanted colour among all that can be printed, loaded or on the shelf, and whether it passes
    for it. (None, False) if there are none. Support material is white, and is not a white filament."""
    def printable(s):
        for h in cfg['hotends']:
            try:
                return bool(filaments.usable(s, h, tuple(cfg['plates']), False))
            except filaments.NoFilament:
                pass
        return False
    have = [s for s in loaded['slots'] + [filaments.spool(i, '') for i in cfg['filaments'].values()] if printable(s)]
    s = min(have, key=lambda s: (not filaments.suits(want, s), filaments.mismatch(want, s)), default=None)
    return s, s is not None and filaments.suits(want, s)


# ---------------------------------------------------------------- choosing

def loaded_pick(model, slots, hotends, plate, sliders=None):
    """The best spools among those on the printer. Returns (choice of filaments.choose(), makeshift?): makeshift means
    that Bambu has no settings for this filament on this hot end. Raises NoFilament if nothing can be printed safely.
    `sliders`: what matters; without them only the colours and the kind count, then the speed."""
    why = []

    def able(cautious):
        ok = []
        for s in slots:
            reasons = []
            for h in hotends:
                try:
                    filaments.usable(s, h, (plate,), cautious); ok.append(s); break
                except filaments.NoFilament as e:
                    reasons.append(str(e))
            else:
                why.extend(r for r in reasons if r not in why)
        return ok

    def flow(s):
        return float(filaments.first(_preset(s, hotends[-1])['filament_max_volumetric_speed']))

    def good_for(s):
        return merit(flow(s), bond_score(ONE, [s], hotends[-1]), w) / unit
    if sliders:
        w, unit = weights(sliders)
    pick = lambda ok: filaments.choose(model.wanted, ok, model.types, model.share, flow, model.firm, model.drawn, good_for if sliders else None)
    good, any_ = able(True), able(False)
    # the user insists on a material that is loaded but has no settings here: try anyway, carefully
    insisted = [s for s in any_ if model.firm and filaments.kind(s['type']) in model.asked]
    if insisted and not any(filaments.kind(s['type']) in model.asked for s in good):
        return pick(insisted), True
    try:
        return pick(good), False
    except filaments.NoFilament:
        pass
    try:
        return pick(any_), True
    except filaments.NoFilament as e:
        raise filaments.NoFilament(f'{e}: ' + '; '.join(why) if why else str(e))


def wrong_plate(pick, hotends, plate, owned):
    """What to tell the user when one of these spools must not be printed on the loaded plate: which spool, and the plate
    to put on. None: the plate is right, or nobody knows which one is loaded. Only the user changes the plate."""
    def forbidden(s, x):
        found = []
        for h in hotends:
            for look in (filaments.find, filaments.makeshift):
                try:
                    found.append(filaments.preset(look(s, h['diameter'])[0])[0]); break
                except filaments.NoFilament:
                    pass
        return bool(found) and not any(filaments.plate_ok(p, x) for p in found)
    spools = list({filaments.title(s): s for s in pick}.values())
    bad = [filaments.title(s) for s in spools if forbidden(s, plate)]
    if not bad:
        return None
    good = [x for x in owned if not any(forbidden(s, x) for s in spools)]
    return f"{' and '.join(bad)} must not be printed on the {plate}, which is loaded. " + (
        f"Put on the {' or the '.join(good)} by hand, then run this again with --use 'plate={good[0]}'" if good
        else 'No other plate in the inventory is right: use another filament')


def why_not_asked(model, slots, hotend, plate):
    """Why the loaded spools of the kind that the user asked for cannot be used on this hot end and plate."""
    why = []
    for s in slots:
        if s.get('type') and filaments.kind(s['type']) in model.asked:
            try:
                filaments.usable(s, hotend, (plate,))
            except filaments.NoFilament as e:
                why.append(str(e))
    return list(dict.fromkeys(why))


def best_pick(model, loaded, cfg, hotend, sliders, no, before=None, typical_s=3600.0):
    """The best spools for this hot end among the loaded ones and the shelf, weighing colours, kind, speed and strength
    against the bother of changing spools. Returns (pick, plate) or None. Spools to load carry 'new': True and the slot
    to put them in. `before`: the pick without swaps, so that a better white goes where the other white was."""
    have = [dict(s, new=False) for s in loaded['slots']]
    ids = {s.get('id') for s in have if s['slot'] == 'EXT' or filaments.in_ams(s)}       # one in the wrong place can be moved
    shelf = [] if no.filament() else [dict(filaments.spool(i, ''), new=True) for k, i in cfg['filaments'].items() if k not in ids and not no.filament(k)]
    plates = [loaded['plate']] + ([] if no.plate() else [p for p in cfg['plates'] if p != loaded['plate']])
    ok = []
    for s in have + shelf:
        try:
            ok.append((s, filaments.preset(filaments.usable(s, hotend, plates))[0]))
        except filaments.NoFilament:
            pass
    n, slots = len(model.wanted), ams_slots(loaded, cfg)
    w, unit = weights(sliders)
    top = max(w.values())
    best = None
    for k in sorted({filaments.kind(s['type']) for s, _ in ok}):
        group = [(s, p) for s, p in ok if filaments.kind(s['type']) == k and (n == 1 or filaments.in_ams(s) and not s['slot'].startswith('EXT'))]
        if not group:
            continue

        def extra(pick):
            """Everything but the colours, in colour-cost units. None: there is no room for these spools."""
            used = set(pick)
            new = [group[i][0] for i in used if group[i][0]['new']]
            off = [group[i][0] for i, c in zip(pick, model.wanted) if not filaments.suits(c, group[i][0])]
            if any(s['new'] for s in off):
                return None         # nobody should fetch a black spool for a white box
            taken = {group[i][0]['slot'] for i in used if not group[i][0]['new']}
            free = [x for x in slots if x not in taken and not no.slot(x)]
            outside = [s for s in new if not filaments.in_ams(s) or not slots]
            if len(new) - len(outside) > len(free) or len(outside) > 1 or outside and no.slot('EXT'):
                return None
            if not any(all(filaments.plate_ok(group[i][1], x) for i in used) for x in plates):
                return None
            flow = sum(model.share) / sum(p / max(0.1, float(filaments.first(group[i][1]['filament_max_volumetric_speed']))) for i, p in zip(pick, model.share))
            t = (typical_s * (0.5 + 0.5 * 21 / flow) + 60 * cfg['swap_minutes']['filament'] * len(new)) / typical_s
            bond = sum(p * clamp((float(filaments.first(group[i][1].get('impact_strength_z', 10))) / TOUGH) ** 0.25, 0.5, 1) for i, p in zip(pick, model.share)) / sum(model.share)
            return (top * BOTHER * len(new) + w['speed'] * 0.5 * math.log2(t) - w['strength'] * 0.7 * bond) / unit + filaments.WRONG_COST * len(off)
        pick, cost = filaments.assign(model.wanted, [s for s, _ in group], model.share, extra, model.drawn)
        if not math.isfinite(cost):
            continue
        cost += top * filaments.kind_cost(k, model.asked, model.firm) / 100 / unit
        if best is None or cost < best[0]:
            best = (cost, [group[i] for i in pick])
    if not best:
        return None
    plate = next(x for x in plates if all(filaments.plate_ok(p, x) for _, p in best[1]))
    return place([s for s, _ in best[1]], have, slots, no, before), plate


def place(pick, have, slots, no, before=None):
    """Give every spool from the shelf a slot: the one that printed this colour so far, then an empty one, then any not needed."""
    full = {s['slot']: filaments.title(s) for s in have}
    kept = {s['slot'] for s in pick if not s['new']}
    free = [x for x in slots if x not in kept and not no.slot(x)]
    given = {}

    def give(s, slot):
        if slot in free:
            free.remove(slot)
        given[s['id']] = dict(s, slot=slot, replaces=full.get(slot))
    new = [(i, s) for i, s in enumerate(pick) if s['new']]
    for i, s in new:
        if s['id'] not in given and filaments.in_ams(s) and before and before[i]['slot'] in free:
            give(s, before[i]['slot'])
    for i, s in new:
        if s['id'] not in given:
            give(s, 'EXT' if not filaments.in_ams(s) or not slots else next((x for x in free if x not in full), free[0] if free else 'EXT'))
    return [given[s['id']] if s['new'] else s for s in pick]


# ---------------------------------------------------------------- asking

def changes(pick, hotend, plate, loaded, minutes):
    """What differs from the printer as it is: [{'use', 'part', 'from', 'to', 'minutes'}]. `use` is the value for --use."""
    out = []
    if loaded['hotend'] and hotend != loaded['hotend']:
        out.append({'use': f'hotend={hotend:g}', 'part': 'hot end', 'from': f"{loaded['hotend']:g} mm", 'to': f'{hotend:g} mm', 'minutes': minutes['hotend']})
    if plate != loaded['plate'] and loaded['plate']:
        out.append({'use': f'plate={plate}', 'part': 'plate', 'from': loaded['plate'], 'to': plate, 'minutes': minutes['plate']})
    for s in {s['slot']: s for s in pick if s.get('new')}.values():
        where = 'external spool' if s['slot'] == 'EXT' else f"slot {s['slot']}"
        out.append({'use': f"{s['slot']}={s['id']}", 'part': where, 'from': s.get('replaces') or 'empty', 'to': filaments.title(s), 'minutes': minutes['filament']})
    return out


def why_spool(slot, model, pick, before, hotend):
    """In words, what a new spool is good for."""
    if not before:
        return 'nothing that is loaded can print this'
    out, speed = [], lambda s: float(filaments.first(_preset(s, hotend)['filament_max_volumetric_speed']))
    for w, s, old in zip(model.wanted, pick, before):
        if s['slot'] != slot or not s.get('new'):
            continue
        a, b = filaments.kind(old['type']), filaments.kind(s['type'])
        if a != b:
            out.append(f'{b} instead of {a}' + (', as asked' if b in model.asked else ''))
        if w and filaments.mismatch(w, old) - filaments.mismatch(w, s) > 5:
            out.append(f"the {filaments.called(w)} parts come out {s['color'] or s['colour']} instead of {old.get('color') or ('clear' if old['clear'] else old['colour'])}")
        if speed(s) > 1.1 * speed(old):
            out.append(f'it can be printed faster ({speed(s):g} instead of {speed(old):g} mm³/s)')
    return '; '.join(dict.fromkeys(out)) or 'a better match overall'


def command(argv, use, decline=('all',)):
    """The command line that was run, with these parts swapped in and no more questions."""
    keep, skip = [], False
    for x in argv:
        if skip:
            skip = False
        elif x in ('--use', '--decline'):
            skip = True
        elif x != '--open' and not x.startswith(('--use=', '--decline=')):
            keep.append(x)
    more = (['--use', ','.join(use)] if use else []) + ['--decline', ','.join(decline), '--open']
    return 'python3 scripts/autoprint.py ' + shlex.join(keep + more)


def steps(parts):
    """What to do by hand for these changes, in order."""
    out = []
    for c in parts:
        key, _, _ = c['use'].partition('=')
        if key == 'hotend':
            out.append(f"Fit the {c['to']} hot end, then set the new size on the printer's screen")
        elif key == 'plate':
            out.append(f"Put on the {c['to']}")
        else:
            out.append(f"Load {c['to']} " + ('on the external spool holder' if key == 'EXT' else f'in slot {key}') + (f" (now: {c['from']})" if c['from'] != 'empty' else ''))
    return out
