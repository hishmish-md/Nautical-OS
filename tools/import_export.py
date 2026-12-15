#!/usr/bin/env python3
"""Verify and copy one flat export from the private Nautical training kit."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def pull(src, dst):
    src, dst = Path(src), Path(dst)
    if not src.is_dir() or src.is_symlink() or dst.is_symlink():
        raise ValueError('Use regular export directories')
    dst.mkdir(parents=True, exist_ok=True)
    # v2 wrote literal backslash-n separators. v2.1 writes actual line breaks.
    rows = (src/'SHA256SUMS').read_text().replace('\\n', '\n').strip().splitlines()
    files = {}
    for row in rows:
        match = re.fullmatch(r'([a-f0-9]{64})  ([a-zA-Z0-9][a-zA-Z0-9._-]+)', row)
        if not match or match[2] in files or match[2] == 'SHA256SUMS':
            raise ValueError('Invalid or duplicate export manifest entry')
        files[match[2]] = match[1]
    if not {'config.json', 'tokenizer.json', 'nautical-model.json'} <= files.keys():
        raise ValueError('Missing required model metadata')
    if not any(name.endswith('.safetensors') for name in files):
        raise ValueError('Weights not listed')
    for name, digest in files.items():
        target = dst/name
        source = src/name
        if source.is_symlink() or not source.is_file() or target.is_symlink():
            raise ValueError(f'Unsafe file {name}')
        if not target.exists():
            partial = dst/(name+'.partial')
            if partial.is_symlink():
                raise ValueError(f'Unexpected temporary link {name}')
            with source.open('rb') as original, partial.open('wb') as out:
                shutil.copyfileobj(original, out, length=4*1024*1024)
            if checksum(partial) != digest:
                raise ValueError(f'Corrupt export file {name}')
            partial.replace(target)
        elif not target.is_file() or checksum(target) != digest:
            raise ValueError(f'Existing file {name} differs. Use an empty directory.')
        print('Verified', name, flush=True)
    extras = {p.name for p in dst.iterdir()} - set(files) - {'SHA256SUMS'}
    if extras:
        raise ValueError('Use a separate empty destination for each export')
    manifest = dst/'SHA256SUMS'
    if manifest.is_symlink():
        raise ValueError('Unexpected manifest link')
    manifest.write_bytes(('\n'.join(rows)+'\n').encode())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('src', type=Path)
    parser.add_argument('dst', type=Path)
    args = parser.parse_args()
    pull(args.src, args.dst)
