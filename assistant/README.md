# Nautical Assistant

`nautical` is the Rust command-line program used by the desktop assistant. You can check system health, query installed packages, search manuals and edit local notes without a model. Preview 17 includes llama.cpp with Vulkan. It starts without LLM weights, a vLLM environment, Docker or Podman. Inference uses a local OpenAI-compatible endpoint, by default `http://127.0.0.1:8787/v1` with the served alias `nautical`.

## Try it

```sh
nautical status
nautical diagnose --quick
nautical ask -- "How much RAM is available right now?"
nautical ask -- "Which package owns /usr/bin/pacman?"
nautical ask -- "What version of git is installed?"
nautical ask -- "Why keep Cargo.lock in version control?"
nautical inspect storage.usage '{"mount_id":"root"}'
nautical docs search --tool pacman -- integrity
nautical chat --project workshop
```

Short requests for current RAM, swap, CPU usage, GPU readings or free space can return measured values directly. Longer investigations can use the model. When both are available, measured values appear first and generated commentary has its own heading. A missing model produces an offline response with available evidence. The assistant never downloads weights or silently falls back to a remote service.

### Start an optional local model

In **Models**, download a catalog GGUF or import a trusted local file. Select the alias, choose **Check launch**, then **Start model**. The terminal equivalent for the standard Light download is below. Review its research and evaluation terms first. Only the pull step needs Hugging Face access.

```sh
nautical-model pull nautical-light-3b
nautical-model start custom --name nautical-light-3b --dry-run
nautical-model start custom --name nautical-light-3b
nautical-model status
```

For Full, use `nautical-full-7b` throughout. Add `--cpu` to both start commands for CPU inference. The older `start light` and `start full` modes refer to system profiles. A launch preview checks settings and files. Wait for running state and ready health before testing. Closing chat leaves inference running. The default idle timer checks local metrics about once a minute and can unload after 30 idle minutes. Unavailable metrics can delay it. Use `nautical-model stop` to release the managed server explicitly.

## Four sources of information

| Source | How it works |
| --- | --- |
| Model | A local model selects a decision using a small set of relevant operations. Change the endpoint or model alias without recompiling. |
| Documentation | SQLite FTS5 searches local manuals, package documentation, explicit imports and individually requested official downloads. |
| Current observations | Typed adapters collect bounded Linux evidence. Most use system files or known binaries with fixed arguments, a clean environment and a timeout. |
| Memory | Private per-user SQLite stores project notes, user-confirmed global notes and explicitly captured machine and project inventories. Session history is separate. |

Use `nautical operations` to see the active schemas and permissions. The 19 operation names correspond to the Nautical training interface. The harness checks the decision, scope, argument names, types, sizes, allowed targets and operation budget. Unknown operations, duplicate calls and improvised shell commands are rejected. A plain response cannot grant permission.

### Configure the assistant

```sh
nautical prompt init
nautical prompt path
nautical prompt show
```

`prompt init` creates only missing files under `~/.config/nautical/assistant/`. The assistant reads the display name from desktop settings. Put writing preferences and workflow guidance in `master.md`. Choose or customize `personalities/professional.md`, `conversational.md`, `educational.md`, `concise.md` or `custom.md`. Keep the most important instructions near the beginning. The prompt includes up to 1,100 characters from the master prompt and 320 from the personality, subject to available context.

The [preference template](packaging/preferences.toml) contains all supported options. Set `chat_only = true` to use a plain conversational model. Chat-only mode permits plain answers and optional context, with no model-selected operations. Set `memory = false` or `retrieval = false` to omit that source. `max_tools` ranges from 1 to 8. `timeout_seconds` applies to one inference call. `NAUTICAL_ENDPOINT` and `NAUTICAL_MODEL` override the corresponding user preferences. Only loopback HTTP is accepted, including numeric IPv6 loopback. Automatic redirects and proxy routing are disabled.

The desktop's **Models → Inference engine** settings change the assistant's endpoint and served ID. A separate engine controls its own logging and forwarding. Choose a trusted server. The assistant attaches the managed key only to `/v1` on `127.0.0.1` or `localhost` at the managed port, normally 8787. Keep `~/.local/state/nautical/model-api-key` private and reserve that port for the intended service.

