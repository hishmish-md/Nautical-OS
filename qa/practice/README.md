# Persistent practice desktop

Use **Details → Workspace → Practice Nautical.cmd** on the prepared Windows PC to keep projects, preferences and installed software across sessions. **Try Nautical.cmd** and **Open Installer.cmd** still discard guest changes.

## First use

1. Shut down any open Nautical VM. Open **Practice Nautical.cmd**. It estimates the initial copy and checks available space inside WSL. Check the free space on the Windows volume holding the NauticalBuilder virtual disk separately. WSL can report more space than Windows can supply.
2. Press **Y** to make the private copy and open it, or **N** to leave without creating it. Wait for copying and verification to finish. The first copy can take several minutes.
3. Sign in with the initial preview account described in the separate **VM login.txt**. The launcher never reads that file. The working copy inherits the guest account, installed Light files and settings. A password changed inside this copy applies only here.
4. Use **Shut Down** in Nautical, then wait for the window to close. Reopen the same launcher to resume work. Reboot exits the viewer too. Closing the emulator or terminating WSL while it is running risks losing unsaved work and damaging the guest filesystem.

Guest files and firmware changes persist inside the shipyard account. The sparse virtual disk can grow toward its full 128 GiB capacity plus overhead. Watch Windows and WSL free space as you work. The launcher keeps a 4 GiB margin at creation and startup. It cannot enforce a free-space limit while the guest is running.

The guest has no network adapter, host drives, shared clipboard or microphone. WSLg playback is optional. This is a working copy with a shared initial test login. Keep secrets out of it. The existing VM helper can write a private serial log beside the virtual disk. Keep independent backups of valuable projects.

## Prepared layout

Install only the two launcher files on the existing preview machine.

| Source | Destination |
| --- | --- |
| `practice.py` | `/home/shipyard/nautical-preview/practice.py` |
| `Practice Nautical.cmd` | `Details/Workspace/Practice Nautical.cmd` in the Windows release folder |

The Linux entry point requires the unprivileged **shipyard** account in **NauticalBuilder**. Use its existing Arch Python, QEMU, edk2, KVM, WSLg and unchanged `guest.py`. The account must own its home directory, the preview directory and both Python files. Keep those locations free of group and other write access. Use mode `0700` for `workstation/` and `0600` for its `.guest`, `empty.qcow2` and `vars.fd`, all owned by shipyard. Use a private `0600` preview lock. No symlinks or file hardlinks. Leave the new `practice/` path absent.

From that account, the equivalent first-use command is

```sh
cd /home/shipyard/nautical-preview
/usr/bin/python -IB ./practice.py create
```

Open the persistent desktop with

```sh
cd /home/shipyard/nautical-preview
/usr/bin/python -IB ./practice.py run
```

Both commands hold the same `preview.lock` as the disposable previews. The first command verifies the source marker, checks the disk and firmware, estimates space using `qemu-img measure`, then exclusively creates `practice/`. It converts the original image read-only into a standalone qcow2 file, checks the result, copies the EFI variables and writes the completion marker last. No logs or control sockets are copied.

The second command uses the existing helper with 9216 MiB RAM, virtio graphics and persistent writes to the private copy. If no copy exists, it reports the estimate and returns 20 for the Windows prompt. It never creates a guest on its own. Existing copies survive preview refreshes and do not receive later preview changes automatically.

If the folder already exists, creation always stops. After an interrupted copy, an unexpected file or a failed disk check, preserve the folder and ask the builder to inspect it. There is no automatic cleanup, reset, repair or fallback to the original desktop.

Run the quick tests from the source repository with `python -IB qa/practice/test_practice.py -v`. Fixtures use tiny synthetic files in temporary directories under this folder and simulate all QEMU calls.
