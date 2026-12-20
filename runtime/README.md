# Nautical model manager

`nautical-model` manages local language models for the Nautical desktop. Preview 17 includes llama.cpp and Vulkan support. It ships without LLM weights, a bundled vLLM environment, Docker or Podman. The installer records a suggestion. No inference service starts at login.

## Start with a catalog model

Run as your regular user in a systemd desktop session. `catalog` reads local metadata. Only `pull` needs an internet connection. Choose one profile and review its terms before downloading.

| Catalog ID | GGUF | Approximate download | Desktop VRAM target |
| --- | --- | --- | --- |
| `nautical-light-3b` | Qwen2.5 3B Q8_0 | 3.06 GiB | 8 GiB |
| `nautical-full-7b` | Qwen2.5 7B Q6_K | 5.82 GiB | 12 GiB |

The standard catalog identifies Light for research or evaluation. VRAM figures are planning targets. Other applications, the driver and the selected context affect actual use.

```sh
nautical-model catalog
nautical-model pull nautical-light-3b --set-default
nautical-model start custom --name nautical-light-3b --dry-run
nautical-model start custom --name nautical-light-3b
nautical-model status
```

Use the Full ID throughout to try Full. For CPU inference add `--cpu` to both start commands. A download registers a **custom** model and leaves it stopped. Wait for `state: running` and `health: ready` before running `nautical-model check --json` or opening chat. Stop inference with `nautical-model stop`. The files remain available for next time.

For an offline installation, use `nautical-model import /path/to/model.gguf --name workshop` followed by `nautical-model start custom --name workshop`. Choose an unused alias. Imports usually reference the original file. GGUF files in `/tmp` or `/var/tmp` are copied into managed storage because the user service has a private temporary directory.

## Storage and trusted sources

- The packaged catalog is `/usr/share/nautical/model-catalog.toml`. The optional `~/.config/nautical/model-catalog.toml` can override entries by ID. Check the selected source and revision before downloading.
- Managed downloads live in `~/.local/share/nautical/models/`. A partial download can use several GiB. Retry the same catalog pull to resume a pinned file. The manager checks the GGUF header and pinned SHA-256 before replacement. Aliases pointing to imported, unrelated or shared payloads are protected against replacement by a pull.
- `~/.config/nautical/model.toml` records preferences, aliases, source locations and available checksums. A digest computed at import identifies those bytes. Obtain models from trusted sources and independently check their provenance.
- The provider runs under `nautical-model.service` with offline and telemetry settings. The default loopback endpoint is `http://127.0.0.1:8787/v1/chat/completions` and its served alias is `nautical`. Managed llama-server uses a private per-user key and restricts browser origins. Nautical clients read the key locally.
- With the default 30-minute timeout, starting inference also starts a user timer. It checks activity about once a minute. An unavailable metrics response postpones unloading. Closing chat leaves the service running.

## Earlier installations and optional providers

The legacy `start light` and `start full` targets look for system files under `/var/lib/nautical/models/`. Each may have a Hugging Face directory named `light` or `full` and a sibling `light.gguf` or `full.gguf`. The controller can verify a directory manifest or GGUF checksum when present.

An independently installed vLLM runtime can serve compatible Hugging Face folders. The GPU provider uses NVIDIA CUDA. The CPU provider requires CPU-compatible weights. The vLLM planner can fall back to a paired GGUF when available. Catalog GGUF downloads use llama-server directly.

## Build and test

From this directory on Linux, run the tests in an isolated development session. Disable systemd control for the fixture run.

```sh
NAUTICAL_NO_SYSTEMD=1 cargo test --locked
cargo build --release --locked
```

See the [CLI reference](docs/CLI.md) for launch options, checks, configuration and exit codes. [Optional vLLM setup](docs/OFFLINE_ENV_SETUP.md) covers separately prepared environments. The Arch packaging recipe is in `packaging/PKGBUILD`. Service units, defaults and the catalog are staged from `overlay/`.