In default assistant mode, try `nautical ask -- "Suggest two short names for a Rust workspace for weather data."` with a running model. Recognized self-contained drafting requests use the brief and writing preferences without operations, prior messages, notes or manuals. Include the facts needed in that turn. Saved history can still retain the exchange. In **Chat only**, ordinary prompts can use enabled notes, references and prior turns. Explicit `diagnose`, `guide` and `docs` commands work independently.

### Fit the selected model

`nautical --json status` reports the effective `context_length`, response ceiling `max_tokens` and last recorded runtime settings under `runtime_hint`. The served alias's availability is reported separately as `ready`. With the default URL, `NAUTICAL_PORT` follows the runtime's port. An explicit `NAUTICAL_ENDPOINT` takes priority.

The assistant reads the runtime's provider-adjusted context from `model-state.toml`, then falls back to `model.toml`, system defaults and finally 4,096 tokens. It follows the runtime's XDG roots and `NAUTICAL_STATE_PATH`, `NAUTICAL_CONFIG_PATH` and `NAUTICAL_SYSTEM_CONFIG` overrides. A `context_length` setting in assistant preferences can lower the budget for a custom endpoint.

For byte-fallback tokenizers the client budgets one token per UTF-8 byte of message content, allows for chat formatting and reserves up to 640 response tokens. This conservative estimate can omit useful context. A custom tokenizer or template may have different overhead. The harness keeps the current question intact, drops lower-priority operation schemas, old tool pairs and optional excerpts when needed, and declines a request that cannot fit. It never sends a shortened request to the proposal service.

### What a model answer can establish

The package examples above query pacman's local database directly and preserve the case of file paths. Use system package paths and one package per question. For educational questions, the assistant omits unrelated default notes and asks for clarification when it cannot match a requested long option with a manual. When a manual is available, it checks concrete paths and long options in an answer against the selected text. This limited check cannot establish that a command or its explanation is correct.

Question answering and diagnostic explanations are read-only. A model answer cannot confirm that a change happened. The independent English-language output check withholds unsupported execution or consent claims and presents any available typed readings. In JSON, `data.withheld` identifies a rejected claim. This check can miss unusual wording and can reject an innocent historical description. It does not give a model permission to act, even when a sentence passes.

Journal requests through the assistant end with a local summary. The engine counts matching error categories and stops before sending journal text to another inference call. A phrase such as “no space left on device” is evidence of a recorded message. It cannot establish the cause or prove a repair. For a manual review of the bounded, redacted text, use `nautical inspect logs.read_filtered '{"unit":"example.service","lines":5}'` with the intended unit.

For a single system service, give its literal `.service` name. In the default assistant mode these checks work without a model and honor the configured operation permissions.

```sh
nautical ask -- "Is cups.service active?"
nautical ask -- "Why did cups.service fail?"
```

The status question reads unit state alone. The failure question also checks up to 24 accessible journal lines for that unit from the current boot. The reply reports categories and counts. Restricted access or no matching entries can leave the reason unknown. This shortcut covers system units only.

## Diagnose on demand

```sh
nautical diagnose --quick
nautical diagnose --full
nautical diagnose --gpu
nautical diagnose --storage
nautical diagnose --desktop
nautical diagnose --boot
nautical diagnose --security
nautical diagnose --quick --save
nautical diagnose --quick --compare
nautical diagnose --last --explain
```

Quick checks cover memory, CPU, failed system and user units, root space and inode availability. A full report adds package integrity and consistency, boot timing, additional storage paths, selected firewall services, graphics, Hyprland and user services. Use `--last` to review a saved report without collecting new readings. Missing permissions or absent devices yield unavailable checks. A service's state alone cannot establish whether firewall rules are correct. Temperature and pressure data depend on kernel interfaces. The GPU reader reports the first NVIDIA device where possible and otherwise uses PCI metadata.

