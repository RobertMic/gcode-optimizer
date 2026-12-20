"""What differs from one computer to the next. Each value has a default, for a Mac with Homebrew, and an environment variable
that changes it. It also runs with an old Python, so that newer_python() can start a newer one.
"""
import os, sys


def _of(name, default):
    return os.environ.get(name) or default


BINARY = _of('BAMBU_STUDIO', '/Applications/BambuStudio.app/Contents/MacOS/BambuStudio')
RESOURCES = _of('BAMBU_RESOURCES', '/Applications/BambuStudio.app/Contents/Resources')
CONF = _of('BAMBU_CONF', os.path.expanduser('~/Library/Application Support/BambuStudio/BambuStudio.conf'))      # its own settings
PYTHON = _of('OPTIMIZER_PYTHON', '/opt/homebrew/bin/python3')
TOOLS = _of('OPTIMIZER_TOOLS', '/opt/homebrew/opt/rustup/bin:/opt/homebrew/bin')     # cargo, uv and gh: an app can start us without them in PATH
KEYCHAIN = _of('OPTIMIZER_KEYCHAIN', 'gcode-optimizer')     # the name of our values in the keychain of the Mac


def newer_python():
    """Start the script again with a newer Python if this one is too old, as the python3 of macOS is."""
    if sys.version_info >= (3, 11):
        return
    if os.path.exists(PYTHON) and os.path.realpath(sys.executable) != os.path.realpath(PYTHON):
        os.execv(PYTHON, [PYTHON] + sys.argv)
    sys.exit('needs Python 3.11 or newer')


def path():
    """PATH with the folders of the tools first."""
    return os.pathsep.join(p for p in (TOOLS, os.environ.get('PATH')) if p)      # an empty part would mean the current folder


def workers(most=5):
    """How many slicers run at the same time. Each one uses several cores itself."""
    n = os.environ.get('OPTIMIZER_WORKERS', '')
    return int(n) if n.isdigit() and int(n) else max(1, min(most, (os.cpu_count() or 2) // 2))
