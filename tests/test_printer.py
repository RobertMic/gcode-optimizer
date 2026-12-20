import errno, json, os, re, shutil, socket, ssl, subprocess, sys, tempfile, threading, unittest
from unittest.mock import patch
import helpers
from helpers import STATUS, TAG, FakePrinter
import config, printer


class Talking(unittest.TestCase):
    def test_packets_survive_a_round_trip_at_every_length_step(self):
        for n in (0, 1, 127, 128, 16383, 16384, 100000):
            b = printer.packet(0x30, b'x' * n); pos = [0]

            def recv(k):
                d = b[pos[0]:pos[0] + k]; pos[0] += k; return d
            self.assertEqual(printer.read_packet(recv), (0x30, b'x' * n))

    def test_reads_the_status(self):
        p = FakePrinter()
        self.assertEqual(printer.fetch_status(p.sock, 'X', '12345678', 5), STATUS)

    def test_skips_other_messages_and_junk(self):
        p = FakePrinter(replies=({'wifi_signal': '-50dBm'}, b'not json', {'ams': {'version': 3}}, STATUS))
        self.assertEqual(printer.fetch_status(p.sock, 'X', '12345678', 5), STATUS)

    def test_the_only_message_ever_published_asks_for_the_status(self):
        p = FakePrinter()
        printer.fetch_status(p.sock, 'X', '12345678', 5); p.sock.close(); p.thread.join(2)
        pub = [b for k, b in p.sent if k >> 4 == 3]
        self.assertEqual(len(pub), 1)
        n = int.from_bytes(pub[0][:2], 'big')
        self.assertEqual(json.loads(pub[0][2 + n:]), {'pushing': {'sequence_id': '0', 'command': 'pushall'}})

    def test_the_file_holds_no_other_command(self):
        src = open(printer.__file__).read()
        self.assertEqual(re.findall(r"'command': '(\w+)'", src), ['pushall'])
        self.assertEqual(src.count('/request'), 1)

    def test_wrong_code(self):
        with self.assertRaisesRegex(printer.PrinterError, 'refused the access code'):
            printer.fetch_status(FakePrinter().sock, 'X', 'wrong', 5)

    def test_silence_times_out(self):
        with self.assertRaisesRegex(printer.PrinterError, 'in time'):
            printer.fetch_status(FakePrinter(silent=True).sock, 'X', '12345678', 0.5)

    def test_hang_up(self):
        a, b = socket.socketpair(); b.close()
        with self.assertRaises((printer.PrinterError, OSError)):
            printer.fetch_status(a, 'X', 'c', 1)


