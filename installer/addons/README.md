# Optional packages from the Complete ISO

`nautical-media` adds a missing model or GPU runtime after installation. It works with the original Complete ISO mounted read-only as ISO9660. Point `--media` at the mount root containing the `nautical` directory. An extracted folder, a writable copy or another installation's signing key will fail verification.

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

No profile preference is changed and no code from the medium is executed. Choose the new model from the assistant when ready. A Full descriptor with a literal false `fine_tuned` value is labeled as upstream Qwen 7B Instruct.
