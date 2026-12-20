import urllib.request as web,xml.etree.ElementTree as tree
def call(ip,service,action,data=""):
    s="urn:schemas-upnp-org:service:"+service+":1"
    path="ZoneGroupTopology" if service=="ZoneGroupTopology" else "MediaRenderer/"+service
    body=f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:{action} xmlns:u="{s}">{data}</u:{action}></s:Body></s:Envelope>'
    req=web.Request("http://"+ip+":1400/"+path+"/Control",body.encode(),{'Content-Type':'text/xml; charset="utf-8"','SOAPACTION':f'"{s}#{action}"'})
    with web.urlopen(req,timeout=3) as f:
        return {v.tag:v.text for v in tree.fromstring(f.read())[0][0]}
inst="<InstanceID>0</InstanceID>"
chan=inst+"<Channel>Master</Channel>"
import os, sys, subprocess, socket, http.server, threading, time, struct, secrets
from pathlib import Path
base=Path(__file__).resolve().parent
# Already running? Exit at once, so the watchdog task can safely launch this every minute.
if not {'--list','--select','-h','--help'} & set(sys.argv[1:]):
    import ctypes as _c
    if _c.WinDLL('kernel32').OpenEventW(0x00100000,False,r'Local\SonosBridgeSwitch'): sys.exit()
if Path(sys.executable).name.lower()=='pythonw.exe':
    subprocess.Popen([str(Path(sys.executable).with_name('python.exe')),str(Path(__file__).resolve()),*sys.argv[1:]],
        cwd=base,creationflags=subprocess.CREATE_NO_WINDOW)
    sys.exit()

import win_audio as win
import audioop, ctypes, tempfile, logging, logging.handlers
from urllib.parse import urlparse
from collections import deque
import argparse, json
ap=argparse.ArgumentParser(description='Stream a Windows playback device to a Sonos room.')
ap.add_argument('--room',help='Sonos room name, as shown in the Sonos app')
ap.add_argument('--device',help='Windows playback device to capture (default: "Sonos Desk")')
ap.add_argument('--host',help='IP of any Sonos player, if discovery fails on your network')
ap.add_argument('--select',action='store_true',help='also make the device the Windows default')
ap.add_argument('--list',action='store_true',help='list playback devices and Sonos rooms, then exit')
args=ap.parse_args()
cfg=json.loads((base/'config.json').read_text(encoding='utf-8')) if (base/'config.json').exists() else {}
ROOM=args.room or cfg.get('room')
DEVICE_NAME=args.device or cfg.get('device') or 'Sonos Desk'
HOST=args.host or cfg.get('host')
kernel=ctypes.WinDLL('kernel32',use_last_error=True)
kernel.CreateEventW.restype=ctypes.c_void_p
activate=kernel.CreateEventW(None,False,False,r'Local\SonosBridgeSwitch')
existing=ctypes.get_last_error()==183
if args.select:
    win.select(win.find(DEVICE_NAME))
    kernel.SetEvent(ctypes.c_void_p(activate))
if existing and not args.list:sys.exit()
log=logging.handlers.RotatingFileHandler(Path(tempfile.gettempdir())/'SonosBridge.log',maxBytes=150000,backupCount=1)
logging.basicConfig(handlers=[log],level=logging.INFO,format='%(asctime)s %(message)s')
# Allow the player to start before using quiet intervals to reduce its lead.
TRIM_SECONDS=0.16
now_s=time.perf_counter

