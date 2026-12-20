# Nautical

An Arch-based desktop for daily work, software development and running local services. A white daytime theme and a darker nautical twilight theme carry through login, the desktop and the assistant. Use Hyprland on supported graphics or choose Openbox at login.

[Preview 17 qualification](docs/preview17.md) · [Preview 14 and results](docs/release.md) · [Install in a VM](docs/try.md) · [Build the images](docs/build.md) · [Installer](installer/README.md) · [Model management](runtime/docs/CLI.md) · [Recovery](installer/rescue/README.md)

![The Nautical welcome page on Hyprland in an installed UEFI guest](docs/images/welcome.png)

**Private development release · x86-64 UEFI.** Test in a disposable VM. The installer accepts unmounted internal disks, including ones with existing Windows, Linux or data partitions. **Erase disk destroys all partitions on the selected drive.** Verify the physical serial, PCI path and disk ID.

## Preview 17 Desktop

Install offline on a dedicated disk of at least 35 GiB. The standard image includes the live installer, signed repository, rescue console, development tools, offline speech recognition, searchable handbook and assistant. Container engines are optional user installs. The ISO includes no LLM weights.

| Local AI choice | First login |
|---|---|
| No model (default) | Use diagnostics, manuals and tools immediately. |
| Light 3B | Offers the Qwen2.5 Q8_0 GGUF download from Hugging Face (3.06 GiB). |
| Full 7B | Offers the Qwen2.5 Q6_K GGUF download from Hugging Face (5.82 GiB). |

The installer saves a preference. Downloading and starting the model each require a separate choice. You can switch later or import your own model. Earlier Complete media and bundled vLLM profiles are separate from this release.

Hyprland is selected at each login, including on virtual displays. Press **F1** to use Openbox for one session. **Super + C** requests a normal close so applications can offer to save your work. Daily diagnostics are opt-in. Enabling the timer schedules background work and replaces the last saved report. On VirtIO graphics VMs, lock the guest and use the host’s pause controls. Guest sleep can lose the display. The [offline desktop handbook](handbook/overlay/usr/share/nautical/handbook/desktop.html) covers USB storage and session settings.

| Start here | Keyboard shortcut in Hyprland |
|---|---|
| Application launcher | Super + Space |
| Terminal | Super + Enter |
| Full assistant or sidebar | Super + A or Super + S |
| Floating chat | Super + Shift + Space |
| Voice input (push-to-talk) | Super + Shift + A (global) · Ctrl + Alt + V (hold in chat) |
| Quick diagnostics | Super + Shift + D |
| Desktop settings | Super + comma |
| Toggle Light and Twilight | Super + T |
| Lock session | Super + L |
| Shortcut reference | Super + / |

| Local administration | Twilight |
|---|---|
| ![Host status and service overview](docs/images/host.png) | ![Floating chat on the Twilight desktop](docs/images/quick-chat.png) |

Screenshots show working development builds in QEMU. Open **Nautical Handbook** for instructions that stay available offline.

On the prepared Windows PC, open **Launch Nautical** beside the Release folder and choose **Start preview**. You can also run **Try Nautical.cmd** directly. Use **Start Here.html** for an offline tour or **Details/Owner manual.html** for 23 chapters on setup, model management, recovery and training. **Details/Quick reference.html** searches 87 Linux topics, and **Details/Desk card.pdf** fits the main shortcuts on one sheet. The [owner guide](docs/assistant-use.md) explains local checks and the exact actions that need a human decision.

## Start without inference

Try the [five assistant exercises](docs/assistant-examples.md). The first two work without a model. Each proposed change needs a separate review.

In **Documentation → Quick reference**, search “timer”, “hard link” or “Cargo.lock”. For details about a particular installed version, use the separate manual finder. The full window, sidebar and floating chat share a Rust backend.

```sh
nautical diagnose --quick
nautical diagnose --security
nautical guide pacman-files
nautical docs discover -- "copy files"
nautical memory map
nautical ask -- "How much RAM is available right now?"
nautical ask -- "Which package owns /usr/bin/pacman?"
nautical ask -- "Why did cups.service fail?"
nautical docs search --tool pacman -- integrity
nautical prompt init
nautical-host --text
nautical-workbench create --template rust ./tide
nautical-recovery status
```

The [Rust assistant](assistant/README.md) combines a model, local documentation, measured system state and optional memory. Both the CLI and [desktop](app/README.md) work without a running model. History, saved project knowledge, microphone use and scheduled diagnostics have separate controls. You can edit the master prompt. Permissions stay in the operation registry and policy. A model answer cannot authorize a package transaction or a service restart.

Use **Diagnostics → Local security** to check selected packages, the pacman database, local file permissions and firewall managers. A named service diagnosis summarizes recent journal categories locally. Look up a command in **Documentation** before acting on model advice. [AUR recipe review](workbench/docs/AUR_REVIEW_GUIDE.md) is opt-in and lets you compare later edits with a saved copy.

## Customize and evaluate locally

- For an existing matching installation, [prepare a small signed update image](tools/update-media/README.md) with only the Nautical packages.
- Rebuild the [owner manual](docs/manual/README.md) or [offline reference](docs/reference/README.md) from the tracked documentation.
- [Plan a build](tools/profiles/README.md) to compare package requests and optional components before changing the catalog.
- [Explore the package inventory](tools/inventory/README.md) generated from the target image. Browse installed versions, direct dependencies and license labels.
- [Export a portable handbook](handbook/portable/README.md) to read or print the installed guides on a different computer.
- [Draft a custom master prompt](tools/prompt/README.md) with a personality and user preferences. Configuration stays under your control.
- [Check for split overlap](training/audit/README.md), [compare evaluations](docs/results/README.md) and [plan new examples](training/review/README.md) without copying held-out prompts.
- On the project builder, [use a persistent practice desktop](qa/practice/README.md) or [run a GPU console](qa/gpu-preview/README.md). These optional launchers rely on the prepared WSL environment and are separate from installed Nautical.

## Change a component

| Area | Start with |
|---|---|
| Distribution version, boot and inference defaults | [Project configuration](config/project.toml) |
| Installed modules, optional package groups and dependencies | [Profiles](config/profiles.toml) and [package catalog](packaging/components.toml) |
| Daily desktop, settings and keyboard controls | [Desktop](desktop/README.md) |
| Boot, installation and recovery | [Build](build/), [live session](live/), [installer](installer/), [recovery](recovery/) |
| Project templates, AUR review and local services | [Workbench](workbench/README.md) and [Host](host/README.md) |
| Models, permissions and memory | [Runtime](runtime/README.md), [assistant](assistant/README.md) and [interfaces](contracts/interfaces.md) |
| Offline documentation and evaluation | [Handbook](handbook/), [training](training/) and [VM checks](qa/) |

Nautical is independent of the Arch Linux project. Source management is private. This repository excludes disk images, private notes, credentials, raw training data, model weights and signing secrets. Review third-party licenses and data provenance before redistributing any build.
