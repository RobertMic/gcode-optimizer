"""What must be true on the simulation page in a browser. tests/test_page.py runs it on the page, and on copies of the page with a fault."""
import math, re

# For each pixel of the 3D picture: its colour and the bead that the mouse finds there. Then the rules that join them to the data.
PROBE = '''(() => {
  beadAt(1, 1); render()
  const c = $('gl'), w = c.width, h = c.height, seen = new Uint8Array(w * h * 4), id = new Uint8Array(w * h * 4)
  gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, seen)
  gl.bindFramebuffer(gl.FRAMEBUFFER, pickBuffer); gl.viewport(0, 0, w, h); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT)
  gl.uniform1i(uniform.pick, 1); beads(); gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, id); gl.uniform1i(uniform.pick, 0); gl.bindFramebuffer(gl.FRAMEBUFFER, null)
  const back = rgb(css('--surface')).map(v => v * 255), N = H.unknown, o = {w, h, beads: 0, missing: 0, wrong: 0, checked: 0, kinds: {}, low: 1e9, high: -1, layers: [1e9, -1], at: null}
  const ends = {left: [1e9], right: [-1], bottom: [1e9], top: [-1]}, rows = []
  const bead = k => id[k] + id[k + 1] * 256 + id[k + 2] * 65536 + id[k + 3] * 16777216 - 1
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const k = 4 * (y * w + x), i = bead(k)
    if (i < 0) continue
    o.beads++; o.low = Math.min(o.low, i); o.high = Math.max(o.high, i); o.layers = [Math.min(o.layers[0], col.layer[i]), Math.max(o.layers[1], col.layer[i])]
    if (x < ends.left[0]) ends.left = [x, i]; if (x > ends.right[0]) ends.right = [x, i]
    if (y < ends.bottom[0]) ends.bottom = [y, i]; if (y > ends.top[0]) ends.top = [y, i]
    const same = [4, -4, 4 * w, -4 * w].every(d => k + d >= 0 && k + d < id.length && bead(k + d) === i)
    const [r, g, b] = seen.subarray(k, k + 3)
    if (!same) continue                       // an edge has a mixed colour
    if (back.every((v, j) => Math.abs(v - [r, g, b][j]) < 3)) o.missing++
    if (!o.at || Math.hypot(x - w / 2, y - h / 2) < Math.hypot(o.at[0] - w / 2, h - 1 - o.at[1] - h / 2)) o.at = [x, h - 1 - y, i]
    let want = null
    const up = [col.lift[2 * i], col.lift[2 * i + 1]], t = col.temperature[i], e = col.wall[i], lift = L.lift * 1000, wall = L.wall * 1000
    if (mode === 'temperature') want = t === N ? 'grey' : t > L.temperature * 10 ? 'red' : 'blue'
    if (mode === 'lift') want = up[0] === N && up[1] === N ? 'grey' : up.includes(N) ? null : Math.min(...up) > lift * 1.02 ? 'red' : Math.max(...up) < lift * .98 ? 'blue' : null
    if (mode === 'wall') want = e === N ? 'grey' : e < -wall ? 'red' : e > wall ? 'blue' : null
    if (!want) continue
    const is = r > b + 30 ? 'red' : b > r + 8 ? 'blue' : 'grey'
    o.checked++; o.kinds[want] = (o.kinds[want] ?? 0) + 1; if (is !== want) o.wrong++
    if (mode === 'temperature' && want === 'blue') rows.push([t, r + g + b])
  }
  const mean = j => rows.reduce((s, q) => s + q[j], 0) / rows.length, a = mean(0), b = mean(1), sum = f => rows.reduce((s, q) => s + f(q[0] - a, q[1] - b), 0)
  o.darker = rows.length ? -sum((x, y) => x * y) / Math.sqrt(sum(x => x * x) * sum((_, y) => y * y)) : null
  for (const k in ends) o[k] = [ends[k][0], ...(ends[k][1] >= 0 ? col.place.subarray(6 * ends[k][1], 6 * ends[k][1] + 6) : [])]
  return o
})()'''
FRAMES = 'new Promise(f => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(f))))'      # the page has seen the new size
READY = 'n && gl && $("message").hidden'
NO_3D = 'const old = HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext = function (k, ...a) { return k === "webgl2" ? null : old.call(this, k, ...a) }'
TITLES = {'temperature': 'Mean temperature below the new beads of each layer', 'lift': 'Largest movement up in each layer',
          'wall': 'Largest error of the visible walls in each layer', 'filament': 'Time of each layer'}


class Enough(Exception):
    """One problem is sufficient."""


