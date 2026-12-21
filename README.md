# <img src="art/nautical-icon.svg" width="40" height="40" alt=""> Nautical

An Arch-based Linux desktop with Hyprland, an offline installer and an optional local AI assistant. Check a failed service, look up an installed command or start a project without a network connection. Download a model when you want one.

> [!WARNING]
> **Installing alongside Windows on a single drive?** Use the separate [build 26 alongside installer](docs/dual-boot.md) only. The older Desktop download below can erase Windows. Build 26 passed [VM qualification](docs/qualification-windows-26.md). Physical Windows and BitLocker remain untested.

[Download Preview 17](https://github.com/hishmish-md/Nautical/releases/tag/v0.1.0-preview.17.23) · [Try in a VM](docs/try.md#verify-the-media) · [Screenshots](#screenshots) · [Build on Arch](docs/build.md) · [Recovery](installer/rescue/README.md)

![Nautical Welcome on the Deep Space desktop with Light, Full and no-model options](docs/images/preview17/welcome.png)

## Preview 17 Desktop · 0.1.0-23

This revision adds **Waterfox** alongside Firefox and **Super + Shift + S** for region capture. Drag to save a PNG and copy it to the clipboard. Escape cancels. Existing Preview 17 users can [add the shortcut without reinstalling](desktop/README.md#snip-a-region-in-hyprland).

Run `fastfetch` in a terminal to see the two-tone Nautical star in ASCII. [Existing accounts](docs/release-p17.md#existing-preview-17-installs) can preview the logo or install Waterfox separately.

Build 23 passed a fresh offline UEFI installation in a VM. See the [release notes and verification steps](docs/release-p17.md). The [physical hardware report](docs/preview17-hardware.md) covers build 21.

### Try the older dedicated-disk Desktop image

1. **Verify the media.** Follow the [part assembly and signature checks](docs/release-p17.md#download-and-verify) for the exact release. Multiple builds use the same ISO filename.
2. **Boot the live environment.** Use an x86-64 UEFI machine with Secure Boot off. Start with a disposable VM and a fresh virtual disk of at least 35 GiB. The live session offers a hardware check, a searchable handbook and a rescue console.
3. **Choose a dedicated disk.** The [offline installer](installer/README.md) supports Btrfs with optional LUKS2 encryption. The installed system includes Linux and Linux LTS, GRUB and Btrfs snapshots.

> [!WARNING]
> **Installation erases every partition on the selected disk.** The installer accepts drives that already contain Windows, Linux or personal files. Back up your data, disconnect unrelated drives and verify the target by serial number, PCI path and disk ID. Root snapshots cannot recover personal files or the EFI partition.

> [!IMPORTANT]
> On NVIDIA systems the default video decoding settings disable the Gecko media decoder sandbox. Review the [opt-out instructions](docs/preview17.md#before-using-physical-hardware) before browsing. Keeping the sandbox enabled can affect hardware decoding.

### Choose a local model

The desktop includes development tools, offline English speech recognition and the assistant. The ISO contains no LLM weights. Install container tools separately if you need them.

| Local AI choice | First login |
|---|---|
| No model (default) | Use diagnostics, manuals and tools immediately. |
| Light 3B | Offers the Qwen2.5 Q8_0 GGUF download from Hugging Face (3.06 GiB). |
| Full 7B | Offers the Qwen2.5 Q6_K GGUF download from Hugging Face (5.82 GiB). |

The installer records your preference. You decide when to download and start a model. You can also [switch models or import your own GGUF](runtime/docs/CLI.md). Daily diagnostics are opt-in. Enabling the timer schedules background work and replaces the last saved report.

## Screenshots

Captured in an offline UEFI virtual machine running Preview 17 Desktop `0.1.0-23`. Select an image for the full-size view.

| Nautical’s ASCII star in Fastfetch | Waterfox on the installed desktop |
|---|---|
| [![Two-tone ASCII navigation star and system info in Kitty](docs/images/preview17/fastfetch.png)](docs/images/preview17/fastfetch.png) | [![Waterfox welcome page on Hyprland](docs/images/preview17/browser.png)](docs/images/preview17/browser.png) |

| Check hardware in the live session | Choose a model during setup |
|---|---|
| [![Live welcome panel with system check and installer](docs/images/preview17/live.png)](docs/images/preview17/live.png) | [![Installer showing No model, Light and Full options](docs/images/preview17/installer.png)](docs/images/preview17/installer.png) |
| **Launch an app in Hyprland** | **Check disk space offline without a model** |
| [![Application launcher on the Deep Space desktop](docs/images/preview17/launcher.png)](docs/images/preview17/launcher.png) | [![Nautical reporting available space in /var in an offline session](docs/images/preview17/assistant.png)](docs/images/preview17/assistant.png) |

## First login

Hyprland is the default, including in VMs. Press **F1** at login to use Openbox for one session. Open the [offline handbook](handbook/overlay/usr/share/nautical/handbook/desktop.html) for USB storage, display and session settings. In a VirtIO graphics VM, lock the guest and pause it from the host. Guest sleep can leave the display blank.

| Start here | Keyboard shortcut in Hyprland |
|---|---|
| Application launcher | Super + Space |
| Terminal | Super + Enter |
| Close the active window | Super + C |
| Snip a region | Super + Shift + S or Print |
| Capture the full desktop or active window | Shift + Print or Super + Print |
| Full assistant or sidebar | Super + A or Super + S |
| Floating chat | Super + Shift + Space |
| Voice input (push-to-talk) | Super + Shift + A (global) · Ctrl + Alt + V (hold in chat) |
| Quick diagnostics | Super + Shift + D |
| Desktop settings | Super + comma |
| Toggle Light and Twilight | Super + T |
| Lock session | Super + L |
| Shortcut reference | Super + / |

## Start without inference

Start with the first two [assistant exercises](docs/assistant-examples.md) or run the examples below. The [owner guide](docs/assistant-use.md) explains which actions require approval.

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