class Understanding(unittest.TestCase):
    def test_slots(self):
        s = printer.slots(STATUS)
        self.assertEqual([x['slot'] for x in s], ['A1', 'A2', 'A4'], 'empty slots and an unknown external spool are left out')
        self.assertEqual((s[0]['colour'], s[0]['clear'], s[0]['remain'], s[0]['weight']), ('#C12E1F', False, 40, 1000))
        self.assertEqual((s[2]['clear'], s[2]['name'], s[2]['remain']), (True, 'PLA', -1))
        self.assertEqual([x['tag'] for x in s], [True, True, False])
        self.assertNotIn(TAG, str(printer.reading(STATUS)), "the tag's number is private")

    def test_the_sensor_says_which_slots_are_empty(self):
        t = {'tray_type': 'PLA', 'tray_color': '112233FF'}
        ams = lambda bits: {'ams': {'tray_exist_bits': bits, 'ams': [{'id': '0', 'tray': [dict(t, id='0'), {'id': '1'}, {'id': '2'}, dict(t, id='3')]}, {'id': '1', 'tray': [dict(t, id='0')]}]}}
        r = printer.reading(ams('13'))
        self.assertEqual([(s['slot'], s['type']) for s in r['slots']], [('A1', 'PLA'), ('A2', ''), ('B1', 'PLA')], 'A2 holds a spool that nobody named; A4 keeps an old setting')
        self.assertEqual(r['empty'], ['A3', 'A4', 'B2', 'B3', 'B4'])
        for bits in (None, '', 'xyz'):
            self.assertEqual(printer.reading(ams(bits))['empty'], [], 'nothing is called empty without the sensor')

    def test_second_ams_and_external_spool(self):
        t = {'tray_type': 'PETG', 'tray_color': '112233FF', 'tray_info_idx': 'GFG99'}
        s = printer.slots({'ams': {'ams': [{'id': '1', 'tray': [dict(t, id='2')]}]}, 'vt_tray': t})
        self.assertEqual([x['slot'] for x in s], ['B3', 'EXT'])

    def test_humidity_of_each_ams(self):
        t = {'tray_type': 'PLA', 'tray_color': '112233FF'}
        ams = lambda n, **kw: {'id': str(n), 'tray': [dict(t, id='0')], **kw}
        s = printer.slots({'ams': {'ams': [ams(0, humidity='4', humidity_raw='32'), ams(1, humidity='3'), ams(2, humidity_raw='0'), ams(3, humidity_raw='101'), ams(128, humidity_raw=47)]}, 'vt_tray': t})
        self.assertEqual({x['slot']: x['humidity'] for x in s}, {'A1': 32, 'B1': None, 'C1': None, 'D1': None, 'HT-A': 47, 'EXT': None},
                         'the index from 1 to 5 is not a percentage, and the external spool is not in the AMS')

    def test_strange_values_do_not_crash(self):
        self.assertEqual(printer.slots({}), [])
        self.assertEqual(printer.slots({'ams': None}), [])
        s = printer.slots({'ams': {'ams': [{'id': '0', 'tray': [{'id': '0', 'tray_type': 'PLA', 'tray_color': '', 'remain': None, 'tray_weight': 'x'}]}]}})
        self.assertEqual((s[0]['colour'], s[0]['remain'], s[0]['weight']), ('#FFFFFF', -1, 0))

    def test_hot_end(self):
        self.assertEqual(printer.reading(STATUS)['hotend'], 0.4)
        self.assertIsNone(printer.reading({'nozzle_diameter': 'N/A'})['hotend'])

    def test_heat(self):
        h = printer.reading({'chamber_temper': 36.0, 'bed_temper': 55, 'big_fan2_speed': '6', 'gcode_state': 'RUNNING', 'layer_num': 7})['heat']
        self.assertEqual((h['chamber'], h['plate'], h['chamber_fan'], h['layer'], h['nozzle']), (36, 55, 40, 7, None))
        self.assertIsNone(printer.reading({'chamber_temper': 'x', 'gcode_state': 'FINISH', 'layer_num': 7})['heat']['layer'])


