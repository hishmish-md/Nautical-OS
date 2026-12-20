"""Resolve only the selected offline payload, then check it before disk writes."""
import hashlib
import json
import os
import re
import stat
import subprocess
from pathlib import Path, PurePosixPath

from disk_guard import InstallError, MINIMUM_GIB, check

MEDIA = Path("/run/archiso/bootmnt/nautical")
SYSTEM = "x86_64/target.sfs"
RUNTIME = "runtime/runtime.sfs"
CHUNK = 4 * 1024**2
KEYRING = Path("/usr/share/pacman/keyrings/nautical.gpg")


def trusted_key():
    key = KEYRING.lstat()
    check(stat.S_ISREG(key.st_mode) and key.st_uid == 0 and not key.st_mode & 0o022,
          "The Nautical verification key in the live system is unsafe.")
    return KEYRING


def authenticate(path, data):
    """Verify the exact manifest bytes parsed below against the live image's public key."""
    signature = Path(str(path) + ".sig")
    check(signature.is_file() and signature.resolve() == signature
          and 0 < signature.stat().st_size <= 256 * 1024,
          f"Missing or invalid signature for {path.name}.")
    with signature.open("rb") as stream:
        check(int.from_bytes(stream.read(1), "big") & 0x80, f"Expected a binary signature for {path.name}.")
        stream.seek(0)
        result = subprocess.run(
            ["/usr/bin/gpgv", "--keyring", trusted_key(), "--status-fd=1", "--weak-digest", "SHA1",
             "--", f"/proc/self/fd/{stream.fileno()}", "-"],
            pass_fds=(stream.fileno(),), input=data, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=30, env={"PATH": "/usr/bin", "HOME": "/",
                                                       "LC_ALL": "C", "GNUPGHOME": "/nonexistent"})
    records = [line.split() for line in result.stdout.splitlines() if line.startswith(b"[GNUPG:] ")]
    valid = [row for row in records if len(row) >= 11 and row[1] == b"VALIDSIG"]
    failed = {b"BADSIG", b"ERRSIG", b"NO_PUBKEY", b"EXPSIG", b"EXPKEYSIG",
              b"REVKEYSIG", b"NODATA", b"BADARMOR", b"FAILURE"}
    check(result.returncode == 0 and len(valid) == 1 and valid[0][9] in (b"8", b"9", b"10", b"12", b"14")
          and valid[0][10] == b"00" and not any(len(row) > 1 and row[1] in failed for row in records),
          f"Signature verification failed for {path.name}. Use an authentic Nautical installation medium.")


def profile_item(media, item):
    """Disclose the upstream Full model independently from disk-size and GPU notes."""
    entry = item.copy()
    metadata = media / "models/full/nautical-model.json"
    if entry["id"] == "full" and metadata.exists():
        check(metadata.is_file() and not metadata.is_symlink() and metadata.stat().st_size <= 256 * 1024,
              "Invalid Full model metadata.")
        record = json.loads(metadata.read_text(encoding="utf-8"))
        check(isinstance(record, dict), "Invalid Full model metadata.")
        if record.get("fine_tuned") is False:
            entry["name"] = "Full · Qwen 7B"
            entry["description"] = (
                "<b>Full ships upstream Qwen 7B Instruct.</b> This model is not fine-tuned "
                "for Nautical.<br/><br/>" + entry["description"])
    return entry


def manifest(path):
    check(path.is_file() and path.resolve() == path and path.stat().st_size <= 8 * 1024**2,
          f"Missing or invalid checksum file {path.name}.")
    data = path.read_bytes()
    authenticate(path, data)
    hashes = {}
    for line in data.decode("utf-8").splitlines():
        match = re.fullmatch(r"([a-fA-F0-9]{64}) [ *]([^\x00-\x1f\\]+)", line)
        check(match, f"Invalid SHA-256 entry in {path.name}.")
        digest, name = match.groups()
        relative = PurePosixPath(name)
        check(not relative.is_absolute() and ".." not in relative.parts and relative.parts,
              f"Unsafe path in {path.name}.")
        key = str(relative)
        check(key not in hashes, f"Duplicate path in {path.name}.")
        hashes[key] = digest.lower()
    check(hashes, f"Empty checksum file {path.name}.")
    return hashes


# These choices only suggest a GGUF download at first login. The verified
# installation stays "none" and never gets a network-dependent deploy step.
DOWNLOADS = {
    "download-light": ("nautical-light-3b", "3.06"),
    "download-full": ("nautical-full-7b", "5.82"),
}


def offers_downloads(media):
    path = media / "release.json"
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 8192:
        return False
    release = json.loads(path.read_text(encoding="utf-8"))
    return release.get("edition") == "desktop" and release.get("profile") == "standard"


