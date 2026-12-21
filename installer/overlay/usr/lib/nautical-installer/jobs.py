"""Small adapters between the Calamares job API and the guarded installer."""
import html
import json
import shutil

from disk_guard import check, check_firmware, session
from media import MEDIA, install, verify
from target import configure, mounted_target


def run(stage, calamares):
    try:
        state = session()
        storage = calamares.globalstorage
        progress = calamares.job.setprogress
        progress(0.0)
        if stage == "verify":
            check_firmware()
            for tool in ("gpgv", "unsquashfs", "findmnt", "chroot", "btrfs", "mkfs.fat",
                         "mkfs.ext4", "mkfs.btrfs", "cryptsetup", "systemctl"):
                check(shutil.which(tool), f"Missing required installation tool {tool}.")
            profile = storage.value("packagechooser_model")
            verified = verify(MEDIA, profile, progress)
            with (state / "verified.json").open("x") as stream:
                json.dump(verified, stream)
        elif stage == "alongside":
            import alongside
            alongside.apply(storage, progress)
        else:
            confirmed = json.loads((state / "confirmed.json").read_text())
            root, parts = mounted_target(storage, confirmed)
            if stage == "deploy":
                verified = json.loads((state / "verified.json").read_text())
                install(MEDIA, root, verified, progress)
            elif stage == "configure":
                configure(root, parts, storage, progress, confirmed.get("alongside"))
            else:
                raise ValueError("Unknown installation stage.")
        progress(1.0)
    except Exception as error:
        # Never serialize Calamares global storage. It may hold LUKS secrets.
        message = str(error) or type(error).__name__
        calamares.utils.warning(f"Nautical {stage}: {message}")
        return "Nautical could not finish this step.", html.escape(message).replace("\n", "<br/>")
