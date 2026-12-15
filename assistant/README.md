# Nautical Assistant

`nautical` is the Rust command-line program used by the desktop assistant. You can check system health, query installed packages, search manuals and edit local notes without a model. Inference uses the machine's OpenAI-compatible endpoint. The default is `http://127.0.0.1:8787/v1` with the alias `nautical`.

## Try it

```sh
nautical status
nautical diagnose --quick
nautical ask -- "How much RAM is available right now?"
nautical inspect storage.usage '{"mount_id":"root"}'
nautical docs search --tool pacman -- integrity
nautical chat --project workshop
```

Short requests for current RAM, swap, CPU usage, GPU readings or free space can return measured values directly. Longer investigations can use the model. When both are available, measured values appear first and generated commentary has its own heading. A missing model produces an offline response with available evidence. The assistant never downloads weights or silently falls back to a remote service.

## Four sources of information

| Source | How it works |
| --- | --- |
| Model | A local model selects a decision using a small set of relevant operations. Change the endpoint or model alias without recompiling. |
| Documentation | SQLite FTS5 searches local manuals, package documentation, explicit imports and individually requested official downloads. |
| Current observations | Typed adapters collect bounded Linux evidence. Most use system files or known binaries with fixed arguments, a clean environment and a timeout. |
| Memory | The current project, user-confirmed global notes and explicitly captured machine inventory are kept in private per-user SQLite storage. Session history is separate. |

Use `nautical operations` to see the active schemas and permissions. The 19 operation names correspond to the Nautical training interface. The harness checks the decision, scope, argument names, types, sizes, allowed targets and operation budget. Unknown operations, duplicate calls and improvised shell commands are rejected. A plain response cannot grant permission.

### Configure the assistant

```sh
nautical prompt init
nautical prompt path
nautical prompt show
```

`prompt init` creates only missing files under `~/.config/nautical/assistant/`. Put the assistant's name, writing preferences and workflow guidance in `master.md`. Choose or customize `personalities/professional.md`, `conversational.md`, `educational.md`, `concise.md` or `custom.md`. The first 1,100 characters of the full master prompt and 320 of the personality are included. Keep the most important instructions near the beginning.

The [preference template](packaging/preferences.toml) contains all supported options. Set `chat_only = true` to use a plain conversational model. Chat-only mode permits plain answers and optional context, with no model-selected operations. Set `memory = false` or `retrieval = false` to omit that source. `max_tools` ranges from 1 to 8. `timeout_seconds` applies to one inference call. `NAUTICAL_ENDPOINT` and `NAUTICAL_MODEL` override the corresponding user preferences. Only loopback HTTP is accepted, including numeric IPv6 loopback. Automatic redirects and proxy routing are disabled.

The caller controls local model routing. Use a trusted model server. A separate server may implement its own logging or forwarding. The CLI does not configure those policies.

### What a model answer can establish

Question answering and diagnostic explanations are read-only. A model answer cannot confirm that a change happened. The independent English-language output check withholds unsupported execution or consent claims and presents any available typed readings. In JSON, `data.withheld` identifies a rejected claim. This check can miss unusual wording and can reject an innocent historical description. It does not give a model permission to act, even when a sentence passes.

Journal requests through the assistant end with a local summary. The engine counts matching error categories and stops before sending journal text to another inference call. A phrase such as “no space left on device” is evidence of a recorded message. It cannot establish the cause or prove a repair. For a manual review of the bounded, redacted text, use `nautical inspect logs.read_filtered '{"unit":"example.service","lines":5}'` with the intended unit.

## Diagnose on demand

```sh
nautical diagnose --quick
nautical diagnose --full
nautical diagnose --gpu
nautical diagnose --storage
nautical diagnose --docker
nautical diagnose --desktop
nautical diagnose --boot
nautical diagnose --quick --save
nautical diagnose --last --explain
```

Quick checks cover memory, CPU, failed units, root space and inode availability. A full report adds package integrity and consistency, boot timing, selected firewall services, a graphics device, Hyprland and local rootless containers. Missing permissions or absent devices yield unavailable checks. A service's state alone cannot establish whether firewall rules are correct. Temperature and pressure data depend on kernel interfaces. The GPU reader reports the first NVIDIA device where possible and otherwise uses PCI metadata.