def describe(media, profile):
    """Build a stable list of regular files on the read-only ISO, without reading weights."""
    if profile in DOWNLOADS:
        check(offers_downloads(media), "The selected download is unavailable on this edition.")
        return {**describe(media, "none"), "selection": profile}
    check(profile in MINIMUM_GIB, "Choose a local model profile.")
    hashes = {}
    for image in ([SYSTEM] if profile == "none" else [SYSTEM, RUNTIME]):
        sums = manifest(media / (image + ".sha256"))
        check(len(sums) == 1 and Path(image).name in sums, f"Invalid checksum for {image}.")
        hashes[image] = sums[Path(image).name]

    if profile != "none":
        folder = media / "models"
        models = manifest(folder / f"{profile}.sha256")
        for name in models:
            check(name.startswith(profile + "/") or name == profile + ".gguf",
                  "Model checksums contain files from a different profile.")
        expected = set()
        directory = folder / profile
        if directory.exists() or directory.is_symlink():
            check(not directory.is_symlink() and directory.is_dir(), "Invalid model directory.")
            for item in directory.rglob("*"):
                check(not item.is_symlink(), "Model payloads must contain regular files.")
                if not item.is_dir():
                    expected.add(item.relative_to(folder).as_posix())
        gguf = folder / (profile + ".gguf")
        if gguf.exists() or gguf.is_symlink():
            expected.add(gguf.name)
        check(expected == models.keys(), f"The {profile} model is incomplete or has unlisted files.")
        check(any(name.endswith((".gguf", ".safetensors", ".bin", ".pt")) for name in expected),
              f"The {profile} model has no weights.")
        hashes.update({"models/" + name: value for name, value in models.items()})

    files = {}
    for name, digest in hashes.items():
        path = media / name
        check(path.resolve() == media.resolve() / name and path.is_file(),
              "The installation medium contains a missing or redirected file.")
        info = path.stat()
        check(info.st_size or name.startswith("models/"), f"Empty image {name}.")
        files[name] = dict(sha256=digest, size=info.st_size, device=info.st_dev,
                           inode=info.st_ino, modified=info.st_mtime_ns)
    return {"profile": profile, "files": files}


def verify(media, profile, progress):
    plan = describe(media, profile)
    total = sum(item["size"] for item in plan["files"].values())
    done = 0
    for name, item in plan["files"].items():
        digest = hashlib.sha256()
        with (media / name).open("rb") as stream:
            for block in iter(lambda: stream.read(CHUNK), b""):
                digest.update(block)
                done += len(block)
                progress(min(done / total, 1.0))
        check(digest.hexdigest() == item["sha256"],
              f"Integrity check failed for {name}. Recreate the installation medium.")
        if name in (SYSTEM, RUNTIME):
            subprocess.run(["unsquashfs", "-stat", media / name], stdout=subprocess.DEVNULL,
                           check=True, timeout=30)
    check(plan == describe(media, profile), "The installation medium changed during verification.")
    return plan


def extract(source, destination, progress, *, system):
    args = ["unsquashfs", "-strict-errors", "-percentage", "-processors", "4",
            "-mem", "256M", "-dest", destination]
    if system:
        # Calamares already mounted the destination, ESP and virtual filesystems.
        args += ["-force", "-exclude-list", "dev", "proc", "sys", "run", "boot/efi", ";"]
    args.append(source)
    with subprocess.Popen(args, stdout=subprocess.PIPE, text=True) as process:
        for line in process.stdout:
            value = line.strip().rstrip("%")
            if value.isdecimal():
                progress(min(int(value), 100) / 100.0)
        check(process.wait() == 0, f"Could not unpack {source.name}. Check media and free space.")
    progress(1.0)


def directory(root, name):
    """Refuse symlink redirects from paths in the freshly installed target."""
    path = root / name
    check(path.resolve() == path and path.is_relative_to(root),
          "Unexpected link in the target directory tree.")
    path.mkdir(parents=True, exist_ok=True)
    return path


def copy_models(media, root, plan, progress):
    models = {key: value for key, value in plan["files"].items() if key.startswith("models/")}
    total = max(1, sum(item["size"] for item in models.values()))
    copied = 0
    for name, item in models.items():
        relative = Path("var/lib/nautical") / name
        dest = directory(root, relative.parent) / relative.name
        digest = hashlib.sha256()
        with (media / name).open("rb") as source, dest.open("xb") as output:
            os.fchmod(output.fileno(), 0o644)
            for block in iter(lambda: source.read(CHUNK), b""):
                output.write(block)
                digest.update(block)
                copied += len(block)
                progress(min(copied / total, 1.0))
        check(digest.hexdigest() == item["sha256"], f"The model file {name} changed while copying.")
    progress(1.0)


def install(media, root, verified, progress):
    profile = verified["profile"]
    check(verified == describe(media, verified.get("selection", profile)), "The installation medium changed. Stop and reboot.")
    has_model = profile != "none"
    extract(media / SYSTEM, root, lambda f: progress(f * (0.6 if has_model else 1)), system=True)
    root.chmod(0o755)
    if has_model:
        runtime = directory(root, "opt/nautical") / "runtime"
        check(not runtime.is_symlink() and not runtime.exists(), "The runtime path is occupied.")
        extract(media / RUNTIME, runtime, lambda f: progress(0.6 + 0.25 * f), system=False)
        copy_models(media, root, verified, lambda f: progress(0.85 + 0.15 * f))
    config = directory(root, "etc/nautical") / "model-profile"
    check(not config.is_symlink(), "Unsafe model configuration path.")
    config.write_text(profile + "\n", encoding="utf-8")
    config.chmod(0o644)
    if "selection" in verified:
        suggestion = config.with_name("model-suggestion")
        with suggestion.open("x", encoding="utf-8") as stream:
            stream.write(DOWNLOADS[verified["selection"]][0] + "\n")
        suggestion.chmod(0o644)
