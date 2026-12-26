import argparse
import audioop
import ctypes
import http.server
import json
import logging
import logging.handlers
import os
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request as web
import xml.etree.ElementTree as tree
from collections import deque
from pathlib import Path

import recovery
import win_audio as win

base = Path(__file__).resolve().parent
temp = Path(tempfile.gettempdir())
kernel = ctypes.WinDLL('kernel32', use_last_error=True)
kernel.CreateEventW.restype = kernel.OpenMutexW.restype = ctypes.c_void_p
kernel.CloseHandle.argtypes = [ctypes.c_void_p]
kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
kernel.SetEvent.argtypes = [ctypes.c_void_p]
TRIM_SECONDS = 0.16
now_s = time.perf_counter
STATE = {'selected': False, 'streaming': False}
heartbeat = now_s()


def ensure_tray():
    handle = kernel.OpenMutexW(0x00100000, False, r'Local\SonosPCSyncTray')
    if handle:
        kernel.CloseHandle(handle)
        return
    exe = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    try:
        subprocess.Popen([str(exe), '-NoProfile', '-STA', '-WindowStyle', 'Hidden',
                          '-ExecutionPolicy', 'Bypass', '-File', str(base / 'tray.ps1')],
                         cwd=base, creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError:
        logging.exception('Could not start the tray')


def check_heartbeat():
    # The scheduled task can replace a crashed process, but not a hung audio driver.
    while True:
        time.sleep(5)
        # Recheck before exiting so system sleep is not mistaken for a hang.
        if now_s() - heartbeat > 45:
            time.sleep(3)
        if now_s() - heartbeat > 45:
            logging.error('Bridge stopped responding. Exiting for scheduled recovery.')
            os._exit(1)


class Health:
    def __init__(self, room, device):
        self.path = temp / 'SonosBridge.status.json'
        self.values = dict(room=room, device=device, pid=os.getpid(), host='',
                           attempts=0, last_error='', last_success='', signal=False,
                           selected=False, streaming=False, state='waiting', detail='')
        self.next_write = 0

    def update(self, state, detail, **values):
        global heartbeat
        heartbeat = now_s()
        changed = state != self.values['state']
        self.values.update(values, state=state, detail=detail, streaming=state == 'playing')
        STATE.update(selected=self.values['selected'], streaming=self.values['streaming'])
        if not changed and heartbeat < self.next_write:
            return
        self.next_write = heartbeat + 2
        scratch = self.path.with_suffix('.tmp')
        try:
            scratch.write_text(json.dumps(self.values), encoding='utf-8')
            scratch.replace(self.path)
        except OSError:
            # A reader can briefly hold the previous file open on Windows.
            logging.debug('Tray status write failed', exc_info=True)


def call(ip,service,action,data=""):
    s="urn:schemas-upnp-org:service:"+service+":1"
    path="ZoneGroupTopology" if service=="ZoneGroupTopology" else "MediaRenderer/"+service
    body=f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:{action} xmlns:u="{s}">{data}</u:{action}></s:Body></s:Envelope>'
    req=web.Request("http://"+ip+":1400/"+path+"/Control",body.encode(),{'Content-Type':'text/xml; charset="utf-8"','SOAPACTION':f'"{s}#{action}"'})
    with web.urlopen(req,timeout=3) as f:
        return {v.tag:v.text for v in tree.fromstring(f.read())[0][0]}
inst="<InstanceID>0</InstanceID>"
chan=inst+"<Channel>Master</Channel>"


class StateHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self):
        body=json.dumps(STATE).encode()
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.send_header('Cache-Control','no-store')
        self.send_header('Access-Control-Allow-Origin','*')
        self.end_headers()
        self.wfile.write(body)
def serve_state():
    try:http.server.ThreadingHTTPServer(('127.0.0.1',47123),StateHandler).serve_forever()
    except Exception:logging.exception('Status endpoint failed')


