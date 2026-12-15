# Build Nautical on Arch Linux

The build produces signed x86-64 UEFI images. Arch packages come from the configured mirror at build time. The build records the resulting package versions. A new mirror snapshot can change the result even when the Nautical revision stays fixed.

## Isolate the builder

Use a dedicated Arch builder on a Linux filesystem with root access, loop devices, mount namespaces, OverlayFS and working DNS. Keep the Windows and Arch installations being protected out of the builder. The build imports its own public key into the builder's pacman keyring. GPU runtime preparation uses `/opt/nautical/runtime` on that builder. These are deliberate changes inside the disposable environment.

The reference build ran with six CPU cores, about 15 GiB of RAM in the builder and 4 GiB of swap. Budget at least 100 GiB of free working space for Desktop and additional room for complete media, model exports and virtual machines. Use an ordinary build account for compilers, Cargo and makepkg. Root orchestrates pacstrap, private mounts and Archiso.

From a clean checkout in a path readable by the build account, run as root on the builder.

```bash
mapfile -t deps < <(sed -e 's/#.*//' -e '/^[[:space:]]*$/d' config/packages/build-deps.txt)
pacman -Syu --needed "${deps[@]}"
id shipyard >/dev/null 2>&1 || useradd --create-home --shell /bin/bash shipyard
export BUILD_USER=shipyard
export NAUTICAL_WORK=/var/tmp/nautical-build
export NAUTICAL_ASSETS=/var/tmp/nautical-assets
export NAUTICAL_PKGREL=1
export NAUTICAL_PROFILE=standard
```

Confirm that `shipyard` can read the source tree and the verified packaging inputs. Keep the private key under `$NAUTICAL_WORK/private` accessible only to root. For a source archive from `git archive --format=tar`, export the original revision from the archive before building.

```bash
export NAUTICAL_REVISION=$(git get-tar-commit-id < /path/to/source.tar)
```

A clean Git checkout can record its own commit. Other source trees are marked `unversioned` unless you set the revision explicitly. For a specific private build, match the authenticated `verified.json` revision and set `NAUTICAL_PKGREL` to its `pkgrel`. Preview 14 uses `14`. The source ID and release number identify the code and project packages. Exact Arch versions also depend on the mirrors and cached inputs. Compare the resulting package list with the original manifest.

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
| `standard` | Desktop, development, hosting, voice and assistant features. Both image types are available. |
| `no-assistant` | Development and hosting with the assistant, UI, speech payload and model runtime omitted. Desktop image only. |
| `desktop-core` | Desktop, handbook and recovery with the development, hosting and inference groups omitted. Desktop image only. |

A component that depends on an omitted component drops out alongside it. `--omit` previews that effect. Save a new named entry in `config/profiles.toml` to build a custom selection. Choose `NAUTICAL_PROFILE` before staging any packages. The dropdown inside the installer changes model payloads only.

## Build Desktop

```bash
bash build/release.sh desktop
```

The release driver verifies pinned source downloads, builds a guarded Calamares package, creates a clean target template, compiles Rust components and signs the project packages and database. It composes the target through a private OverlayFS mount, then adds the signed payloads to the live Archiso profile. The live session and installed system have distinct accounts, configuration and software. Offline speech recognition uses a pinned Whisper English asset.

Once a protected Calamares package has been built, a trusted local rebuild can set `NAUTICAL_CALAMARES` to that package's absolute path. The release driver checks its package name and guard revision. Keep the original package until the next rebuild. Bump `NAUTICAL_PKGREL` when shipping changed packages at the same version.

## Add the Complete image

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

Keep the finished ISO, its `.sig` and `.sha256`, `nautical-builder.asc` and `signing-fingerprint.txt`. Retain the corresponding Git archive, `payload/nautical/x86_64/packages.txt`, `profile.json` and GPU lockfile. The signing key is a local development key without a passphrase. Protect the builder and back up private material separately. Never package its secret key or copy it to a release folder.

Target templates are cached by the explicit package set. For a new Arch mirror snapshot use a fresh workspace. A new workspace creates a different development key unless a trusted operator provisions the original private key first. Keep the old package set and media until recovery has been checked. See the [offline VM test](try.md), [secondary disk fixture](../qa/witness/) and [hardware checks](../qa/hardware/README.md).

After verifying a pair, you can [build a smaller update image](../tools/update-media/README.md) to transfer the signed Nautical packages alone. This image cannot boot a computer. The existing [interactive updater](../installer/updates/README.md) checks the signing key and installed profile again on the destination.
