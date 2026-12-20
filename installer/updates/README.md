# Update Nautical packages from a release ISO

Use this on an installed Nautical system with a later Desktop, Complete or [compact update image](../../tools/update-media/README.md) already verified and mounted read-only. Choose the same installation profile. Keep a current backup and close other package managers. The command never mounts or formats anything.

Use the ordinary **Nautical Linux** or **Nautical Linux LTS** boot entry. Preview and apply require the installed writable Btrfs `/@` root. In a temporary snapshot session or rescue clone, reboot into the installed system before updating.

## Operator steps

Replace `/mnt/release` with the absolute path of the ISO mount. The `nautical` folder should be directly inside it.

```sh
nautical-update status
nautical-update status --media /mnt/release
nautical-update preview --media /mnt/release
sudo nautical-update apply --media /mnt/release
nautical-update status --media /mnt/release
```

1. **Status** lists installed versions. With media, it checks the signed indexes and reports available versions. Older releases such as `0.1.0-4` lack the two signed installed-only indexes. They can serve as a starting installation but cannot supply an update.
2. **Preview** verifies all selected package signatures, bytes, paths, metadata, dependencies, profile, local cache and signing key. It writes no files. Check the version changes and the 12-character plan code.
3. **Apply** repeats the preview. At an interactive root terminal, type `UPDATE` followed by a space and the displayed code. Leave the ISO mounted. The command verifies everything again while preparing a private copy. Review pacman's separate transaction prompt and decline any unexpected change.
4. **Verify** the installed versions. A second preview should report the cache and components as current. Keep the previous repository until the updated system has been checked.

Only existing Nautical packages can advance. The tool leaves Arch packages, mirrors, boot partitions, model weights, the GPU runtime and per-user settings alone. Existing pacman hooks and normal backup-file handling still apply. A changed configuration can yield a `.pacnew` file. Review those changes separately.

## Read-only desktop integration

```sh
nautical-update status --json
nautical-update preview --media /mnt/release --json
```

Both emit one JSON object with schema `nautical-update-v1`, an `action` and an `installed` map from component names to current versions. Use ordinary user permissions.

- **Status** lists `mounts` discovered from the process mount table. These unverified paths are already mounted read-only ISO9660 roots. Discovery never opens or probes them. Supplying `--media` explicitly adds the selected release's indexed versions as `available`, or null and a `notice` for an older ISO.
- **Preview** verifies the selected media and returns the validated signing fingerprint in `signer`, the plan code in `plan`, changed package versions in `updates`, and a `refresh` flag for a changed repository cache. The `stage_bytes` field totals compressed package bytes to stage. Additional storage is needed for unpacked files and safety margins. An empty `updates` map and false `refresh` indicate the current release. The signer and code remain present in that case, with zero staging bytes.
- **Failure** returns a nonzero status and a JSON `error` for a valid report request. Invalid command syntax prints usage instead. The command refuses `apply --json`. Only the interactive terminal can approve a new transaction.

## What the command verifies

- A mounted read-only ISO9660 filesystem with canonical filenames. Regular files must be single-link entries on the same mount. The conventional repository alias symlinks are checked but never followed.
- Binary detached signatures against the one root-controlled project key in `/usr/share/pacman/keyrings/nautical.gpg`. The signer must match `nautical-trusted`. Key rotation and changes to the local repository policy require a separate reviewed migration.
- Both signed repository databases and their file lists agree about every selected package. The installed-only subset and the incoming profile must match the installed Nautical package names exactly. The full release database may also name `nautical-calamares`, which is live-only. Nothing from that package enters the transaction or cache.
- The release must use the known component names, numeric release versions, x86_64 packages, unversioned dependency names and ordinary project files. The command rejects unknown components, package scripts, replacement or conflict metadata, older versions and same-version rebuilds with changed bytes.
- A temporary pacman configuration uses the normal installed package database, trusted keyring, standard hooks and required signatures. It defines no sync repositories or download servers. Custom roots, extra hook directories and conflicting local exclusions stop the update.
- After typed approval, the updater and its children enter a private Linux network namespace. Host networking stays unchanged. The existing mount namespace keeps the system D-Bus filesystem socket available for Snapper. Environments that prohibit network namespaces can still preview, but apply stops before staging.
- After approval, the updater checks available space, stages files, runs a signed `pacman -Up` preflight, compares its exact package list and rechecks installed versions. An additional transaction-local hook checks all installed versions and approved targets again while pacman holds its transaction lock. There is no unattended switch or dependency override.

## Cache and interruption handling

The command publishes the new `/usr/share/nautical/repo` only after checking the installed result, every other package version, key continuity, local database health and both cache trees. A single Linux `renameat2(RENAME_EXCHANGE)` swaps the directories. The prior complete repository stays in the printed root-only `/usr/share/nautical/.update-…/repo` directory. Each retained copy consumes disk space.

Pacman's package transaction and the directory exchange are **separate operations**. Cancellation, interruption or failed verification leaves the private work directory for review. The command never rolls back packages, clears locks or deletes other caches automatically.

- If pacman stops, inspect `/var/log/pacman.log`, `nautical-update status` and `pacman -Dk`. Resolve any incomplete package operation before retrying.
- If packages succeeded and the cache is still old, preview the same mounted release again. The command can complete a verified cache-only refresh after typed approval.
- If the cache is damaged, the package set has changed, or the signing key differs, stop and review the installation. Preserve both directories and the original release media.
- The command leaves `/var/lib/pacman/sync` untouched. Its indexes may still describe the previous release. Use `pacman -Q` for installed versions. Resume the normal full `sudo pacman -Syu` workflow when online before relying on sync indexes.

## Packaging and verification

Install `nautical-update` as root-owned mode 0755 at `/usr/bin/nautical-update`. Install this file at `/usr/share/doc/nautical-update/README.md`. The command uses Python 3.14 or newer with standard-library zstd support, `pacman` including `pacman-conf` and `vercmp`, `gnupg` including `gpgv`, glibc and the installed Nautical keyring. It adds no service or sudoers rule.

The mounted ISO supplies these signed artifacts. Every archive and package below has a detached binary `.sig` sibling.

| Directory | Contents |
| --- | --- |
| `nautical/repo` | `nautical.db.tar.gz`, `nautical.files.tar.gz` and the named `.pkg.tar.zst` files |
| `nautical/x86_64` | `nautical.db.tar.gz` and `nautical.files.tar.gz` from the installed-only repository |

An older system needs the trusted updater installed separately before its first transition. Verify the tool through a trusted release channel. Never run a loose script from unverified media as root.

Run the fixtures as an ordinary user on Arch from this directory.

```sh
python -ISB test_updates.py
```

The fixtures generate a temporary key, signed package archives, two miniature repositories and a local test database. They exercise real signature checks, pacman queries and preflight, the lock-time guard, cancellation, tampering, low space, postconditions and an atomic directory swap. Privileged installation is replaced with a simulation. The tests do not use the host package database, mount anything or install software.

For release acceptance, use a disposable VM with a trusted copy of this tool on the older installation. Compare `pacman -Q` before and after applying the next release. Confirm that only the displayed Nautical packages advanced, no optional component appeared, the previous cache remains readable by root, `pacman -Dk` succeeds and a repeat preview proposes no changes. Check a cancelled transaction and a mismatched ISO on separate disposable states.