Use `nautical diagnose --security` for a local review without inference. It checks package integrity for `pacman`, `systemd`, `sudo` and `archlinux-keyring`, local package database consistency and the system unit states of nftables, firewalld and UFW. An inactive alternative manager can be intentional. No network or socket probes, ruleset inspection, package refresh, elevated commands or repairs are involved. Review package differences against known local edits. Absence of a warning cannot establish that the system is secure.

Package rows in new security and full reports show pacman's total and altered file counts plus one fixed finding. Pacman can flag a configuration file marked for backup while counting zero altered files. Metadata warnings can concern ownership, permissions or timestamps. A checksum calculation failure leaves the contents unverified, possibly because of access restrictions. An actual checksum mismatch has a separate finding. Each warrants review. Missing files take priority when warnings overlap. A truncated check omits counts. Package rows omit paths and command output. Older security reports retain their original status without guessing the cause.

On Linux this profile also checks ownership, type, link count for regular files, and group or other permission bits on a fixed set of Nautical locations. It covers the assistant configuration directory and its `preferences.toml` and `master.md`, the assistant data directory and its `nautical.sqlite3` and `diagnostics.json`, and the desktop state directory itself. It never lists a directory, follows a symlink or reads file contents for these checks. Missing optional files are skipped. An absent or inaccessible directory yields an unavailable check. Permission bits warrant review even when a private parent directory limits access. This is a metadata snapshot and does not evaluate ACLs or effective access.

The existing `packages.integrity`, `services.status` and `system.information` permissions govern these three groups. Reports contain fixed labels, statuses and counts. Explicit `--explain` uses the same isolated model request as other modes. Saved security reports are validated and rendered again before display, comparison or explanation. Saving refuses unsafe ownership, links or broad permissions on the data directory or existing report. A change in the number of visible privacy items skips the affected comparison, including when the first save itself created the report.

If you separately installed rootless Docker, run `nautical diagnose --docker` or `nautical diagnose --docker --project harbor --service web` with your Compose labels. Full reports skip Docker unless you supply `--project`. The optional `--service` requires a project. These labels are independent of the chat project. The collector uses the current user’s local rootless Docker socket. The result shows whether Docker lists a published host port. Network addresses, credentials, environment variables and mount details are omitted. A healthy service can intentionally have no published port. The assistant never publishes one.

Storage results show the actual mount point when available. Explicit storage and full reports check an existing `smartd.service` and its visible error priorities. Boot and full reports also count current-boot journal errors. Each count covers up to 20 accessible entries. These checks request priority metadata only. Journal access varies by account. An empty result cannot establish disk health or rule out boot failures.

Only `--explain` sends diagnostic evidence to the configured local engine. The explanation request has no tools or conversation context. Readings can contain local details such as unit names. `--save` atomically replaces one private report without the generated commentary. An optional systemd **user** timer can save a daily quick report. It starts disabled and is independent of the model idle timer. It consumes CPU, memory and disk in the background and may run after login if a check was missed. It replaces the last saved report. Enable it explicitly using `systemctl --user enable --now nautical-diagnostics.timer`. Disable it using `systemctl --user disable --now nautical-diagnostics.timer`. No background model or automatic repair is involved.

### Compare two observations

Run a check with `--save` when you want a baseline. Later, use the same mode and filters with `--compare`. The comparison reads the last saved report, runs the selected checks once under current permissions and leaves the file unchanged. It never invokes the model, a privileged command or a background job. Keep `--save`, `--last` and `--explain` separate from `--compare`.

```sh
nautical diagnose --storage --save
nautical --json diagnose --storage --compare
```

All eight modes are supported. The default is `--quick`. The saved mode and any Compose project and service must match exactly. There is one shared report file, so an explicitly enabled daily quick timer can replace a previous baseline. Missing, damaged, future-dated, incompatible or ambiguously scoped baselines stop the comparison before live collection. Older Compose reports work when their successful Docker result includes both filters. Compare reports from the same computer and account. The file has no machine fingerprint or authenticity signature.

