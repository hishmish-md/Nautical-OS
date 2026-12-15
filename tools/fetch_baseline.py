#!/usr/bin/env python3
"""Stage an optional, unmodified upstream alternative until the Full export arrives.

Only explicitly pinned files are accepted. Use private local build storage.
"""
from hashlib import file_digest, sha1
import json
from pathlib import Path
import subprocess
import sys
from urllib.request import urlopen
import re

REVISIONS = {
    'Qwen2.5-7B-Instruct': 'a09a35458c702b33eeacc393d103063234e8bc28',
    'Qwen2.5-7B-Instruct-AWQ': 'b25037543e9394b818fdfca67ab2a00ecc7dd641',
    'Qwen2.5-7B-Instruct-GGUF': 'bb5d59e06d9551d752d08b292a50eb208b07ab1f',
    'Qwen2.5-3B-Instruct': 'aa8e72537993ba99e69dfaafa59ed015b17504d1',
}


def correct(path, item):
    if not path.is_file() or path.stat().st_size != item['size']:
        return False
    with path.open('rb') as src:
        if item.get('lfs'):
            return file_digest(src, 'sha256').hexdigest() == item['lfs']['sha256']
        prefix = ('blob %d\0' % item['size']).encode('ascii')
        return sha1(prefix + src.read()).hexdigest() == item['blobId']


def fetch(name, destination):
    revision = REVISIONS[name]
    repo = 'Qwen/' + name
    with urlopen(f'https://huggingface.co/api/models/{repo}/revision/{revision}?blobs=true', timeout=60) as src:
        metadata = json.load(src)
    if metadata['sha'] != revision:
        raise ValueError('bad revision')
    destination.mkdir(parents=True, exist_ok=True)
    count = 0
    for item in metadata['siblings']:
        filename = item['rfilename']
        if filename != 'LICENSE':
            if name.endswith('AWQ') or name == 'Qwen2.5-7B-Instruct':
                if not re.fullmatch(r'(?:model-\d+-of-\d+\.safetensors|model\.safetensors\.index\.json|config\.json|generation_config\.json|merges\.txt|tokenizer(?:_config)?\.json|vocab\.json)', filename):
                    continue
            elif not name.endswith('GGUF') or not re.fullmatch(r'qwen2.5-7b-instruct-q4_k_m-\d+-of-\d+\.gguf', filename):
                continue
        path = destination / filename
        count += 1
        if not correct(path, item):
            print('Fetching', filename, flush=True)
            tmp = path.with_suffix(path.suffix + '.partial')
            if tmp.exists() and tmp.stat().st_size >= item['size']:
                tmp.unlink()
            subprocess.run(['curl', '-fLsS', '--proto', '=https', '--retry', '6',
                            '--retry-delay', '5', '--speed-limit', '8192', '--speed-time', '120',
                            '--continue-at', '-', '-o', str(tmp),
                            f'https://huggingface.co/{repo}/resolve/{revision}/{filename}'], check=True)
            if not correct(tmp, item):
                raise ValueError('Integrity check failed for ' + filename)
            tmp.replace(path)
        print('Verified', filename, flush=True)
    if count != (12 if name == 'Qwen2.5-7B-Instruct' else 10 if name.endswith('AWQ') else 3 if name.endswith('GGUF') else 1):
        raise ValueError(f'Unexpected file count {count}')
    if name.endswith('AWQ'):
        model = {'profile': {'id': repo, 'revision': revision}, 'precision': 'awq',
                 'provider': 'vllm', 'fine_tuned': False, 'label': 'Full · upstream Qwen 7B Instruct'}
        (destination / 'nautical-model.json').write_text(json.dumps(model, indent=2) + '\n')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--training':
        name = 'Qwen2.5-7B-Instruct'
        dest = Path(sys.argv[2]) / 'hub' / ('models--Qwen--'+name) / 'snapshots' / REVISIONS[name]
        fetch(name, dest)
        sys.exit(0)
    dest = Path(sys.argv[1])
    fetch('Qwen2.5-3B-Instruct', dest / 'notices' / 'Light')
    fetch('Qwen2.5-7B-Instruct-AWQ', dest / 'upstream' / 'full')
    fetch('Qwen2.5-7B-Instruct-GGUF', dest / 'upstream' / 'parts')
