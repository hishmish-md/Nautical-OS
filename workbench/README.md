# Nautical Workbench (`nautical-workbench`)

Portable, zero-dependency Rust CLI for Nautical Arch Linux providing offline
environment checks, curated distro capability profiles, loopback-only starter
templates and opt-in AUR recipe review.

## Design Guarantees
- **Zero external crate dependencies**: builds and tests completely offline
  using only the Rust standard library (`cargo test --offline`).
- **No administrative or network actions by default**: `status`, `catalog`, and
  `create` never make network requests or require root.
- **No fake results**: `status` inspects real local binaries and read-only
  `systemd` units where available.
- **Loopback-only starter templates**: `rust`, `python`, `web`, `compose`, and
  `host-demo` bind to `127.0.0.1` by default, disable telemetry, and require no
  privileges. `host-demo` serves local content 100% offline with `start`/`status`/`test`/`stop`.
- **Opt-in user-session rootless Docker**: `docker status|preflight|start|stop|verify`
  manages only `systemctl --user start|stop docker.service` (disabled by default,
  user socket `/run/user/<uid>/docker.sock`, explicit `DOCKER_HOST`, fail-safe on
  custom unit overrides). Never touches the system daemon, `docker` group, config
  files, Docker contexts, or firewall.
- **AUR review** requires an ordinary user in a local terminal. Each opted-in
  request fetches one PKGBUILD from aur.archlinux.org over HTTPS. Workbench
  escapes terminal controls and never runs, builds or installs recipes.
- **No offensive tools**: the `audit` profile is strictly defensive.

## Commands
```sh
nautical-workbench help
nautical-workbench status [--json]
nautical-workbench catalog [--profile development|hosting|audit] [--json]
nautical-workbench create --template rust|python|web|compose|host-demo <new-directory>
nautical-workbench docker status [--json]
nautical-workbench docker preflight [--json]
nautical-workbench docker start [--json]
nautical-workbench docker stop [--json]
nautical-workbench docker verify [--json]
nautical-workbench aur status [--json]
nautical-workbench aur opt-in
nautical-workbench aur opt-out
nautical-workbench aur review [--opt-in] [--save] <pkg>
nautical-workbench aur diff [--opt-in] <pkg>
```

## Compare an AUR recipe

Run `nautical-workbench aur review --opt-in --save example` with the package
base name in place of `example`. Read the text, then type `SAVE example` to
keep a private, non-executable comparison copy. Press Enter to cancel.
Later, run `nautical-workbench aur diff --opt-in example`. A match covers only
the PKGBUILD text. Workbench never replaces an existing copy.

## Build, Test, and Install
```sh
# Offline test suite (works on Linux and Windows)
cargo test --offline

# Release build and DESTDIR install (Arch packaging / Linux)
make build
make DESTDIR=/path/to/pkgroot PREFIX=/usr install
```

## Documentation
- [Launcher Integration](docs/LAUNCHER_INTEGRATION.md)
- [AUR Review Guide](docs/AUR_REVIEW_GUIDE.md)
- [Hosting & Containers](docs/HOSTING_AND_CONTAINERS.md)
- Handbook man page: `man/nautical-workbench.1`
- Shell completions: `completions/` (bash, zsh, fish)
