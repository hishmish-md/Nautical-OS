#!/usr/bin/env python3
"""Create disposable firmware copies and disk branches. Never launch a guest."""
import argparse
import json
import struct

from virt.firmware.varstore.edk2 import Edk2VarStore

from common import (check, firmware_state, load_fixture, overlay_info, require_user, run,
                    safe, sha, variable)


def append_next(store, values, original, number):
    """Append a single authenticated-layout EDK2 variable in unused flash."""
    values.set_boot_next(number)
    record = store.bytes_var(values['BootNext'])
    pos = store.start
    while pos + 60 <= store.end and original[pos:pos+2] == b'\xaa\x55':
        name, data = struct.unpack_from('<II', original, pos + 36)
        pos = (pos + 60 + name + data + 3) & ~3
    check(pos + len(record) <= store.end and original[pos:store.end] == b'\xff' * (store.end-pos),
          'OVMF variable store not in a clean appendable state')
    return original[:pos] + record + original[pos+len(record):]


def create(fixture, destination, installed=None):
    require_user()
    root, manifest = load_fixture(fixture)
    disk = root / 'disk.raw'
    source = root / 'baseline.fd'
    if installed:
        disk = overlay_info(installed[0], root)
        source = safe(installed[1])
    store, values, order = firmware_state(root, manifest, source, not installed)
    data = source.read_bytes()
    check(data == store.filedata, 'Firmware changed during inspection')
    before = {key: variable(value) for key, value in values.items()}
    result = {'input_sha256': sha(data), 'order': [f'Boot{n:04X}' for n in order], 'branches': {}}
    work = safe(destination, new=True)
    choices = [('default', None)]
    if installed:
        choices.extend([('windows', 25), ('nautical', order[-1])])
    for label, index in choices:
        payload = data if index is None else append_next(store, values, data, index)
        copy = work / (label + '.fd')
        with copy.open('xb') as f:
            f.write(payload)
        after = Edk2VarStore(str(copy)).get_varlist()
        check(before == {k: variable(v) for k, v in after.items() if k != 'BootNext'},
              'Unexpected variable change')
        if index is not None:
            check(variable(after['BootNext']) ==
                  (after['BootOrder'].guid, 7, struct.pack('<H', index)), 'BootNext verification')
        run('qemu-img', 'create', '-q', '-f', 'qcow2', '-F', 'qcow2' if installed else 'raw',
            '-b', disk, work / (label + '.qcow2'))
        result['branches'][label] = {
            'sha256': sha(payload), 'BootNext': f'Boot{index:04X}' if index is not None else None,
        }
    check(source.read_bytes() == data, 'Input firmware changed')
    with (work / 'branches.json').open('x') as output:
        json.dump(result, output, indent=2)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixture')
    parser.add_argument('destination')
    parser.add_argument('--installed', nargs=2, metavar=('OVERLAY', 'VARS'))
    args = parser.parse_args()
    print(json.dumps(create(args.fixture, args.destination, args.installed), indent=2))