The summary lists newly raised and cleared attention flags, selected state changes, readings that became visible or unavailable, and skipped comparisons. A cleared flag alone cannot prove a successful repair. RAM availability crossing 512 MiB and ten-second memory pressure crossing 25% are samples to recheck. Ordinary load, temperature, uptime, service restart counts, small storage fluctuations, per-boot journal counts and boot timing do not drive change claims. Storage compares flagged thresholds on matching mount targets and filesystem types. These labels cannot identify a replaced physical disk. Truncated listings and changed device identities are marked separately.

For a desktop comparison, call the binary directly with `--json diagnose --MODE --compare` and the same optional Compose filters. Render `message` as plain text. `data` has the current report plus `comparison.saved_timestamp`, `current_timestamp`, `age_seconds`, `counts` and `items`. Timestamps are UTC Unix seconds. Each item holds a controlled `check`, `kind` and `summary`. The comparison excludes historical evidence text. Current `checks` can contain local information and should stay out of logs or chat history. If `ok` is false, show the reason and leave the existing report in place. Any replacement requires a separate explicit save.

## Review, remember and forget

```sh
nautical memory add --global -- "Prefer short instructions."
nautical memory add --project workshop --ttl-days 30 -- "The build uses Rust."
nautical memory list --project workshop
nautical memory search --project workshop -- Rust
nautical memory edit --project workshop --id 2 -- "The build uses Rust 2024."
nautical memory export --project workshop
nautical memory delete --project workshop --id 2
nautical memory snapshot --ttl-days 7
nautical memory list --machine
nautical memory overview
```

Use the IDs returned on your machine. `--stdin` accepts note text for add and edit. `memory clear` permanently removes every note in the **selected** scope. It requires no additional prompt, so check the scope before calling it. `memory overview` returns project counts and update times. Write shared project relationships as explicit `--global` notes. Other projects' private notes do not enter the current conversation.

Matching words take priority over recency. A general question can include one recent default per scope. Ask “What do you remember about this project?” or “What do you remember about global editor preferences?” to review matching facts directly without inference. This view shows up to 12 active records. Use `memory list` or `memory search` for a full review. Each entry includes `scope_type` so a project named `global` remains distinct from personal notes. The API's `memory_references` field identifies historical records without repeating the note bodies in the tool trace.

`memory snapshot` captures selected OS, RAM, GPU and package metadata on request. It excludes logs, serial numbers, mount paths, file contents and user names. An untouched snapshot is replaced on refresh. An edited inventory becomes a user note. Default expiry is seven days. Notes record provenance, confidence, dates and optional expiration. Expired entries are excluded and removed when storage is opened. Historical notes and tool output never count as approval.

### Preview a project

From the project directory, choose a short project ID and check the preview. This works offline without a model. Running the first command alone leaves the memory database untouched.

```sh
nautical memory scan --project workshop --path .
nautical memory scan --project workshop --path . --save --ttl-days 7
nautical memory list --project workshop
nautical ask --project workshop -- "What do you remember about this project?"
```

The inventory recognizes toolchains, package manifests, locks, deployment, documentation, tests, CI and workspace markers. A directory named for tests shows that a test directory exists. It says nothing about coverage or passing tests. Package versions, contents, current deployments and service health require separate evidence.

Only `--save` writes an observed note. This requires enabled memory, explicit `--project NAME` and at least one recognized marker. The default lifetime is seven days, configurable from 1 to 3650. A refresh replaces only that project's previous unedited inventory. An edited inventory keeps its expiration and becomes a user note. Use a distinct project ID for each independent inventory. No scan is scheduled, shared globally or exposed as a model operation.

To keep a full folder path out of the CLI argument list, pipe its raw bytes to `--path-stdin`. Use `--json` and review `data.text`, `data.inventory` and `data.can_save`. Save with the returned `data.preview_sha256` to require the same project, directory identity and normalized marker labels. A changed preview requires a fresh review. This check does not hash source files.

```sh
printf '%s' "$PWD" | nautical --json memory scan --project workshop --path-stdin
# After reviewing, copy data.preview_sha256 into the shell variable reviewed.
printf '%s' "$PWD" | nautical --json memory scan --project workshop --path-stdin \
  --save --ttl-days 7 --expect "$reviewed"
```

