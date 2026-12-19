"""Put an edited G-code into a Bambu .gcode.3mf (replaces plate_1.gcode and its md5)."""
import sys, zipfile, hashlib
src, gcode, dst = sys.argv[1:4]
g = open(gcode, 'rb').read()
with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zo:
    for it in zi.infolist():
        if it.filename == 'Metadata/plate_1.gcode': zo.writestr(it, g)
        elif it.filename == 'Metadata/plate_1.gcode.md5': zo.writestr(it, hashlib.md5(g).hexdigest().upper())
        else: zo.writestr(it, zi.read(it.filename))
print('wrote', dst)
