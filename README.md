# Nautical

An independently built Arch-based workstation with a Hyprland desktop and an optional local administrator. Nautical twilight guides the light and dusk themes. The desktop and system diagnostics work independently of model installation.

**Development build.** Use a disposable UEFI virtual machine until the release report explicitly qualifies a layout. Never point an experimental installer at a disk containing the only copy of your data.

## Components

| Directory | Responsibility |
|---|---|
| build, packaging | Arch build, local packages, signed manifests and offline media |
| installer | Graphical installation and target setup |
| desktop | Hyprland session, Waybar and themes |
| assistant | CLI, local observations, retrieval, memory and operation policy |
| app | Desktop UI and voice |
| runtime | Model discovery and local serving |
| qa | Virtual machine and contract checks |

Weights, credentials, generated disk images, private notes and local histories stay outside source control. Nautical is independent of the Arch Linux project.
