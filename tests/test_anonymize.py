"""anonymize.py: the copy has the same shape and settings, and no text that a person wrote."""
import json, os, struct, tempfile, unittest, zipfile
import helpers
import anonymize, models

MODEL = '''<?xml version="1.0"?><!-- Jane made it --><model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
<metadata name="Application">BambuStudio-02</metadata><metadata name="Designer">Jane
Roe</metadata><metadata name="Title" preserve="1">Jane's ring</metadata>
<resources><object id="1" name="Jane" type="model"><mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="9" y="0" z="0"/><vertex x="0" y="9" z="0"/><vertex x="0" y="0" z="9"/></vertices>
<triangles><triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="1" v3="3"/><triangle v1="1" v2="2" v3="3"/><triangle v1="0" v2="3" v3="2"/></triangles></mesh></object></resources>
<build><item objectid="1"/></build></model>'''
OBJECTS = '''<config><object id="1"><metadata key="name" value="Jane"/><metadata key="extruder" value="2"/><part id="1"><metadata key="source_file" value="/Users/jane/ring.stl"/>
<text_info text="Jane" font_name="Arial"/></part></object><plate><metadata key="plater_name" value="Jane"/><metadata key="thumbnail_file" value="Metadata/plate_1.png"/></plate></config>'''
RELS = '<Relationships><Relationship Target="/3D/3dmodel.model" Id="a"/><Relationship Target="/Metadata/plate_1.png" Id="b"/></Relationships>'


class Anonymize(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src, self.dst = os.path.join(tmp.name, 'jane.3mf'), os.path.join(tmp.name, '1.3mf')

    def write(self, **settings):
        with zipfile.ZipFile(self.src, 'w') as z:
            for n, text in {'3D/3dmodel.model': MODEL, 'Metadata/model_settings.config': OBJECTS, '_rels/.rels': RELS, 'Metadata/plate_1.png': 'Jane', 'Auxiliaries/Jane.txt': 'Jane',
                            'Metadata/project_settings.config': json.dumps({'layer_height': '0.2', 'printer_notes': 'Jane', 'post_process': ['/Users/jane/x'], **settings})}.items():
                z.writestr(n, text)

    def test_3mf(self):
        self.write()
        anonymize.anonymize(self.src, self.dst)
        with zipfile.ZipFile(self.dst) as z:
            files = {i.filename: z.read(i).decode() for i in z.infolist()}
            self.assertEqual({i.date_time[0] for i in z.infolist()}, {1980})
        self.assertNotIn('jane', (' '.join(files) + ' '.join(files.values())).lower())
        self.assertNotIn('plate_1.png', ' '.join(files.values()))
        self.assertIn('BambuStudio-02', files['3D/3dmodel.model'])
        self.assertIn('key="extruder" value="2"', files['Metadata/model_settings.config'])
        self.assertEqual(json.loads(files['Metadata/project_settings.config']), {'layer_height': '0.2', 'printer_notes': '', 'post_process': []})
        shape = lambda p: [x[1:] for x in models.read_plain_3mf(p)[0]]
        self.assertEqual(shape(self.src), shape(self.dst))

    def test_samples_keep_their_shape(self):
        for name in ('boarding_pass.3mf', 'sign.3mf'):
            src = os.path.join(helpers.ROOT, 'tests', 'samples', name)
            anonymize.anonymize(src, self.dst)
            shape = lambda p: [x[1:] for x in models.read_plate(p, 1, (256, 256))[0]]
            self.assertEqual(shape(src), shape(self.dst), name)

    def test_refuses_what_it_cannot_clean(self):
        self.write(machine_start_gcode='; by jane@example.com')
        with self.assertRaises(anonymize.Private):
            anonymize.anonymize(self.src, self.dst)
        with self.assertRaises(anonymize.Private):
            anonymize.anonymize('x.gcode', self.dst)
        self.assertFalse(os.path.exists(self.dst))

    def test_stl(self):
        one = struct.pack('<I12fH', 1, *[0] * 3, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
        self.assertEqual(anonymize.clean_stl(b'Jane'.ljust(80) + one), bytes(80) + one)
        self.assertEqual(anonymize.clean_stl(b'solid Jane\n facet\nendsolid Jane\n'), b'solid\n facet\nendsolid\n')


if __name__ == '__main__':
    unittest.main()
