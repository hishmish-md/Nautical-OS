"""Cache the official tarball and stage it unchanged as the packaging user."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

VERSION = "6.7.10"
NAME = f"waterfox-{VERSION}.tar.bz2"
URL = f"https://cdn.waterfox.com/waterfox/releases/{VERSION}/Linux_x86_64/{NAME}"
# Published beside the Linux x64 tarball at https://www.waterfox.com/download/
SHA512 = ("18a240ded5c17fe5297747186e55ae8afc9eb7d44c28a1478795962ce239523b"
          "da23303d7c2e808d32ddfea350620686c310ecaabc9f4fed1e73e525607cf00d")


def verify(stream):
    if hashlib.file_digest(stream, "sha512").hexdigest() != SHA512:
        raise ValueError(f"Checksum mismatch for {NAME}")
    stream.seek(0)


def fetch(assets):
    assets.mkdir(parents=True, exist_ok=True)
    path = assets / NAME
    if path.is_symlink():
        raise ValueError("Refusing symlinked Waterfox archive")
    if path.exists():
        with path.open("rb") as stream:
            verify(stream)
        return
    with tempfile.TemporaryDirectory(dir=assets) as tmp:
        downloaded = Path(tmp) / NAME
        subprocess.run(["curl", "-fsSL", "--proto", "=https", "--retry", "3",
                        "--max-time", "600", "--max-filesize", "160000000",
                        "-o", downloaded, URL], check=True)
        with downloaded.open("rb") as stream:
            verify(stream)
        downloaded.chmod(0o644)
        downloaded.replace(path)


def unpack(assets, dest):
    with (assets / NAME).open("rb") as stream:
        verify(stream)
        with tarfile.open(fileobj=stream, mode="r|bz2") as archive:
            for member in archive:
                path = Path(member.name)
                if (path.parts[:1] != ("waterfox",) or ".." in path.parts
                        or not (member.isdir() or member.isfile())):
                    raise ValueError(f"Unexpected archive entry {member.name}")
                archive.extract(member, dest / "opt", filter="data")
    for name in ("waterfox", "libxul.so", "browser/chrome/icons/default/default256.png"):
        if not (dest / "opt/waterfox" / name).is_file():
            raise ValueError(f"Waterfox archive missing {name}")


if __name__ == "__main__":
    fetch(Path(sys.argv[1]))