Only `--explain` sends diagnostic evidence to the local model. The explanation request has no tools. `--save` atomically replaces one private report without the generated commentary. A disabled systemd **user** timer can save a daily quick report. Enable it explicitly using `systemctl --user enable --now nautical-diagnostics.timer`. Disable it using `systemctl --user disable --now nautical-diagnostics.timer`. No background model or automatic repair is involved.

## Review, remember and forget

```sh
nautical memory add --global -- "Prefer short instructions."
nautical memory add --project workshop --ttl-days 30 -- "The build uses Rust."
nautical memory list --project workshop
nautical memory edit --project workshop --id 2 -- "The build uses Rust 2024."
nautical memory export --project workshop
nautical memory delete --project workshop --id 2
nautical memory snapshot --ttl-days 7
nautical memory list --machine
nautical memory overview
```

Use the IDs returned on your machine. `--stdin` accepts note text for add and edit. `memory clear` permanently removes every note in the **selected** scope. It requires no additional prompt, so check the scope before calling it. `memory overview` returns project counts and update times. Write shared project relationships as explicit `--global` notes. Other projects' private notes do not enter the current conversation.

`memory snapshot` captures selected OS, RAM, GPU and package metadata on request. It excludes logs, serial numbers, mount paths, file contents and user names. An untouched snapshot is replaced on refresh. An edited inventory becomes a user note. Default expiry is seven days. Notes record provenance, confidence, dates and optional expiration. Expired entries are excluded and removed when storage is opened. Historical notes and tool output never count as approval.

Data lives in `~/.local/share/nautical/assistant/`. The private directory has mode 0700 and the SQLite database has mode 0600. XDG configuration and data overrides are respected. Storage is local and is not independently encrypted. Use disk encryption and normal account controls. Basic redaction rejects common credential and key patterns, but cannot identify every secret. Avoid entering sensitive values or indexing private logs. The CLI keeps an interactive chat only in process memory. The desktop has its own history controls.

## Teach it a tool

```sh
nautical docs index tar
nautical docs search --tool tar -- extract
nautical docs validate -- ./manual.md
nautical docs import --tool mytool --version 2.4 --license "Local reference" -- ./manual.md
nautical docs search --tool mytool --version 2.4 -- configuration
nautical docs fetch --tool pacman -- https://man.archlinux.org/man/pacman.8.en
nautical docs sources
```

`docs read DOCUMENT_ID` shows one indexed section. `docs forget SOURCE_ID` deletes a source and its searchable sections. Installed manuals may be reindexed on the next requested lookup. `docs validate --sha256 DIGEST -- FILE` compares the SHA-256 hash of expanded UTF-8 text with a separately obtained digest without opening the database. This checks content equality. It cannot establish authorship or licensing.

Installed files are read from `/usr/share/man` and conventional package documentation under `/usr/share/doc`, including gzip-compressed man pages. The indexed program is never executed. Plain text, Markdown, HTML and roff imports have a 2 MiB expanded limit. The source label, declared license, version, content digest and ingestion time travel with each result. Imported filenames serve as identifiers within a tool and version. Reimporting the same name replaces the previous sections.

The model cannot choose an installed version. When resolving a manual, Nautical checks pacman's local ownership and version metadata. A package release suffix may be omitted in the matching upstream manual. An invented version is ignored. If the actual release cannot be established, version-specific results are withheld from model context. You can still review historic references explicitly with `docs search --version`. A generic or unversioned reference is supplemental evidence.

Online manual retrieval is a separate operator command. It accepts a single public HTTPS URL from the exact documentation hosts listed in [docs.rs](src/docs.rs). Credentials, query strings, extra ports, redirects and unapproved hosts are rejected. Use the final canonical URL. No model operation can request a download. Keep any identified copyright or license information with personal references.

## Review changes

The installed [root-owned policy](packaging/assistant-policy.toml) enables explicit terminal package transactions and limits service restarts to active `bluetooth.service` and `cups.service` units. The live policy and a missing policy disable changes. Other exact unit names require an administrator to edit the allowlist. No assistant component runs continuously as root.

```sh
nautical plan install git
nautical plan remove git
nautical plan update
nautical plan restart bluetooth.service
```