def topology(host):
    return tree.fromstring(call(host,"ZoneGroupTopology","GetZoneGroupState")["ZoneGroupState"])


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self):
        b=self.server.bridge
        if self.client_address[0]!=b.ip or self.path!=b.path: return self.send_error(404)
        self.connection.settimeout(4)
        self.connection.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        try:
            self.send_response(200)
            self.send_header('Content-Type','audio/wav')
            self.send_header('Connection','close')
            self.end_headers()
            self.wfile.write(struct.pack('<4sI4s4sIHHIIHH4sI',b'RIFF',0x7ffff024,b'WAVE',b'fmt ',16,1,2,b.rate,b.rate*4,4,16,b'data',0x7ffff000))
            seq=-1
            start=now_s()
            sent=0
            report=start+4
            worst=0
            samples=0
            total=0
            while not b.stop.is_set():
                with b.cv:
                    if not b.cv.wait_for(lambda:b.seq!=seq or b.stop.is_set(),timeout=3): break
                    if b.stop.is_set(): break
                    # The WAV reader makes multiple requests while probing the header.
                    # Never replay old audio to each new connection.
                    pending=list(b.recent)[-max(1,b.seq-seq):] if seq>=0 else [b.data]
                    seq=b.seq
                    captured=b.captured
                pcm=b''.join(pending)
                age=now_s()-start
                # Feed one second per second even if Windows stops providing
                # packets between sounds. Bound drift without chopping speech.
                target=round((age-min(TRIM_SECONDS,max(0,age-1.0)*0.25))*48000)
                lead=sent+len(pcm)//4-target
                if lead>480 and audioop.max(pcm,2)<=4:
                    remove=min(lead-240,len(pcm)//8)
                    pcm=pcm[4*remove:]
                elif lead < -1920:
                    pcm=bytes(4*min(4800,-lead-480))+pcm
                if pcm:
                    self.wfile.write(pcm)
                    sent+=len(pcm)//4
                    b.last=now_s()
                    delay=b.last-captured
                    worst=max(worst,delay)
                    total+=delay
                    samples+=1
                    if b.last>=report:
                        logging.info('PC read to socket mean %.2f ms max %.2f ms, stream time vs wall %+.0f ms',total*1000/samples,worst*1000,(sent/48000-age)*1000)
                        report=b.last+60
                        worst=total=samples=0
        except OSError: pass


class Bridge:
    def __init__(self, locator, device, manual=False):
        self.locator = locator
        self.manual = manual
        self.stop = threading.Event()
        self.cv = threading.Condition()
        self.seq = 0
        self.recent = deque(maxlen=7)
        self.captured = self.progress = now_s()
        self.data = bytes(3840)
        self.rate = 48000
        self.device = device
        self.ip = ''
        self.state = 'connecting'
        self.error = ''
        self.last = self.last_signal = float('-inf')
        self.path = '/' + secrets.token_hex(24) + '/stream.wav'
        self.thread = threading.Thread(target=self.run, daemon=True)

    def av(self, action, data=''):
        return call(self.ip, 'AVTransport', action, inst + data)

    def source(self):
        return self.av('GetMediaInfo')['CurrentURI'] or ''

    def transport(self):
        return self.av('GetTransportInfo')['CurrentTransportState']

    def push(self, data, signal):
        captured = now_s()
        if signal:
            self.last_signal = captured
        with self.cv:
            self.captured = captured
            self.seq += 1
            self.data = data
            self.recent.append(data)
            self.cv.notify_all()

    def play(self, uri):
        # Never let an automatic retry replace someone else's active source.
        transport = self.transport()
        if not self.manual and transport in ('PLAYING', 'TRANSITIONING', 'PAUSED_PLAYBACK'):
            source = self.source()
            if not is_local_stream(source, self.local):
                self.state = 'other_source'
                return
            if transport == 'PAUSED_PLAYBACK':
                self.state = 'paused'
                return
        if self.stop.is_set():
            return
        self.av('SetAVTransportURI', f'<CurrentURI>{uri}</CurrentURI><CurrentURIMetaData></CurrentURIMetaData>')
        self.started = True
        self.av('Play', '<Speed>1</Speed>')
        begin = healthy_at = now_s()
        live = False
        while not self.stop.wait(1):
            self.progress = now_s()
            transport = self.transport()
            source = self.source()
            now = now_s()
            if not source and transport == 'STOPPED':
                raise RuntimeError('Speaker cleared the PC stream.')
            state = recovery.playback_state(transport, source == uri, live,
                                            now - self.last_signal < 3, now - healthy_at,
                                            now - self.last)
            if state == 'retry':
                raise RuntimeError(f'Speaker stopped receiving PC audio ({transport}).')
            self.state = state
            if state in ('other_source', 'paused', 'waiting'):
                logging.info('Room yielded: %s (%s)', state, transport)
                return
            if state == 'playing':
                healthy_at = now
                if not live:
                    live = True
                    self.locator.connected(self.ip)
                    logging.info('Sonos playing from %s via %s, %d Hz', self.device, self.ip, self.rate)
                if now - begin > 10500:
                    self.state = 'renew'
                    return

    def run(self):
        server = None
        self.started = False
        try:
            self.ip = self.locator.locate(self.stop)
            if self.stop.is_set() or not self.ip:
                return
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((self.ip, 1400))
                self.local = s.getsockname()[0]
            server = http.server.ThreadingHTTPServer((self.local, 0), Handler)
            server.bridge = self
            threading.Thread(target=server.serve_forever, daemon=True).start()
            uri = f'http://{self.local}:{server.server_port}{self.path}'
            self.play(uri)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
            if self.ip:
                self.locator.failed.add(self.ip)
            logging.warning('Stream failed: %s', self.error)
            logging.debug('Stream failure details', exc_info=True)
        finally:
            cancelled = self.stop.is_set()
            self.stop.set()
            if self.started:
                # Leave another source or an explicit pause alone.
                if cancelled or self.state == 'renew':
                    try:
                        if self.source() == uri:
                            self.av('Stop')
                    except Exception:
                        logging.debug('Stop failed', exc_info=True)
            if server:
                server.shutdown()
                server.server_close()
            logging.info('Stream closed')


def is_local_stream(uri, local):
    from urllib.parse import urlparse
    import re
    source = urlparse(uri)
    return (source.scheme == 'http' and source.hostname == local and
            bool(re.fullmatch(r'/[a-f0-9]{48}/stream\.wav', source.path)))


def triggered(event):
    return kernel.WaitForSingleObject(event, 0) == 0


def monitor(locator, device, health, activate, reconnect):
    desk = win.find(device)
    cap = win.Loopback(desk)
    b = None
    selected = None
    hold = 'waiting'
    manual = False
    last_sound = float('-inf')
    next_check = retry = next_status = 0
    clock = now_s()
    attempts = 0
    try:
        while True:
            now = now_s()
            if now >= next_check:
                default = win.current() == desk
                force = triggered(activate) or triggered(reconnect)
                if default != selected or force:
                    logging.info('Default output selected=%s, reconnect=%s', default, force)
                    if selected is not None or force:
                        hold = None
                        retry = attempts = 0
                        manual = force
                    if not default and selected:
                        last_sound = float('-inf')
                    selected = default
                    if force and b:
                        b.stop.set()
                next_check = now + .35
            data = cap.read()
            now = now_s()
            if data:
                clock = now
            elif now - clock >= .018:
                frames = min(4800, round((now - clock) * 48000))
                data = bytes(frames * 4)
                clock = now
            signal = bool(data and audioop.max(data, 2) > 10)
            if signal:
                if hold == 'waiting':
                    hold = None
                last_sound = now
            recent = now - last_sound < 3
            if b and not b.thread.is_alive():
                if manual:
                    retry = 0
                elif b.error:
                    attempts += 1
                    retry = now + recovery.retry_delay(attempts)
                    health.values['last_error'] = b.error
                    logging.info('Retry %d in %d seconds', attempts, retry - now)
                elif b.state in ('paused', 'other_source', 'waiting'):
                    hold = b.state
                b = None
            wanted = not hold and (selected or now - last_sound < 15)
            if not b and now >= retry:
                # A tray retry never switches Windows away from the user's headphones.
                if wanted:
                    b = Bridge(locator, device, manual)
                    b.thread.start()
                manual = False
            if b:
                if data:
                    b.push(data, signal)
                if not wanted:
                    b.stop.set()
                if now - b.progress > 40 and now - heartbeat > 10:
                    b.progress = now  # allow the control thread to resume after sleep
                if now - b.progress > 40:
                    raise TimeoutError('Sonos control worker stopped responding.')
            if now >= next_status:
                next_status = now + .25
                state = hold or 'waiting'
                detail = 'Waiting for audio on ' + device + '.'
                if not selected and not recent:
                    detail = 'Select ' + device + ' in Windows or your music app.'
                if b:
                    state = 'connecting'
                    detail = 'Connecting to the room.'
                    if b.ip:
                        health.values['host'] = b.ip
                    if b.state == 'playing' and not b.stop.is_set():
                        if health.values['state'] != 'playing':
                            health.values['last_success'] = time.strftime('%H:%M:%S')
                        attempts = 0
                        state = 'playing'
                        detail = 'Streaming PC audio.' if recent else 'Connected. No PC audio detected.'
                elif hold == 'paused':
                    detail = 'Sonos paused. Choose Reconnect now to resume PC audio.'
                elif hold == 'other_source':
                    detail = 'Another source has the room. Reconnect now will replace it.'
                elif wanted and retry > now:
                    state = 'retrying'
                    detail = 'Retrying in {} seconds.'.format(int(retry - now) + 1)
                health.update(state, detail, selected=selected, signal=recent, attempts=attempts)
            time.sleep(.004 if b else .009)
    finally:
        if b:
            b.stop.set()
            b.thread.join(8)
            if b.thread.is_alive():
                logging.error('Control worker stuck. Exiting for scheduled recovery.')
                os._exit(1)
        cap.close()


def main():
    ap = argparse.ArgumentParser(description='Stream a Windows playback device to a Sonos room.')
    ap.add_argument('--room', help='Sonos room name, as shown in the Sonos app')
    ap.add_argument('--device', help='Windows playback device to capture (default: "Sonos Desk")')
    ap.add_argument('--host', help='Preferred address of a Sonos player')
    ap.add_argument('--select', action='store_true', help='also make the device the Windows default')
    ap.add_argument('--list', action='store_true', help='list playback devices and Sonos rooms, then exit')
    args = ap.parse_args()
    if not args.list:
        activate = kernel.CreateEventW(None, False, False, r'Local\SonosBridgeSwitch')
        existing = ctypes.get_last_error() == 183
        if existing or Path(sys.executable).name.lower() != 'pythonw.exe':
            ensure_tray()
        if existing and not args.select:
            return
        if Path(sys.executable).name.lower() == 'pythonw.exe' and not existing:
            # Release before relaunch so the console-free child can become the singleton.
            kernel.CloseHandle(activate)
            subprocess.Popen([str(Path(sys.executable).with_name('python.exe')),
                              str(Path(__file__).resolve()), *sys.argv[1:]],
                             cwd=base, creationflags=subprocess.CREATE_NO_WINDOW)
            return

    config = base / 'config.json'
    cfg = json.loads(config.read_text(encoding='utf-8-sig')) if config.exists() else {}
    room = args.room or cfg.get('room')
    device = args.device or cfg.get('device') or 'Sonos Desk'
    locator = recovery.Locator(room, args.host or cfg.get('host'), topology)
    if args.list:
        print('Windows playback devices:')
        for _, name in win.endpoints():
            print('  ' + name)
        print('Sonos rooms:')
        for host in locator.candidates():
            try:
                topo = topology(host)
            except Exception:
                continue
            for name in sorted({m.get('ZoneName') for m in topo.iter('ZoneGroupMember')}):
                print('  ' + name)
            break
        else:
            print('  (none found)')
        return

    if args.select:
        win.select(win.find(device))
        kernel.SetEvent(activate)
    if existing:
        return
    reconnect = kernel.CreateEventW(None, False, False, r'Local\SonosBridgeReconnect')
    log = logging.handlers.RotatingFileHandler(temp / 'SonosBridge.log', maxBytes=150000,
                                               backupCount=1, encoding='utf-8')
    logging.basicConfig(handlers=[log], level=logging.INFO, format='%(asctime)s %(message)s')
    logging.info('Monitoring %s for room %s', device, room)
    health = Health(room, device)
    threading.Thread(target=serve_state, daemon=True).start()
    threading.Thread(target=check_heartbeat, daemon=True).start()
    while True:
        try:
            monitor(locator, device, health, activate, reconnect)
        except Exception as exc:
            logging.warning('Reopening Windows audio: %s', exc)
            health.update('device_error', 'Check the Windows playback device. Retrying automatically.',
                          last_error=str(exc), selected=False, signal=False)
            kernel.WaitForSingleObject(reconnect, 5000)


if __name__ == '__main__':
    main()
