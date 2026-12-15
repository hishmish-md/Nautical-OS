# Nautical 0.1.0 · Private preview 12

Built 15 December 2026 for x86-64 UEFI. The [image source](https://github.com/hishmish-md/Nautical/tree/v0.1.0-preview.12) is commit `ddfffa519b46b8845d0dd9dfb2c41fce039011b3`. The later companion pages, references and builder checks on the main branch can evolve independently of the two signed images.

**Use a disposable VM first.** The installer erases its entire target. Use a blank dedicated virtual disk. Secure Boot must be off. Physical NVIDIA display support and Windows coexistence still need a hardware trial. Preserve the existing operating systems and their EFI partitions. See [VM instructions](try.md) and [hardware limits](hardware.md).

## Changes in this build

- Search 87 Linux topics under **Documentation → Quick reference**. Filter by phrase, subject or command. The installed manual search stays independent. Try “timer”, “Cargo.lock”, “snapshot backup” or “hard link”.
- The assistant now checks whether a previous turn or manual passage fits the subject of a new educational question. Direct reference answers distinguish timers from services, lockfiles from manifests, and independent backups from local snapshots. Use the manual when a version matters.
- The installer explains that any error after confirmation may leave a partial installation. Its live welcome screen uses fixed error messages and keeps raw installer output private. Review the target before retrying.
- Raw training metadata can supply a base model without an explicit tuning declaration. The runtime reports an unknown origin in that case. Check the receipt separately.
- Open **Start Here.html** on the prepared PC. The [owner manual](manual/README.md) covers 20 chapters. The separate [quick reference](reference/README.md) provides the same catalog as the CLI. These pages work offline.

## Choose what to run

| Choice | Where to find it | What runs |
|---|---|---|
| Quick desktop | **Try Nautical.cmd** in the prepared Windows folder | Disposable Hyprland desktop with the Light pack available. Use F1 at sign-in to change session. |
| Fresh install | **Open Installer.cmd** in the prepared folder | Complete live desktop with a disposable empty disk. A reboot closes this preview. |
| Keep practice work | **Details/Workspace/Practice Nautical.cmd** | Creates an independent local copy on confirmation. Power it off from inside the guest. |
| Use the GPU | **Details/Workspace/GPU Console.cmd** | Isolated Linux chat session on the local NVIDIA card. Choose a tier, wait for the prompt and use `/quit` when done. |
| Bring a different host | A verified ISO and a blank test VM | [Create a test guest](try.md) and choose your own login. |

The four prepared launchers share one builder and allow one session at a time. Credentials for the disposable desktop remain local. Both temporary launchers discard changes. The GPU console sees its own isolated Linux environment. It has no access to the desktop guest's memory or Windows administration. Keep the builder and the signed folder private.

## Signed media

| Edition | Bytes | Offline choices |
|---|---:|---|
| Desktop | 5,547,960,320 | No model. Includes local administration and the assistant interface. |
| Complete | 26,585,925,632 | No model, Light or Full. Only the chosen profile is copied. |

Both images use the standard profile with 862 packages, including 12 Nautical packages. The installed database lists 8,338,007,806 bytes of package contents and no unresolved dependencies. Use a target of at least 35 GiB for No model and 80 GiB for a bundled model. Custom models can be registered later. The **desktop-core** and **no-assistant** source profiles are separate build options.

The builder supports profiles with no Rust compilation targets, keeps locally signed package caches separate, and checks the GPU runtime lock before reuse. A separate desktop-core build passed image verification at 4,413,693,952 bytes, with 762 installed packages and six Nautical components. It used a different development signer. The owner folder includes its profile and manifest as an example.

```text
f90db5e44b2273e285309d253e18f1eba11b002b0fa731051c2a4dcadd689ac4  nautical-0.1.0-desktop-x86_64.iso
09dbb6cd17ae67e73aaccb08bfae5132046ddbe392a76f2dbc45c9b5324a6bec  nautical-0.1.0-complete-x86_64.iso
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

- Both preview 12 ISOs passed the builder's signature, checksum, UEFI structure, package database, profile and selected-payload checks. The pinned runtime requirements match the staged environment.
- The preview 12 Desktop ISO declined to install with two occupied virtual disks. QEMU recorded no writes or discards on either one.
- A fresh preview 12 Complete install with Light on an empty 128 GiB virtual disk recorded 16,707,330,560 bytes written to that disk. A separate 96 GiB virtual disk recorded no writes or discards, kept its fingerprint and booted its synthetic EFI loader independently. The network stayed disconnected.
- After removing the install media the system reported a clean package database, no failed system units and only Light and its CPU companion in model storage. The prepared VM opened Hyprland, filtered the local reference, answered a timer question offline, switched theme and displayed floating chat. The Light CPU server passed all three GUI samples in 13.1 seconds and stopped on request.
- Local security diagnostics on a clean guest flagged an edited pacman configuration, journal directory metadata and a restricted sudo checksum. Investigate findings before acting. A standard user may lack read permission.
- On preview 12 both profiles passed the endpoint, chat and two structured decision samples in the prepared GPU console. These four samples took 17.3 seconds per profile after loading. Both sessions released the GPU. Five consecutive educational questions used local reference answers. These answers measure retrieval and routing, independently of the model weights.
- The GPU console keeps recent questions in memory. Use `/clear` to reset it. In the preview 12 writing test, Full incorrectly requested access for a project naming task and Light returned a response the assistant rejected. A short “Why keep Cargo.lock?” form also missed the offline answer. Use the Documentation filter to open a reference directly. See the [GPU guide](../qa/gpu-preview/README.md) for scope and shutdown.
- The source checks for preview 12 covered 43 installer cases with the matching Calamares source, 18 live desktop cases and 23 runtime checks. The assistant code passed 104 Arch tests and 45 offline CLI scenarios. The desktop interface passed 72 tests.
- Earlier signed previews exercised fresh No model, Full and encrypted installations, the two kernels, a snapshot rescue clone, project backup and restore, signed updates, manual lookup, custom model import and removal, and rootless Docker. These are development observations across builds.
- The synthetic EFI fixture contains a test loader. Passing its independent boot check cannot establish compatibility with a physical Windows installation, OEM firmware or BitLocker.
- Physical sleep and resume, multi-monitor behavior, VRR, microphone quality, GPU desktop acceleration, reliability on smaller VRAM cards and third-SSD installation require separate qualification. Audio recognition was exercised with synthetic speech.
- Image generation emitted optional firmware warnings for the aic94xx, bfa, qed, qla1280, qla2xxx, wd719x and xhci_pci_renesas drivers. Check hardware-specific needs before installation. A package documentation compression warning did not prevent the installed Host binary from matching its compiled artifact.
- This private preview has no redistribution clearance. Check dataset provenance, model terms, third-party notices, and source rights before considering distribution.

## Rebuild or change one part

Use [project settings](../config/project.toml), [build profiles](../config/profiles.toml), the [component catalog](../packaging/components.toml), [build instructions](build.md) and [model export guide](../training/EXPORT.md). Keep the original private model exports and receipts separate from the desktop images. Mirror state, upstream toolchains and local signing keys affect rebuilds. Matching a source revision alone does not guarantee byte-identical media.