def problems(b, path, data, columns, first_only=False):
    """Use the page as a person does. Returns what is wrong, in words. With first_only it stops at the first problem."""
    bad = []
    try:
        look(b, path, data, columns, bad, first_only)
    except (Enough, TimeoutError, RuntimeError) as e:
        if not isinstance(e, Enough):
            bad.append(f'the page stopped the test: {e}')
    return bad


def layer_values(mode, columns, a, e, unknown):
    """What the chart must show for the beads a to e, from the data and not from the page."""
    if mode == 'lift':
        v = [v for v in columns['lift'][2 * a:2 * e + 2] if v != unknown]
        return max(v) / 1000 if v else None
    if mode == 'wall':
        v = [abs(v) for v in columns['wall'][a:e + 1] if v != unknown]
        return max(v) / 1000 if v else None
    sums = [0, 0]
    for i in range(a, e + 1):
        t, (x0, y0, _, x1, y1, _), (w, h) = columns['temperature'][i], columns['place'][6 * i:6 * i + 6], columns['size'][2 * i:2 * i + 2]
        if t != unknown:
            volume = math.hypot(x1 - x0, y1 - y0) * w * h
            sums = [sums[0] + volume * t / 10, sums[1] + volume]
    return sums[0] / sums[1] if sums[1] else None


