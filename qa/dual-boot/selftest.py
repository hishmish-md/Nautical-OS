#!/usr/bin/env python3
"""Exercise the checker on generated files only. No VM, loop devices or mounts."""
import argparse
import os
import shutil
import struct
import tempfile
from pathlib import Path

from virt.firmware.varstore.edk2 import Edk2VarStore

import bootcopies
import build
from common import (GIB, LINUX, MIB, NAUTICAL, SECTOR, check, chunks, device, require_user,
                    run, safe)
from verify import section, verify

# Deliberately static stand-in used to exercise the menu parser.
MENU = """set timeout_style=menu
set timeout=12
menuentry 'test' {
    echo vmlinuz-linux vmlinuz-linux-lts initramfs-linux.img initramfs-linux-lts.img
    echo nautical-text-recovery
}
menuentry 'Windows Boot Manager' --class windows --id nautical-windows {
    insmod part_gpt
    insmod fat
    insmod chain
    if search --no-floppy --fs-uuid --set=win 1975-ABCD; then
        chainloader ($win)/EFI/Microsoft/Boot/bootmgfw.efi
    fi
}
"""


def reject(message, action, exception=ValueError):
    try:
        action()
    except exception as error:
        check(message in str(error), f'Wrong failure: {error}')
        print('PASS rejected', message)
    else:
        raise RuntimeError('Unexpected acceptance: ' + message)


def write(image, offset, data):
    # The command interpreter sees only numeric offsets and a fixed local filename.
    with tempfile.TemporaryDirectory(dir=image.parent) as temp:
        with (Path(temp) / 'source').open('xb') as f:
            f.write(data)
        run('qemu-io', '-f', 'qcow2', '-c', f'write -q -s source {offset} {len(data)}', image, cwd=temp)


def add_linux(work, image, fixture, gap):
    raw = fixture / 'disk.raw'
    size = raw.stat().st_size
    staged = work / 'staged.raw'
    build.sparse(staged, size)
    with raw.open('rb') as src, staged.open('r+b') as dest:
        dest.write(src.read(34*SECTOR))
        dest.seek(size - 33*SECTOR)
        dest.write(os.pread(src.fileno(), 33*SECTOR, size - 33*SECTOR))
    spec = (f'start={gap},size={2*GIB//SECTOR},type={LINUX},name="Nautical boot"\n'
            f'start={gap+2*GIB//SECTOR},size={33*GIB//SECTOR},type={LINUX},name="Nautical root"\n')
    run('sfdisk', '--append', '--wipe=never', '--wipe-partitions=never', staged, input=spec.encode())
    with staged.open('rb') as src:
        write(image, 0, src.read(34*SECTOR))
        write(image, size - 33*SECTOR, os.pread(src.fileno(), 33*SECTOR, size - 33*SECTOR))
    menu = work / 'boot' / 'grub'
    menu.mkdir(parents=True)
    (menu / 'grub.cfg').write_text(MENU)
    boot, root = work / 'boot.ext4', work / 'root.btrfs'
    build.sparse(boot, 2*GIB)
    build.sparse(root, 33*GIB)
    run('mkfs.ext4', '-q', '-d', menu.parent, '-L', 'NauticalBoot', boot)
    run('mkfs.btrfs', '-q', '-L', 'Nautical', root)
    with boot.open('rb') as src:
        for offset, data in chunks(src):
            if data.count(0) != len(data):
                write(image, gap*SECTOR + offset, data)
    # The verifier only probes the root superblock. No guest is booted.
    with root.open('rb') as src:
        write(image, gap*SECTOR + 2*GIB, src.read(MIB))


def make_installed(fixture, work, manifest, image, nv):
    add_linux(work, image, fixture, manifest['gap_start'])
    fat = section(image, work / 'verification.fat', MIB, 260*MIB)
    run('mmd', '-i', fat, '::/EFI/Nautical')
    run('mcopy', '-i', fat, build.stub(work, 'test', 'Synthetic Linux placeholder'), '::/EFI/' + NAUTICAL)

    def sync():
        with (fixture / 'disk.raw').open('rb') as original, fat.open('rb') as current:
            original.seek(MIB)
            while data := current.read(MIB):
                if data != original.read(len(data)):
                    write(image, current.tell(), data)

    sync()
    store = Edk2VarStore(str(fixture / 'baseline.fd'))
    values = store.get_varlist()
    values.set_boot_entry(5, 'Nautical', device(manifest['esp'], NAUTICAL))
    values.append_boot_order(5)
    nv.write_bytes(store.bytes_varstore(values))
    return store, values, fat, sync


