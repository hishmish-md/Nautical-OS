#!/usr/bin/env python3
"""Stage self-contained pacman packages. Never run makepkg as root."""
from pathlib import Path
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import json
import tarfile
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
                      or rel.parts[:4] == ('usr', 'lib', 'systemd', 'user-environment-generators')
                      or rel.as_posix() == 'usr/lib/nautical-handbook/viewer'
                      or child.name in {'nautical-model-wait-ready', 'select-session'})
        put(child, dst / rel, 0o755 if executable else 0o644)


def stage_bibata_cursor(archive_path: Path, icons_root: Path) -> None:
    """Extract Bibata-Modern-Ice with dereferenced regular files (0755 dirs, 0644 files)."""
    if not archive_path.is_file() or archive_path.is_symlink():
        raise ValueError(f'Missing Bibata cursor archive {archive_path}')
    regulars: dict[str, bytes] = {}
    symlinks: dict[str, str] = {}
    dirs: set[str] = set()
    with tarfile.open(archive_path, 'r:xz') as tf:
        for member in tf.getmembers():
            rel = posixpath.normpath(member.name.lstrip('./'))
            parts = rel.split('/')
            if not rel or rel in ('.', '..') or parts[0] != 'Bibata-Modern-Ice' or '..' in parts:
                raise ValueError(f'Unexpected cursor archive member: {member.name}')
            if member.isdir():
                dirs.add(rel)
            elif member.isreg():
                extracted = tf.extractfile(member)
                if extracted is None:
                    raise ValueError(f'Could not read cursor archive member: {member.name}')
                regulars[rel] = extracted.read()
            elif member.issym():
                parent = posixpath.dirname(rel)
                target = posixpath.normpath(posixpath.join(parent, member.linkname))
                tparts = target.split('/')
                if tparts[0] != 'Bibata-Modern-Ice' or '..' in tparts or posixpath.isabs(member.linkname):
                    raise ValueError(f'Unsafe cursor symlink target: {member.name} -> {member.linkname}')
                symlinks[rel] = target
            else:
                raise ValueError(f'Unsupported cursor archive member type: {member.name}')

    for rel in sorted(dirs):
        d = icons_root / rel
        d.mkdir(parents=True, exist_ok=True)
        d.chmod(0o755)
    for rel, payload in sorted(regulars.items()):
        out = icons_root / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.parent.chmod(0o755)
        out.write_bytes(payload)
        out.chmod(0o644)
    for rel, target in sorted(symlinks.items()):
        seen_hops: set[str] = {rel}
        resolved = target
        while resolved in symlinks:
            if resolved in seen_hops:
                raise ValueError(f'Symlink cycle in cursor archive: {rel}')
            seen_hops.add(resolved)
            resolved = symlinks[resolved]
        if resolved not in regulars:
            raise ValueError(f'Dangling cursor symlink: {rel} -> {target}')
        out = icons_root / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.parent.chmod(0o755)
        out.write_bytes(regulars[resolved])
        out.chmod(0o644)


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
    elif module == 'waterfox':
        from waterfox import unpack
        unpack(assets, dest)
        add_tree(HERE / 'waterfox', dest)
    elif module in ('app', 'assistant', 'workbench', 'host'):
        stage_target = {'app':'stage', 'host':'stage', 'assistant':'install-files', 'workbench':'install'}[module]
        subprocess.run(['make', '-C', compiled / module, stage_target, f'DESTDIR={dest}',
                        'PREFIX=/usr', f'CARGO_TARGET_DIR={compiled}/target',
                        f'BIN_PATH={binary}/nautical-workbench',
                        f'BINARY={binary}/{"nautical-host" if module == "host" else "nautical"}',
                        'CARGO_FLAGS=--locked --release --offline'], check=True)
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
        if module == 'desktop':
            stage_bibata_cursor(assets / 'bibata/Bibata-Modern-Ice.tar.xz', dest / 'usr/share/icons')
            put(assets / 'bibata/LICENSE', dest / 'usr/share/licenses/nautical-desktop/bibata/LICENSE')
            put(assets / 'papirus-folders/LICENSE',
                dest / 'usr/share/licenses/nautical-desktop/papirus-folders/LICENSE')
        if module == 'art':
            subprocess.run(['bash', code / 'render.sh', dest], check=True)
    if not any(dest.rglob('*')):
        raise ValueError(f'Package was empty: {module}')


def build(directory, name, description, depends, version, release, optdepends=()):
    if not re.fullmatch('[a-z0-9-]+', name) or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)+',version) or not release.isdecimal():
        raise ValueError('Invalid package metadata')
    backup = [p.relative_to(directory/'files').as_posix() for p in (directory/'files/etc').rglob('*')
              if p.is_file() and 'skel' not in p.parts]
    optdepends_line = f"\noptdepends=({shlex.join(optdepends)})" if optdepends else ""
    pkgbuild = f"""pkgname={name}
pkgver={version}
pkgrel={release}
pkgdesc={shlex.quote(description)}
arch=(x86_64)
license=('LicenseRef-Private')
depends=({shlex.join(depends)}){optdepends_line}
backup=({shlex.join(backup)})
options=(!lto !debug !strip)
package() {{
    cp -a --no-preserve=ownership "$startdir/files/." "$pkgdir/"
}}
"""
    if name == 'nautical-voice-en':
        pkgbuild = pkgbuild.replace("'LicenseRef-Private'", "'MIT'")
    elif name == 'nautical-waterfox':
        pkgbuild = pkgbuild.replace("'LicenseRef-Private'", "'MPL-2.0'")
        pkgbuild += "url='https://www.waterfox.com/'\nconflicts=('waterfox' 'waterfox-bin')\n"
    elif name == 'nautical-desktop':
        pkgbuild = pkgbuild.replace("'LicenseRef-Private'", "'LicenseRef-Private' 'GPL-3.0-or-later' 'MIT'")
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
              version=version, release=release, optdepends=definition.get("optdepends", ()))


if __name__ == '__main__':
    main()
