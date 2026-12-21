# Build Nautical on Arch Linux

For [Preview 17 Desktop](preview17.md), use the `standard` profile and `bash build/release.sh desktop`. This builds one x86-64 UEFI image with an offline installer. It includes the assistant, development tools, local diagnostics, offline English speech recognition and a GGUF runtime. The user can download or import model weights later. No LLM export, vLLM environment, Docker or Podman installation is required for this build.

The [Preview 14 Desktop and Complete pair](release.md) is a separate release. The optional [Complete build](#optional-complete-build) below is for builders with both verified model exports. Arch package versions depend on the configured mirrors. The source revision alone cannot reproduce the original ISO digest.

## Isolate the builder

Use a dedicated x86-64 Arch builder on a Linux filesystem with root access, loop devices, mount namespaces, OverlayFS and working DNS. Keep the Windows and Arch installations being protected out of the builder. The build imports its own public key into the builder's pacman keyring. Only the optional Complete build prepares a GPU runtime under `/opt/nautical/runtime`.

The reference build ran with six CPU cores, about 15 GiB of RAM in the builder and 4 GiB of swap. Budget at least 100 GiB of free working space for Desktop and additional room for complete media, model exports and virtual machines. Use an ordinary build account for compilers, Cargo and makepkg. Root orchestrates pacstrap, private mounts and Archiso.

Use a fresh build account. Keep the source tree outside that account’s `~/nautical` directory, where the build synchronizes and replaces working copies. From the source root, run as root on the disposable builder. The example package release `21` is a placeholder. Set it to the intended positive integer before building.

```bash
mapfile -t deps < <(sed -e 's/#.*//' -e '/^[[:space:]]*$/d' config/packages/build-deps.txt)
pacman -Syu --needed "${deps[@]}"
id shipyard >/dev/null 2>&1 || useradd --create-home --shell /bin/bash shipyard
export BUILD_USER=shipyard
export NAUTICAL_WORK=/var/tmp/nautical-build
export NAUTICAL_ASSETS=/var/tmp/nautical-assets
export NAUTICAL_PKGREL=21
export NAUTICAL_PROFILE=standard
```

Confirm that `shipyard` can read the source tree and the verified packaging inputs. Keep the private key under `$NAUTICAL_WORK/private` accessible only to root. For a source archive from `git archive --format=tar`, export the original revision from the archive before building.

```bash
NAUTICAL_REVISION=$(git get-tar-commit-id < /path/to/source.tar) &&
  export NAUTICAL_REVISION &&
  printf '%s\n' "$NAUTICAL_REVISION"
```

A clean Git checkout can record its own commit. Other source trees are marked `unversioned` unless you set the revision explicitly. Confirm the archive command returned the expected 40-character commit ID. A changed source tree needs its own revision. Keep a separate output folder for each candidate because the ISO filename omits the commit and package release.

**Preview 17 is a preview label.** Its candidate builds can have different package release numbers. To match a build, use the source ID in `nautical/release.json` and the `nautical-identity` package version in `nautical/x86_64/packages.txt` from verified media. For example, `0.1.0-21` has package release `21`. For the legacy Preview 14 pair, use the authenticated `verified.json` revision and `pkgrel` (`14`). Compare the resulting package list with the original.

## Select installed features

The build reads [project defaults](../config/project.toml), [profiles](../config/profiles.toml), [external package groups](../config/packages) and [component dependencies](../packaging/components.toml). Review a change before building.

```bash
python -IB packaging/catalog.py modules
python -IB packaging/catalog.py packages --profile no-assistant
python -IB packaging/catalog.py requested --profile desktop-core
python -IB packaging/catalog.py modules --omit runtime
```

| Profile | Contents |
|---|---|
| `standard` | Desktop, development tools, Host overview, speech, assistant and model runtime. Preview 17 uses Desktop. |
| `no-assistant` | Development and Host overview with the assistant, UI, speech payload and model runtime omitted. Desktop image only. |
| `desktop-core` | Desktop, handbook and recovery without Workbench, Host, speech or inference. Desktop image only. |

A component that depends on an omitted component drops out alongside it. `--omit` previews that effect. Save a new named entry in `config/profiles.toml` to build a custom selection. Choose `NAUTICAL_PROFILE` before staging packages. On standard Preview 17 Desktop, **No model**, **Light** and **Full** all install offline on a disk of at least 35 GiB. Light and Full save a download suggestion. They do not change the package set or start inference.

## Build Desktop

```bash
bash build/release.sh desktop
```

The release driver builds a guarded Calamares package, creates a clean target template, compiles Rust components and signs project packages and the database. It composes the target through a private OverlayFS mount, then adds the payloads to the live Archiso profile. The live session and installed system have distinct accounts, configuration and software.

The first build needs network access for Arch packages, Calamares, locked Cargo dependencies and checksum-pinned assets. [Bibata cursors](../build/cursors.sh), [Papirus folders](../build/papirus-folders.sh), [Whisper English](../build/voice.sh) and [Waterfox](../packaging/waterfox.py) are cached in `$NAUTICAL_ASSETS`. Keep the corresponding licenses. Cached assets are checked again before packaging.

All desktop profiles install Firefox and a separate `nautical-waterfox` package. The live installer keeps Firefox. When updating Waterfox, verify the Linux x86_64 archive against the [upstream digest](https://www.waterfox.com/download/), update the version and SHA-512 in `packaging/waterfox.py`, the component description and the source revision in [NOTICE](../packaging/waterfox/usr/share/licenses/nautical-waterfox/NOTICE). Increment `NAUTICAL_PKGREL` and rebuild. The browser under `/opt/waterfox` is package-managed. Distribute browser fixes as fresh signed packages.

On a trusted local rebuild, `NAUTICAL_CALAMARES` can point to a previously built package from the same recipe and patches. The driver checks the package name and `dedicated-disk-v3` marker. That marker alone cannot verify the complete build. Leave the variable unset to rebuild the package. Increase `NAUTICAL_PKGREL` whenever shipping changed packages at the same version. The offline updater rejects different package bytes at an unchanged version.

## Optional Complete build

Skip this section for Preview 17 Desktop. The paired release workflow uses **80 GiB** for a bundled Light or Full installation and **35 GiB** for No model.

Prepare a matched BNB4 model directory and GGUF file for each tier using the [private training workflow](../training/README.md). Never package optimizer state, arbitrary model code, a tokenizer from a different model or unapproved data. Keep the original license with each export. The example assumes the verified exports live outside the source checkout.

```bash
bash build/model.sh light /exports/light/bnb4 /exports/light/light.gguf /exports/light/LICENSE
bash build/model.sh full  /exports/full/bnb4  /exports/full/full.gguf  /exports/full/LICENSE
bash build/release.sh both
```

Treat each export directory as a verified [pair](../training/EXPORT.md). Retain the original pair and its independently stored receipt digest privately. The signer adapts metadata and adds a checksum for the CPU model. An installed model directory cannot replace the original export.

Compare `$NAUTICAL_WORK/payload/nautical/runtime/requirements.txt` with `packaging/runtime/gpu-requirements.txt` before reusing a runtime. Use a fresh builder and workspace if they differ or the original environment is uncertain. The builder checks this file before reusing the runtime.

Use `complete` instead of `both` to build only the larger medium. The first Complete build installs the [locked vLLM environment](../packaging/runtime/gpu-requirements.txt) in its fixed prefix and creates a signed SquashFS runtime. The two model directories have separate signed manifests. Complete retains No model as a valid selection. Use the same build workspace and signer across the two editions for offline add-ons to work.

## Verify and retain

The release driver calls `qa/verify-image.sh`. This checks the detached ISO signature and SHA-256 before a private read-only mount. It verifies the EFI entry point, release details, live installer guard, local key, packages and repository signatures, then applies the installer's manifest checks to each possible payload choice. To rerun manually on the builder, use the same build environment.

```bash
for iso in "$NAUTICAL_WORK"/out/nautical-*-x86_64.iso; do
    bash qa/verify-image.sh "$iso"
done
```

For a Desktop build, retain the following files from `$NAUTICAL_WORK`.

| Source | Purpose |
| --- | --- |
| `out/nautical-0.1.0-desktop-x86_64.iso` and its `.sig` and `.sha256` siblings | Image and verification files |
| `keyring/nautical.gpg`, `nautical-builder.asc`, `signing-fingerprint.txt` | Public signing material. Copy `nautical.gpg` beside the ISO for the [verification commands](try.md#verify-the-media). Distribute the trusted fingerprint independently. |
| `payload/nautical/x86_64/packages.txt` and `profile.json` | Installed package list and profile. Keep these with the corresponding source archive and release record. |

The driver generates `verified.json` and the two-edition `Start Here.html` companion only for a source-pinned standard `both` build. Retain the GPU lockfile for Complete media. The local development signing key has no passphrase. Protect the builder and back up private material separately. Never package its secret key or copy it to a release folder.

Target templates are cached by the explicit package set. For a new Arch mirror snapshot use a fresh workspace. A new workspace creates a different development key unless a trusted operator provisions the original private key first. Keep the old package set and media until recovery has been checked. See the [offline VM test](try.md), [secondary disk fixture](../qa/witness/) and [hardware checks](../qa/hardware/README.md).

After verifying a pair, you can [build a smaller update image](../tools/update-media/README.md) to transfer the signed Nautical packages alone. This image cannot boot a computer. The existing [interactive updater](../installer/updates/README.md) checks the signing key and installed profile again on the destination.
