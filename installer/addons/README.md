# Optional packages from the Complete ISO

`nautical-media` adds a missing model or GPU runtime after installation. It can also remove an unchanged bundled Light or Full model. It works with the original Complete ISO mounted read-only as ISO9660. Point `--media` at the mount root containing the `nautical` directory. An extracted folder, a writable copy or another installation's signing key will fail verification.

## List or install

For example, with media mounted at `/mnt/complete`, check the available signed manifests before adding a payload.

```sh
nautical-media list --media /mnt/complete
sudo nautical-media add light --media /mnt/complete
sudo nautical-media add runtime --media /mnt/complete
```

Use `full` to request the larger profile. Each command adds just the requested component. A user who already has the runtime can add another model without installing it again. The preview lists the destination and transfer size. Type the displayed confirmation exactly to continue. There is no unattended mode.

| Option | Destination | Detached signature relative to the media root |
|---|---|---|
| Light | `/var/lib/nautical/models/light/` and optional `light.gguf` sibling | `nautical/models/light.sha256.sig` |
| Full | `/var/lib/nautical/models/full/` and optional `full.gguf` sibling | `nautical/models/full.sha256.sig` |
| Runtime | `/opt/nautical/runtime/` | `nautical/runtime/runtime.sfs.sha256.sig` |

The program uses Python's standard library plus the installed GnuPG, glibc and squashfs-tools. It requires the trusted local public keyring at `/usr/share/pacman/keyrings/nautical.gpg`. Only the administrator invokes sudo. No extra policy, service or background task is installed.

The listing verifies detached signatures and sizes. Adding a payload hashes the bytes staged in a private directory. A bad file stops publication. The runtime needs space for the compressed image and its expanded files at the same time, plus filesystem overhead and at least 1 GiB of headroom. The full space check happens after image verification and before extraction. Runtime links must be relative, resolvable and entirely internal. Model links and redirected paths are rejected.

Existing model files with identical hashes are skipped. Conflicts and any existing runtime path stop the operation. Each new file or directory is published with Linux's atomic no-replace rename. Several objects, such as a profile and its sibling GGUF, are separate publications. If storage fails between them, rerun the same signed request to complete the remaining model files. The tool only cleans up its own private staging directory.

Adding a payload leaves profile preferences unchanged. The utility never executes code from the medium. Choose the new model from the assistant when ready. A Full descriptor with a literal false `fine_tuned` value is labeled as upstream Qwen 7B Instruct.

## Remove a bundled model

Use the installed Nautical system with its original `/@` and `/@models` mounts. Keep the matching Complete ISO mounted throughout. Have each signed-in user stop local inference, including manually launched servers. Close programs reading the model files. A custom registration that points directly at a bundled file will lose access to that file.

```sh
nautical-model stop
nautical-media list --media /mnt/complete
sudo nautical-media remove light --media /mnt/complete
```

Use `full` instead of `light` for the larger profile. Review the displayed paths and byte count. Type `REMOVE light` or `REMOVE full` exactly to continue. There is no unattended removal and no runtime removal command.

The program verifies the selected signed manifest, exact installed directory contents, owner, mode, mount and SHA-256 of each file. It refuses active managed model services, readers or memory mappings that prevent exclusive [Linux file leases](https://man7.org/linux/man-pages/man2/F_SETLEASE.2const.html), redirected paths, additional files, modified weights and unsupported layouts. A server outside Nautical that has already copied the entire model into memory and released every file must be stopped separately.

Only the selected bundled profile and its signed GGUF sibling are removed. The shared GPU runtime, other profiles, independent custom files and user preferences remain in place. When the removed profile was the installer's choice, `/etc/nautical/model-profile` becomes `none`. An unrelated installer choice stays unchanged. Use `nautical-model stop` in your own account for No model, or select an available replacement in the assistant. Per-user aliases and settings are never edited automatically.

### Interrupted removal

The profile directory and GGUF are separate filesystem objects. A power failure during the move can leave one object in a private staging directory. Before starting another model, repeat the same removal command with the identical signed ISO. The utility checks the contents again and offers one action.

| Prompt for Light | Effect |
|---|---|
| `RESTORE light` | The operation stopped before committing. Restore the original locations and installer choice. Run removal again separately if still desired. |
| `FINISH light` | Both public paths have already been detached. Finish deleting only the remaining signed files and empty directories. |

The same prompts use `full` for Full. Unknown contents or conflicting paths stop the operation. Preserve the private `.nautical-remove-*` directory for inspection if verification fails. Never clear it with a recursive removal command.
