#!/usr/bin/env python3
"""Generate a Windows-like test disk in a brand-new directory, without mounting it."""
import argparse
import json
import os
import tempfile
from pathlib import Path

from virt.firmware.varstore.edk2 import Edk2VarStore

from common import (GIB, MIB, ORIGINALS, SECTOR, WIN, check, chunks, device, fingerprint,
                    read_table, require_user, run, safe, sha)


def sparse(path, length):
    with path.open('xb') as stream:
        stream.truncate(length)


def install_image(raw, part, path):
    check(path.stat().st_size == part['size'] * SECTOR, 'Partition image size mismatch')
    with raw.open('r+b') as dest, path.open('rb') as source:
        for offset, payload in chunks(source):
            wrote = os.pwrite(dest.fileno(), payload, part['start'] * SECTOR + offset)
            check(wrote == len(payload), 'Short image write')


def stub(work, name, message):
    cfg, binary = work / (name + '.cfg'), work / (name + '.efi')
    cfg.write_text(f"set timeout=-1\nmenuentry '{message}' {{\n echo '{message}'\n sleep 300\n}}\n")
    run('grub-mkstandalone', '-O', 'x86_64-efi', '--locales=', '--themes=', '--fonts=',
        '--install-modules=normal part_gpt fat sleep echo efi_gop all_video gfxterm terminal',
        '-o', binary, 'boot/grub/grub.cfg=' + str(cfg))
    return binary


def make_esp(work, part):
    fat = work / 'esp.fat'
    sparse(fat, part['size'] * SECTOR)
    run('mkfs.fat', '-F', '32', '-n', 'SYSTEM', '-i', '1975ABCD', fat)
    for sub in ('', '/Microsoft', '/Microsoft/Boot', '/Boot', '/Lenovo'):
        run('mmd', '-i', fat, '::/EFI' + sub)
    paths = {
        WIN: stub(work, 'windows', 'WINDOWS BOOT MANAGER - EFI WITNESS SUCCESS'),
        'Boot/BOOTX64.EFI': stub(work, 'fallback', 'OEM FALLBACK STUB - NOT WINDOWS'),
        'Microsoft/Boot/BCD': work / 'dummy-bcd',
        'Lenovo/guard.txt': work / 'oem-guard',
    }
    paths['Microsoft/Boot/BCD'].write_text('Synthetic BCD sentinel only\n')
    paths['Lenovo/guard.txt'].write_text('Synthetic OEM sentinel only\n')
    for relative in ORIGINALS:
        run('mcopy', '-i', fat, paths[relative], '::/EFI/' + relative)
    run('fsck.fat', '-n', fat)
    return fat, {name: sha(path.read_bytes()) for name, path in paths.items()}


def make_disk(root, compact):
    raw = root / 'disk.raw'
    length = 38 * GIB if compact else 500_000_000_000
    gap = 35 if compact else 80
    sparse(raw, length)
    unit = MIB // SECTOR
    recovery = (length // MIB - 1025) * unit
    windows_end = recovery - gap * GIB // SECTOR
    layout = f'''label: gpt
start={unit},size={260*unit},type=uefi,name="EFI system partition"
start={261*unit},size={16*unit},type=e3c9e316-0b5c-4db8-817d-f92df00215ae,name="Microsoft reserved partition"
start={277*unit},size={windows_end-277*unit},type=ebd0a0a2-b9e5-4433-87c0-68b6b72699c7,name="Basic data partition"
start={recovery},size={1024*unit},type=de94bba4-06d1-4d40-a16a-bfd50179d6ac,name="Windows RE tools",attrs="RequiredPartition GUID:63"
'''
    run('sfdisk', '--wipe=never', '--wipe-partitions=never', raw, input=layout.encode())
    run('sfdisk', '--verify', raw)
    parts = json.loads(run('sfdisk', '--json', raw))['partitiontable']['partitions']
    with tempfile.TemporaryDirectory(dir=root) as folder:
        temp = Path(folder)
        for part, label in zip(parts[2:], ('Windows', 'WinRE')):
            file = temp / (label + '.ntfs')
            sparse(file, part['size'] * SECTOR)
            # mkntfs requires force for newly created regular files.
            run('mkntfs', '-F', '-Q', '-L', label, '-p', str(part['start']),
                '-s', '512', '-H', '255', '-S', '63', file)
            sentinel = temp / (label + '.txt')
            sentinel.write_text(label + ' synthetic guard\n')
            run('ntfscp', file, sentinel, '/guard.txt')
            check(run('blkid', '-p', '-s', 'TYPE', '-o', 'value', file).strip() == b'ntfs',
                  'Missing NTFS signature')
            install_image(raw, part, file)
        fat, hashes = make_esp(temp, parts[0])
        install_image(raw, parts[0], fat)
    with raw.open('rb') as f:
        table = read_table(f.read(34*SECTOR), os.pread(f.fileno(), 33*SECTOR, length-33*SECTOR), length)
        check(len(table) == 4, 'Expected four original partitions')
    raw.chmod(0o400)
    return {'raw_fingerprint': fingerprint(raw), 'gap_gib': gap, 'gap_start': windows_end,
            'esp': {k: parts[0][k] for k in ('start', 'size', 'uuid')}, 'efi_hashes': hashes}


def generate(output, template, compact=False):
    require_user()
    template = safe(template)
    check(0 < template.stat().st_size <= 16*MIB, 'Expected a small OVMF VARS template')
    ovmf = Edk2VarStore(str(template))
    values = ovmf.get_varlist()
    check(not any(key.startswith('Boot') for key in values), 'Use an unused OVMF VARS template')
    root = safe(output, new=True)
    manifest = make_disk(root, compact)
    values.set_boot_entry(25, 'Windows Boot Manager', device(manifest['esp'], WIN))
    values.append_boot_order(25)
    firmware = root / 'baseline.fd'
    data = ovmf.bytes_varstore(values)
    with firmware.open('xb') as f:
        f.write(data)
    firmware.chmod(0o400)
    manifest['vars_sha256'] = sha(data)
    with (root / 'fixture.json').open('x') as f:
        json.dump(manifest, f, indent=2)
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output')
    parser.add_argument('--ovmf-vars', required=True)
    parser.add_argument('--compact', action='store_true', help='38 GiB sparse logical size for tests')
    args = parser.parse_args()
    print(json.dumps(generate(args.output, args.ovmf_vars, args.compact), indent=2))
