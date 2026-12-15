#!/usr/bin/env python3
"""Run the graphical installer on a disposable, unnetworked UEFI guest.

All media are files. Only a newly created qcow2 disk with our marker may be
opened for writes. No host volume, block device, or network adapter is shared.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import time

FIRMWARE = Path("/usr/share/edk2/x64")
MARKER = "nautical-vm-1\n"


def regular(p):
    if not p.is_file() or p.is_symlink() or not stat.S_ISREG(p.stat().st_mode) or ',' in str(p):
        raise ValueError(f"Expected a regular file with no comma in its name: {p}")
    return p


def init(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    os.chdir(directory)
    shutil.copyfile(FIRMWARE / 'OVMF_VARS.4m.fd', 'vars.fd')
    subprocess.run(['qemu-img', 'create', '-f', 'qcow2', 'empty.qcow2', '128G'], check=True)
    Path('.guest').write_text(MARKER)


def connect():
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(10)
    sock.connect('qmp')
    stream = sock.makefile("rwb", buffering=0)
    if 'QMP' not in json.loads(stream.readline()):
        raise RuntimeError('No QMP greeting')

    def execute(command, **args):
        stream.write(json.dumps(dict(execute=command, arguments=args)).encode() + b'\n')
        while True:
            output = json.loads(stream.readline())
            if 'error' in output:
                raise RuntimeError(output['error']['desc'])
            if 'return' in output:
                return output['return']
    execute('qmp_capabilities')
    return execute


def boot(args):
    for item in ['vars.fd', 'empty.qcow2']:
        regular(Path(item))
    info = json.loads(subprocess.check_output(['qemu-img','info','--output=json','-f','qcow2','empty.qcow2']))
    if info.get("backing-filename") or "data-file" in info.get("format-specific",{}).get("data",{}):
        raise ValueError('Only standalone scratch images are accepted')
    firmware = 'if=pflash,format=raw,file=vars.fd'
    disk = 'if=none,id=testdisk,file=empty.qcow2,format=qcow2,discard=unmap'
    if args.temporary:
        firmware += ',snapshot=on'
        disk += ',snapshot=on'
    # Let the guest set the initial size. GTK's zoom-to-fit can advertise the
    # firmware's 640x480 window as the preferred mode to virtio at boot.
    display = 'gtk,gl=off,clipboard=off,zoom-to-fit=off' if args.window else 'none'
    if args.media_first:
        if not args.iso:
            raise ValueError('--media-first requires an ISO')
        # Revisit rescue media after installing without altering the saved EFI variables.
        firmware = f'if=pflash,format=raw,snapshot=on,file={FIRMWARE}/OVMF_VARS.4m.fd'
    if args.installed_first and (not args.iso or args.media_first):
        raise ValueError('--installed-first requires an ISO and a normal installed boot')
    disk_order, media_order = (1, 2) if args.installed_first else (2, 1)
    argv = ['qemu-system-x86_64', '-machine', 'q35,accel=kvm', '-cpu', 'host',
            '-m', str(args.ram), '-smp', '4', '-no-reboot', '-nic', 'none',
            '-drive', f'if=pflash,format=raw,readonly=on,file={FIRMWARE}/OVMF_CODE.4m.fd',
            '-drive', firmware,
            '-drive', disk,
            '-device', f'virtio-blk-pci,drive=testdisk,serial=NAUTICAL-SCRATCH-01,bootindex={disk_order}',
            '-name', 'Nautical', '-display', display, '-vga', args.graphics,
            '-serial', 'null' if args.temporary else 'file:serial.log',
            '-device', 'qemu-xhci', '-device', 'usb-tablet',
            '-qmp', 'unix:qmp,server=on,wait=off', '-pidfile', 'guest.pid']
    if args.speakers:
        # Output only. Do not expose a host microphone to a guest.
        argv += ['-audiodev', 'pa,id=playback', '-device', 'ich9-intel-hda',
                 '-device', 'hda-output,audiodev=playback']
    if args.iso:
        iso = regular(args.iso)
        argv += ['-drive', f'if=none,id=media,file={iso},media=cdrom,readonly=on,format=raw',
                 '-device', f'ide-cd,bus=ide.0,drive=media,bootindex={media_order}']
    if args.witness:
        witness = regular(args.witness)
        argv += ['-drive', f'file={witness},if=none,id=witness,format=raw,snapshot=on',
                 '-device', 'virtio-blk-pci,drive=witness,serial=NAUTICAL-WITNESS-02']
    os.execvp(argv[0], argv)


def key(exe, keys):
    exe('send-key', keys=[dict(type='qcode', data=k) for k in keys.split('+')], **{'hold-time':40})
    time.sleep(0.085)


def type_line(exe, value):
    symbols = {' ': 'spc', '.': 'dot', '/':'slash', ',':'comma', '-':'minus', '_':'shift+minus',
               ':':'shift+semicolon', '=':'equal', '~':'shift+grave_accent', "'":'apostrophe',
               '"':'shift+apostrophe', '|':'shift+backslash', '>':'shift+dot', '<':'shift+comma',
               '?':'shift+slash', '*':'shift+8', '$':'shift+4', '(': 'shift+9', ')':'shift+0',
               '!':'shift+1', ';':'semicolon', '&':'shift+7', '@':'shift+2', '\n':'ret'}
    for char in value:
        if char in symbols:
            code = symbols[char]
        elif char.isascii() and char.isalnum():
            code = 'shift+' + char.lower() if char.isupper() else char
        else:
            raise ValueError(f'Unknown key {char!r}')
        key(exe, code)


def screenshot(exe):
    # PNG output is available when the distribution builds QEMU with libpng.
    exe('screendump', filename=str(Path.cwd() / 'screen.png'), format='png')


def click(exe, x, y, button='left'):
    screenshot(exe)
    data = Path('screen.png').read_bytes()[:25]
    if data[:4] != b'\x89PNG':
        raise RuntimeError('QEMU needs PNG support')
    for axis, pos, size in [('x',x,int.from_bytes(data[16:20])), ('y',y,int.from_bytes(data[20:24]))]:
        if not 0 <= pos < size:
            raise ValueError('outside guest screen')
        exe('input-send-event', events=[dict(type='abs', data=dict(axis=axis, value=round(pos*32767/(size-1))))])
    time.sleep(.12)
    for down in (True,False):
        exe('input-send-event',events=[dict(type='btn',data=dict(button=button,down=down))])
        time.sleep(.07)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('action', choices=['init','boot','status','io','shutdown','quit','key','type','screen','click'])
    parser.add_argument('values',nargs='*')
    parser.add_argument('--iso',type=Path)
    parser.add_argument('--ram', type=int, default=5120, choices=range(3072,12289), metavar='MIB')
    parser.add_argument('--witness',type=Path,help="Optional file representing a second disk in snapshot mode")
    parser.add_argument('--graphics', choices=['std','virtio'], default='std')
    parser.add_argument('--window', action='store_true', help='Open a local GTK viewer with no clipboard sharing')
    parser.add_argument('--temporary', action='store_true', help='Discard guest disk and firmware changes on exit')
    parser.add_argument('--speakers', action='store_true', help='Enable audio output through the local PulseAudio server')
    parser.add_argument('--media-first',action='store_true',help='Use fresh temporary EFI variables for offline rescue')
    parser.add_argument('--installed-first',action='store_true',help='Boot installed disk with read-only update media attached')
    args = parser.parse_args()
    if args.action == 'init':
        init(args.directory)
        return
    for attr in ['iso', 'witness']:
        if getattr(args, attr):
            setattr(args, attr, getattr(args, attr).absolute())
    os.chdir(args.directory)
    if regular(Path('.guest')).read_text() != MARKER:
        raise ValueError('Unexpected guest directory')
    if args.action == 'boot':
        boot(args)
        return
    execute = connect()
    if args.action == 'status':
        print(execute('query-status'))
    elif args.action == 'io':
        for item in execute('query-blockstats'):
            stats = item['stats']
            print(item.get('device'), {k: v for k, v in stats.items() if k in ('wr_operations', 'wr_bytes', 'unmap_bytes', 'wr_zeroes_bytes', 'rd_bytes')})
    elif args.action == 'shutdown':
        execute('system_powerdown')
    elif args.action == 'quit':
        execute('quit')
    elif args.action == 'screen':
        screenshot(execute)
    elif args.action == 'click':
        click(execute, *[int(v) for v in args.values[:2]], *args.values[2:])
    elif args.action == 'type':
        type_line(execute, ' '.join(args.values) if args.values else sys.stdin.read())
    elif args.action == 'key':
        for k in args.values:
            key(execute,k)


if __name__ == '__main__':
    main()
