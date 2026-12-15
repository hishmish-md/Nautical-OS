# Nautical OS Model Runtime Controller (`nautical-model`)

`nautical-model` is a lightweight standalone Rust binary and systemd user-service integration layer that manages local AI model payloads and OpenAI-compatible serving for **Nautical OS** (Arch Linux x86-64).

## Architecture

- **Loopback-Only Serving**: Always binds `127.0.0.1:8787` (never `0.0.0.0`).
- **OpenAI-Compatible Endpoint**: `http://127.0.0.1:8787/v1/chat/completions`
- **Served Model Alias**: Always `nautical`.
- **User-Level Systemd Units**: Managed via `systemctl --user` (`nautical-model.service` and `nautical-model-idle.timer`).
- **No-AI Mode First-Class**: Disabled by default. Systems with no model weights or stopped services operate cleanly with zero background AI processes.
- **Pluggable Providers**:
  - **Default GPU HF Provider (CUDA-only)**: `/opt/nautical/runtime/gpu/bin/vllm` (validated on RTX 5060 Ti 16GB with vLLM 0.35.0, `vllm-bnb-plugin==0.0.3`, `bitsandbytes==0.50.2`, `torch 2.14.0`). Supports native NVIDIA (`/dev/nvidia0`) and WSL2 NVIDIA (`/dev/dxg`); never loads AMD into CUDA. Supports `Qwen2.5-3B` NF4 (`light`) and finetuned `Qwen2.5-7B` NF4 or stock `Qwen2.5-7B` AWQ (`full`).
  - **Automatic GPU headroom**. Existing GPU usage counts toward an 8 GiB Light or 12 GiB Full desktop target. The default model caps are 4.25 GiB and 8 GiB respectively. The planner allows 256 MiB for transient allocations and reserves 1 GiB on the device. It considers a lower user limit and checks the budget again after a model switch. The defaults are one sequence and eager execution. When memory counters are unavailable or the resulting model budget falls below 3.75 GiB (Light) or 7 GiB (Full), automatic selection prefers a matching CPU GGUF if allowed. See the [launch options](docs/CLI.md) for overrides and measurement limits.
  - **CPU GGUF Provider**: `/usr/bin/llama-server` for optional sibling `light.gguf`, `full.gguf`, or imported `.gguf` payloads (preferred when no NVIDIA GPU is present).
  - **CPU HF Provider**: `/opt/nautical/runtime/cpu/bin/vllm` for CPU-compatible unquantized HF models.
- **Idle Unloading**: Optional automatic unload via `nautical-model-idle.timer` polling loopback `/metrics` (works with both vLLM and `llama-server`).

## Model Payload Layout

System-installed models live in `/var/lib/nautical/models/`:

```text
/var/lib/nautical/models/
├── light/            # HF weights (e.g. Qwen2.5-3B-Instruct) + optional SHA256SUMS
├── light.gguf        # Optional GGUF fallback for CPU llama-server (+ optional light.gguf.sha256)
├── full/             # HF weights (e.g. Qwen2.5-7B-Instruct bitsandbytes NF4) + optional SHA256SUMS
└── full.gguf         # Optional GGUF fallback for CPU llama-server (+ optional full.gguf.sha256)
```

User-imported models are registered by canonical path pointer (without duplicating multi-GB weights) in `~/.config/nautical/model.toml`.

## Security & Offline Guarantees

- **No `--trust-remote-code`**: Never passed to any provider. HF directories declaring `auto_map` in `config.json` or containing `.py` modules are rejected.
- **Safe Weight Formats Only**: Only `.safetensors` (for HF) and validated GGUF v2/v3 files are accepted; pickle-only `.bin`/`.pt` weights are rejected.
- **No Shell Execution**: All provider and `systemctl` invocations use direct `exec`/argv arrays without `sh -c`.
- **Strict Offline Environment**: Injects `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `HF_DATASETS_OFFLINE=1`, `HF_HUB_DISABLE_TELEMETRY=1`, `VLLM_DO_NOT_TRACK=1`, `VLLM_NO_USAGE_STATS=1`, `DO_NOT_TRACK=1`, `NO_PROXY=127.0.0.1,localhost`, and unsets `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`.
- **Checksums**: Verifies `SHA256SUMS` / `.gguf.sha256` manifests for system models and records/verifies SHA-256 digests on `import`.

## Repository Layout

- `Cargo.toml`, `Cargo.lock`, `src/`: Standalone Rust controller (`nautical-model`).
- `overlay/`: Files installed into the Arch Linux rootfs:
  - `overlay/usr/lib/systemd/user/nautical-model.service`
  - `overlay/usr/lib/systemd/user/nautical-model-idle.service`
  - `overlay/usr/lib/systemd/user/nautical-model-idle.timer`
  - `overlay/usr/lib/tmpfiles.d/nautical-model.conf`
  - `overlay/etc/nautical/model-defaults.toml`
  - `overlay/usr/lib/nautical/nautical-model-wait-ready`
  - `overlay/usr/share/man/man1/nautical-model.1`
- `packaging/PKGBUILD`: Arch Linux x86-64 package definition.
- `tests/`: Self-contained Rust test suite and fixtures.
- `docs/CLI.md`: Full CLI, configuration, and exit-code reference.
- `docs/OFFLINE_ENV_SETUP.md`: Reproducible commands to build isolated offline GPU/CPU vLLM environments and stage model weights.

## Quick Build & Test

```bash
cargo test --locked
cargo build --release --locked
```

## Quick Usage

Run these examples individually. After each start, check `nautical-model status` and allow the model to load. Wait for `health: ready` before testing chat. An early `offline` result can mean the server is still loading. See the [CLI guide](docs/CLI.md) for retry guidance.

```bash
nautical-model list
nautical-model status
nautical-model start light
nautical-model start light --cpu
nautical-model start full
nautical-model import /path/to/local-model --name my-model --set-default
nautical-model start custom
nautical-model status
nautical-model check --json
nautical-model stop
nautical-model forget my-model
```
