# `nautical-model` CLI Reference

All commands produce deterministic plain-text output suitable for both interactive terminals and scripts.

## Commands

### `nautical-model list`

Lists built-in model profiles (`light`, `full`), imported custom models, and detected runtime providers (`vllm-gpu`, `vllm-cpu`, `llama-server`, GPU device presence, and `no-ai` support).

### `nautical-model status`

Displays current serving state (`running`, `starting`, `stopped (no-ai)`, `failed`), active mode, provider, loopback endpoint (`http://127.0.0.1:8787/v1/chat/completions`), served model alias (`nautical`), `/health` probe result, systemd user unit state, idle unload timer setting, and effective resource budgets.

### `nautical-model start <light|full|custom> [OPTIONS]`

Validates the target payload, verifies checksums, selects a compatible provider, persists state, and starts (or cleanly switches) `nautical-model.service`.

The provider can still be loading when this command returns. Run `nautical-model status` and wait for `health: ready` before checking compatibility. During loading, `state: starting` can appear with `health: unreachable` or `health: unhealthy (http 503)`. If the service reports `state: failed`, inspect its diagnostic before trying again.

Options:
- `--cpu`: Force CPU-only serving (`llama-server` for GGUF or `vllm-cpu` for CPU-compatible HF).
- `--provider <auto|vllm-gpu|vllm-cpu|llama-server>`: Explicitly request a provider.
- `--name <alias>`: Select a named imported custom model when starting `custom` (also accepted as `start custom <alias>` or `start custom:<alias>`).
- `--context <tokens>`: Override max context length (`256..=131072`, automatically clamped to the model's `max_position_embeddings`).
- `--gpu-memory <ratio>`: Override GPU VRAM utilization (`0.10..=0.98`).
- `--threads <count>`: Override CPU thread count (`1..=256`).
- `--no-verify`: Skip checksum verification for this launch.
- `--dry-run`: Validate everything and print the exact launch command and offline environment variables without starting the service.

Automatic NVIDIA selection counts existing GPU use toward an 8 GiB Light or 12 GiB Full session target. The planner subtracts another 256 MiB for transient allocations, keeps 1 GiB free on the physical device and caps the model allocation at 4.25 GiB or 8 GiB respectively. It also honors a lower configured fraction. Explicit `--gpu-memory` overrides the profile target. Model estimates cannot constrain other programs or guarantee a peak.

When the device counters are unavailable or the budget falls below 3.75 GiB for Light or 7 GiB for Full, automatic selection prefers the matching GGUF if available and enabled. It checks again when the service launches, after the previous model exits. Use `nautical-model status` to see the running provider.

Examples:
```bash
nautical-model start light
nautical-model start light --cpu
nautical-model start full --gpu-memory 0.80 --context 8192
nautical-model start custom my-model --cpu
nautical-model start light --cpu --dry-run
```

### `nautical-model stop`

Reliably stops `nautical-model-idle.timer` and `nautical-model.service`, waits until the systemd unit is inactive and loopback port `8787` is closed, and transitions the system into **No-AI** mode. Idempotent if already stopped.

### `nautical-model import <PATH> [OPTIONS]`

Validates a local HuggingFace model folder (containing `config.json`, tokenizer, and `.safetensors` weights) or a `.gguf` file (or folder containing a single `.gguf` file), computes SHA-256 checksums, and registers the canonical path in `~/.config/nautical/model.toml` without copying weights.

Options:
- `--name <alias>`: Custom identifier (alphanumeric, `-`, `_`, `.`; cannot be `light`, `full`, `custom`, or `none`).
- `--set-default`: Make this model the default for `nautical-model start custom`.
- `--no-checksum`: Skip SHA-256 computation on import.

### `nautical-model forget <alias>`

Removes a user-imported custom model alias from `~/.config/nautical/model.toml` atomically.
- Never unlinks, moves, or edits model files or their source directory on disk.
- Rejects system profiles (`light`, `full`, `custom`, `none`) and unregistered aliases.
- Rejects forgetting a currently running alias with an actionable `nautical-model stop` instruction.
- Clears `active_custom` if the forgotten alias was the default custom model (preventing stale defaults) while leaving all other imported entries untouched.

### `nautical-model check [--json]`

Runs a strictly bounded, read-only set of synthetic onboarding checks against an **already running** loopback OpenAI-compatible server on `127.0.0.1:<port>` serving the `nautical` alias (works even when no `RuntimeState` is active, supporting plug-in third-party local servers).
- Never starts or stops services, never executes tools, never writes config/state, never sends credentials or system details, never uses proxy env vars, and never follows HTTP redirects.
- The model list has a 5-second deadline. Other requests have 45 seconds each, with a 105-second overall limit and a 256 KiB response cap.
- The four synthetic checks run in order.
  1. `endpoint_ready` requires `GET /v1/models` to advertise alias `nautical`. If the first inference is unavailable, the endpoint remains unready.
  2. `chat_basic`: short explicit plain-text chat probe (`READY`).
  3. `decision_package_query`: Nautical JSON decision selecting `packages.query` for `curl` with exact schema and allowed arguments.
  4. `decision_missing_details`: Nautical JSON decision requiring `clarify` or `decline` (with `operation: null` and empty `arguments`) when the service name is omitted.
- With `--json`, emits a fixed bounded JSON object (`schema: 1`, `ready`, `chat`, `structured`, `tools`, `elapsed_ms`, `recommendation`, `results`) without echoing arbitrary model text, prompts, or paths.
- `recommendation` is one of `offline`, `incompatible`, `chat_only` (suggesting Nautical's `chat_only` preference), or `candidate` (meaning only that the quick synthetic sample checks passed, not a full benchmark or safety guarantee).

**When to retry.** A connection failure, timeout or HTTP 503 while listing models or sending the first chat probe returns `offline` with `ready: false` and one failed `endpoint_ready` result. The server may be stopped, busy or loading. Check `nautical-model status` and run the check again once the server is ready and idle. The check never retries automatically.

A wrong alias or malformed model list still returns `incompatible`. A completed check exits successfully even when the recommendation reports a problem. Use the JSON fields to interpret the result.

### `nautical-model config [show | set <key> <value> | reset]`

Views or modifies per-user preferences in `~/.config/nautical/model.toml`.

Supported keys:
- `gpu_memory_utilization` (`0.10..=0.98`, default `0.85`)
- `context_length` (`256..=131072`, default `4096`)
- `cpu_threads` (`1..=256` or `auto`, default `auto`)
- `cpu_kv_cache_space_gib` (`1..=128`, default `4`)
- `max_num_seqs_gpu` (`1..=256`, default `1`)
- `max_num_seqs_cpu` (`1..=64`, default `1`) controls concurrent CPU requests. GGUF sessions share the configured context pool and turn off the extra RAM prompt cache and slot inspection endpoint. An active request still needs its working memory. Stop a model to release its process.
- `idle_unload_minutes` (`0..=1440`, default `30`; `0` disables idle unloading)
- `verify_checksums` (`true`/`false`, default `true`)
- `allow_gguf_fallback` (`true`/`false`, default `true`)
- `prefer_provider` (`auto`, `vllm-gpu`, `vllm-cpu`, `llama-server`, default `auto`)

### Internal Systemd Entrypoints

- `nautical-model serve`: Executed by `nautical-model.service`. Re-validates the configured target, enforces offline environment variables, and `exec`s the selected provider directly so systemd manages the process cgroup cleanly.
- `nautical-model idle-check`: Executed every minute by `nautical-model-idle.timer`. Polls loopback `127.0.0.1:8787/metrics` for in-flight requests and completed token/request counters, and stops the model cleanly when idle time reaches `idle_unload_minutes`.

## Environment Overrides (Testing & Integration)

| Variable | Default | Purpose |
| --- | --- | --- |
| `NAUTICAL_MODEL_DIR` | `/var/lib/nautical/models` | Override built-in model directory |
| `NAUTICAL_GPU_VLLM_BIN` | `/opt/nautical/runtime/gpu/bin/vllm` | Override GPU vLLM executable path |
| `NAUTICAL_CPU_VLLM_BIN` | `/opt/nautical/runtime/cpu/bin/vllm` | Override CPU vLLM executable path |
| `NAUTICAL_LLAMA_SERVER_BIN` | `/usr/bin/llama-server` | Override `llama-server` executable path |
| `NAUTICAL_SYSTEM_CONFIG` | `/etc/nautical/model-defaults.toml` | Override system defaults TOML |
| `NAUTICAL_CONFIG_PATH` | `$XDG_CONFIG_HOME/nautical/model.toml` | Override user config path |
| `NAUTICAL_STATE_PATH` | `$XDG_RUNTIME_DIR/nautical/model-state.toml` | Override runtime state path |
| `NAUTICAL_PORT` | `8787` | Override loopback port |
| `NAUTICAL_ASSUME_GPU` | *(auto-detect)* | Force NVIDIA GPU detection (`0`/`1`) in tests |
| `NAUTICAL_NVIDIA_MEMORY_MIB` | *(queried via `nvidia-smi`)* | Override `total,free` MiB CSV in tests |
| `NAUTICAL_NO_SYSTEMD` | *(unset)* | Disable `systemctl --user` probing (`1`) |

## Exit Codes

| Code | Meaning |
| --- | --- |
| `0` | Success |
| `2` | Invalid CLI arguments |
| `3` | Requested model or target not found |
| `4` | Path or model payload validation failed |
| `5` | Security policy violation (`auto_map`, `.py` files, pickle weights, path traversal) |
| `6` | Checksum verification failed |
| `7` | Provider or hardware capability unsupported |
| `8` | Configuration error |
| `9` | Systemd or serving lifecycle error |
| `10` | I/O error |
