# Nautical 0.1.0 · Private preview 10

Built 15 December 2026 for x86-64 UEFI. The [image source](https://github.com/hishmish-md/Nautical/tree/v0.1.0-preview.10) is commit `f2bd77bf1603e7ff382471b7f832c1493a9c3147`. The later companion pages, references and builder checks on the main branch can evolve independently of the two signed images.

**Use a disposable VM first.** The installer erases its entire target. Use a blank dedicated virtual disk. Secure Boot must be off. Physical NVIDIA display support and Windows coexistence still need a hardware trial. Preserve the existing operating systems and their EFI partitions. See [VM instructions](try.md) and [hardware limits](hardware.md).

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
| Desktop | 5,547,859,968 | No model. Includes local administration and the assistant interface. |
| Complete | 26,585,825,280 | No model, Light or Full. Only the chosen profile is copied. |

Both images use the standard profile with 862 packages, including 12 Nautical packages. Use a target of at least 35 GiB for No model and 80 GiB for a bundled model. Custom models can be registered later. The **desktop-core** and **no-assistant** source profiles are separate build options.

For smaller builds use [the corrected builder](https://github.com/hishmish-md/Nautical/tree/9c0325d98ad7ca2ddfa275d26e1f39edf0bd7c04) or later. This follow-up fixes empty compile lists and isolates the cache for locally signed target packages. It also checks the GPU runtime dependency lock. A separate desktop-core build passed image verification at 4,413,693,952 bytes, with 762 installed packages and six Nautical components. It used a different development signer. The owner folder includes its profile and manifest as an example.

```text
c26478c2462849bef02c45aac7d1da635d3394140430cedc5465ffc284fc5cd9  nautical-0.1.0-desktop-x86_64.iso
70e81b62cfc347e281efc6ac2c640c8c1ec6d7fc0e536274a33c54387eb68a67  nautical-0.1.0-complete-x86_64.iso
```

The local development signer has fingerprint `6B8C60CC7160056619ED750CE2E11BBAD7624097`. Validate it against a trusted record of the original build. Verify the media using a trusted checkout of [the verifier](../tools/verify_media.py). The prepared folder also carries [a signed inventory](../tools/owner/README.md) that deliberately excludes the local login file. Never publish the folder, training records or export pairs.

## Desktop and administration

The install includes Linux 7.3.8 and LTS 6.18.68, GRUB, Btrfs, Snapper, optional LUKS2, Hyprland 0.57.2 and the Openbox fallback. Both installed kernel trees include NVIDIA open modules. The live system uses a lightweight graphical session. The [desk card](desk-card.html) has the common shortcuts.

Use the **Nautical Handbook** for offline setup and recovery. **Nautical Host** reads service state, reports local container and development tools, and samples GPU memory on demand. The workbench provides project templates, backups and opt-in AUR recipe review. Docker and optional services require setup before use. Read the [assistant owner guide](assistant-use.md) for permissions, diagnostics and cancellation.

| Manual-backed answers | Reviewed projects |
|---|---|
| ![A shell pipeline explained from the offline quick reference](images/quick-reference.png) | ![Local overview of two saved project inventories](images/projects.png) |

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

- Both preview 10 ISOs passed the builder's signature, checksum, UEFI structure, package database, profile and selected-payload checks. The pinned runtime requirements match the staged environment.
- A fresh Complete install with Light reached Hyprland without network or installer media. Only Light and its CPU variant were installed. The second virtual disk recorded no writes or discards, kept the same fingerprint and booted independently. The installed pacman database passed. Light passed all three GUI compatibility samples over the CPU in 38.6 seconds.
- Local security diagnostics on a clean guest flagged an edited pacman configuration, journal directory metadata and a restricted sudo checksum. Investigate findings before acting. A standard user may lack read permission.
- Both profiles ran through the prepared GPU console. The four endpoint, chat and structured decision samples took 23.3 seconds for Light and 23.6 seconds for Full after loading. Both released the GPU on exit.
- The GPU console keeps recent questions in memory. Light carried context into an unrelated generated answer. The read-only check withheld one Full response to a request for project names. Use `/clear` when changing topics. The [GPU guide](../qa/gpu-preview/README.md) covers scope and shutdown.
- Earlier signed previews exercised fresh No model, Full and encrypted installations, the two kernels, a snapshot rescue clone, project backup and restore, signed updates, manual lookup, custom model import and removal, and rootless Docker. These are development observations across builds.
- The synthetic EFI fixture contains a test loader. Passing its independent boot check cannot establish compatibility with a physical Windows installation, OEM firmware or BitLocker.
- Physical sleep and resume, multi-monitor behavior, VRR, microphone quality, GPU desktop acceleration, reliability on smaller VRAM cards and third-SSD installation require separate qualification. Audio recognition was exercised with synthetic speech.
- Image generation emitted optional firmware warnings for some controllers. Check hardware-specific needs before installation. A package documentation compression warning did not prevent the installed Host binary from matching its compiled artifact.
- This private preview has no redistribution clearance. Check dataset provenance, model terms, third-party notices, and source rights before considering distribution.

## Rebuild or change one part

Use [project settings](../config/project.toml), [build profiles](../config/profiles.toml), the [component catalog](../packaging/components.toml), [build instructions](build.md) and [model export guide](../training/EXPORT.md). Keep the original private model exports and receipts separate from the desktop images. Mirror state, upstream toolchains and local signing keys affect rebuilds. Matching a source revision alone does not guarantee byte-identical media.
