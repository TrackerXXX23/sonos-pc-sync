"""Windows Core Audio helpers (playback endpoints only), via plain ctypes."""
import ctypes as c, uuid, struct, time, sys
from ctypes import c_void_p as P, c_uint32 as U, c_int64 as Q, byref as ref

ole = c.OleDLL("ole32")
ole.CoInitializeEx(None, 0)

def guid(s): return c.create_string_buffer(uuid.UUID(s).bytes_le)

def com(obj, idx, types=(), args=()):
    vtable = c.cast(obj, c.POINTER(c.POINTER(P))).contents
    hr = c.WINFUNCTYPE(c.c_long, P, *types)(vtable[idx])(obj, *args)
    if hr < 0: raise OSError(f'Core Audio {idx}: {hr & 0xffffffff:08x}')
    return hr

def create(clsid, iid):
    obj = P()
    ole.CoCreateInstance(guid(clsid), None, 23, guid(iid), ref(obj))
    return obj

enum = create('BCDE0395-E52F-467C-8E3D-C4579291692E', 'A95664D2-9614-4F35-A746-DE8DB63617E6')
FRIENDLY_NAME = struct.pack('<16sI', uuid.UUID('a45c254e-df1c-4efd-8020-67d146a850e0').bytes_le, 14)

def _id(dev):
    value = P()
    com(dev, 5, (P,), (ref(value),))
    text = c.wstring_at(value)
    ole.CoTaskMemFree(value)
    return text

def _name(dev):
    store = P()
    com(dev, 4, (U, P), (0, ref(store)))           # OpenPropertyStore(STGM_READ)
    try:
        key = c.create_string_buffer(FRIENDLY_NAME)
        var = c.create_string_buffer(32)              # PROPVARIANT
        com(store, 5, (P, P), (key, var))             # GetValue
        try:
            vt = struct.unpack_from('<H', var.raw)[0]
            ptr = struct.unpack_from('<Q', var.raw, 8)[0]
            return c.wstring_at(ptr) if vt == 31 and ptr else ''
        finally:
            ole.PropVariantClear(var)
    finally:
        com(store, 2)

def endpoints():
    """[(endpoint_id, friendly_name)] for every active playback device."""
    col = P()
    com(enum, 3, (U, U, P), (0, 1, ref(col)))        # EnumAudioEndpoints(eRender, ACTIVE)
    try:
        n = U()
        com(col, 3, (P,), (ref(n),))
        out = []
        for i in range(n.value):
            dev = P()
            com(col, 4, (U, P), (i, ref(dev)))
            try: out.append((_id(dev), _name(dev)))
            finally: com(dev, 2)
        return out
    finally:
        com(col, 2)

def find(name):
    """Endpoint id of the playback device whose name starts with `name`."""
    name = name.lower()
    for eid, fname in endpoints():
        if fname.lower().startswith(name): return eid
    raise LookupError(f'No playback device named "{name}". Run with --list to see them.')

def policy(): return create("870af99c-171d-4f9e-af0d-e63df40c2bc9", "f8679f50-850a-41cf-9c72-430f290290c8")

def select(device):
    """Make `device` the default playback device."""
    pol = policy()
    try:
        for role in (0, 1): com(pol, 13, (c.c_wchar_p, U), (device, role))
    finally: com(pol, 2)

def current(role=1):
    dev = P()
    com(enum, 4, (U, U, P), (0, role, ref(dev)))
    try: return _id(dev)
    finally: com(dev, 2)

def device(id):
    dev = P()
    com(enum, 5, (c.c_wchar_p, P), (id, ref(dev)))
    return dev

def activate(id, iid):
    dev = device(id)
    ptr = P()
    try: com(dev, 3, (P, U, P, P), (guid(iid), 23, None, ref(ptr)))
    finally: com(dev, 2)
    return ptr

class Loopback:
    """Captures what Windows plays on one endpoint (48 kHz, 16-bit stereo)."""
    def __init__(self, device_id):
        self.pipe = P()
        self.client = activate(device_id, '1CB9AD4C-DBFA-4c32-B178-C2F568A703B2')
        fmt = c.create_string_buffer(struct.pack('<HHIIHHH', 1, 2, 48000, 192000, 4, 16, 0))
        try:
            com(self.client, 3, (U, U, Q, Q, P, P), (0, 0x20000 | 0x80000000, 1500000, 0, fmt, None))
            com(self.client, 14, (P, P), (guid('C8ADBD64-E71E-48a0-A4DE-185C395CD317'), ref(self.pipe)))
            com(self.client, 10)
        except:
            self.close()
            raise
    def read(self):
        size = U(); data = P(); flags = U()
        pcm = bytearray()
        while True:
            com(self.pipe, 5, (P,), (ref(size),))
            if not size.value: break
            com(self.pipe, 3, (P, P, P, P, P), (ref(data), ref(size), ref(flags), None, None))
            try:
                n = size.value * 4
                pcm.extend(bytes(n) if flags.value & 2 else c.string_at(data, n))
            finally: com(self.pipe, 4, (U,), (size,))
        return bytes(pcm)
    def close(self):
        if self.pipe: com(self.pipe, 2)
        com(self.client, 2)

if __name__ == '__main__':
    for eid, name in endpoints(): print(name)
