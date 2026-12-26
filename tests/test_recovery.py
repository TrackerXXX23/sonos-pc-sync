"""Run with python -m unittest discover -s tests. No real speakers or audio devices."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.request
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bridge'))
import recovery
import sonos_bridge as bridge


def room(name='Desk', ip='127.0.0.1'):
    return ET.fromstring(f'<ZoneGroup Coordinator="A"><ZoneGroupMember UUID="A" '
                         f'ZoneName="{name}" Location="http://{ip}:1400/xml/device.xml"/>'
                         '</ZoneGroup>')


class RecoveryTests(unittest.TestCase):
    def test_stale_host_and_wrong_room_then_new_address(self):
        def lookup(ip):
            if ip == 'old':
                raise TimeoutError()
            return room('Kitchen') if ip == 'wrong' else room()
        locator = recovery.Locator('Desk', 'old', lookup)
        with mock.patch.object(recovery, 'discover', return_value=['wrong', 'new']):
            self.assertEqual(locator.locate(threading.Event()), '127.0.0.1')
        locator.connected('127.0.0.1')
        with mock.patch.object(recovery, 'discover', side_effect=AssertionError):
            self.assertEqual(locator.locate(threading.Event()), '127.0.0.1')

    def test_discovery_uses_explicit_adapter_and_filters_replies(self):
        with mock.patch.object(recovery, 'interfaces', return_value=['192.0.2.50']), \
                mock.patch.object(recovery.socket, 'socket') as factory, \
                mock.patch.object(recovery.select, 'select') as ready:
            nic, default = mock.Mock(), mock.Mock()
            factory.side_effect = [nic, default]
            default.sendto.side_effect = OSError()
            ready.return_value = ([nic], [], [])
            nic.recvfrom.side_effect = [(b'other', ('192.0.2.4', 1900)),
                                        (b'SERVER: Sonos/1', ('192.0.2.5', 1900))]
            replies = recovery.discover()
            self.assertEqual(next(replies), '192.0.2.5')
            replies.close()
            nic.bind.assert_called_once_with(('192.0.2.50', 0))
            nic.setsockopt.assert_called_once()
            nic.close.assert_called_once()
            default.close.assert_called_once()

    def test_missing_room_and_missing_network(self):
        with mock.patch.object(recovery, 'discover', return_value=[]):
            for host, message in [('known', 'Room'), (None, 'No Sonos')]:
                locator = recovery.Locator('Office', host, lambda _: room())
                with self.assertRaisesRegex(RuntimeError, message):
                    locator.locate(threading.Event())

    def test_backoff_cap(self):
        self.assertEqual([recovery.retry_delay(i) for i in (1,2,3,4,5,6,90)], [1,2,4,8,16,30,30])

    def test_state_policy(self):
        check = recovery.playback_state
        self.assertEqual(check('STOPPED', True, True, True, 1, .1), 'retry')
        self.assertEqual(check('STOPPED', True, True, False, 1, .1), 'waiting')
        self.assertEqual(check('PLAYING', True, True, True, 1, 7), 'retry')
        self.assertEqual(check('TRANSITIONING', True, True, True, 14, .1), 'retry')
        self.assertEqual(check('PLAYING', True, False, True, 14, 50), 'retry')
        self.assertEqual(check('PLAYING', False, True, True, 1, .1), 'other_source')
        self.assertEqual(check('PAUSED_PLAYBACK', True, True, True, 1, .1), 'paused')

    def test_automatic_connection_respects_busy_room(self):
        b = bridge.Bridge(None, 'Test')
        b.local = '127.0.0.1'
        b.transport = lambda: 'PLAYING'
        b.source = lambda: 'x-other:music'
        b.av = mock.Mock(side_effect=AssertionError)
        b.play('test')
        self.assertEqual(b.state, 'other_source')
        b.transport = lambda: 'PAUSED_PLAYBACK'
        b.source = lambda: 'http://127.0.0.1:1234/' + 'a'*48 + '/stream.wav'
        b.play('test')
        self.assertEqual(b.state, 'paused')

    def test_status_file_is_local_only(self):
        with tempfile.TemporaryDirectory() as d:
            h = bridge.Health('Desk', 'Test')
            h.path = Path(d) / 'state.json'
            h.update('connecting', 'checking', selected=True, host='192.0.2.5')
            self.assertEqual(json.loads(h.path.read_text())['host'], '192.0.2.5')
            self.assertEqual(bridge.STATE, dict(selected=True, streaming=False))
            h.update('playing', 'ok')
            self.assertTrue(bridge.STATE['streaming'])


class EndMonitor(Exception):
    pass


class StreamTest(unittest.TestCase):
    def test_real_local_wav_socket_recovery_and_reconnect(self):
        # Fake transport and capture only. Exercise real monitor, HTTP server and named-event API.
        signal = b'\x30\x00' * 960
        done = threading.Event()
        readers = []
        starts = []
        errors = []
        uri = ''
        state = 'STOPPED'
        button = bridge.kernel.CreateEventW(None, False, False, None)
        activate = bridge.kernel.CreateEventW(None, False, False, None)

        def read_audio(url):
            try:
                client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with client.open(url, timeout=3) as stream:
                    self.assertEqual(stream.read(4), b'RIFF')
                    while stream.read(3840):
                        pass
            except Exception as exc:
                errors.append(exc)

        def fake_call(ip, service, action, data):
            nonlocal uri, state
            self.assertEqual(ip, '127.0.0.1')
            if action == 'GetTransportInfo':
                return {'CurrentTransportState': state}
            if action == 'GetMediaInfo':
                return {'CurrentURI': uri}
            if action == 'SetAVTransportURI':
                uri = ET.fromstring('<a>'+data+'</a>').findtext('CurrentURI')
            elif action == 'Play':
                state = 'PLAYING'
                starts.append(uri)
                reader = threading.Thread(target=read_audio, args=(uri,), daemon=True)
                reader.start()
                readers.append(reader)
            elif action == 'Stop':
                state = 'STOPPED'
            else:
                self.fail(action)
            return {}

        cap = mock.Mock()
        def capture():
            if done.is_set():
                raise EndMonitor()
            return signal
        cap.read.side_effect = capture
        def run():
            try:
                bridge.monitor(locator, 'Test', health, activate, button)
            except EndMonitor:
                pass
            except Exception as exc:
                errors.append(exc)

        def wait_for(predicate, timeout=7):
            deadline = time.monotonic() + timeout
            while not predicate() and not errors and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertFalse(errors, errors)
            self.assertTrue(predicate(), (health.values, len(starts)))

        locator = recovery.Locator('Desk', '127.0.0.1', lambda _: room())
        with tempfile.TemporaryDirectory() as d, mock.patch.object(bridge,'call',fake_call), \
                mock.patch.object(bridge,'win') as win, \
                mock.patch.object(recovery,'discover',return_value=['127.0.0.1']):
            health = bridge.Health('Desk','Test')
            health.path = Path(d) / 'status.json'
            win.current.return_value = win.find.return_value = 'Test'
            win.Loopback.return_value = cap
            worker = threading.Thread(target=run,daemon=True)
            worker.start()
            try:
                wait_for(lambda: health.values['streaming'])
                state = 'STOPPED'
                wait_for(lambda: health.values['state'] == 'retrying')
                wait_for(lambda: len(starts) == 2 and health.values['streaming'])
                state = 'PAUSED_PLAYBACK'
                wait_for(lambda: health.values['state'] == 'paused')
                self.assertEqual(len(starts), 2)
                bridge.kernel.SetEvent(button)
                wait_for(lambda: len(starts) == 3 and health.values['streaming'])
                uri = 'another:source'
                wait_for(lambda: health.values['state'] == 'other_source')
                self.assertEqual(len(set(starts)), 3)
                self.assertEqual(state, 'PLAYING')
                win.select.assert_not_called()
            finally:
                done.set()
                worker.join(5)
                for reader in readers:
                    reader.join(3)
                bridge.kernel.CloseHandle(button)
                bridge.kernel.CloseHandle(activate)
            self.assertFalse(worker.is_alive())
            self.assertFalse(errors, errors)
            cap.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
