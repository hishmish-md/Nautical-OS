#!/usr/bin/env python3
"""Verify an offline direct overlay and its original, unmodified OVMF variable file."""
import argparse
import json
import os
import re
import struct
import tempfile
import uuid
from pathlib import Path

from common import (GIB, LINUX, MIB, NAUTICAL, ORIGINALS, SECTOR, WIN, check,
                    firmware_state, load_fixture, overlay_info, read_table, require_user,
                    run, safe, sha)


def section(image, destination, offset, length):
    """Export a bounded slice to a new sparse regular file for read-only inspection."""
    options = (f'driver=raw,offset={offset},size={length},file.driver=qcow2,'
               'file.file.driver=file,file.file.filename=' + str(image).replace(',', ',,'))
    run('qemu-img', 'convert', '--image-opts', '-O', 'raw', options, destination)
    check(destination.stat().st_size == length, 'Short slice')
    return destination


def span(row):
    start, end = struct.unpack_from('<QQ', row, 32)
    return start * SECTOR, (end + 1) * SECTOR


def verify_layout(root, image, work, manifest, gib):
    raw = root / 'disk.raw'
    size = raw.stat().st_size
    primary, backup = 34*SECTOR, 33*SECTOR
    with raw.open('rb') as f:
        first, last = f.read(primary), os.pread(f.fileno(), backup, size-backup)
    before = read_table(first, last, size)
    check(len(before) == 4, 'Unexpected baseline')
    modifications = [x for x in json.loads(run('qemu-img', 'map', '-f', 'qcow2',
                                               '--output=json', image)) if x['depth'] == 0]
    for number, row in enumerate(before[1:], 2):
        lo, hi = span(row)
        for block in modifications:
            check(block['start'] >= hi or block['start'] + block['length'] <= lo,
                  f'Overlay allocation inside original partition {number}')
    front = section(image, work / 'primary', 0, primary).read_bytes()
    back = section(image, work / 'secondary', size-backup, backup).read_bytes()
    after = read_table(front, back, size)
    check(front[:512] == first[:512] and front[552:584] == first[552:584]
          and after[:4] == before, 'Protective MBR, GPT bounds, disk ID or original entries changed')
    if gib is None:
        check(not modifications and first == front and last == back, 'Cancelled disk has changes')
    else:
        check(35 <= gib <= manifest['gap_gib'], 'Expected allocation outside the fixture gap')
        check(len(after) == 6 and all(str(uuid.UUID(bytes_le=r[:16])) == LINUX for r in after[4:]),
              'Expected two new Linux partitions')
        lo, hi = span(before[2])[1], span(before[3])[0]
        check(hi - lo == manifest['gap_gib'] * GIB and lo == manifest['gap_start'] * SECTOR,
              'Inconsistent fixture gap')
        check(span(after[4]) == (lo, lo + 2*GIB)
              and span(after[5]) == (lo + 2*GIB, lo + gib*GIB), 'Unexpected Linux partition layout')
        cluster = json.loads(run('qemu-img', 'info', '-f', 'qcow2',
                                 '--output=json', image))['cluster-size']
        check(cluster <= MIB and MIB % cluster == 0, 'Unexpected cluster geometry')
        allowed = [(0, cluster), span(before[0]), (lo, lo + gib*GIB),
                   ((size-backup) // cluster * cluster, size)]
        for block in modifications:
            start, end = block['start'], block['start'] + block['length']
            check(any(left <= start and end <= right for left, right in allowed),
                  'Unexpected retained changes outside GPT, ESP and selected space')
    return after, {'gpt_before_sha256': sha(first+last), 'gpt_after_sha256': sha(front+back),
                   'original_entries_preserved': 4, 'protected_partition_allocations': 0}


def verify_esp(fat, manifest, installed):
    run('fsck.fat', '-n', fat)
    volume = run('blkid', '-p', '-s', 'UUID', '-o', 'value', fat).decode().strip()
    check(volume == '1975-ABCD', 'EFI volume ID changed')
    expected = ['EFI/', 'EFI/Microsoft/', 'EFI/Microsoft/Boot/', 'EFI/Boot/', 'EFI/Lenovo/']
    expected.extend('EFI/' + name for name in ORIGINALS)
    if installed:
        expected.extend(('EFI/Nautical/', 'EFI/' + NAUTICAL))
    paths = run('mdir', '-a', '-i', fat, '-b', '-s', '::/').decode().splitlines()
    check(sorted(name.casefold() for name in paths) == sorted('::/' + n.casefold() for n in expected),
          'Unexpected files or directories on the ESP')
    hashes = {}
    for name in ORIGINALS:
        hashes[name] = sha(run('mtype', '-i', fat, '::/EFI/' + name))
        check(hashes[name] == manifest['efi_hashes'][name], f'Changed EFI file: {name}')
    if installed:
        loader = run('mtype', '-i', fat, '::/EFI/' + NAUTICAL)
        check(loader.startswith(b'MZ') and len(loader) >= 512, 'Missing EFI loader')
        pe = struct.unpack_from('<I', loader, 60)[0]
        check(loader[pe:pe+6] == b'PE\x00\x00\x64\x86' and loader[pe+24:pe+26] == b'\x0b\x02'
              and loader[pe+92:pe+94] == b'\x0a\x00', 'Expected an x86-64 EFI application')
        check(sha(loader) not in hashes.values(), 'Nautical loader matches a fixture stub')
        hashes[NAUTICAL] = sha(loader)
    return hashes


def menu_check(boot):
    config = run('debugfs', '-R', 'cat /grub/grub.cfg', boot)
    check(config, 'Missing GRUB configuration')
    run('grub-script-check', input=config)
    text = config.decode()
    entries = re.findall(r"(?ms)^menuentry 'Windows Boot Manager' --class windows "
                         r"--id nautical-windows \{(.*?)^\}", text)
    check(len(entries) == 1, 'Expected one Windows Boot Manager entry')
    for value in ('insmod part_gpt', 'insmod fat', 'insmod chain',
                  'search --no-floppy --fs-uuid --set=win 1975-ABCD', 'chainloader ($win)/EFI/' + WIN):
        check(value in entries[0], 'Missing Windows boot command: ' + value)
    for value in ('set timeout_style=menu', 'set timeout=12', 'vmlinuz-linux', 'vmlinuz-linux-lts',
                  'initramfs-linux.img', 'initramfs-linux-lts.img', 'nautical-text-recovery'):
        check(value in text, 'Missing GRUB item: ' + value)
    return sha(config)


def verify(fixture, overlay, variables, gib=None, menu=False, prior_order=None):
    require_user()
    check(gib is not None or not menu, 'No GRUB on the cancellation fixture')
    root, manifest = load_fixture(fixture)
    image = overlay_info(overlay, root)
    vars_file = safe(variables)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        parts, report = verify_layout(root, image, work, manifest, gib)
        start, end = span(parts[0])
        fat = section(image, work / 'esp.fat', start, end-start)
        report['efi_sha256'] = verify_esp(fat, manifest, gib is not None)
        for row, fmt, name in zip(parts[4:], ('ext4', 'btrfs'), ('NauticalBoot', 'Nautical')):
            start, end = span(row)
            data = section(image, work / fmt, start, end-start if menu and fmt == 'ext4' else MIB)
            tags = dict(line.split('=', 1) for line in
                        run('blkid', '-p', '-o', 'export', data).decode().splitlines() if '=' in line)
            check(tags.get('TYPE') == fmt and tags.get('LABEL') == name, f'Bad {fmt} header')
            report[fmt + '_uuid'] = tags['UUID']
            if menu and fmt == 'ext4':
                report['grub_cfg_sha256'] = menu_check(data)
    _, _, order = firmware_state(root, manifest, vars_file, gib is None)
    if prior_order is not None:
        check((order if gib is None else order[:-1]) == prior_order, 'Prior firmware order changed')
    report.update(status='PASS', mode='cancel' if gib is None else 'install', allocation_gib=gib,
                  firmware_sha256=sha(vars_file.read_bytes()), windows_record_preserved=True,
                  boot_order=[f'{n:04X}' for n in order], original_order_checked=prior_order is not None)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixture')
    parser.add_argument('overlay')
    parser.add_argument('variables')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--before', action='store_true', help='Check a cancelled install')
    mode.add_argument('--gib', type=int, help='Exact allocation chosen in the installer')
    parser.add_argument('--menu', action='store_true', help='Read ext4 GRUB configuration')
    parser.add_argument('--prior-order', help='Comma-separated hex BootOrder seen in the live guest')
    args = parser.parse_args()
    prior = [int(n, 16) for n in args.prior_order.split(',')] if args.prior_order else None
    print(json.dumps(verify(args.fixture, args.overlay, args.variables, args.gib, args.menu, prior), indent=2))
