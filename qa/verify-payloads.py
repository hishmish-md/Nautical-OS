#!/usr/bin/env python3
"""Verify all unique shipped resources using the installer's checked manifests."""
from pathlib import Path
import hashlib
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer/overlay/usr/lib/nautical-installer'))
import media  # noqa: E402


def validate(medium, flavour, keyring):
    media.KEYRING = keyring
    plans = ['none']
    if flavour == 'complete':
        plans.extend(('light', 'full'))
    elif flavour != 'desktop' or (medium/'runtime').exists() or (medium/'models').exists():
        raise ValueError("Unexpected model payload in Desktop image")
    elif media.offers_downloads(medium):
        plans.extend(media.DOWNLOADS)
    unique = {}
    baseline = media.describe(medium, "none")
    for target in plans:
        selection = baseline if target == 'none' else media.describe(medium, target)
        if target in media.DOWNLOADS and selection != dict(baseline, selection=target):
            raise ValueError(f"Download preference {target} changed the offline payload")
        for name, facts in selection['files'].items():
            if unique.setdefault(name, facts) != facts:
                raise ValueError(f"Inconsistent file {name}")
        print(f"{target}: {len(selection['files'])} selected files")
    for name, facts in unique.items():
        with (medium/name).open('rb') as f:
            if hashlib.file_digest(f, 'sha256').hexdigest() != facts['sha256']:
                raise ValueError(f"Corrupt file {name}")
    size = sum(entry['size'] for entry in unique.values())
    print(f"Verified {len(unique)} unique files, {size} bytes")


if __name__ == '__main__':
    validate(Path(sys.argv[1]).resolve(strict=True), sys.argv[2], Path(sys.argv[3]).resolve(strict=True))