def tests(work, template):
    fixture = work / 'fixture'
    meta = build.generate(fixture, template, compact=True)
    check((fixture / 'disk.raw').stat().st_blocks * 512 < 256*MIB, 'Baseline unexpectedly dense')
    branch = work / 'source'
    bootcopies.create(fixture, branch)
    image, nv = branch / 'default.qcow2', branch / 'default.fd'
    verify(fixture, image, nv, prior_order=[25])
    print('PASS compact baseline, cancelled overlay and Windows record')
    reject('File exists', lambda: bootcopies.create(fixture, branch), FileExistsError)
    link = work / 'link'
    link.symlink_to(nv)
    reject('Use a direct path', lambda: safe(link))
    reject('Expected a regular file', lambda: safe(work))
    reject('Unsafe path', lambda: safe('/dev/null'))
    reject('Prior firmware order', lambda: verify(fixture, image, nv, prior_order=[2, 25]))
    store, values, fat, sync = make_installed(fixture, work, meta, image, nv)
    verify(fixture, image, nv, 35, True, [25])
    print('PASS simulated installation, GPT, FAT, filesystem headers and static menu')
    reject('Cancelled disk', lambda: verify(fixture, image, nv))
    reject('outside the fixture gap', lambda: verify(fixture, image, nv, 36))
    branches = work / 'copies'
    before = nv.read_bytes()
    report = bootcopies.create(fixture, branches, (image, nv))
    check(nv.read_bytes() == (branches / 'default.fd').read_bytes() == before, 'Default variables changed')
    check(report['branches']['windows']['BootNext'] == 'Boot0019', 'Wrong Windows branch')
    check(report['branches']['nautical']['BootNext'] == 'Boot0005', 'Wrong Nautical branch')
    reject('one-time boot', lambda: verify(fixture, image, branches / 'nautical.fd', 35))
    reject('does not point', lambda: verify(fixture, branches / 'default.qcow2', nv, 35))
    print('PASS isolated raw and nested overlays, default and one-time firmware copies')
    spill = work / 'spill.qcow2'
    shutil.copyfile(image, spill)
    write(spill, MIB//2, b'X' * SECTOR)
    reject('outside GPT, ESP', lambda: verify(fixture, spill, nv, 35))
    changed = work / 'fault.fd'
    values['BootOrder'].data = struct.pack('<HH', 5, 25)
    changed.write_bytes(store.bytes_varstore(values))
    reject('appended Nautical', lambda: verify(fixture, image, changed, 35))
    values['BootOrder'].data = struct.pack('<HH', 25, 5)
    values.set_boot_entry(6, 'Nautical', device(meta['esp'], NAUTICAL))
    changed.write_bytes(store.bytes_varstore(values))
    reject('Unordered Nautical', lambda: verify(fixture, image, changed, 35))
    del values['Boot0006']
    values.set_boot_entry(5, 'Nautical', device(meta['esp'], 'Boot/BOOTX64.EFI'))
    changed.write_bytes(store.bytes_varstore(values))
    reject('Wrong Nautical EFI', lambda: verify(fixture, image, changed, 35))
    values.set_boot_entry(5, 'Nautical', device(meta['esp'], NAUTICAL))
    values['Boot0019'].attr = 3
    changed.write_bytes(store.bytes_varstore(values))
    reject('Windows record changed', lambda: verify(fixture, image, changed, 35))
    outside = work / 'outside'
    bootcopies.create(fixture, outside)
    extra = outside / 'default.qcow2'
    write(extra, SECTOR, b'X' * SECTOR)
    reject('Unexpected GPT header', lambda: verify(fixture, extra, outside / 'default.fd'))
    marker = work / 'bad-bcd'
    marker.write_bytes(b'altered')
    run('mcopy', '-o', '-i', fat, marker, '::/EFI/Microsoft/Boot/BCD')
    sync()
    reject('Changed EFI file', lambda: verify(fixture, image, nv, 35))
    for offset, number in ((277*MIB, 3), (261*MIB, 2)):
        write(image, offset, b'X' * SECTOR)
        reject(f'original partition {number}', lambda: verify(fixture, image, nv, 35))
    recovery = work / 'recovery'
    bootcopies.create(fixture, recovery)
    overlay = recovery / 'default.qcow2'
    write(overlay, meta['gap_start']*SECTOR + 35*GIB, b'X' * SECTOR)
    reject('original partition 4', lambda: verify(fixture, overlay, recovery / 'default.fd'))
    print('PASS verifier self-test. No VM or real installation was run.')


if __name__ == '__main__':
    require_user()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ovmf-vars', required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='nautical-dual-') as directory:
        tests(Path(directory), args.ovmf_vars)