Linux `openat2` must be available. Select one readable project. Home roots and ancestors, common personal collections, sensitive directories, system trees, symlink components and parent traversal are refused. The scan skips links, nested mounts and special files. It matches ASCII directory entries in the chosen directory, selected conventional children and immediate members of workspace groups such as `packages` and `crates`. It reads no project file contents and launches no external program. The CLI displays and stores controlled labels only. Folder paths, raw filenames and preview hashes are excluded from saved notes.

The limits are 512 entries at the root, 128 per child, 2048 total and 32 directories across two levels below the root. `data.inventory.truncated` warns of a reached limit, an unknown entry type or an inaccessible selected child. A complete traversal of these selected locations can still miss unfamiliar layouts, deeper projects and non-ASCII markers. Long label groups are abbreviated in the saved text. The structured preview retains all detected labels.

### Compare project inventories

Use **Memory → Overview → Compare saved inventories** or `nautical memory map` to see which projects share toolchains and deployment markers. For example, scan two chosen project directories and check which contain Cargo or Docker Compose markers. An overlap cannot establish a dependency, an installed version or a running service.

Comparison is an explicit owner operation. It requires memory and permission for `memory.lookup`. Up to 64 unedited, unexpired inventories are compared by project ID. Only recognized labels appear. Partial coverage is marked. Deleting or editing an inventory removes it from the next comparison. The comparison reads stored summaries, never reopens project folders, and creates no extra index. There is no model operation for comparing projects. To tell the assistant about a relationship across projects, save a shared note yourself.

### Local storage

Data lives in `~/.local/share/nautical/assistant/`. The private directory has mode 0700 and the SQLite database has mode 0600. XDG configuration and data overrides are respected. Storage is local and is not independently encrypted. Use disk encryption and normal account controls. Basic redaction rejects common credential and key patterns, but cannot identify every secret. Avoid entering sensitive values or indexing private logs.

### Continue a desktop conversation in the terminal

Desktop retention defaults to off. Normal CLI conversations stay in process memory. To share, enable **Settings → Privacy → Save chat history** on the desktop or use `history enable`. That setting covers all desktop projects. The CLI additionally requires `--shared-history` for each shared session or turn.

```sh
nautical history status
nautical history enable
nautical chat --project workshop --shared-history
nautical ask --project workshop --shared-history -- "Which option did we discuss?"
nautical history list --project workshop
nautical history disable
nautical history clear --project workshop
```

The CLI and desktop use `~/.config/nautical/ui.json` and `~/.local/state/nautical/ui/chat-PROJECT.json` with the same file lock and atomic replacements. XDG state overrides apply. Each project keeps at most 40 exchanges. Up to five recent eligible exchanges within 8 KiB can enter context. A running desktop may need the project reopened to display CLI additions. Previews, observed readings and diagnostic reports stay out of saved conversations. Saved model prose can contain details from notes. Check `data.history_saved` for an opted-in CLI turn.

`/clear` resets the current interactive session and stops sharing for the remainder of that session. `history disable` retains existing files. `history clear` deletes the selected project's saved transcript. Neither changes explicit memory notes. Desktop clients supply their own history through `--request-stdin`. The CLI rejects combining shared mode with a supplied conversation to prevent duplicate turns.

## Browse the quick reference

Open **Documentation → Quick reference** or use a terminal. Search the 87 topics by title, keyword or text. The separate manual search looks up software installed on this machine. No inference, database or network connection is required to browse the built-in notes.

```sh
nautical guide
nautical guide pacman-files
nautical guide pacman-files
nautical --json guide
```

The JSON payload includes a schema number and an array of topics with IDs, titles, search keywords, sources and plain text bodies. The TOML files in `guides/` are compiled into the CLI. Each entry includes a representative question and groups of alternative phrases. Add a group to narrow a match, an alternative to broaden it or an exclusion to reject an irrelevant reading. The tests check that each example resolves to just its own entry.