# Local status for the Sonos Sync Chrome extension: is PC audio going to the Sonos right now?
import json
STATE={'selected':False,'streaming':False}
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
if not args.list: threading.Thread(target=serve_state,daemon=True).start()
def discover():
    if HOST: yield HOST
    seen=set()
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
        s.settimeout(2)
        s.sendto(b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 1\r\nST: urn:schemas-upnp-org:device:ZonePlayer:1\r\n\r\n',('239.255.255.250',1900))
        try:
            for _ in range(25):
                packet,addr=s.recvfrom(4096)
                if addr[0] not in seen:
                    seen.add(addr[0])
                    yield addr[0]
        except socket.timeout: pass
def topology(host):
    return tree.fromstring(call(host,"ZoneGroupTopology","GetZoneGroupState")["ZoneGroupState"])
def locate():
    if not ROOM: raise RuntimeError('Set your Sonos room with --room or config.json.')
    for host in discover():
        try: topo=topology(host)
        except Exception: continue
        for group in topo.iter('ZoneGroup'):
            members=group.findall('ZoneGroupMember')
            if any((m.get('ZoneName') or '').lower()==ROOM.lower() for m in members):
                coord=next(m for m in members if m.get('UUID')==group.get('Coordinator'))
                ip=urlparse(coord.get('Location')).hostname
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
                    s.connect((ip,1400))
                    return ip,s.getsockname()[0]
        raise RuntimeError(f'No Sonos room named "{ROOM}". Run with --list to see them.')
    raise RuntimeError('No Sonos players found. Check this PC is on the same network.')

if args.list:
    print('Windows playback devices:')
    for _,name in win.endpoints(): print('  '+name)
    print('Sonos rooms:')
    for host in discover():
        try: topo=topology(host)
        except Exception: continue
        for name in sorted({m.get('ZoneName') for m in topo.iter('ZoneGroupMember')}): print('  '+name)
        break
    else: print('  (none found)')
    sys.exit()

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
    def __init__(self):
        self.stop=threading.Event()
        self.cv=threading.Condition()
        self.seq=0
        self.recent=deque(maxlen=7)
        self.captured=now_s()
        self.data=bytes(3840)
        self.rate=48000
        self.device=DEVICE_NAME
        self.interrupted=False
        self.signal=False
        self.last=self.peak=0
        self.path='/'+secrets.token_hex(24)+'/stream.wav'
        self.thread=threading.Thread(target=self.run,daemon=True)
    def av(self,a,b=''): return call(self.ip,'AVTransport',a,inst+b)
    def source(self): return self.av('GetMediaInfo')['CurrentURI'] or ''

    def push(self,data):
        captured=now_s()
        if audioop.max(data,2)>20:self.signal=True
        with self.cv:
            self.captured=captured
            self.seq+=1
            self.data=data
            self.recent.append(data)
            self.cv.notify_all()
    def run(self):
        server=None
        started=False
        try:
            self.ip,local=locate()
            if self.stop.is_set(): return
            server=http.server.ThreadingHTTPServer((local,0),Handler)
            server.bridge=self
            threading.Thread(target=server.serve_forever,daemon=True).start()
            uri='http://%s:%d%s'%(local,server.server_port,self.path)
            if self.stop.is_set():return
            self.av('SetAVTransportURI',f'<CurrentURI>{uri}</CurrentURI><CurrentURIMetaData></CurrentURIMetaData>')
            started=True
            self.av('Play','<Speed>1</Speed>')
            begin=now_s()
            live=False
            verified=False
            while not self.stop.wait(1):
                state=self.av('GetTransportInfo')['CurrentTransportState']
                if self.path.split('/')[1] not in self.source():
                    self.interrupted=True
                    break
                elapsed=now_s()-begin
                if state=='PLAYING' and now_s()-self.last<1:
                    if not live:
                        live=True
                        logging.info('Sonos playing from %s, %d Hz',self.device,self.rate)

                    if elapsed>10500:break
                    if self.signal and not verified:
                        logging.info('Audio detected, playback %s',self.av('GetPositionInfo')['RelTime'])
                        verified=True
                elif live and state in ('STOPPED','PAUSED_PLAYBACK'):
                    self.interrupted=True
                    break
                elif elapsed>10 and now_s()-self.last>6:raise RuntimeError('Sonos disconnected.')
        except Exception as exc:
            logging.exception('Stream failed')

        finally:
            self.stop.set()
            if started:
                try:
                    if self.path.split('/')[1] in self.source():self.av('Stop')
                except Exception:pass
            if server:server.shutdown();server.server_close()

            logging.info('Stream closed')

# Only read the dedicated render device. When an app explicitly selects
# that device, it can play independently of the system default.
def monitor():
    desk=win.find(DEVICE_NAME)
    cap=win.Loopback(desk)
    b=None
    selected=False
    paused=False
    last_sound=next_check=retry=0
    clock=now_s()
    first=True
    try:
        while True:
            now=now_s()
            force=kernel.WaitForSingleObject(ctypes.c_void_p(activate),0)==0
            if now>=next_check or force:
                default=win.current()==desk
                if default!=selected or force:
                    selected=default
                    paused=False
                    retry=0
                    # On sign-in, wait for sound instead of interrupting other music.
                    if first and not force:paused=True
                    if not selected:last_sound=0
                    logging.info('Device is default: %s',selected)
                next_check=now+.35
                first=False
            data=cap.read()
            now=now_s()
            if data:clock=now
            elif now-clock>=.018:
                frames=min(4800,round((now-clock)*48000))
                data=bytes(frames*4)
                clock=now
            signal=data and audioop.max(data,2)>10
            if signal:
                if now-last_sound>2:
                    logging.info('Sound on device, peak %d',audioop.max(data,2))
                    paused=False
                last_sound=now
            if b and not b.thread.is_alive():
                paused=b.interrupted
                b=None
                retry=now+(.1 if paused else 1.5)
            wanted=not paused and (selected or now-last_sound<15)
            if not b and wanted and now>=retry:
                b=Bridge()
                b.thread.start()
            if b:
                if data:b.push(data)
                if not wanted:b.stop.set()
            STATE['selected']=selected
            STATE['streaming']=b is not None
            time.sleep(.004 if b else .009)
    finally:
        if b:b.stop.set()
        cap.close()

logging.info('Monitoring %s for room %s',DEVICE_NAME,ROOM)
while True:
    try:monitor()
    except Exception:
        logging.exception('Waiting for audio endpoint')
        time.sleep(5)