def look(b, path, data, columns, bad, first_only):
    view, parts = data['view'], data['parts']
    n, unknown, corner, layer = view['beads'], view['unknown'], view['corner'], columns['layer']
    layers = sorted(set(layer))
    first = {l: layer.index(l) for l in layers}
    end = {l: (first[layers[k + 1]] if k + 1 < len(layers) else n) - 1 for k, l in enumerate(layers)}
    places = list(zip(*[iter(columns['place'])] * 3))
    box = [(min(p[a] for p in places), max(p[a] for p in places)) for a in (0, 1, 2)]
    risks = [r for c in parts['checks'] for r in c['findings']] + parts['accurate'] + [r for k in parts['fast'] for r in k['findings']]

    def need(true, text):
        if not true:
            bad.append(text)
            if first_only:
                raise Enough

    def place(risk):
        x, y, z = risk['position']
        return [x - corner[0], y - corner[1], z]

    def picture(where):
        p = b.js(PROBE)
        need(p['beads'] > 500, f'{where}: no print in the picture')
        need(p['missing'] <= p['beads'] * 0.005, f'{where}: {p["missing"]} pixels of beads have the colour of the background')
        need(p['wrong'] <= p['checked'] * 0.005, f'{where}: {p["wrong"]} of {p["checked"]} pixels have a colour that does not agree with the value')
        need(p['darker'] is None or p['darker'] > 0.3, f'{where}: warmer is not darker ({p["darker"]})')
        return p

    def inside(p, where):
        need(p['left'][0] > 0 and p['bottom'][0] > 0 and p['right'][0] < p['w'] - 1 and p['top'][0] < p['h'] - 1, f'{where}: part of the print is outside the picture')

    # ---- start ----
    b.colours("light")
    b.open(path, READY)
    need(b.js('document.title') == data['name'] == b.js('$("name").textContent'), 'the name is not correct')
    need(f'{n:,} beads' in b.js('$("facts").textContent'), 'the number of beads is not correct')
    p = picture('start')
    inside(p, 'start')
    need(p['layers'][1] == layers[-1], 'the page does not start with the complete print')

    # ---- the place of each bead: left is −X, right is +X, up is +Y in the view from the top, +Z in the view from the front ----
    b.click('document.querySelector("[data-view=top]")')
    p = picture('top')
    inside(p, 'top')
    for side, axis, limit, pick in (('left', 0, box[0][0], min), ('right', 0, box[0][1], max), ('bottom', 1, box[1][0], min), ('top', 1, box[1][1], max)):
        need(abs(pick(p[side][1 + axis], p[side][4 + axis]) - limit) < 100, f'top: the {side} side of the picture does not show that side of the print')
    eye, low = b.js('Array.from(eye)'), b.js('cam.at')

    def pixel(*at):
        q = [sum(v * eye[4 * k + r] for k, v in enumerate((*at, 1))) for r in range(4)]
        return [(q[0] / q[3] + 1) / 2 * p['w'], (q[1] / q[3] + 1) / 2 * p['h']]
    middle, right, up = pixel(*low), pixel(low[0] + 10, *low[1:]), pixel(low[0], low[1] + 10, low[2])
    mm = (right[0] - middle[0]) / 10
    need(mm > 0 and abs(up[1] - middle[1] - 10 * mm) < 0.5, 'top: 10 mm to the right and 10 mm up do not have the same size')
    for side, axis in (('left', 0), ('right', 0), ('bottom', 1), ('top', 1)):
        of = max if side in ('right', 'top') else min
        want = of(pixel(*(v / 100 for v in q))[axis] for q in places)
        need(abs(p[side][0] - want) < mm, f'top: the {side} side of the print is at pixel {p[side][0]}, the data puts it at {want:.0f}')
    b.click('document.querySelector("[data-view=front]")')
    flat = picture('front')
    inside(flat, 'front')
    need(flat['top'][3] >= box[2][1] - 100 and flat['left'][1] < flat['right'][4] + 1, 'front: the top layer is not at the top')
    b.js('$("grow").value = "10"; $("grow").onchange()')
    need(b.js(PROBE)['top'][0] > flat['top'][0] + 5, 'a larger movement does not change the picture')
    b.js('$("grow").value = "1"; $("grow").onchange()')
    b.click('document.querySelector("[data-view=fit]")')

    # ---- the mouse ----
    x, y, i = b.js(PROBE)['at']
    left, top = b.js('(() => { const r = $("gl").getBoundingClientRect(); return [r.x, r.y] })()')
    b.mouse(left + x + 0.5, top + y + 0.5)
    b.js(FRAMES)
    tip = b.js('$("tip").hidden ? "" : $("tip").textContent')
    need(f'G-code line {columns["line"][i]}' in tip, f'the mouse does not show the bead below it: {tip!r}')
    b.mouse(2, 2)

    # ---- the colours and the chart ----
    kinds = set()
    for mode, title in TITLES.items():
        b.click(f'document.querySelector("[data-mode={mode}]")')
        need(b.js('$("title").textContent') == title, f'{mode}: the title of the chart is not correct')
        need(b.js('[...document.querySelectorAll("[data-mode][aria-pressed=true]")].map(e => e.dataset.mode).join()') == mode, f'{mode}: the button does not show that it is on')
        for l in (layers[0], layers[len(layers) // 8], layers[-1]):             # the last layers hide the first ones
            b.js(f'stop(); moment({end[l]})')
            kinds |= {(mode, k) for k in picture(f'{mode}, layer {l}')['kinds']}
            if mode != 'filament':
                v, said = layer_values(mode, columns, first[l], end[l], unknown), b.js('$("chartkey").textContent')
                shown = re.fullmatch(r'This layer: (−?[\d.]+) (mm|°C)', said)
                need(said == 'This layer: no value' if v is None else shown and abs(v - float(shown[1].replace('−', '-'))) <= (0.51 if mode == 'temperature' else 0.0051), f'{mode}: the chart says {said!r} for layer {l}, the data has {v}')
        need(b.js('(() => { const c = $("chart"); return c.getContext("2d").getImageData(0, 0, c.width, c.height).data.some(v => v) })()'), f'{mode}: the chart is empty')
        keys = b.js('$("legend").hidden ? "" : $("legend").textContent')
        need(('Filament 1' if mode == 'filament' else 'No value') in keys, f'{mode}: the legend is not complete')
    missing = {(m, k) for m in ('lift', 'temperature', 'wall') for k in ('red', 'blue', 'grey')} - kinds
    need(not missing, f'the print does not test all colours: {sorted(missing)} are not there')

    # ---- layers and time ----
    b.click('document.querySelector("[data-mode=lift]")')
    b.js('$("layer").focus()')
    b.key('Home'); b.key('ArrowRight')
    l = layers[1]
    need(b.js('last') == end[l], 'the second place of the layer slider is not the end of the second layer')
    need(b.js('$("layerout").textContent') == f'{l} of {layers[-1]}, {columns["place"][6 * end[l] + 5] / 100:.2f} mm high', 'the text of the layer is not correct')
    p = picture('second layer')
    need(p['high'] <= end[l] and p['layers'][1] == l, 'the picture shows plastic that comes later')
    b.js(f'moment({end[layers[-1]]})')
    b.click('$("only")')
    need(picture('only this layer')['layers'] == [layers[-1]] * 2, '"Only this layer" shows other layers')
    b.js('$("bead").focus()'); b.key('Home')
    need(b.js('last') == first[layers[-1]], 'the moment slider does not go to the start of the layer')
    p = b.js(PROBE)
    need([p['low'], p['high']] == [first[layers[-1]]] * 2, 'the picture does not show the one bead of this moment')
    b.click('$("only")')
    b.js('moment(0)'); b.click('$("play")')
    b.until('last > 20'); b.click('$("play")')
    now = b.js('[last, $("play").textContent]')
    b.js('new Promise(f => setTimeout(f, 100))')
    need(b.js('[last, $("play").textContent]') == now and now[1] == 'Play', 'the second click does not stop the film')
    b.js(f'moment({n - 5})'); b.click('$("play")')
    b.until('!playing')
    need(b.js('last') == n - 1, 'the film does not go to the end')

    # ---- the chart and the picture with the mouse ----
    x, y, w = b.js('(() => { const r = $("chart").getBoundingClientRect(); return [r.x, r.y + r.height / 2, r.width] })()')
    b.mouse(x + w / 2, y, click=True)
    need(abs(b.js('step') - (len(layers) - 1) / 2) <= 1 and b.js('last') == end[b.js('col.layer[last]')], 'a click on the chart does not go to that layer')
    x, y = b.js('(() => { const r = $("gl").getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2] })()')
    old = b.js('({...cam})')
    b.drag(x, y, 50, 20)
    new = b.js('({...cam})')
    need(new['turn'] < old['turn'] - 0.1 and new['tilt'] > old['tilt'] + 0.05, 'the mouse does not turn the picture')
    b.js('$("gl").focus()'); b.key('ArrowRight')
    need(b.js('cam.turn') > new['turn'], 'the keys do not turn the picture')
    b.js('$("gl").dispatchEvent(new WheelEvent("wheel", {deltaY: -200, cancelable: true}))')
    need(b.js('cam.far') < old['far'], 'the wheel does not make the picture larger')

    # ---- the risks ----
    need(b.js('document.querySelectorAll("#risks button").length') == len(risks) > 0, f'the list does not have the {len(risks)} risks of the report')
    b.js('document.querySelectorAll("#risks details").forEach(d => d.open = true)')
    for k in sorted({round(j * (len(risks) - 1) / 7) for j in range(8)}):
        b.click(f'document.querySelectorAll("#risks button")[{k}]')
        line, layer_now = b.js('[+document.querySelector("tr[aria-current] button").title.match(/\\d+/)[0], col.layer[last]]')
        at = b.js('cam.at')
        here = [r for r in risks if r['line'] == line]
        r = min(here, key=lambda r: math.dist(at, place(r)), default=None)
        where = f'risk {k + 1}'
        need(r and r['layer'] <= layer_now <= max(r['layer'], r['to_layer']), f'{where}: the page goes to layer {layer_now}')
        if r:
            b.js('render()')
            off = b.js('(() => { const a = $("pin").getBoundingClientRect(), v = $("gl").getBoundingClientRect(); return $("pin").hidden ? 1e9 : Math.hypot(a.x + a.width / 2 - v.x - v.width / 2, a.y + a.height / 2 - v.y - v.height / 2) })()')
            need(off < 20, f'{where}: the mark is not in the middle of the picture')
            need(math.dist(at, place(r)) < 0.01, f'{where}: the picture does not go to its place')
    need(b.js('document.querySelectorAll("tr[aria-current]").length') == 1, 'more than one risk is marked')

    # ---- a small window, and the colours at night ----
    b.click('document.querySelector("[data-view=fit]")')
    for width, height in ((420, 700), (1000, 500), (1280, 800)):
        b.size(width, height)
        b.js(FRAMES)
        where = f'window of {width} × {height}'
        need(b.js('document.documentElement.scrollWidth') <= width, f'{where}: the page is too wide')
        need(b.js('Math.min($("layer").clientWidth, $("bead").clientWidth)') > 100, f'{where}: a slider is too short')
        need(b.js('[...document.querySelectorAll("header button, header select, header input, footer button, #cameras button")].every(e => { const r = e.getBoundingClientRect(); return r.width > 5 && r.x >= 0 && r.right <= innerWidth })'), f'{where}: a button is outside the window')
        need(not b.js('(() => { const a = $("legend").getBoundingClientRect(), c = $("cameras").getBoundingClientRect(); return a.right > c.x && a.bottom > c.y && a.y < c.bottom })()'), f'{where}: the buttons hide the legend')
        inside(picture(where), where)
    light = b.js('css("--surface")')
    b.colours('dark')
    b.js(FRAMES)
    need(b.js('css("--surface")') != light, 'there are no dark colours')
    need(b.js('(() => { const v = s => rgb(css(s)).reduce((a, c) => a + c); return Math.abs(v("--surface") - v("--ink")) })()') > 1.5, 'dark: the text is hard to read')
    p = b.js(PROBE)
    need(p['missing'] + p['wrong'] <= p['beads'] * 0.01, f'dark: {p["missing"]} and {p["wrong"]} pixels are not correct')
    b.colours('light')

    need(not b.errors, 'errors in the browser: ' + '; '.join(b.errors)[:500])
    need(len(b.asked) == 1 and b.asked[0].startswith('file://'), f'the page asks for other files: {b.asked[1:4]}')

    # ---- a browser without 3D ----
    b.open(path, 'n && $("message").textContent.includes("WebGL")', before=NO_3D)
    need(b.js('document.querySelectorAll("#risks button").length') == len(risks), 'without 3D the list of risks is not complete')
    b.click('document.querySelector("[data-mode=lift]")')
    need(b.js('$("title").textContent') == TITLES['lift'] and not b.errors, 'without 3D the chart does not work')
    return bad