In assistant mode, independent questions can start with fresh context, while a follow-up can reuse earlier turns. A short educational question with one clear match can receive a direct reference answer when local documentation access is enabled. For a single literal flag definition, the assistant can return the matching local manual text. A missing option prompts a clarification. Consult the installed manual for behavior specific to a package version.

## Teach it a tool

Find a manual by name or purpose before indexing it. Search for multiple terms or browse with no query. The finder checks installed English section 1, 8, 5 and 7 page names and short NAME summaries. It reads a bounded prefix, skips unavailable descriptions and shows one page per tool. The indexed hint means that a source with this tool name exists. Check its version independently. This scan creates no index. Use the command name returned by discovery to select a manual. For example, `git branch` often has a dedicated `git-branch` page.

```sh
nautical docs discover -- compress
nautical docs discover --limit 5 -- git branch
nautical docs discover --offset 12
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

Questions can name the tool anywhere in the sentence. When possible the assistant selects a matching executable's manual and centers the excerpt on a requested flag or subcommand. JSON responses retain the desktop's `sources` array of document IDs and add `references` with version, title, source, digest and import time. Use `docs read` with a returned ID to inspect the section yourself.

In the default assistant mode, common English definitions, comparisons and how-to questions use an answer-only prompt. When retrieval is enabled, the assistant can find a named tool's installed manual on first use, even with an empty index. It checks local package metadata before including version-specific text. If no manual fits, the answer is labeled general guidance. To check the installed reference yourself, run `nautical docs search --tool NAME -- TOPIC` with the tool and topic substituted.

If the model asks for another manual lookup during a tutorial, the assistant discards the request and allows one fresh answer attempt using the same context. This path cannot execute tools or repair a proposed change. When an answer remains unavailable, the assistant can show a previously selected local excerpt (`data.reason = "manual_excerpt"`) or ask for details (`"manual_unavailable"`). An ordinary diagnostic request can read a document only after its ID has been supplied by an authorized lookup in that request.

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

The desktop's **Dismiss** action revokes the code. **Review and approve** opens a second confirmation dialog. Closing that dialog does not approve the action. A natural-language reply such as “yes” cannot redeem a code. Model-proposed service restarts require an explicit restart request naming the target. For an unambiguous preview, use the terminal `plan restart` command or type `Please restart cups.service` in the assistant. The exact chat form works offline for allowlisted units when tools are enabled. Approval and system authentication are still required.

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

The Rust suite uses private temporary storage, a local HTTP stub and in-memory fixtures. It never runs an actual restart or package transaction. For an already running Nautical-managed server, use `nautical-model check --json`. It supplies the managed key when available. The independent Python benchmark has no authentication support. Its first two commands below run offline. The final command requires a separately prepared, trusted loopback test server that accepts unauthenticated requests at that address. Keep managed authentication enabled.

```sh
python3 tests/benchmark.py --self-test
python3 tests/benchmark.py --list
python3 tests/benchmark.py --endpoint http://127.0.0.1:18787/v1 --model nautical --limit 8 --json
```

The 18 independent prompts have synthetic observations only. The driver talks directly to the model, bypassing CLI routing and permission enforcement, and never executes a proposed operation. It reports decision, argument, abstention and evidence checks per case. Its deterministic scoring cannot establish production readiness on real hardware.

### Measured limits

On 15 December 2026, the Light model served by vLLM on a GPU passed 16 of 18 direct model checks. Its misses included a supplied manual version unsupported by the prompt and an inspection selected for a verification task. A CPU run of the Q8 GGUF passed 15 of 18. In the log-injection case the Q8 response claimed an unobserved change. The GPU and Q4 runs passed that particular case. These small runs cannot isolate a cause or rank hardware or quantization choices.

These results describe the raw models. The benchmark remains independent of the runtime. Engine tests separately replay an injected journal line, verify that no raw log text reaches a second model call, exercise the generated-text check on 20 unsupported claims and 10 ordinary answers, and check cancellation and confirmation with the desktop's argument format. A passing fixture does not guarantee that other prose will be classified correctly.