@unittest.skipUnless(helpers.PROFILES, 'needs Bambu Studio')
class WhatIsLoaded(unittest.TestCase):
    """The printer's own report, with [loaded] in config.toml filling the gaps."""

    def setUp(self):
        self.cfg = helpers.shop(printer={'access_code_from': 'keychain'}, load={'hotend': 0.4})

    def read(self, cfg=None, **status):
        return printer.loaded(cfg or self.cfg, lambda c: printer.reading({**STATUS, **status}))

    def trays(self, *t):
        return {'ams': [{'id': '0', 'tray': [dict(x, id=str(i)) for i, x in enumerate(t)]}]}

    def test_live_reading_matched_to_the_inventory(self):
        r = self.read()
        self.assertEqual(r['source'], 'printer')
        self.assertEqual({s['slot']: s.get('id') for s in r['slots']}, {'A1': 'red', 'A2': 'black', 'A3': 'olive', 'A4': 'clear'})
        self.assertEqual(r['slots'][0]['remain'], 40, 'only the printer knows how much is left')
        self.assertIn('does not say if anything is in A3', ' '.join(r['warnings']))

    def test_the_printer_wins_over_an_outdated_config(self):
        t = {'tray_type': 'PLA', 'tray_sub_brands': 'PLA Basic', 'tray_info_idx': 'GFA00', 'tray_color': 'F4EE2AFF', 'tag_uid': TAG}
        r = self.read(ams=self.trays(t))
        self.assertEqual(r['slots'][0]['id'], 'yellow')
        self.assertIn('config.toml says A1 holds Bambu PLA Basic #C12E1F, but the printer reports', ' '.join(r['warnings']))

    def test_the_config_says_which_generic_filament_it_is(self):
        t = {'tray_type': 'PLA', 'tray_sub_brands': '', 'tray_info_idx': 'GFL99', 'tray_color': 'FFFFFFFF'}
        c = helpers.shop(printer={'access_code_from': 'keychain'}, load={'hotend': 0.4, 'A1': 'fast-white'})
        r = self.read(c, ams=self.trays(t))
        self.assertEqual((r['slots'][0]['preset'], r['unknown']), ('PolySonic PLA', []))

    def slot_a1(self, has, tag=False, bits='1', **t):
        """The reading with only A1, which config.toml says holds `has`."""
        t = {'tray_type': 'PLA', 'tray_color': 'FFFFFFFF', 'tag_uid': TAG if tag else '0' * 16, **t}
        c = helpers.cfg(filaments=helpers.SHELF, printer={'access_code_from': 'keychain'}, loaded={'A1': has} if has else {})
        r = self.read(c, ams={**self.trays(t), 'tray_exist_bits': bits})
        return [s.get('id') for s in r['slots']], [u['slot'] for u in r['unknown']], ' '.join(r['warnings'])

    def test_without_a_tag_only_the_config_counts(self):
        claim = {'tray_sub_brands': 'PLA Basic', 'tray_info_idx': 'GFA00', 'tray_color': 'C12E1FFF'}     # picked by hand on the screen
        self.assertEqual(self.slot_a1('fast-white', **claim), (['fast-white'], [], ''))
        self.assertEqual(self.slot_a1('clear', tray_type='', tray_color=''), (['clear'], [], ''))
        self.assertEqual(self.slot_a1(None, **claim), ([], ['A1'], ''), 'what the printer says is no reason to guess')
        ids, unknown, w = self.slot_a1('red', **claim)
        self.assertEqual((ids, unknown), ([], ['A1']))
        self.assertIn('a Bambu spool has a tag and this one has none', w)
        self.assertIn('change the setting on the printer', self.slot_a1('fast-white', tray_type='PETG')[2])

    def test_with_a_tag_the_config_is_wrong(self):
        ids, unknown, w = self.slot_a1('fast-white', tag=True, tray_sub_brands='PLA Basic', tray_color='C12E1FFF')
        self.assertEqual((ids, unknown), (['red'], []))
        self.assertIn('config.toml says A1 holds PolySonic PLA', w)

    def test_a_tag_with_another_gold_than_the_shop(self):
        gold = dict(tag=True, tray_sub_brands='PLA Silk', tray_color='FFC600FF')
        self.assertEqual(self.slot_a1('gold', **gold), (['gold'], [], ''))
        self.assertEqual(self.slot_a1('red', **gold)[0], [None], 'only the config entry gets this allowance')

    def test_an_empty_slot_is_empty(self):
        for has in ('red', 'fast-white'):
            ids, unknown, w = self.slot_a1(has, bits='0')
            self.assertEqual((ids, unknown), ([], []))
            self.assertIn('the slot is empty', w)
        self.assertEqual(self.slot_a1(None, bits='0'), ([], [], ''))

    def test_the_external_spool_is_what_the_config_says(self):
        t = {'tray_type': 'TPU', 'tray_color': '0072CEFF'}
        c = lambda **kw: helpers.cfg(filaments=helpers.SHELF, printer={'access_code_from': 'keychain'}, loaded=kw)
        self.assertEqual([s['id'] for s in self.read(c(EXT='flex'), ams={}, vt_tray=t)['slots']], ['flex'])
        r = self.read(c(), ams={}, vt_tray=t)
        self.assertEqual((r['slots'], r['unknown']), ([], []), 'an old setting there must not stop each print')
        self.assertIn('left out', r['warnings'][0])

    def test_an_unknown_spool_stops_the_job_until_the_user_names_it(self):
        import autoprint as ap
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d)
        box = helpers.write_stl(os.path.join(d, 'b.stl'), *helpers.box(0, 0, 0, 9, 9, 9))
        now = {**helpers.loaded(helpers.slot('A1')), 'unknown': [{'slot': 'A4', 'why': 'not set on the printer'}]}

        class Past(Exception):
            pass
        def job(**kw):
            a = type('A', (), dict(model=[box], out=None, warnings=[], sliders={}, decline=[], use={}, filament=None, filaments=None))()
            vars(a).update(kw)
            with patch.object(ap, 'cache_prune', side_effect=Past):
                ap.run(a, self.cfg, now)
        with self.assertRaisesRegex(ap.Failed, r'ask the user which filament is in A4.*loaded A4=ID'):
            job()
        for kw in ({'use': {'A4': 'fast-white'}}, {'use': {'A4': ''}}, {'filament': 'Generic PLA'}, {'filaments': 'project'}):
            with self.assertRaises(Past):
                job(**kw)

    def test_save_writes_no_claim_of_the_printer(self):
        c = helpers.shop(printer={'access_code_from': 'keychain'}, load={'hotend': 0.4, 'A2': '', 'A4': 'white'})
        read = lambda cfg: printer.reading({**STATUS, 'ams': {**STATUS['ams'], 'tray_exist_bits': 'b'}})
        r = printer.loaded(c, read)
        with (patch.object(config, 'load', return_value=c), patch.object(printer, 'loaded', return_value=r), patch.object(config, 'record') as rec,
              patch.object(sys, 'argv', ['printer.py', '--save']), patch('builtins.print')):
            printer.main()
        rec.assert_called_once_with({'A1': 'red', 'A2': 'black', 'A3': ''})

    def test_a_spool_that_is_not_in_the_inventory_is_still_used(self):
        t = {'tray_type': 'PETG', 'tray_sub_brands': 'PETG HF', 'tray_info_idx': 'GFG02', 'tray_color': '00FF00FF', 'tag_uid': TAG}
        s = self.read(ams=self.trays(t))['slots'][0]
        self.assertEqual((s['type'], s.get('id')), ('PETG', None))

    def test_different_hot_ends_are_pointed_out(self):
        r = self.read(helpers.shop(printer={'access_code_from': 'keychain'}))
        self.assertEqual(r['hotend'], 0.6)
        self.assertIn('printer is set to 0.4 mm', ' '.join(r['warnings']))
        self.assertEqual(self.read(helpers.cfg(printer={'access_code_from': 'keychain'}))['hotend'], 0.4, 'nothing in the config: believe the printer')

    def test_without_the_printer_the_config_is_used_and_says_so(self):
        def off(c):
            raise printer.PrinterError('it is off')
        r = printer.loaded(self.cfg, off)
        self.assertEqual((r['source'], [s['id'] for s in r['slots']]), ('config.toml', ['red', 'black', 'olive', 'clear']))
        self.assertIn('it is off', r['warnings'][0])

    def test_local_network_hint_only_for_unreachable_host_on_macos(self):
        for platform, code, hint in [('darwin', errno.EHOSTUNREACH, True),
                                     ('darwin', errno.ECONNREFUSED, False),
                                     ('linux', errno.EHOSTUNREACH, False)]:
            with (self.subTest(platform=platform, code=code),
                  patch.object(printer.sys, 'platform', platform),
                  patch.object(printer.ssl, 'SSLContext'),
                  patch.object(printer.time, 'sleep'),
                  patch.object(printer, 'addresses', return_value=['127.0.0.1']),
                  patch.object(socket, 'create_connection', side_effect=OSError(code, os.strerror(code))) as dial):
                r = printer.loaded(self.cfg)
                self.assertEqual(dial.call_count, 4)
                self.assertEqual(r['source'], 'config.toml')
                self.assertIsNone(r['setup'])
                self.assertIn(os.strerror(code), r['warnings'][0])
                self.assertEqual('Privacy & Security > Local Network' in r['warnings'][0], hint)

    def test_a_missing_or_refused_code_tells_the_user_what_to_do(self):
        for source in ('keychain', 'env', 'bambu-studio'):
            def no_code(c):
                return printer.access_code(source, 'S', conf='/nowhere')
            old, printer.subprocess = printer.subprocess, type('S', (), {'run': staticmethod(lambda *a, **k: type('R', (), {'stdout': ''})())})
            try:
                c = helpers.shop(printer={'access_code_from': source})
                r = printer.loaded(c, no_code)
            finally:
                printer.subprocess = old
            self.assertIn(printer.SAVE_CODE, r['setup']); self.assertIn('themselves', r['setup'])
            self.assertEqual('access_code_from = "keychain"' in r['setup'], source != 'keychain')
            self.assertIn('access code', r['warnings'][0])
            self.assertEqual(len(r['slots']), 4, 'and it goes on with [loaded]')

    def test_other_trouble_needs_no_setup(self):
        def off(c):
            raise printer.PrinterError('it is off')
        self.assertIsNone(printer.loaded(self.cfg, off)['setup'])
        self.assertIsNone(self.read()['setup'])

    def test_off_never_contacts_the_printer(self):
        def boom(c):
            raise AssertionError('contacted')
        r = printer.loaded(helpers.shop(), boom)
        self.assertEqual((r['warnings'], len(r['slots'])), ([], 4))
        with self.assertRaisesRegex(printer.PrinterError, 'turned off'):
            printer.live(helpers.shop())

    def test_nothing_known(self):
        self.assertEqual(printer.loaded(helpers.cfg())['slots'], [])


