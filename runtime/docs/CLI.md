# Nautical model manager CLI

Run `nautical-model` as the logged-in desktop user. Preview 17 starts without a language model. Downloading or importing registers a model. Starting it is a separate action. Output is plain text by default. Both `catalog` and `check` accept `--json` after the command.

## Get a model

### `nautical-model catalog [--json]`

Read the local catalog without making a network request. The standard entries pin a Hugging Face revision and SHA-256 for each GGUF. The user catalog can override a system entry by ID. Check the selected repo and revision before downloading.

The JSON fields `installed` and `installed_alias` indicate an existing registered file with a matching recorded digest, or a matching source and revision for unpinned entries. This lookup skips rehashing. An unrelated file with the same alias does not qualify. `can_update` indicates that this alias passed the destination checks for this catalog source. A protected local import can have `installed` true and `can_update` false. Select its existing alias to launch it. Use `list` to see the actual registered paths.

### `nautical-model pull ID [OPTIONS]`

Choose one model. These examples use Light. For Full, substitute `nautical-full-7b` throughout.

```sh
nautical-model catalog --json
nautical-model pull nautical-light-3b --set-default
nautical-model list
nautical-model start custom --name nautical-light-3b --dry-run
nautical-model start custom --name nautical-light-3b
nautical-model status
```

The controller uses curl over HTTPS to download into `~/.local/share/nautical/models/`. Allow room for the complete new file alongside any previous copy. Light is about 3.06 GiB and Full about 5.82 GiB. Review model terms before use.

| Option | Behavior |
| --- | --- |
| `--name ALIAS` | Choose a local name. The default is the catalog ID or the file stem for a direct repository pull. |
| `--set-default` | Select the alias for `start custom`. The first registered model also becomes the default if none exists. |
| `--repo OWNER/REPO` | Use this in place of a catalog ID to request a specific Hugging Face repository. |
| `--file PATH.gguf` | Select a relative repository path. A direct pull without this flag queries repository metadata and needs one unambiguous GGUF. |
| `--revision REV` | Select a branch, tag or commit. Direct pulls default to `main`. A pinned ID requires its catalog revision and file. |
| `--token-stdin` | Read an optional access token through standard input. The controller also accepts `HF_TOKEN`. Keep credentials out of shell history and command arguments. |
| `--no-checksum` | Skip recording an unpinned digest. Pinned downloads still require a matching checksum, including direct pulls of the exact catalog repository, file and revision. |

For a trusted third-party repository, replace the placeholders and use a fresh alias.

```sh
nautical-model pull --repo OWNER/REPO --file FILE.gguf --revision REV --name workshop
```

A pull checks the alias and destination before the weight transfer and again before publishing. It protects imported registrations, unrelated repositories or files, shared targets and unregistered files already at the destination. To update a renamed catalog download, use `pull ID --name EXISTING_ALIAS`. On a conflict, use an unused alias. An update from the same repo and file can replace the old revision. Choose a new alias to keep both.

### Cancel and retry

Cancel the desktop download or interrupt a terminal pull with Ctrl+C. An interrupted transfer can leave `ALIAS.gguf.part`. Retry the same pull and alias. Pinned downloads ask the server to resume. A complete partial with the expected digest can still finish after a refused range. If the server rejects a partial range, the controller can retry once from the beginning. Unpinned transfers start fresh.

Only one weight transfer at a time can hold the download lock. Before replacing the final file, Nautical checks the GGUF header and any required digest. A bad header or checksum discards the partial. Check `list` after interruption because cancellation can arrive after the file was registered.

### `nautical-model import PATH [OPTIONS]`

Import a local GGUF v2/v3 file, a directory with a single GGUF, or an eligible Hugging Face directory. Use `--name ALIAS`, `--set-default` or `--no-checksum` as needed. Choose a fresh alias because importing can reassign an existing name. Use 1–64 ASCII letters, digits, dots, underscores or dashes. A leading dot is invalid. For desktop compatibility, begin with a letter, digit or underscore. The names `light`, `full`, `custom` and `none` are reserved.

```sh
nautical-model import /path/to/local.gguf --name workshop
nautical-model start custom --name workshop --cpu --dry-run
```

The normal import registers the canonical path and a digest. Keep the file in place. The user service isolates temporary directories with `PrivateTmp=yes`. A GGUF under `/tmp` or `/var/tmp` is copied into managed storage without replacing an existing file. Move a Hugging Face directory out of temporary storage before importing it. Keep the managed directory outside those temporary trees.

Hugging Face folders need a compatible vLLM installation, `config.json`, tokenizer data and safetensors weights. The controller rejects `auto_map`, top-level Python modules and pickle-only weights. A sidecar is an origin hint. A locally computed checksum can detect changes since import. Neither check establishes who produced the model.

## Run and stop inference

### `nautical-model list` and `nautical-model status`

`list` shows system profiles, custom aliases, file paths, saved sources and provider availability. `status` shows the requested target, active provider, service and timer state, health, resource settings and recent idle estimates. Review these details before sharing output.

### `nautical-model start TARGET [OPTIONS]`

Use `custom --name ALIAS` for downloaded and imported models. The forms `custom ALIAS` and `custom:ALIAS` also work. Bare `custom` uses the default alias. Earlier system installations may have `light` and `full` targets in `/var/lib/nautical/models/`.

| Option | Behavior |
| --- | --- |
| `--dry-run` | Inspect the selected payload, provider, launch arguments and applicable checksums. Print the plan without starting a service or creating an API key. |
| `--cpu` | Request CPU inference. GGUF uses zero GPU layers. A GPU-only Hugging Face model needs a compatible alternative. |
| `--provider NAME` | Choose `auto`, `llama-server`, `vllm-gpu` or `vllm-cpu`. |
| `--context N` | Set 256–131072 tokens, capped by a known model maximum when available. |
| `--gpu-memory RATIO` | Override the vLLM GPU fraction with 0.10–0.98. GGUF offload uses `llama_gpu_layers`. |
| `--threads N` | Set 1–256 CPU threads. |
| `--no-verify` | Skip launch checksum verification for this start. |

