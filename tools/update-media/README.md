# Offline component updates

Use an update image to carry signed Nautical packages between computers with the same installation profile and signing key. It cannot boot a computer or install an operating system. Arch packages, kernels, firmware, boot partitions, per-user settings, model weights and the inference runtime stay in place. A desktop change under `/etc/skel` applies to new user accounts. Existing home directories keep their files.

## Use an image

Use the signed Desktop or Complete ISO for a fresh installation. For an existing matching installation, keep backups and close package managers. Use a trusted release key and compare its fingerprint with an independent record. Verify the image signature and checksum before mounting it. The builder below produces a file containing individually signed packages. The release operator signs the outer ISO separately.

In a terminal on the installed system, start in the directory holding the update ISO, its checksum and its detached signature. Substitute the file name of your update. Check the full signer fingerprint in the output.

```bash
file=nautical-0.1.0-13-update-x86_64.iso
gpgv --status-fd 1 --keyring /usr/share/pacman/keyrings/nautical.gpg --weak-digest SHA1 -- "$file.sig" "$file" &&
    sha256sum --strict --check -- "$file.sha256"
```

Stop on any error or an unexpected signer. Mount the verified ISO read-only and review it. Run these steps one at a time in the same terminal.

```bash
media=$(mktemp -d)
sudo mount -t iso9660 -o loop,ro,nodev,noexec,nosuid "$file" "$media"
nautical-update status --media "$media"
nautical-update preview --media "$media"
```

Check the version changes, signer and required space. A system already using the same release usually needs no update. Follow [the interactive update procedure](../../installer/updates/README.md) for a newer matching image. Only the operator can approve the displayed plan. Leave the ISO mounted throughout the operation. Check for any pending configuration merges. When finished, unmount and remove the empty temporary directory.

```bash
sudo umount "$media" && rmdir "$media"
```

## Build an update image

Use a dedicated Arch builder with Python 3.14 or later, `gpgv` and `xorriso`. Finish and verify the [standard Desktop and Complete pair](../../docs/build.md) first. Keep the build workspace idle and read-only to the account running this step. Supply the project signing fingerprint from an independent record. The output must be a new ISO file in an existing directory outside the build workspace.

```bash
python -ISB tools/update-media/nautical-update-media \
  --work /var/tmp/nautical-build \
  --output /var/tmp/nautical-0.1.0-13-update-x86_64.iso \
  --fingerprint "$FINGERPRINT"
```

The tool checks the signed release receipt, full repository, installed package subset, embedded profile, trusted key and package signatures. It stages a fixed list, builds an ISO9660 filesystem with Rock Ridge names, extracts it into a fresh directory and compares every file and SHA-256 hash. A hard link publishes the completed image without overwriting an existing file. The tool never mounts the ISO, reads a private key, signs files, or applies changes.

| Path inside the ISO | Contents |
|---|---|
| `nautical/repo` | Signed database and file list with the matching package archives and signatures. The full repository may include the live Calamares package. The updater excludes it from the installation. |
| `nautical/x86_64` | The two installed-only indexes and their signatures. |

The release receipt identifies the source revision, package release, signing key and hashes of the two bootable images. It contains no per-package digests. A second build with the same key and version could still contain different bytes. Keep the exact release workspace. Compare the staged files against the verified Desktop ISO before signing and distributing an update.

Run the synthetic checks without privileges in the repository root.

```bash
python -ISB tools/update-media/test_update_media.py -v
```