class Address(unittest.TestCase):
    """The printer's address lives in the keychain. A stand-in is used here: tests never touch the real one."""

    def setUp(self):
        self.saved, self.calls = {}, []

        def run(args, **k):
            self.calls.append(args[:2])
            out = ''
            if args[:2] == ['security', 'find-generic-password']:
                out = self.saved.get(args[args.index('-a') + 1], '')
            if args[:2] == ['security', 'add-generic-password']:
                self.saved[args[args.index('-a') + 1]] = args[-1]
            return type('R', (), {'stdout': out})()
        stand_in = patch.object(printer, 'subprocess', type('S', (), {'run': staticmethod(run)}))
        stand_in.start(); self.addCleanup(stand_in.stop)

    def test_a_saved_address_is_tried(self):
        self.saved['printer-address'] = '192.168.1.50'
        self.assertEqual(next(printer.addresses(listen=0)), '192.168.1.50')

    def test_found_and_proved_is_saved(self):
        sock = type('K', (), {'__enter__': lambda s: s, '__exit__': lambda *a: None})()
        with (patch.object(printer, 'addresses', return_value=['192.168.1.50']),
              patch.object(printer, 'connect', return_value=(sock, 'S')),
              patch.object(printer, 'access_code', return_value='x'),
              patch.object(printer, 'fetch_status', return_value=STATUS)):
            printer.live({'access_code_from': 'keychain'})
        self.assertEqual(self.saved, {'printer-address': '192.168.1.50'})

    def test_saved_only_when_it_changes(self):
        printer.remember('192.168.1.50'); printer.remember('192.168.1.50')
        self.assertEqual(self.calls.count(['security', 'add-generic-password']), 1)

    def test_nothing_found_and_nothing_saved_asks_the_user(self):
        with patch.object(printer, 'addresses', return_value=[]):
            r = printer.loaded({'access_code_from': 'keychain', 'loaded': {'hotend': 0.4, 'plate': None, 'slots': {}}, 'filaments': {}})
        self.assertIn(printer.SAVE_ADDRESS, r['setup'])
        self.assertIn('no address is saved', r['warnings'][0])

    def test_typed_in_the_terminal(self):
        self.assertTrue(printer.ask_address(lambda q: ' 192.168.1.50 '))
        self.assertEqual(self.saved, {'printer-address': '192.168.1.50'})
        self.saved.clear()
        for bad in ('', 'printer', '8.8.8.8'):
            with patch('builtins.print'):
                self.assertFalse(printer.ask_address(lambda q: bad))
        self.assertEqual(self.saved, {})

    def test_the_address_may_not_be_in_config_toml(self):
        with self.assertRaisesRegex(config.ConfigError, 'keychain'):
            config.parse({'printer': {'address': '192.168.1.50'}})


