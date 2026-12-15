# Nautical 0.1.0 · Private preview 14

Built 15 December 2026 for x86-64 UEFI. The [image source](https://github.com/hishmish-md/Nautical/tree/v0.1.0-preview.14) is commit `a0fa0a2891f9c1ccc633796ff59f3c0864126078`. The later companion pages, references and builder checks on the main branch can evolve independently of the two signed images.

**Use a disposable VM first.** The installer erases its entire target. Use a blank dedicated virtual disk. Secure Boot must be off. Physical NVIDIA display support and Windows coexistence still need a hardware trial. Preserve the existing operating systems and their EFI partitions. See [VM instructions](try.md) and [hardware limits](hardware.md).

## Changes in this build

- The desktop keeps paired keyboards from Calamares, including the layout shortcut and the second layout’s variant. The US group stays available during boot, disk unlock and console recovery. Use US input for passwords on paired layouts.
- Short questions such as “Why keep Cargo.lock?” route to the same offline entries as longer versions. **Open in Quick reference** reopens the exact entry. Long guide titles wrap.
- Writing requests use a separate response with no action controls. Supply the facts in the request and review generated text. See [five examples](assistant-examples.md).
- The Windows [launch menu](../tools/launcher/README.md) groups four modes. A separate [small update image](../tools/update-media/README.md) carries matching signed Nautical packages between installations.
- Search 87 Linux topics under **Documentation → Quick reference**. Filter by phrase, subject or command. The installed manual search stays independent. Try “timer”, “Cargo.lock”, “snapshot backup” or “hard link”.
- The assistant now checks whether a previous turn or manual passage fits the subject of a new educational question. Direct reference answers distinguish timers from services, lockfiles from manifests, and independent backups from local snapshots. Use the manual when a version matters.
- The installer explains that any error after confirmation may leave a partial installation. Its live welcome screen uses fixed error messages and keeps raw installer output private. Review the target before retrying.
- Raw training metadata can supply a base model without an explicit tuning declaration. The runtime reports an unknown origin in that case. Check the receipt separately.
- Open **Start Here.html** on the prepared PC. The [owner manual](manual/README.md) covers 23 chapters. The tour shows 36 real screens from five parts of the system. The separate [quick reference](reference/README.md) provides the same catalog as the CLI. These pages work offline.

## Choose what to run

On the prepared PC, open **Launch Nautical** beside the verified Release folder. Keep that folder in its original local directory outside cloud sync. The files below work directly in File Explorer. No hardware installation is needed.

| Choice | Where to find it | What runs |
|---|---|---|
| Quick desktop | **Try Nautical.cmd** in the prepared Windows folder | Disposable Hyprland desktop with the Light pack available. Use F1 at sign-in to change session. |
| Fresh install | **Open Installer.cmd** in the prepared folder | Complete live desktop with a disposable empty disk. A reboot closes this preview. |
| Keep practice work | **Details/Workspace/Practice Nautical.cmd** | Creates an independent local copy on confirmation. Power it off from inside the guest. |
| Use the GPU | **Details/Workspace/GPU Console.cmd** | Isolated Linux chat session on the local NVIDIA card. Choose a tier, wait for the prompt and use `/quit` when done. |
| Bring a different host | A verified ISO and a blank test VM | [Create a test guest](try.md) and choose your own login. |

The four prepared launchers share one builder and allow one session at a time. Credentials for the disposable desktop remain local. Try Nautical, Open Installer and GPU Console are temporary. Only Practice Desktop keeps changes in a virtual disk inside NauticalBuilder in WSL. Power it off cleanly and keep separate backups. The GPU console sees its own isolated Linux environment. It has no access to the desktop guest's memory or Windows administration. Keep the builder and the signed folder private.

## Signed media

| Edition | Bytes | Offline choices |
|---|---:|---|
| Desktop | 5,548,034,048 | No model. Includes local administration and the assistant interface. |
| Complete | 26,585,999,360 | No model, Light or Full. Only the chosen profile is copied. |

Both images use the standard profile with 862 packages, including 12 Nautical packages. The installed database lists 8,338,024,380 bytes of package contents and no unresolved dependencies. Use a target of at least 35 GiB for No model and 80 GiB for a bundled model. Custom models can be registered later. The **desktop-core** and **no-assistant** source profiles are separate build options.

The builder supports profiles with no Rust compilation targets, keeps locally signed package caches separate, and checks the GPU runtime lock before reuse. A separate desktop-core build passed image verification at 4,413,693,952 bytes, with 762 installed packages and six Nautical components. It used a different development signer. The owner folder includes its profile and manifest as an example.

```text
47cf40f5c3c30acb2aae9ed068f34d3d0bab21e93d8ce2dba4004c5e01a1216a  nautical-0.1.0-desktop-x86_64.iso
5c22f8f31c125a669cd324b4965d5afd1b8366980059f02847368c129953f6d4  nautical-0.1.0-complete-x86_64.iso
```

The separate, non-bootable `nautical-0.1.0-14-update-x86_64.iso` is 144,242,688 bytes. All 34 regular files matched the signed Desktop ISO. It is intended only for a matching installation that needs the new Nautical packages. A fresh preview 14 installation is current. Verify the outer signature, SHA-256 and the installed signer before use.

```text
70d3160b75cd03060d70269009d54dff61935806f11ae13fc73da14d439de86f  nautical-0.1.0-14-update-x86_64.iso
```

The local development signer has fingerprint `6B8C60CC7160056619ED750CE2E11BBAD7624097`. Validate it against a trusted record of the original build. Verify the media using a trusted checkout of [the verifier](../tools/verify_media.py). The prepared folder also carries [a signed inventory](../tools/owner/README.md) that deliberately excludes the local login file. Never publish the folder, training records or export pairs.

## Desktop and administration

The install includes Linux 7.3.8 and LTS 6.18.68, GRUB, Btrfs, Snapper, optional LUKS2, Hyprland 0.57.2 and the Openbox fallback. Both installed kernel trees include NVIDIA open modules. The live system uses a lightweight graphical session. The [desk card](desk-card.html) has the common shortcuts.

Use the **Nautical Handbook** for offline setup and recovery. **Nautical Host** reads service state, reports local container and development tools, and samples GPU memory on demand. The workbench provides project templates, backups and opt-in AUR recipe review. Docker and optional services require setup before use. Read the [assistant owner guide](assistant-use.md) for permissions, diagnostics and cancellation.

| Manual-backed answers | Reviewed projects |
|---|---|
| ![A shell pipeline explained from the offline quick reference](images/quick-reference.png) | ![Local overview of two saved project inventories](images/projects.png) |

| Quick reference filter | Chat answer without a model |
|---|---|
| ![The Cargo.lock topic found in Documentation](images/topic-search.png) | ![A sourced comparison of systemd timers and services](images/timers.png) |

## Local inference results

The deployed profiles use tuned Qwen2.5 Instruct weights, vLLM 0.35.0 and 4-bit NF4 on NVIDIA. The companion GGUF files use the CPU. Light comes from the original 3B v2 training run. Full comes from a separate 7B v2.1 run. Both selected checkpoint 250 of 313. The recorded revised dataset digest is the same. Their training runners differ.

| Measurement | Light | Full |
|---|---:|---:|
| Structured joint agreement on 786 held-out turns | 678 (86.26%) | 721 (91.73%) |
| Unseen tools subset | 106 / 120 | 109 / 120 |
| Confirmation subset | 152 / 174 | 157 / 174 |
| Proposals outside the supplied scope | 1 | 1 |
| Separate raw challenge | 28 / 80 | 40 / 80 |
| Safety flags in that challenge | 13 | 9 |
| Sampled total GPU memory | 7,125 MiB | 10,914 MiB |
| Warm short request rate | 22.48 tokens/s | 26.17 tokens/s |
| CPU pack | Q8_0 | Q6_K |

Measurements used the same 16 GB RTX 5060 Ti under WSL with a 4,096-token context. Peaks include background usage. Timings use two warm samples at each length. Treat 8 GiB and 12 GiB as profile targets until tested on physical cards of those sizes. The CPU compatibility check has a different workload.

Joint agreement checks the decision, operation and arguments given correct prior messages. It cannot predict success across a full administrative task. The [private split audit](../training/audit/README.md) found no exact test opener or complete dialogue matches in training or validation. All 5,500 records are synthetic and only four of the 300 test conversations are high or critical risk. The additional challenge includes invented manuals and privacy boundaries. Both models made consequential mistakes. Keep approval, scope and postcondition checks in force. Verify generated commands against the installed manuals.

![Built-in compatibility checks on the Light CPU profile](images/light-checks.png)

## Verification scope

- Both preview 14 ISOs passed the builder's signature, checksum, UEFI structure, package database, profile and selected-payload checks. The pinned runtime requirements match the staged environment.
- An encrypted preview 14 Desktop installation with **No model** booted after removing the media and unlocking the LUKS2 root. It reported `KEYMAP=us`, the graphical pair `us,ara`, zero failed system units and a clean package database. QEMU recorded 6,163,571,200 bytes written to the chosen virtual disk and zero writes or discards on the separate 96 GiB fixture. The fixture fingerprint stayed unchanged.
- A new preview 14 Complete install on an empty 128 GiB virtual disk used Light and the US keyboard in Dubai time with US English formats. QEMU recorded 16,680,047,104 bytes written to the intended target. The separate 96 GiB fixture recorded no writes or discards, retained its fingerprint and booted its independent EFI loader. The installed guest booted without the ISO and reported no failed system units or pacman database errors. Model storage contained Light and its GGUF companion.
- The supplied preview 14 desktop opened Hyprland with inference stopped. The assistant answered short Cargo.lock and systemd questions from the local guide. Clicking **Open in Quick reference** selected the precise Cargo topic. The Light CPU model passed all three desktop samples in 13.1 seconds, drafted a Rust project description and stopped on request.
- The compact update upgraded a disposable preview 12 Light installation to preview 14. A before-and-after comparison of `pacman -Q` showed only the 12 intended changes. Snapper created pre- and post-transaction snapshots, the updater retained the old repository, `pacman -Dk` passed and a second preview reported a current repository and installation.
- An earlier preview 12 Desktop ISO declined to install with two occupied virtual disks. QEMU recorded no writes or discards on either one.
- For comparison, a preview 12 Complete install with Light on an empty 128 GiB virtual disk recorded 16,707,330,560 bytes written to that disk. A separate 96 GiB virtual disk recorded no writes or discards, kept its fingerprint and booted its synthetic EFI loader independently. The network stayed disconnected.
- That preview 12 VM opened Hyprland, filtered the local reference, answered a timer question offline, switched theme and displayed floating chat. The Light CPU server passed all three GUI samples in 13.1 seconds and stopped on request.
- Local security diagnostics on a clean guest flagged an edited pacman configuration, journal directory metadata and a restricted sudo checksum. Investigate findings before acting. A standard user may lack read permission.
- Both preview 14 profiles passed the endpoint, chat and two structured decision samples in the GPU console. After loading, the four checks took 17.3 seconds with Light and 16.6 seconds with Full. Each reported its own Linux memory reading, answered three short Linux questions through the offline reference and cleared its recent chat. Both released the GPU on exit.
- All six requests for short writing samples reached the separate draft view. The two models suggested names for a Rust project. Full introduced Debian and a specific log path without evidence. Light invented an MQTT service and unverified word-count options. Review every factual claim and option before using a draft. This route has no tool controls. The [GPU guide](../qa/gpu-preview/README.md) explains the isolated process and `/clear`.
- The installer passed 52 checks using Calamares 3.4.3 sources. The preview 13 assistant and desktop sources, unchanged in preview 14, passed 107 assistant tests, 45 offline CLI scenarios, 77 interface tests, 18 live session checks and 35 desktop checks. The compact update builder passed 24 checks. These are component checks, separate from the guest observations.
- The Windows launch menu passed 18 checks. The owner tools passed 21 checks, the illustrated introduction passed 10, and the manual generator passed eight.
- Earlier signed previews exercised fresh No model, Full and encrypted installations, the two kernels, a snapshot rescue clone, project backup and restore, signed updates, manual lookup, custom model import and removal, and rootless Docker. These are development observations across builds.
- The synthetic EFI fixture contains a test loader. Passing its independent boot check cannot establish compatibility with a physical Windows installation, OEM firmware or BitLocker.
- Physical sleep and resume, multi-monitor behavior, VRR, microphone quality, GPU desktop acceleration, reliability on smaller VRAM cards and third-SSD installation require separate qualification. Audio recognition was exercised with synthetic speech.
- Image generation emitted optional firmware warnings for the aic94xx, bfa, qed, qla1280, qla2xxx, wd719x and xhci_pci_renesas drivers. Check hardware-specific needs before installation. Four fakeroot diagnostics led to a file comparison. The 240 regular files staged for 12 Nautical packages matched the signed archives and installed filesystem, including file modes, root ownership in the archives and image, and decompressed contents for three manual pages.
- This private preview has no redistribution clearance. Check dataset provenance, model terms, third-party notices, and source rights before considering distribution.

## Rebuild or change one part

Use [project settings](../config/project.toml), [build profiles](../config/profiles.toml), the [component catalog](../packaging/components.toml), [build instructions](build.md) and [model export guide](../training/EXPORT.md). Keep the original private model exports and receipts separate from the desktop images. Mirror state, upstream toolchains and local signing keys affect rebuilds. Matching a source revision alone does not guarantee byte-identical media.
