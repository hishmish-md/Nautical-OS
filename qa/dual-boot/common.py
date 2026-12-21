"""Shared validators for disposable, local, regular-file dual-boot fixtures."""
import errno
import hashlib
import json
import os
import re
import stat
import struct
import subprocess
import zlib
from pathlib import Path

from virt.firmware.efi.bootentry import BootEntry
from virt.firmware.efi.devpath import DevicePath, DevicePathElem
from virt.firmware.varstore.edk2 import Edk2VarStore

MIB = 1024**2
GIB = 1024**3
SECTOR = 512
WIN = 'Microsoft/Boot/bootmgfw.efi'
NAUTICAL = 'Nautical/grubx64.efi'
ORIGINALS = (WIN, 'Microsoft/Boot/BCD', 'Boot/BOOTX64.EFI', 'Lenovo/guard.txt')
LINUX = '0fc63daf-8483-4772-8e79-3d69d8477de4'


def check(condition, message):
    if not condition:
        raise ValueError(message)


def require_user():
    check(os.geteuid() != 0, 'Use an ordinary Linux account, never root.')
    os.umask(0o077)
    os.environ['LC_ALL'] = 'C'


def safe(path, *, new=False):
    """Refuse symlinks, special files, and device or kernel namespaces."""
    path = Path(path).absolute()
    check(path.resolve() == path and '..' not in path.parts, f'Use a direct path: {path}')
    check(path.parts[1:2] not in [('dev',), ('sys',), ('proc',)], 'Unsafe path')
    if new:
        check(path.parent.is_dir(), 'Create the destination parent first')
        path.mkdir(mode=0o700, exist_ok=False)
    else:
        check(stat.S_ISREG(path.lstat().st_mode), f'Expected a regular file: {path}')
    return path


def run(*args, **kwargs):
    return subprocess.check_output(args, **kwargs)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def chunks(stream):
    """Read only allocated extents. Never expand a sparse half-terabyte image."""
    fd = stream.fileno()
    size = os.fstat(fd).st_size
    offset = total = 0
    while offset < size:
        try:
            offset = os.lseek(fd, offset, os.SEEK_DATA)
        except OSError as error:
            if error.errno == errno.ENXIO:
                return
            raise
        end = os.lseek(fd, offset, os.SEEK_HOLE)
        total += end - offset
        check(end > offset and total < 2 * GIB, 'Expected a sparse local fixture')
        while offset < end:
            data = os.pread(fd, min(MIB, end - offset), offset)
            check(data, 'Unexpected end of image')
            yield offset, data
            offset += len(data)


def fingerprint(path):
    h = hashlib.sha256()
    with safe(path).open('rb') as stream:
        h.update(struct.pack('<Q', path.stat().st_size))
        for offset, data in chunks(stream):
            h.update(struct.pack('<QQ', offset, len(data)))
            h.update(data)
    return h.hexdigest()


def read_table(first, last, size):
    """Independently check both GPT copies and return raw entries in slot order."""
    check(len(first) == 34 * SECTOR and len(last) == 33 * SECTOR, 'Short GPT read')
    end = size // SECTOR - 1
    check(first[510:512] == b'\x55\xaa' and first[450] == 0xee, 'Missing protective MBR')
    check(first[1024:] == last[:-512], 'Partition arrays disagree')
    primary, backup = first[512:1024], last[-512:]
    for head, here, other, start in ((primary, 1, end, 2), (backup, end, 1, end-32)):
        magic, rev, length, crc, reserved, a, b = struct.unpack_from('<8sIIIIQQ', head)
        check((magic, rev, length, reserved, a, b) == (b'EFI PART', 65536, 92, 0, here, other),
              'Unexpected GPT header')
        check(zlib.crc32(head[:16] + bytes(4) + head[20:92]) == crc, 'GPT header CRC')
        check(struct.unpack_from('<QIII', head, 72) ==
              (start, 128, 128, zlib.crc32(first[1024:])), 'GPT array geometry or CRC')
    check(primary[40:72] == backup[40:72], 'GPT bounds or identity differ')
    rows = [first[i:i+128] for i in range(1024, len(first), 128)]
    active = [row for row in rows if any(row)]
    check(rows[:len(active)] == active, 'Non-contiguous GPT slots')
    check(len({row[16:32] for row in active}) == len(active), 'Duplicate partition IDs')
    return active