class AccessCode(unittest.TestCase):
    def test_env(self):
        os.environ['BAMBU_ACCESS_CODE'] = 'abc'
        try:
            self.assertEqual(printer.access_code('env', 'S'), 'abc')
        finally:
            del os.environ['BAMBU_ACCESS_CODE']
        with self.assertRaises(printer.PrinterError):
            printer.access_code('env', 'S')

    def test_bambu_studio_file_by_serial_only(self):
        with tempfile.NamedTemporaryFile('w', suffix='.conf', delete=False) as f:
            f.write(json.dumps({'user_access_code': {'SERIAL1': 'one'}, 'access_code': {'SERIAL2': 'two'}}) + '\n# MD5 checksum')
        try:
            self.assertEqual(printer.access_code('bambu-studio', 'SERIAL1', f.name), 'one')
            self.assertEqual(printer.access_code('bambu-studio', 'SERIAL2', f.name), 'two')
            with self.assertRaises(printer.PrinterError):
                printer.access_code('bambu-studio', 'OTHER', f.name)
        finally:
            os.remove(f.name)

    def test_errors_never_show_a_code(self):
        p = FakePrinter()
        try:
            printer.fetch_status(p.sock, 'X', 'topsecret', 5)
        except printer.PrinterError as e:
            self.assertNotIn('topsecret', str(e))