A dry run cannot establish whether the server will load or answer. The real start can interrupt an existing model. The service reevaluates available hardware after it stops the previous process. An unchanged GGUF and digest or manifest can reuse cached verification. Review the printed checksum result, especially when no manifest was available.

Wait for `state: running` and `health: ready` before testing. An unreachable endpoint or HTTP 503 during startup can mean the model is loading. On failure, inspect `journalctl --user -u nautical-model.service -n 50` locally.

With the GGUF provider, auto mode requests GPU layers when a compatible backend and device are detected. Choose `--cpu` to avoid offload. For legacy paired vLLM profiles, the automatic planner counts existing GPU use toward an 8 GiB Light or 12 GiB Full desktop target. It allows 256 MiB for transient use, reserves 1 GiB on the device and caps model budgets at 4.25 GiB or 8 GiB. Low or unavailable NVIDIA memory readings can select a paired CPU GGUF if enabled. These estimates cannot guarantee a peak.

### `nautical-model stop`

Stops the managed timer and server, then checks for the service to stop and the port to close. This keeps registrations and model files. A separate provider listening on the same port can prevent a clean stop check.

### `nautical-model forget ALIAS` and `nautical-model remove ALIAS [--delete-file]`

Stop the active alias first. Both commands unregister the alias and clear its default selection if applicable. Only `remove --delete-file` requests file deletion. It can unlink a managed GGUF and its metadata, including a local file imported from inside managed storage. External paths and files still shared by another alias are kept. Check `files_untouched` or `deleted_file` in the result.

## Test a running model

`nautical-model check --json` requires an already running server on the configured numeric loopback port. It checks the `nautical` alias through `/v1/models` and sends three fixed chat prompts. It looks for a basic answer, a structured package query and clarification or refusal when a service name is missing. It executes no requested operations and sends no user chat or machine inventory.

The checks use a five-second model-list deadline, 45 seconds per inference, 105 seconds overall and a 256 KiB response cap. A completed check can exit successfully with a negative recommendation. Inspect `ready`, `chat`, `structured`, `tools` and `recommendation`.

| Recommendation | Next step |
| --- | --- |
| `offline` | Check service state and retry after loading finishes. |
| `incompatible` | Check the endpoint, authentication, alias and response format. |
| `chat_only` | Use a plain text model with Chat only enabled. |
| `candidate` | The small sample passed. Continue reviewing advice and approvals. |

### Loopback privacy

The managed server listens on `127.0.0.1:8787` by default. Managed llama-server restricts browser origins and uses the per-user key in `~/.local/state/nautical/model-api-key`. Keep this file private with mode 0600. The manager supplies this key when available during local probes, including `check`. Use a trusted server on the configured port. The local model probes bypass proxies and do not follow redirects.

## Configuration and idle unloading

`nautical-model config show` reads the effective preferences. Use `config set KEY VALUE` to save a change or `config reset` to restore defaults. Per-user settings and registrations live in `~/.config/nautical/model.toml`.

| Key | Range or choices | Default |
| --- | --- | --- |
| `gpu_memory_utilization` | 0.10–0.98 | 0.85 |
| `context_length` | 256–131072 | 4096 |
| `cpu_threads` | 1–256 or `auto` | `auto` |
| `llama_gpu_layers` | 0–999 or `auto` | `auto` |
| `cpu_kv_cache_space_gib` | 1–128 | 4 |
| `max_num_seqs_gpu` | 1–256 | 1 |
| `max_num_seqs_cpu` | 1–64, also controls GGUF slots | 1 |
| `idle_unload_minutes` | 0–1440 | 30 |
| `verify_checksums` | `true` or `false` | `true` |
| `allow_gguf_fallback` | `true` or `false` | `true` |
| `prefer_provider` | `auto`, `llama-server`, `vllm-gpu`, `vllm-cpu` | `auto` |

`nautical-model.service` runs `serve` under the desktop user. A managed start with a positive timeout starts `nautical-model-idle.timer`. About once per minute it runs `idle-check` against local `/metrics`. In-flight requests, counter changes and a nonzero first sample refresh the idle baseline. An unused model keeps its original start time. Unavailable metrics, a cut-off HTTP body or an unrecognized response pause eviction for that check. Actual unloading depends on the next successful timer check.

Run `nautical-model config set idle_unload_minutes 0` to disable unloading. Restore `30` before the next managed start to resume automatic checks. The diagnostic schedule is separate. No model or diagnostic timer needs to be enabled manually to serve chat.

## Environment Overrides (Testing & Integration)

| Variable | Default | Purpose |
| --- | --- | --- |
| `NAUTICAL_USER_MODEL_DIR` | `$XDG_DATA_HOME/nautical/models` | Managed GGUF directory |
| `NAUTICAL_CATALOG_PATH` | `/usr/share/nautical/model-catalog.toml` | System catalog |
| `NAUTICAL_USER_CATALOG_PATH` | `$XDG_CONFIG_HOME/nautical/model-catalog.toml` | Personal catalog |
| `NAUTICAL_CURL_BIN` | `/usr/bin/curl` | HTTPS transfer helper |
| `NAUTICAL_API_KEY_PATH` | `$XDG_STATE_HOME/nautical/model-api-key` | Private managed key path |
| `NAUTICAL_LLAMA_GPU` | *(auto-detect)* | Override GPU backend detection in tests |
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
| `9` | Systemd, serving or transfer error |
| `10` | I/O error |