def load_fixture(directory):
    path = Path(directory).absolute()
    raw, nv = safe(path / 'disk.raw'), safe(path / 'baseline.fd')
    manifest = json.loads(safe(path / 'fixture.json').read_text())
    check(fingerprint(raw) == manifest['raw_fingerprint'], 'Baseline extents or bytes changed')
    check(sha(nv.read_bytes()) == manifest['vars_sha256'], 'Baseline firmware changed')
    return path, manifest


def overlay_info(image, fixture):
    """Check the backing path before allowing qemu-img to open any backing file."""
    image = safe(image)
    raw = safe(fixture / 'disk.raw')
    with image.open('rb') as f:
        h = f.read(104)
        magic, version, offset, length = struct.unpack_from('>4sIQI', h)
        check((magic, version) == (b'QFI\xfb', 3) and 104 <= offset < MIB and 0 < length < 4096,
              'Expected direct qcow2 v3 overlay')
        check(struct.unpack_from('>Q', h, 72)[0] == 0, 'Unexpected qcow2 features or dirty disk')
        f.seek(offset)
        check(f.read(length) == os.fsencode(raw), 'Overlay does not point to this raw fixture')
    info = json.loads(run('qemu-img', 'info', '--output=json', '-f', 'qcow2', image))
    check(info['backing-filename-format'] == 'raw' and info['virtual-size'] == raw.stat().st_size,
          'Unexpected backing format or size')
    return image


def device(esp, loader):
    dev = DevicePath.filepath('\\EFI\\' + loader.replace('/', '\\'))
    hd = DevicePathElem()
    hd.set_gpt(1, esp['start'], esp['size'], esp['uuid'])
    dev.insert(0, hd)
    return dev


def variable(v):
    return (v.guid, v.attr, v.data)


def firmware_state(fixture, manifest, source, control):
    base = Edk2VarStore(str(fixture / 'baseline.fd')).get_varlist()
    source = safe(source)
    check(source.stat().st_size == (fixture / 'baseline.fd').stat().st_size, 'Bad OVMF size')
    store = Edk2VarStore(str(source))
    values = store.get_varlist()
    check('BootNext' not in values, 'A one-time boot is already pending')
    check(variable(values['Boot0019']) == variable(base['Boot0019']), 'Windows record changed')
    check(variable(values['BootOrder'])[:2] == variable(base['BootOrder'])[:2], 'Order attributes')
    order = [n for n, in struct.iter_unpack('<H', values['BootOrder'].data)]
    check(25 in order and len(order) == len(set(order)), 'Missing Windows or duplicate boot entries')
    for key, option in values.items():
        if re.fullmatch(r'Boot[0-9A-Fa-f]{4}', key) and int(key[4:], 16) not in order:
            check(str(BootEntry(option.data).title) != 'Nautical', 'Unordered Nautical record')
    found = []
    for number in order:
        option = values[f'Boot{number:04X}']
        entry = BootEntry(option.data)
        if str(entry.title) == 'Nautical':
            wanted = bytes(device(manifest['esp'], NAUTICAL))
            actual = bytes(entry.devicepath)
            check(actual[:42] == wanted[:42] and actual[42:].lower() == wanted[42:].lower(),
                  'Wrong Nautical EFI file or partition')
            check(entry.attr & 1 and option.attr == 7 and option.guid == base['Boot0019'].guid,
                  'Inactive or malformed Nautical entry')
            found.append(number)
    check(found == ([] if control else [order[-1]]), 'Expected only the appended Nautical entry')
    return store, values, order