class Impostor(unittest.TestCase):
    """The access code must only ever reach a device with a certificate from Bambu Lab."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(); d = cls.dir
        run = lambda *a: subprocess.run(('openssl',) + a, cwd=d, check=True, capture_output=True)
        for ca in ('real', 'fake'):
            run('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', f'{ca}.key', '-out', f'{ca}.pem', '-days', '2', '-subj', f'/CN={ca} CA')
            run('req', '-newkey', 'rsa:2048', '-nodes', '-keyout', f'{ca}-dev.key', '-out', f'{ca}.csr', '-subj', '/CN=00M00A000000000')
            run('x509', '-req', '-in', f'{ca}.csr', '-CA', f'{ca}.pem', '-CAkey', f'{ca}.key', '-CAcreateserial', '-out', f'{ca}-dev.pem', '-days', '2')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def serve(self, who):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(f'{self.dir}/{who}-dev.pem', f'{self.dir}/{who}-dev.key')
        srv = socket.create_server(('127.0.0.1', 0)); got = []

        def go():
            c, _ = srv.accept()
            try:
                with ctx.wrap_socket(c, server_side=True) as s:
                    s.settimeout(1); got.append(s.recv(100))
            except OSError:
                pass
            srv.close()
        t = threading.Thread(target=go, daemon=True); t.start()
        return srv.getsockname()[1], got, t

    def test_signed_by_bambu(self):
        port, _, _ = self.serve('real')
        s, serial = printer.connect('127.0.0.1', f'{self.dir}/real.pem', port, 1); s.close()
        self.assertEqual(serial, '00M00A000000000')

    def test_anyone_else_gets_nothing(self):
        port, got, t = self.serve('fake')
        with self.assertRaisesRegex(printer.PrinterError, 'not a Bambu Lab printer'):
            printer.connect('127.0.0.1', f'{self.dir}/real.pem', port, 1)
        t.join(2)
        self.assertEqual(got, [])


if __name__ == '__main__':
    unittest.main()
