"""Geometry and preset decisions, independent of a real printer."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import helpers
import autoprint as ap
import make_print
import models
import overhangs
import tradeoff


def block(*box):
    return ('part', None, *helpers.box(*box))


class Overhangs(unittest.TestCase):
    def test_stacked_colours_and_tiny_ledges_need_no_support(self):
        s = overhangs.scan([block(0, 0, 0, 8, 8, 2), block(1, 1, 2, 6, 6, 3),
                            block(8, 0, 1, 8.5, 0.5, 2)])
        self.assertEqual((s['recommendation'], s['regions']), ('none', []))
        self.assertEqual(overhangs.settings(s, 'auto', {}, []), {})

    def test_downward_slope_and_reversed_winding(self):
        def slope(rise):
            v, f = helpers.box(0, 0, 1, 10, 5, 20)
            v = [(x, y, z + rise*x/10 if z == 1 else z) for x, y, z in v]
            return overhangs.scan([('slope', None, v, [(a, c, b) for a, b, c in f])])
        self.assertEqual(slope(2)['recommendation'], 'plate')
        self.assertEqual(slope(12)['recommendation'], 'none')

    def test_model_blocks_support_and_auto_does_not_fill_a_cavity(self):
        s = overhangs.scan([block(0, 0, 0, 10, 10, 1), block(0, 0, 4, 10, 10, 5)])
        self.assertEqual(s['recommendation'], 'everywhere')
        self.assertEqual(s['regions'][0]['path'], 'model')
        self.assertEqual(overhangs.settings(s, 'auto', {}, []), {})
        self.assertEqual(overhangs.settings(s, 'everywhere', {}, [])['support_on_build_plate_only'], '0')
        warnings = []
        overhangs.report(s, 'auto', {}, {}, warnings, b'')
        self.assertIn('No support extrusion', ' '.join(warnings))
        self.assertIn('--supports everywhere', ' '.join(warnings))

    def test_bridge_span_and_the_way_out_for_support(self):
        def deck(*walls):       # a 20 x 10 mm deck at Z5 over a 1 mm floor
            s = overhangs.scan([block(0, 0, 0, 20, 10, 1), block(0, 0, 5, 20, 10, 6), *(block(*w) for w in walls)])
            return s['regions'][0]['bridge_mm'], s['regions'][0]['removal']
        left, right = (0, 0, 1, 2, 10, 5), (18, 0, 1, 20, 10, 5)
        front, back = (0, 0, 1, 20, 1, 5), (0, 9, 1, 20, 10, 5)
        self.assertEqual(deck(left), (None, 'side'))
        self.assertEqual(deck(left, right), (16, 'side'))
        self.assertEqual(deck(left, right, front, back), (8, 'closed'))
        window = (0, 9, 1, 14, 10, 5)
        self.assertEqual(deck(left, right, front, window)[1], 'narrow')
        s = overhangs.scan([block(0, 0, 0, 2, 10, 5), block(0, 0, 5, 20, 10, 6)])
        self.assertEqual((s['regions'][0]['bridge_mm'], s['regions'][0]['removal']), (None, 'below'))
        # half of the deck hangs over the floor: neither half holds the other
        s = overhangs.scan([block(0, 0, 0, 10, 10, 1), block(0, 0, 5, 20, 10, 6)])
        self.assertEqual([r['bridge_mm'] for r in s['regions']], [None, None])

    def test_an_objects_own_support_setting_wins(self):
        parts = [block(0, 0, 3, 5, 5, 4), block(10, 0, 3, 15, 5, 4)]
        off = {'enable_support': '0'}
        s = overhangs.scan(parts, [off, off])
        self.assertEqual(s['recommendation'], 'plate')
        self.assertEqual(overhangs.settings(s, 'auto', {}, []), {})
        warnings = []
        overhangs.report(s, 'auto', {}, {}, warnings, b'')
        self.assertIn('turns support off', ' '.join(warnings))
        self.assertEqual(overhangs.settings(overhangs.scan(parts, [off, {}]), 'auto', {}, [])['enable_support'], '1')

    def test_only_the_chosen_plate_is_read(self):
        box = lambda oid, part, b: (f'<object id="{oid}" type="model"><components>' + ''.join(
            f'<component objectid="{p}"/>' for p in part) + '</components></object>') if part else (
            f'<object id="{oid}" type="model"><mesh><vertices>' + ''.join('<vertex x="%g" y="%g" z="%g"/>' % v for v in helpers.box(*b)[0])
            + '</vertices><triangles>' + ''.join('<triangle v1="%d" v2="%d" v3="%d"/>' % f for f in helpers.box(*b)[1]) + '</triangles></mesh></object>')
        # object 3: a body (1) and a modifier (2). Copy 0 is on plate 1, copy 1 on plate 3 (second row)
        model = ('<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
                 + box(1, (), (0, 0, 3, 5, 5, 4)) + box(2, (), (0, 0, 0, 9, 9, 9)) + box(3, (1, 2), None) + '</resources><build>'
                 '<item objectid="3" transform="1 0 0 0 1 0 0 0 1 10 10 0"/>'
                 '<item objectid="3" transform="1 0 0 0 1 0 0 0 1 20 -287.2 0"/></build></model>')
        plate = lambda n, *inst: f'<plate><metadata key="plater_id" value="{n}"/>' + ''.join(
            f'<model_instance><metadata key="object_id" value="3"/><metadata key="instance_id" value="{i}"/></model_instance>' for i in inst) + '</plate>'
        config = lambda kind: ('<config><object id="3"><metadata key="enable_support" value="0"/><part id="1" subtype="normal_part"/>'
                               f'<part id="2" subtype="{kind}"/></object>' + plate(1, 0) + plate(2) + plate(3, 1) + '</config>')
        with tempfile.TemporaryDirectory() as d:
            def project(kind):
                with zipfile.ZipFile(f'{d}/{kind}.3mf', 'w') as z:
                    z.writestr('3D/3dmodel.model', model)
                    z.writestr('Metadata/model_settings.config', config(kind))
                return f'{d}/{kind}.3mf'
            for n, corner in ((1, (10, 10, 3)), (3, (20, 20, 3))):
                parts, owners = models.read_plate(project('modifier_part'), n, (256, 256))
                self.assertEqual((len(parts), owners), (1, [{'enable_support': '0'}]))
                self.assertEqual(tuple(round(min(v[i] for v in parts[0][2]), 3) for i in range(3)), corner)
            with self.assertRaisesRegex(make_print.Failed, 'nothing to print'):
                models.read_plate(project('modifier_part'), 2, (256, 256))
            with self.assertRaisesRegex(make_print.Failed, 'support blocker'):
                models.read_plate(project('support_blocker'), 1, (256, 256))

    def test_project_overrides(self):
        s = overhangs.scan([block(0, 0, 2, 10, 10, 4)])
        for cfg in ({'enable_support': '1'}, {'support_type': 'tree(manual)'}):
            self.assertEqual(overhangs.settings(s, 'auto', cfg, []), {})
        self.assertEqual(overhangs.settings(s, 'project', {}, []), {})
        self.assertEqual(overhangs.settings(s, 'off', {}, []), {'enable_support': '0'})
        self.assertEqual(overhangs.settings(s, 'plate', {}, ['enable_support']), {})
        self.assertNotIn('support_type', overhangs.settings(s, 'auto', {}, ['support_type']))

    def test_support_moves_crossing_a_region_and_no_false_hits_from_travel(self):
        s = overhangs.scan([block(0, 0, 3, 5, 5, 4), block(10, 0, 3, 15, 5, 4)])
        moves = (b'; Z_HEIGHT: 2.7\n; FEATURE: Support interface\nG1 X2 Y-3\nG1 X2 Y4 E.2\n'
                 b'G1 X12 Y-3\nG1 X12 Y4 E-.2\n; FEATURE: Outer wall\nG1 X12 Y-3 E.2\n')
        warnings = []
        info = overhangs.report(s, 'auto', {'extruder_offset': ['0x2'], 'enable_support': '1'},
                                {'Support interface': {'volume_mm3': 1}}, warnings, moves)
        self.assertEqual([r['support_z_mm'] for r in info['regions']], [2.7, None])
        self.assertIn('below X10.0', ' '.join(warnings))


class Presets(unittest.TestCase):
    def test_relative_priorities_and_explicit_body(self):
        for want, expected in [('strength', 'solid'), ('strength,speed', 'functional'),
                               ('strength,quality', 'functional'), ('speed', 'standard')]:
            self.assertEqual(ap.arguments(['a.stl', '--want', want], helpers.cfg()).body, expected)

    def test_regions(self):
        base = ['a.stl', '--speed', '80', '--quality', '10', '--strength', '20']
        regions = lambda *t: ap.arguments(base + [x for r in t for x in ('--region', r)], helpers.cfg()).regions
        self.assertEqual(regions(), [])
        a, b = regions('3:6=quality', '9:=quality=100, speed=0')
        self.assertEqual((a.z, a.lock, a.sliders), ((3, 6), None, ap.tradeoff.want('quality')))
        self.assertEqual((b.z, b.sliders), ((9, ap.lock.TOP), {'speed': 0, 'quality': 100, 'strength': 20}))
        for bad, why in (('3:6', 'pick from'), ('3:6=nice', 'pick from'), ('3:6=quality=high', 'could not convert'), ('3:6=quality=200', '0 to 100'),
                         ('3:6=walls=3', 'not a slider'), ('6:3=quality', 'not a range'), ('3:6=speed=0,quality=0,strength=0', 'all three'), ('3:6=no.json', 'not a lock')):
            with self.subTest(bad), self.assertRaisesRegex(ap.Failed, why):
                regions(bad)
        with self.assertRaisesRegex(ap.Failed, 'overlap'):
            regions('3:6=quality', '5:8=strength')
        box, all_ = regions('box:0,0,2,5,5,9=strength', '3:6=quality')
        self.assertEqual((box.shape.high, box.z, all_.shape), ([5, 5, 9], (2, 9), None))
        for bad, why in (('box:0,0,2=quality', 'is not a shape'), ('ball:1,2,3=quality', 'not a place'), ('box:0,0,2,5,5,9', 'pick from')):
            with self.subTest(bad), self.assertRaisesRegex(ap.Failed, why):
                regions(bad)

    def test_a_region_is_searched_as_if_it_were_the_full_model(self):
        """Its sliders choose its settings. The rest is searched with the region in place."""
        a = ap.arguments(['a.stl', '--want', 'speed', '--region', '3:6=strength'], helpers.cfg())
        asked = []

        class Bench:
            plans, cfg = {}, {0.4: {'wall_loops': '2', 'sparse_infill_density': '15%', 'default_acceleration': '10000', 'layer_height': '0.2'}}

            def one(self, p, body=None):
                asked.append(body)
                return ap.tradeoff.Result(p, seconds=1000, settings=ap.tradeoff.settings(p, 0.42, 0.45, 500, 20000, body)).score(0.5, p.body / 10)

        rack = ap.Rack.__new__(ap.Rack)
        rack.job, rack.bench, rack.heights, rack.goals, rack.why = SimpleNamespace(a=a, ex=SimpleNamespace(map=map)), Bench(), {0.4: [0.12, 0.2]}, {}, {}
        self.assertEqual(rack.plan([0.4], 20, time.time() + 60), [0.4])
        self.assertEqual(set(asked), {'solid'})
        fit, = rack.bench.plans[0.4].fits
        self.assertEqual((fit.lock['region']['sparse_infill_density'], rack.goals[a.regions[0], 0.4].point.body), ('100%', 10))
        n = len(asked)
        rack.plan([0.4], 20, time.time() + 60)
        self.assertEqual(len(asked), n, 'not searched again')
        self.assertEqual(tradeoff.body_preset(dict(speed=25, quality=25, strength=25), 'auto'), 'standard')
        self.assertEqual(tradeoff.body_preset(dict(speed=10, quality=10, strength=30), 'auto'), 'solid')
        self.assertEqual(tradeoff.body_preset(tradeoff.want('strength'), 'standard'), 'standard')

    def test_strength_floors_and_hard_speed_cap(self):
        for preset, walls, density in [('functional', '4', '40%'), ('solid', '6', '100%')]:
            s = tradeoff.settings(tradeoff.Point(0.6, 0.24, 1, 0), 0.62, 0.62, 37, 1000, preset)
            self.assertEqual((s['wall_loops'], s['sparse_infill_density']), (walls, density))
            self.assertEqual(s['outer_wall_speed'], '37')
        self.assertEqual(s['sparse_infill_pattern'], 'alignedrectilinear')
        fine = tradeoff.settings(tradeoff.Point(0.6, 0.24, 10, 0), 0.62, 0.62, preset='functional')
        self.assertEqual(fine['outer_wall_speed'], '60')

    def test_detail_location_uses_bed_coordinates(self):
        tile = dict(bounds_mm=[4, 4, 9, 9], missing=3, extra=0, colour=0, height=1)
        r = tradeoff.Result(tradeoff.Point(.6, .24, 5, 5), kept=.4, extra={'regions': [tile]})
        scan = overhangs.scan([block(4, 10, 2, 6, 12, 6)])
        warn = []
        regions = ap.detail_report(r, .2, scan, warn, {'extruder_offset': ['0x2']})
        self.assertEqual(regions[0]['bounds_mm'], [4, 6, 9, 11])
        self.assertIn('overhang', warn[0])
        self.assertIn('missing outline', warn[0])
        self.assertNotIn('text and codes', warn[0])
        self.assertIsNone(ap.lost_strokes(r, .2, warn, {}))

    def test_lost_strokes_are_reported_at_bed_coordinates(self):
        piece = dict(bounds_mm=[4, 4, 5, 9], area_mm2=2.5)
        found = dict(detail_mm2=100, lost_mm2=2.5, lost_share=.025, lost_count=1, largest=[piece])
        point, warn = tradeoff.Point(.6, .24, 5, 5), []
        r = tradeoff.Result(point, kept=.97, extra={'strokes': found})
        lost = ap.lost_strokes(r, .2, warn, {'extruder_offset': ['0x2']})
        self.assertEqual(lost['largest'][0]['bounds_mm'], [4, 6, 5, 11])
        self.assertEqual(piece['bounds_mm'], [4, 4, 5, 9])
        self.assertIn('X4.0–5.0, Y6.0–11.0', warn[0])
        none = tradeoff.Result(point, extra={'strokes': dict(found, lost_mm2=0, lost_share=0, lost_count=0, largest=[])})
        ap.lost_strokes(none, .2, warn, {})
        self.assertEqual(len(warn), 1)


class Humidity(unittest.TestCase):
    slots = {0: {'slot': 'A1', 'humidity': 30.0}, 1: {'slot': 'A4', 'humidity': 30.0}, 2: {'slot': 'EXT', 'humidity': None}, 3: {'slot': None}}

    def test_the_user_comes_before_the_ams(self):
        args = lambda given, mapping={}: ap.humidity_args(self.slots, mapping, given)
        self.assertEqual(args({}), ['--ams-rh', '1=30', '--ams-rh', '2=30'], 'nothing is known of a spool that is not in the AMS')
        self.assertEqual(args({'A4': 90.0}), ['--ams-rh', '1=30', '--rh', '2=90'])
        self.assertEqual(args({None: 50.0, 'EXT': 10.0})[:2], ['--rh', '50'])
        self.assertIn('3=10', args({None: 50.0, 'EXT': 10.0}))
        self.assertEqual(args({}, {2: 1}), ['--ams-rh', '1=30'], 'a merged filament does not print')


class Diagnostics(unittest.TestCase):
    def test_generic_result_includes_parameter_and_remedy(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, 'result.json').write_text(json.dumps(dict(return_code=-18, error_string='Invalid parameters')))
            log = "Param values in 3mf/config error:\nsparse_infill_pattern: cubic doesn't work at 100%% density\n"
            message = make_print.slicer_result(d, log + 'access_code: private\n')['error_string']
            self.assertIn('sparse_infill_pattern: cubic', message)
            self.assertIn('alignedrectilinear', message)
            self.assertNotIn('private', message)
            self.assertNotIn('%%', message)

    def test_broken_result_still_reports_the_failure(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, 'result.json').write_text('{')
            r = make_print.slicer_result(d, '[error] plate too full', 3)
            self.assertEqual(r['return_code'], 3)
            self.assertIn('plate too full', r['error_string'])


class TimeoutAndCache(unittest.TestCase):
    def test_run_slicer_kills_sleeping_process(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            make_print.run_slicer([sys.executable, '-c', 'import time; time.sleep(10)'], timeout=0.3)

    def test_run_slicer_stops_it_after_ctrl_c(self):
        started = []
        real = subprocess.Popen
        def popen(*a, **kw):
            started.append(real(*a, **kw))
            started[0].communicate = mock.Mock(side_effect=[KeyboardInterrupt, (None, None)])
            return started[0]
        with mock.patch.object(make_print.subprocess, 'Popen', popen), self.assertRaises(KeyboardInterrupt):
            make_print.run_slicer([sys.executable, '-c', 'import time; time.sleep(10)'])
        self.assertNotEqual(started[0].wait(5), 0)

    def test_cache_prune_keeps_what_is_used_and_small(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ap, 'CACHE', d):
            names = ['stock_a.gcode', 'stock_b.gcode', 'stock_a.json', 'ref_a.gcode', 'ref_a.gcode.grid', 'share_a.json']
            for n in names:
                Path(d, n).touch(); os.utime(Path(d, n), (0, 0))
            self.assertTrue(ap.cache_hit(os.path.join(d, 'stock_b.gcode')))
            self.assertFalse(ap.cache_hit(os.path.join(d, 'stock_c.gcode')))
            ap.cache_prune()
            self.assertEqual(sorted(os.listdir(d)), ['share_a.json', 'stock_a.json', 'stock_b.gcode'])

    def test_slice_project_wraps_timeout_in_failed(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(make_print, 'run_slicer', side_effect=subprocess.TimeoutExpired(['bambu'], 0.3)):
                with self.assertRaisesRegex(make_print.Failed, 'timed out'):
                    make_print.slice_project(os.path.join(d, 'in.3mf'), d, plate=1, timeout=0.3)

    def test_cache_key_and_cache_write(self):
        with tempfile.TemporaryDirectory() as d:
            old = ap.CACHE
            ap.CACHE = os.path.join(d, 'cache')
            try:
                k1 = ap.cache_key('stock', 1, 'fp', 'High Temp Plate', 0.5)
                k2 = ap.cache_key('stock', 1, 'fp', 'High Temp Plate', 0.5)
                k3 = ap.cache_key('stock', 1, 'fp2', 'High Temp Plate', 0.5)
                self.assertEqual(k1, k2)
                self.assertNotEqual(k1, k3)
                self.assertEqual(len(k1), 32)
                jpath = os.path.join(ap.CACHE, 'item.json')
                ap.cache_write(jpath, data={'total_s': 12.5})
                self.assertEqual(json.loads(Path(jpath).read_text()), {'total_s': 12.5})
                src = os.path.join(d, 'src.gcode')
                Path(src).write_bytes(b'G1 X10 Y20\n')
                gpath = os.path.join(ap.CACHE, 'item.gcode')
                ap.cache_write(gpath, src=src)
                self.assertEqual(Path(gpath).read_bytes(), b'G1 X10 Y20\n')
            finally:
                ap.CACHE = old

    def test_bench_prepare_hits_cache(self):
        with tempfile.TemporaryDirectory() as d:
            old = ap.CACHE
            ap.CACHE = os.path.join(d, 'cache')
            try:
                proj = os.path.join(d, 'p.3mf')
                with zipfile.ZipFile(proj, 'w') as z:
                    z.writestr('Metadata/project_settings.config', '{}')
                b1 = ap.Bench(os.path.join(d, 'w1'), 'High Temp Plate', 1)
                b1.add(0.4, proj)
                def fake_slice(p, outdir, plate=1, export=None, timeout=make_print.SLICE_TIMEOUT):
                    g = os.path.join(outdir, f'plate_{plate}.gcode')
                    Path(g).write_text('; fake stock gcode\n')
                    return g
                with mock.patch.object(ap, 'slice_project', side_effect=fake_slice), \
                     mock.patch.object(ap, 'gbench', return_value=({'report': {'total_s': 42.0, 'violation_counts': {}}}, '')):
                    b1.prepare(0.4)
                b2 = ap.Bench(os.path.join(d, 'w2'), 'High Temp Plate', 1)
                b2.add(0.4, proj)
                with mock.patch.object(ap, 'slice_project', side_effect=AssertionError('slice_project must not be called on cache hit')), \
                     mock.patch.object(ap, 'gbench', side_effect=AssertionError('gbench must not be called on cache hit')):
                    b2.prepare(0.4)
                self.assertEqual(b2.base[0.4], {'total_s': 42.0, 'violation_counts': {}})
                self.assertTrue(b2.limits[0.4].startswith(ap.CACHE))
                self.assertEqual(Path(b2.limits[0.4]).read_text(), '; fake stock gcode\n')
            finally:
                ap.CACHE = old

    def test_bench_reference_hits_cache(self):
        with tempfile.TemporaryDirectory() as d:
            old = ap.CACHE
            ap.CACHE = os.path.join(d, 'cache')
            try:
                proj = os.path.join(d, 'p.3mf')
                with zipfile.ZipFile(proj, 'w') as z:
                    z.writestr('Metadata/project_settings.config', '{}')
                b1 = ap.Bench(os.path.join(d, 'w1'), 'High Temp Plate', 1)
                def fake_slice(p, outdir, plate=1, export=None, timeout=make_print.SLICE_TIMEOUT):
                    g = os.path.join(outdir, f'plate_{plate}.gcode')
                    Path(g).write_text('; fake ref gcode\n')
                    return g
                def fake_gbench(gcode, js, *args):
                    Path(gcode + '.grid').write_bytes(b'GRID')
                    return {'report': {'total_s': 30.0}}, ''
                with mock.patch.object(ap, 'slice_project', side_effect=fake_slice), \
                     mock.patch.object(ap, 'gbench', side_effect=fake_gbench):
                    b1.reference(0.4, proj, {})
                b2 = ap.Bench(os.path.join(d, 'w2'), 'High Temp Plate', 1)
                with mock.patch.object(ap, 'slice_project', side_effect=AssertionError('slice_project must not be called on cache hit')), \
                     mock.patch.object(ap, 'gbench', side_effect=AssertionError('gbench must not be called on cache hit')):
                    b2.reference(0.4, proj, {})
                self.assertTrue(b2.ref.startswith(ap.CACHE))
                self.assertEqual(Path(b2.ref).read_text(), '; fake ref gcode\n')
                self.assertEqual(Path(b2.ref + '.grid').read_bytes(), b'GRID')
            finally:
                ap.CACHE = old

    def test_run_py_rejects_bogus_suite(self):
        r = subprocess.run([sys.executable, os.path.join(helpers.ROOT, 'tests', 'run.py'), '--suite', 'bogus'],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
