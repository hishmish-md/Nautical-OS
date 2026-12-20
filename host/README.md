# Nautical Host

Open **Nautical Host** from the application menu for a read-only overview of this computer. For a one-time terminal summary, run `nautical-host --text`. It works without a graphical session. No model is required.

The first check runs when the window opens. Select **Refresh**, press **F5** or press **Ctrl+R** for a new sample. Press **F1** for the offline handbook. The window follows the `active` setting in `$XDG_CONFIG_HOME/nautical/theme.toml`, with `~/.config` as the default. Supported themes are `light` and `twilight`.

## Reading the panels

- **Overview** reports aggregate processor use across a short sample, available memory, space available to regular users on the root filesystem and uptime. Disk usage excludes reserved blocks. The bars are a snapshot of conditions at refresh time.
- **Graphics** offers a one-time **Sample GPU memory** button to inspect NVIDIA GPU 0 VRAM total, used, free space and optional utilization. Nothing runs in the background and other tabs do not probe graphics hardware. On NVIDIA systems it compares current total usage against the 8,192 MiB Light and 12,288 MiB Full combined session targets separately from physical free space, tracks an in-memory idle baseline and keeps up to five recent manual samples. Adapters reporting a suspended or transitioning power state are skipped. Virtual machines and non-NVIDIA systems show compact guidance for CPU Light, CPU Full and No model.
- **Services** shows failed-unit totals separately for the system and your session. A fixed list of service and timer names carries details for hosting, network, development and recovery tasks. An active service can be disabled at startup. A dash means no direct startup setting was reported. Missing or inaccessible data stays distinct from zero.
- **Firewall managers** reports service activity and startup settings for nftables, UFW, firewalld and the iptables services when readable. This cannot establish the effective firewall policy. Host does not read firewall rules, inspect ports or send test traffic.
- **Containers** appears when the optional Docker client is executable at `/usr/bin/docker`. Refresh after installing or removing the client. Each accessible, active local Docker service offers a one-time **Read counts** button. Other scopes show their status. The counts include running, stopped, paused, restarting and removing containers. Health totals include only explicit verdicts from running containers. Leaving this panel or refreshing discards the counts. No container is started, stopped or changed.
- **Developer tools** reads `/usr/bin/nautical-workbench status --json`. It displays known tools, availability and recognized numeric versions. The check uses `/usr/bin` and excludes personal shell aliases, custom paths, raw version text and report details.
- **Recovery** displays Snapper and rsync availability, snapshot timers and the count of visible numbered directories directly inside `/.snapshots` on a Btrfs root. Only directory metadata is examined. More than 4,096 entries or an unreadable directory return an unavailable state. A visible snapshot or installed utility does not establish that an independent backup exists or can be restored.

The optional handbook, diagnostics and recovery buttons open their installed desktop launchers. Each opens a separate application. No backup, restore or diagnostic action is submitted by Host.

## Local data and permissions

No daemon, startup entry, background polling, network requests, authentication prompts or saved reports. Host reads aggregate counters from `/proc/stat`, `/proc/meminfo` and `/proc/uptime`, filesystem statistics, and fixed local systemd properties. It does not enumerate user processes, collect logs or expose command output. Collectors have bounded timeouts, a 384 KiB output limit per command, and a minimal environment. Unavailable dependencies produce a local explanation.

A container count requires a regular user, the Docker CLI, a running `docker.service` in the selected scope and existing permission on one of two owner-checked Unix sockets. The session endpoint is `/run/user/<uid>/docker.sock`. The system endpoint is `/run/docker.sock`. The CLI receives an explicit local endpoint and an empty configuration. Remote contexts, custom sockets and inherited Docker variables are ignored. Only state and health counters reach the interface. Normal refresh and `--text` never request a container list.

A graphics memory sample requires a regular user, a bound NVIDIA display adapter that is not suspended, `/dev/nvidiactl`, `/dev/nvidia0` and `/usr/bin/nvidia-smi`. Host invokes the fixed binary directly for GPU 0 numeric counters with a 3-second timeout, a 4 KiB output cap and a clean environment. No process lists, serial numbers, model prompts or logs are read or saved. Leaving the Graphics panel cancels any in-flight check. Normal refresh and `--text` never probe graphics hardware.

## Build and stage

Requires Rust 1.89 or later, Cargo, pkgconf, GNU Make, GTK 4.12 or later and Adwaita icons. Nautical uses Linux x86-64. With the locked Cargo dependencies cached, run these commands inside `host/`.

```sh
export CARGO_NET_OFFLINE=true
export CARGO_TARGET_DIR="$PWD/target"
make build test
make stage DESTDIR="$PWD/target/stage" PREFIX=/usr
"$CARGO_TARGET_DIR/release/nautical-host" --text
```

`make stage` uses an existing release binary without recompiling. The distribution builder can pass `BINARY=/absolute/path/to/nautical-host`. The stage contains the executable, one desktop entry, the scalable launcher icon and this guide.

Nautical packages this directory independently as `nautical-host`. For a standalone local Arch package, use `(cd packaging && makepkg)` from the checked-out `host/` directory. Run makepkg as a regular user from `packaging/` so its disposable build directories stay separate from the Rust source tree. Removing the package leaves the assistant, Workbench, Recovery, container engines and their data untouched.

## Source layout

- `src/commands.rs` pins local subprocess arguments, permissions, launchers and time limits.
- `src/graphics.rs` performs NVIDIA preflight checks, parses bounded GPU 0 counters and computes session target and baseline differences.
- `src/inventory.rs` defines known units and tools, filters reports and counts container states.
- `src/resources.rs` collects and validates kernel counters and filesystem metadata.
- `src/ui.rs` and `src/ui/` contain GTK navigation, views, the Graphics page and theme handling.
- `src/art.rs` and `src/host.css` contain the original lighthouse scene and visual styles.

`cargo test --locked --offline --release` uses fixture data. It does not need a display, a real Docker daemon or permissions to modify a host.
