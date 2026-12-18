#!/usr/bin/env python3
"""Stage self-contained pacman packages. Never run makepkg as root."""
from pathlib import Path
import os
import re
import shlex
import shutil
import subprocess
import sys
import json
from catalog import DEFAULT, manifest, selected

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
PROFILE = os.environ.get("NAUTICAL_PROFILE", DEFAULT)


def put(src, dst, mode=0o644):
    if not src.is_file() or src.is_symlink():
        raise ValueError(f'Expected regular input file {src}')
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    dst.chmod(mode)


def add_tree(src, dst):
    if not src.is_dir():
        raise ValueError(f'Missing overlay {src}')
    for child in sorted(src.rglob('*')):
        rel = child.relative_to(src)
        if child.is_symlink():
            raise ValueError(f'Unexpected symlink {child}')
        if not child.is_file() or '__pycache__' in rel.parts or child.suffix in ('.pyc', '.tmp', '.swp'):
            continue
        if rel.as_posix() in {'usr/share/applications/nautical-ui.desktop',
                              'usr/share/applications/nautical-install.desktop'}:
            # The main app owns the launcher. The live installer is separate.
            continue
        executable = (rel.parts[:2] == ('usr', 'bin')
                      or rel.as_posix() == 'usr/lib/nautical-handbook/viewer'
                      or child.name in {'nautical-model-wait-ready', 'select-session'})
        put(child, dst / rel, 0o755 if executable else 0o644)


def stage(module, dest, compiled, keys, assets, version):
    code = PROJECT / module
    binary = compiled / 'target/release'
    if module == 'keyring':
        for name in ['nautical.gpg', 'nautical-trusted', 'nautical-revoked']:
            put(keys / name, dest / 'usr/share/pacman/keyrings' / name)
    elif module == 'identity':
        add_tree(HERE / 'identity', dest)
        identity = dest / 'usr/share/nautical/os-release'
        identity.write_text(identity.read_text().replace('@VERSION@', version))
        put(PROJECT/'config/project.toml', dest/'usr/share/nautical/project.toml')
        profile = dest/'usr/share/nautical/profile.json'
        profile.write_text(json.dumps(manifest(PROFILE), indent=2) + "\n")
        profile.chmod(0o644)
        revision = os.environ.get("NAUTICAL_REVISION", "unversioned")
        if not re.fullmatch("unversioned|[a-f0-9]{40}", revision):
            raise ValueError("NAUTICAL_REVISION must be a full git commit")
        identity.with_name("source-revision").write_text(revision + "\n")
        put(PROJECT / 'CREDITS.md', dest / 'usr/share/licenses/nautical-identity/CREDITS.md')
        add_tree(PROJECT / 'LICENSES', dest / 'usr/share/licenses/nautical-identity')
    elif module == 'voice':
        put(assets / 'ggml-base.en.bin', dest / 'usr/share/nautical/voice/ggml-base.en.bin')
        put(assets / 'WHISPER-LICENSE', dest / 'usr/share/licenses/nautical-voice-en/WHISPER-LICENSE')
    elif module in ('app', 'assistant', 'workbench', 'host'):
        stage_target = {'app':'stage', 'host':'stage', 'assistant':'install-files', 'workbench':'install'}[module]
        subprocess.run(['make', '-C', compiled / module, stage_target, f'DESTDIR={dest}',
                        'PREFIX=/usr', f'CARGO_TARGET_DIR={compiled}/target',
                        f'BIN_PATH={binary}/nautical-workbench',
                        f'BINARY={binary}/{"nautical-host" if module == "host" else "nautical"}',
                        'CARGO_FLAGS=--locked --release --offline'], check=True)
        if module == 'workbench':
            put(assets / 'moby/dockerd-rootless.sh', dest / 'usr/lib/nautical/dockerd-rootless.sh', 0o755)
            for name in ('LICENSE', 'NOTICE'):
                put(assets / 'moby' / name, dest / 'usr/share/licenses/nautical-workbench/moby' / name)
    else:
        add_tree(code / 'overlay', dest)
        if module == 'runtime':
            put(PROJECT/'installer/addons/nautical-media', dest/'usr/bin/nautical-media', 0o755)
            put(binary / 'nautical-model', dest / 'usr/bin/nautical-model', 0o755)
            add_tree(code / 'docs', dest / 'usr/share/doc/nautical-model')
        if module == 'recovery':
            put(PROJECT/'installer/diagnostics/nautical-recovery-check',
                dest/'usr/bin/nautical-recovery-check', 0o755)
            put(PROJECT/'qa/hardware/nautical-hardware-check',
                dest/'usr/bin/nautical-hardware-check', 0o755)
            put(PROJECT/'qa/hardware/README.md',
                dest/'usr/share/doc/nautical-hardware-check/README.md')
            put(PROJECT/'installer/updates/nautical-update',
                dest/'usr/bin/nautical-update', 0o755)
            put(PROJECT/'installer/updates/README.md',
                dest/'usr/share/doc/nautical-update/README.md')
        if module == 'art':
            subprocess.run(['bash', code / 'render.sh', dest], check=True)
    if not any(dest.rglob('*')):
        raise ValueError(f'Package was empty: {module}')


def build(directory, name, description, depends, version, release):
    if not re.fullmatch('[a-z0-9-]+', name) or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)+',version) or not release.isdecimal():
        raise ValueError('Invalid package metadata')
    backup = [p.relative_to(directory/'files').as_posix() for p in (directory/'files/etc').rglob('*')
              if p.is_file() and 'skel' not in p.parts]
    pkgbuild = f"""pkgname={name}
pkgver={version}
pkgrel={release}
pkgdesc={shlex.quote(description)}
arch=(x86_64)
license=('LicenseRef-Private')
depends=({shlex.join(depends)})
backup=({shlex.join(backup)})
options=(!lto !debug !strip)
package() {{
    cp -a --no-preserve=ownership "$startdir/files/." "$pkgdir/"
}}
"""
    if name == 'nautical-voice-en':
        pkgbuild = pkgbuild.replace('LicenseRef-Private','MIT')
    (directory / 'PKGBUILD').write_text(pkgbuild)
    subprocess.run(['makepkg', '--nodeps', '--noconfirm'], cwd=directory, check=True)


def main():
    if os.getuid() == 0:
        sys.exit('Use the unprivileged packaging account.')
    work, compiled, keys, assets = map(Path, sys.argv[1:5])
    version, release = sys.argv[5:]
    catalog, _ = selected(PROFILE)
    owners = {}
    for module, definition in catalog.items():
        directory = work / definition['name']
        dest = directory / 'files'
        dest.mkdir(parents=True)
        stage(module, dest, compiled, keys, assets, version)
        for path in dest.rglob('*'):
            if path.is_symlink():
                raise ValueError(f'Symlink in explicit package staging {path}')
            if path.is_file():
                rel = path.relative_to(dest).as_posix()
                if rel in owners:
                    raise ValueError(f'{rel} belongs to both {owners[rel]} and {module}')
                owners[rel] = module
        build(directory, definition["name"], definition["description"], definition["depends"],
              version=version, release=release)


if __name__ == '__main__':
    main()
