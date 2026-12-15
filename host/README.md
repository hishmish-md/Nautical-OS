# Nautical Host

Open **Nautical Host** from the application menu for a read-only overview of this computer. For a one-time terminal summary, run `nautical-host --text`. It works without a graphical session. No model is required.

The first check runs when the window opens. Select **Refresh**, press **F5** or press **Ctrl+R** for a new sample. Press **F1** for the offline handbook. The window follows the `active` setting in `$XDG_CONFIG_HOME/nautical/theme.toml`, with `~/.config` as the default. Supported themes are `light` and `twilight`.

## Reading the panels

- **Overview** reports aggregate processor use across a short sample, available memory, space available to regular users on the root filesystem and uptime. Disk usage excludes reserved blocks. The bars are a snapshot of conditions at refresh time.
- **Services** shows failed-unit totals separately for the system and your session. A fixed list of service and timer names carries details for hosting, network, development and recovery tasks. An active service can be disabled at startup. A dash means no direct startup setting was reported. Missing or inaccessible data stays distinct from zero.
- **Firewall managers** reports service activity and startup settings for nftables, UFW, firewalld and the iptables services when readable. This cannot establish the effective firewall policy. Host does not read firewall rules, inspect ports or send test traffic.
- **Containers** offers a one-time **Read counts** button for each accessible, active local Docker service. The counts include running, stopped, paused, restarting and removing containers. Health totals include only explicit verdicts from running containers. Leaving this panel or refreshing discards the counts. No container is started, stopped or changed.
- **Developer tools** reads `/usr/bin/nautical-workbench status --json`. It displays known tools, availability and recognized numeric versions. The check uses `/usr/bin` and excludes personal shell aliases, custom paths, raw version text and report details.
- **Recovery** displays Snapper and rsync availability, snapshot timers and the count of visible numbered directories directly inside `/.snapshots` on a Btrfs root. Only directory metadata is examined. More than 4,096 entries or an unreadable directory return an unavailable state. A visible snapshot or installed utility does not establish that an independent backup exists or can be restored.

The optional handbook, diagnostics and recovery buttons open their installed desktop launchers. Each opens a separate application. No backup, restore or diagnostic action is submitted by Host.

## Local data and permissions

No daemon, startup entry, background polling, network requests, authentication prompts or saved reports. Host reads aggregate counters from `/proc/stat`, `/proc/meminfo` and `/proc/uptime`, filesystem statistics, and fixed local systemd properties. It does not enumerate user processes, collect logs or expose command output. Collectors have bounded timeouts, a 384 KiB output limit per command, and a minimal environment. Unavailable dependencies produce a local explanation.

A container count requires a regular user, the Docker CLI, a running `docker.service` in the selected scope and existing permission on one of two owner-checked Unix sockets. The session endpoint is `/run/user/<uid>/docker.sock`. The system endpoint is `/run/docker.sock`. The CLI receives an explicit local endpoint and an empty configuration. Remote contexts, custom sockets and inherited Docker variables are ignored. Only state and health counters reach the interface. Normal refresh and `--text` never request a container list.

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
- `src/inventory.rs` defines known units and tools, filters reports and counts container states.
- `src/resources.rs` collects and validates kernel counters and filesystem metadata.
- `src/ui.rs` and `src/ui/` contain GTK navigation, views and theme handling.
- `src/art.rs` and `src/host.css` contain the original lighthouse scene and visual styles.

`cargo test --locked --offline --release` uses fixture data. It does not need a display, a real Docker daemon or permissions to modify a host.
