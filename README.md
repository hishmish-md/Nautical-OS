<div align="center">

<img src="docs/images/echo/echo.svg" width="88" height="88" alt="Polaris Echo">

# Nautical

**An Arch Linux desktop built around Hyprland, with an optional local AI assistant.**

[Download Preview 17 · build 23](https://github.com/hishmish-md/Nautical/releases/tag/v0.1.0-preview.17.23) · [Installation](#installation) · [Screenshots](#screenshots) · [Handbook](handbook/overlay/usr/share/nautical/handbook/desktop.html) · [Build from source](docs/build.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/echo/twilight.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/echo/light.png">
  <img src="docs/images/echo/twilight.png" width="100%" alt="Nautical on Hyprland with the Polaris Echo star in Fastfetch">
</picture>

[Twilight](docs/images/echo/twilight.png) · [First Light](docs/images/echo/light.png) · <kbd>Super</kbd> + <kbd>T</kbd> to switch

</div>

## Desktop preview

The screenshots show **build 24** with the Polaris Echo logo. The [GitHub prerelease](docs/release-p17.md) is **build 23** and uses the previous artwork.

- **Desktop** — Tile windows in Hyprland, launch apps with <kbd>Super</kbd> + <kbd>Space</kbd> and capture a region with <kbd>Super</kbd> + <kbd>Shift</kbd> + <kbd>S</kbd>. Firefox and Waterfox are installed.
- **System tools** — Inspect failed services, storage and memory, search offline manuals or start a project from a template. These work without a model.
- **Local assistant** — Choose No model, Light 3B or Full 7B. The installer records your choice. You control downloads, model startup, memory and scheduled checks.
- **Recovery** — GRUB offers Linux, Linux LTS, a text console and Btrfs snapshot entries. [Read the recovery guide](installer/rescue/README.md) before you need it.

## Installation

> [!WARNING]
> **The Desktop installer erases the entire selected disk.** Use a dedicated drive or a disposable VM. Back up your files, disconnect unrelated drives where possible and verify the target by model, serial number and capacity. Snapshots cannot restore a wiped drive.

1. [Download and verify the image](docs/release-p17.md#download-and-verify). Match the signature and checksum to the exact build. Several builds share a filename.
2. Boot an x86-64 UEFI machine with Secure Boot off. For a [first run in a VM](docs/try.md#open-a-test-machine), allocate a fresh virtual disk of at least 35 GiB.
3. Open **Install Nautical**. Choose plain Btrfs or LUKS2 encryption, review the disk and complete the [offline installation](installer/README.md). Remove the installation media before booting the installed system.

> [!IMPORTANT]
> The NVIDIA video decoding defaults disable the Gecko media decoder sandbox. Review [how to keep decoder isolation enabled](docs/preview17.md#before-using-physical-hardware) before browsing.

## Screenshots

Captured in an offline UEFI VM running the build 24 desktop packages. Select any image to view it at full size.

| Sign in | Choose a model |
|:--:|:--:|
| ![Polaris Echo on the Hyprland login screen](docs/images/echo/login.png) | ![Welcome with Light, Full and no-model choices](docs/images/echo/welcome.png) |
| **Ask Nautical** | **Run a local check** |
| ![The assistant and its quick actions in Twilight](docs/images/echo/assistant.png) | ![Five system checks in First Light](docs/images/echo/diagnostics.png) |
| **Find an app** | **Browse with Waterfox** |
| ![The launcher showing Nautical tools](docs/images/echo/launcher.png) | ![Waterfox running on the First Light desktop](docs/images/echo/waterfox.png) |

Twilight wallpaper adapted from [ESA/Hubble image heic1215a](https://esahubble.org/images/heic1215a/) by NASA, ESA, Harald Ebeling (University of Hawaii at Manoa) & Jean-Paul Kneib (LAM) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). See [credits](CREDITS.md) for modifications.

## Release status

| Build | Evidence |
|---|---|
| [24 · Desktop candidate](https://github.com/hishmish-md/Nautical/tree/3a148f644b42c458408fe708da39e88c9748587a) | Signed ISO and SHA-256 verified. 181 automated tests passed. VM testing used the build 26 installer with the build 24 desktop packages. The owner reported a full pass on dedicated desktop hardware, including LTS and snapshot boots. |
| [23 · Downloadable prerelease](docs/release-p17.md) | Fresh offline UEFI VM installation passed. Includes Waterfox, Fastfetch and region capture. |
| [21 · Hardware baseline](docs/preview17-hardware.md) | Plain Btrfs installation tested on a Ryzen 5 9600X and RTX 5060 Ti with two displays. |

**Polaris 0.1.0 · Early Access.** Keep the tested media private until matching third-party source archives, distribution terms and notices are verified. The public-source candidate changes NVIDIA browser defaults and requires fresh image qualification. See the [build 24 test record](docs/polaris-qualification.md).

## Using Nautical

<details>
<summary><strong>Model choices and downloads</strong></summary>

The desktop includes development tools, offline English speech recognition and the assistant. The ISO contains no LLM weights. Install container tools separately if you need them.

| Local AI choice | First login |
|---|---|
| No model (default) | Use diagnostics, manuals and tools immediately. |
| Light 3B | Offers the Qwen2.5 Q8_0 GGUF download from Hugging Face (3.06 GiB). |
| Full 7B | Offers the Qwen2.5 Q6_K GGUF download from Hugging Face (5.82 GiB). |

The installer records your preference. You decide when to download and start a model. You can also [switch models or import your own GGUF](runtime/docs/CLI.md). Daily diagnostics are opt-in. Enabling the timer schedules background work and replaces the last saved report.

</details>

<details>
<summary><strong>First login and keyboard shortcuts</strong></summary>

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

</details>

<details>
<summary><strong>Offline commands and assistant examples</strong></summary>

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

</details>

## Development

[Build on Arch](docs/build.md) · [Project configuration](config/project.toml) · [Package catalog](packaging/components.toml) · [Report an issue](https://github.com/hishmish-md/Nautical/issues)

<details>
<summary><strong>Customize and test a build</strong></summary>

- For an existing matching installation, [prepare a small signed update image](tools/update-media/README.md) with only the Nautical packages.
- Rebuild the [owner manual](docs/manual/README.md) or [offline reference](docs/reference/README.md) from the tracked documentation.
- [Plan a build](tools/profiles/README.md) to compare package requests and optional components before changing the catalog.
- [Explore the package inventory](tools/inventory/README.md) generated from the target image. Browse installed versions, direct dependencies and license labels.
- [Export a portable handbook](handbook/portable/README.md) to read or print the installed guides on a different computer.
- [Draft a custom master prompt](tools/prompt/README.md) with a personality and user preferences. Configuration stays under your control.
- [Check for split overlap](training/audit/README.md), [compare evaluations](docs/results/README.md) and [plan new examples](training/review/README.md) without copying held-out prompts.
- On the project builder, [use a persistent practice desktop](qa/practice/README.md) or [run a GPU console](qa/gpu-preview/README.md). These optional launchers rely on the prepared WSL environment and are separate from installed Nautical.

</details>

<details>
<summary><strong>Source directory guide</strong></summary>

| Area | Start with |
|---|---|
| Distribution version, boot and inference defaults | [Project configuration](config/project.toml) |
| Installed modules, optional package groups and dependencies | [Profiles](config/profiles.toml) and [package catalog](packaging/components.toml) |
| Daily desktop, settings and keyboard controls | [Desktop](desktop/README.md) |
| Boot, installation and recovery | [Build](build/), [live session](live/), [installer](installer/), [recovery](recovery/) |
| Project templates, AUR review and local services | [Workbench](workbench/README.md) and [Host](host/README.md) |
| Models, permissions and memory | [Runtime](runtime/README.md), [assistant](assistant/README.md) and [interfaces](contracts/interfaces.md) |
| Offline documentation and evaluation | [Handbook](handbook/), [training](training/) and [VM checks](qa/) |

</details>

---

Nautical is independent of the Arch Linux project. Source management is private. This repository excludes disk images, private notes, credentials, raw training data, model weights and signing secrets. Review third-party licenses and data provenance before redistributing any build.
