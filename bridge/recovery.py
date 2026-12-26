"""Recovery policy and local network discovery for the Windows Sonos bridge."""
import ipaddress
import logging
import select
import socket
import time
from urllib.parse import urlparse


def interfaces():
    """Use Windows' list of host IPv4 addresses, even if multicast defaults to loopback."""
    try:
        addresses = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET,
                                       socket.SOCK_DGRAM)
    except OSError:
        addresses = []
    return sorted({entry[4][0] for entry in addresses
                   if not ipaddress.ip_address(entry[4][0]).is_loopback})


def discover(timeout=2.5):
    """Send on each usable interface. One deadline covers all probes and replies."""
    sockets = []
    seen = set()
    try:
        for address in interfaces() + ['0.0.0.0']:
            s = None
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sockets.append(s)
                s.bind((address, 0))
                if address != '0.0.0.0':
                    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                                 socket.inet_aton(address))
                for target in ('urn:schemas-upnp-org:device:ZonePlayer:1', 'ssdp:all'):
                    msg = ('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n'
                           'MAN: "ssdp:discover"\r\nMX: 1\r\nST: ' + target + '\r\n\r\n')
                    s.sendto(msg.encode('ascii'), ('239.255.255.250', 1900))
            except OSError:
                logging.debug('Skipping unavailable interface %s', address)
                if s is not None:
                    sockets.pop().close()
        deadline = time.monotonic() + timeout
        while sockets and len(seen) < 25:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            for s in select.select(sockets, [], [], remaining)[0]:
                try:
                    data, (ip, _) = s.recvfrom(8192)
                except OSError:
                    continue
                if ip not in seen and (b'zoneplayer:' in data.lower() or b'sonos/' in data.lower()):
                    seen.add(ip)
                    yield ip
    finally:
        for s in sockets:
            s.close()


def coordinator(topo, room):
    for group in topo.iter('ZoneGroup'):
        members = group.findall('ZoneGroupMember')
        if any((m.get('ZoneName') or '').casefold() == room.casefold() for m in members):
            for member in members:
                if member.get('UUID') == group.get('Coordinator'):
                    return urlparse(member.get('Location')).hostname
    return None


class Locator:
    def __init__(self, room, host, topology):
        self.room = room
        self.host = host
        self.topology = topology
        self.last_good = None
        self.failed = set()

    def candidates(self):
        # On a failed connection give discovery priority over stale addresses.
        known = list(dict.fromkeys(h for h in (self.last_good, self.host) if h))
        yield from (h for h in known if h not in self.failed)
        yield from discover()
        yield from (h for h in known if h in self.failed)

    def locate(self, stop):
        if not self.room:
            raise RuntimeError('Set a Sonos room in config.json.')
        seen = set()
        found = False
        for host in self.candidates():
            if stop.is_set():
                return None
            if host in seen:
                continue
            seen.add(host)
            try:
                ip = coordinator(self.topology(host), self.room)
            except (OSError, ValueError, LookupError, SyntaxError) as exc:
                logging.debug('Cannot read topology from %s: %s', host, exc)
                self.failed.add(host)
                continue
            found = True
            if ip:
                return ip
        if found:
            raise RuntimeError('Room "{}" was not found. Check the room name.'.format(self.room))
        raise RuntimeError('No Sonos players responded. Check power and the local network.')

    def connected(self, ip):
        self.last_good = ip
        self.failed.clear()


def retry_delay(failures):
    return min(30, 2 ** min(5, max(0, failures - 1)))


def playback_state(transport, same_source, live, signal, age, idle):
    """Differentiate an interrupted stream from an intentional handoff or pause."""
    if not same_source:
        return 'other_source'
    if transport == 'PAUSED_PLAYBACK':
        return 'paused'
    if transport == 'PLAYING' and idle < 2:
        return 'playing'
    if transport == 'STOPPED' and live:
        return 'retry' if signal else 'waiting'
    if (live and idle > 6) or age > 12:
        return 'retry'
    return 'connecting'
