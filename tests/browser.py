"""A real browser for the tests of the simulation page: Chrome without a window and with an empty profile. No package is necessary.

Commands go through a pipe (Chrome DevTools Protocol), so the test needs no port and no change to the page."""
import fcntl, json, os, select, shutil, subprocess, tempfile, time

PLACES = ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
CHROME = next((p for p in map(shutil.which, PLACES) if p), None)
# The processor draws the picture, so it is the same on the Mac and on GitHub.
OPTIONS = ('--headless=new', '--remote-debugging-pipe', '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-background-networking',
           '--disable-component-update', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--hide-scrollbars', '--mute-audio', '--use-mock-keychain')


class Browser:
    """with Browser() as b: b.open(path); b.js('1 + 1')"""

    def __init__(self, wait=60):
        self.wait, self.count, self.rest, self.session = wait, 0, b'', None
        self.errors, self.asked = [], []        # errors of the page; addresses that it asked for

    def __enter__(self):
        self.home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        low_read, self.out = os.pipe()
        self.inp, low_write = os.pipe()
        # Chrome reads commands from 3 and writes answers to 4. The shell puts the pipes there. High numbers: else one pipe can have
        # the number 3 already, and the shell closes it. This occurs when several browsers start at the same time.
        to_read, to_write = (fcntl.fcntl(n, fcntl.F_DUPFD_CLOEXEC, 20) for n in (low_read, low_write))
        os.close(low_read); os.close(low_write)
        args = [CHROME, *OPTIONS, f'--user-data-dir={self.home.name}', 'about:blank']
        self.chrome = subprocess.Popen(['/bin/bash', '-c', f'exec "$@" 3<&{to_read} 4>&{to_write}', 'chrome', *args],
                                       pass_fds=(to_read, to_write), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(to_read); os.close(to_write)
        try:
            page = next(t for t in self.send('Target.getTargets')['targetInfos'] if t['type'] == 'page')
            self.session = self.send('Target.attachToTarget', targetId=page['targetId'], flatten=True)['sessionId']
            for part in ('Page', 'Runtime', 'Log', 'Network'):
                self.send(part + '.enable')
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        self.chrome.kill(); self.chrome.wait()
        os.close(self.inp); os.close(self.out)
        self.home.cleanup()

    def _read(self, end):
        while b'\0' not in self.rest:
            if not select.select([self.inp], [], [], max(0, end - time.monotonic()))[0]:
                raise ConnectionError('the browser does not answer')
            more = os.read(self.inp, 1 << 20)
            if not more:
                raise ConnectionError('the browser stopped')
            self.rest += more
        one, self.rest = self.rest.split(b'\0', 1)
        m = json.loads(one)
        kind, p = m.get('method'), m.get('params', {})
        if kind == 'Runtime.exceptionThrown':
            d = p['exceptionDetails']
            self.errors.append(d.get('exception', {}).get('description') or d['text'])
        elif kind == 'Runtime.consoleAPICalled' and p['type'] in ('error', 'warning', 'assert'):
            self.errors.append(' '.join(str(a.get('value', a.get('description'))) for a in p['args']))
        elif kind == 'Log.entryAdded' and p['entry']['level'] == 'error':
            self.errors.append(p['entry']['text'])
        elif kind == 'Network.requestWillBeSent':
            self.asked.append(p['request']['url'])
        return m

    def send(self, method, **params):
        self.count += 1
        m = {'id': self.count, 'method': method, 'params': params}
        if self.session:
            m['sessionId'] = self.session
        data, end = json.dumps(m).encode() + b'\0', time.monotonic() + self.wait
        while data:
            data = data[os.write(self.out, data):]
        while True:
            r = self._read(end)
            if r.get('id') == m['id']:
                if 'error' in r:
                    raise RuntimeError(f'{method}: {r["error"]}')
                return r['result']

    def js(self, text):
        """The value of an expression in the page. It waits for a promise."""
        r = self.send('Runtime.evaluate', expression=text, returnByValue=True, awaitPromise=True)
        if 'exceptionDetails' in r:
            raise RuntimeError(r['exceptionDetails'].get('exception', {}).get('description', text))
        return r['result'].get('value')

    def open(self, path, ready, width=1280, height=800, before=''):
        """Open a file as a person does and wait until `ready` is true. `before` runs before the scripts of the page."""
        self.errors, self.asked = [], []
        self.size(width, height)
        script = self.send('Page.addScriptToEvaluateOnNewDocument', source=before)['identifier']
        self.send('Page.navigate', url='file://' + path)
        self.until(f'document.readyState === "complete" && location.protocol === "file:" && ({ready})')
        self.send('Page.removeScriptToEvaluateOnNewDocument', identifier=script)

    def until(self, what):
        end = time.monotonic() + self.wait
        while not self.js(what):
            if time.monotonic() > end:
                raise TimeoutError(f'not true in {self.wait} s: {what}\n' + '\n'.join(self.errors))
            time.sleep(0.02)

    def size(self, width, height):
        self.send('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=False)

    def colours(self, scheme):
        self.send('Emulation.setEmulatedMedia', features=[{'name': 'prefers-color-scheme', 'value': scheme}])

    def mouse(self, x, y, click=False):
        self.send('Input.dispatchMouseEvent', type='mouseMoved', x=x, y=y)
        for kind in ('mousePressed', 'mouseReleased') if click else ():
            self.send('Input.dispatchMouseEvent', type=kind, x=x, y=y, button='left', clickCount=1)

    def drag(self, x, y, dx, dy):
        for kind, i in (('mouseMoved', 0), ('mousePressed', 0), ('mouseMoved', 1), ('mouseReleased', 1)):
            self.send('Input.dispatchMouseEvent', type=kind, x=x + i * dx, y=y + i * dy, button='none' if not i and kind == 'mouseMoved' else 'left', buttons=int(kind != 'mouseReleased'), clickCount=1)

    def click(self, element):
        """A real click in the middle of an element (a JavaScript expression). Something in front of it gets the click, as for a person."""
        x, y = self.js(f'(() => {{ const e = {element}; e.scrollIntoView({{block: "nearest"}}); const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2] }})()')
        self.mouse(x, y, click=True)

    def key(self, name):
        for kind in ('keyDown', 'keyUp'):
            self.send('Input.dispatchKeyEvent', type=kind, key=name, code=name, windowsVirtualKeyCode={'Home': 36, 'End': 35, 'ArrowRight': 39, 'ArrowLeft': 37}[name])