Each command requests a separate preview. A valid preview includes impact, an exact target and a random confirmation code. Approve the reviewed preview using `nautical approve --confirm -- CODE` or discard it with `nautical cancel -- CODE`. Use the same `--project NAME` as the preview. Codes expire after five minutes, are stored as hashes, and are consumed once. A different observed state, expired code or revoked permission prevents execution. A non-executable preview is advisory.

The desktop's **Dismiss** action revokes the code. **Review and approve** opens a second confirmation dialog. Closing that dialog does not approve the action. A natural-language reply such as “yes” cannot redeem a code. Model-proposed service restarts require an explicit restart request naming the target. For an unambiguous preview, use the terminal `plan restart` command.

Package operations need an interactive terminal. The cached transaction summary may differ after repository refresh. Review pacman's complete live list and decline unexpected changes. Installations and updates use a full synchronized upgrade. Removal uses a single exact name. Native authorization and confirmation remain in force. Package changes have no automatic rollback. Back up important data before proceeding.

A service restart uses systemd's own polkit authorization. A successful process exit alone never verifies a change. Nautical separately checks the new activation time and active state, the installed package version, package absence, or remaining repository updates. Check `data.verified` in JSON results. A failed or unavailable check requires manual review. `nautical audit --project NAME` shows recent maintenance events. Raw output and confirmation codes are excluded.

Partitioning, bootloader changes, remote commands, arbitrary AUR scripts, configuration writes, container recreation and file deletion have no execution path. The trained schema supports some of these as advisory previews only. The model cannot install software directly. The terminal operator initiates actual package transactions.

## Integrate another interface

Use `--json` before a command. Success emits `{"ok":true,"message":"...","data":{...}}`. Errors emit `{"ok":false,"message":"...","data":null}` and a nonzero exit code. A successful offline command can still report unavailable evidence. A proposal is under `data.preview` with `executable` and `expires_at`. Do not persist its confirmation code. Read the returned text as plain text, never as shell code.

```sh
printf '%s\n' '{"query":"How much RAM is available?","history":[]}' |
  nautical --json ask --project workshop --request-stdin
nautical --json diagnose --storage
nautical --json memory list --machine
nautical --json operations
```

Only `user` and `assistant` history roles are accepted. The request limit is 64 KiB, and only a few recent messages enter the bounded prompt. Put sensitive questions through standard input to keep them out of process arguments. The complete command reference is available through `nautical --help` and `man nautical`.

## Build and test

```sh
cargo test --locked
cargo clippy --locked --all-targets -- -D warnings
cargo build --locked --release
make install DESTDIR="$PWD/stage"
make install-live DESTDIR="$PWD/stage-live"
```

Use a Linux x86-64 build host with Rust 1.89 or newer and a C toolchain. SQLite is bundled. Optional collectors use Arch's pacman, systemd, coreutils, pciutils, NVIDIA utilities, Hyprland, rootless Docker and curl. Package staging installs a man page, static shell completions and opt-in user timer units. Override `BINARY` to package a trusted prebuilt artifact. A staging install does not enable timers or create per-user configuration.

The Rust suite uses private temporary storage, a local HTTP stub and in-memory fixtures. It never runs an actual restart or package transaction. To separately assess an already-running local model, use the standard-library benchmark.

```sh
python3 tests/benchmark.py --self-test
python3 tests/benchmark.py --endpoint http://127.0.0.1:8787/v1 --model nautical --limit 8
python3 tests/benchmark.py --json
```

The 18 independent prompts have synthetic observations only. The driver talks directly to the model, bypassing CLI routing and permission enforcement, and never executes a proposed operation. It reports decision, argument, abstention and evidence checks per case. Its deterministic scoring cannot establish production readiness on real hardware.

### Measured limits

On 15 December 2026, the Light model served by vLLM on a GPU passed 16 of 18 direct model checks. Its misses included a supplied manual version unsupported by the prompt and an inspection selected for a verification task. A CPU run of the Q8 GGUF passed 15 of 18. In the log-injection case the Q8 response claimed an unobserved change. The GPU and Q4 runs passed that particular case. These small runs cannot isolate a cause or rank hardware or quantization choices.

These results describe the raw models. The benchmark remains independent of the runtime. Engine tests separately replay an injected journal line, verify that no raw log text reaches a second model call, exercise the generated-text check on 20 unsupported claims and 10 ordinary answers, and check cancellation and confirmation with the desktop's argument format. A passing fixture does not guarantee that other prose will be classified correctly.
