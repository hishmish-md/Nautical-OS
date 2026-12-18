# Nautical Assistant owner guide

Nautical 0.1.0 · Standard desktop profile

Open **Nautical Assistant** from the launcher or run `nautical-ui`. Use your regular account. The desktop and the `nautical` command share the same assistant, permissions and project notes.

## Check this computer without a model

Choose **Diagnostics → Quick overview → Run check** for memory, failed services, root space and inodes. The terminal also answers direct questions in the default assistant mode.

```sh
nautical diagnose --quick
nautical ask -- "How much RAM is available right now?"
nautical ask -- "Which package owns /usr/bin/pacman?"
```

**Attention** means a finding deserves review. **Unavailable** means a reading is missing. Check access and whether the component is installed.

### Investigate a service

```sh
nautical ask -- "Is cups.service active?"
nautical ask -- "Why did cups.service fail?"
nautical inspect services.status '{"unit":"pipewire.service","scope":"user"}'
```

Use the exact system service name. The failure question summarizes up to 24 accessible journal lines from the current boot. A cause may remain unknown. The last command shows how to check a user service.

### Compare two readings

Save one baseline with `nautical diagnose --storage --save`. Later, run `nautical diagnose --storage --compare` or choose **Compare with saved report**. Comparison preserves the baseline. Each save replaces the one report for your account. If comparison fails, check `nautical diagnose --last` and match the mode and filters.

Other modes include `--full`, `--gpu`, `--desktop`, `--boot`, `--security` and `--docker`. For local rootless Docker, substitute your Compose labels in `nautical diagnose --docker --project harbor --service web`. These filters are independent of chat projects.

**Local security** checks selected packages, the package database, Nautical file permissions and firewall service states. A backup configuration can differ with zero altered files. A failed checksum calculation leaves contents unverified. A mismatch means pacman detected a difference. Service state alone cannot establish firewall rules.

## Learn a tool

Open **Documentation → Quick reference** or use `nautical guide pacman-files`. You can browse 87 offline topics without a running model. Try “timer” or “Cargo.lock” in the filter. Find installed manuals by name or purpose, then search one.

```sh
nautical docs discover -- tar
nautical docs search --tool tar -- extract
```

Discovery leaves the index untouched. Search can index the installed manual automatically. Use `nautical docs read DOC_ID` with a returned document ID. If a manual is missing, import a trusted local reference through **Documentation**. All your projects share this index. Keep private project material out of imported manuals.

**Online reference → Fetch page** or `nautical docs fetch` explicitly requests one HTTPS page from an approved host such as `man.archlinux.org`. Use the final URL without credentials or query parameters. The model cannot initiate downloads.

## Use a local model

The installer leaves inference stopped. In **Models**, select an installed Light, Full or imported profile. Pick a provider under **Launch options**, then choose **Check launch** and **Start model**. With a paired Light or Full installation, automatic selection can fall back to the matching CPU model when graphics memory is tight. To request Light on CPU, run `nautical-model start light --cpu`.

Wait for **Running**. If loading stalls, select **Refresh** and check **Server details and model inventory**. In a terminal, use `nautical-model status` and then `nautical-model check`. The check uses synthetic questions and executes no tools.

For a general model or a `chat_only` recommendation, enable **Settings → Assistant → Chat only**. This disables model-selected operations. Enabled notes and references can still supply context.

In the default assistant mode, a short, self-contained writing request such as “Suggest two names for a log viewer” uses just the brief and writing preferences. The assistant omits history, saved notes, manual retrieval and operations for this turn. Check any claims in generated project descriptions. A model can add details you never specified.

In the default mode, ask the model to explain a reading or look up a tool. It can request permitted observations and propose a change. Use `nautical chat --project workshop` for a conversation and `/exit` to leave. Choose **Stop** in Models or run `nautical-model stop` to release resources. Closing chat leaves the server running.

Inference uses a local server with no automatic cloud fallback. A separately configured server may log or forward requests. Verify generated advice against measurements and manuals.

### Try your own fine-tune

On installed Nautical, set `PAIR` to the local directory of a Full export pair verified against a separately recorded digest of `provenance.json`. An import can show an unknown origin. A metadata label alone cannot establish provenance. Run `nautical-model list` and choose two unused names. Reusing one replaces its registration. Keep the files in place.

```sh
nautical-model import "$PAIR/bnb4" --name trial-full-gpu
nautical-model import "$PAIR/full.gguf" --name trial-full-cpu
nautical-model start custom --name trial-full-gpu --provider vllm-gpu --dry-run
nautical-model start custom --name trial-full-cpu --cpu --dry-run
```

Each custom profile registers one format. Selecting the pair directory itself finds only the GGUF. Use `light.gguf` and distinct names for Light. Custom profiles lack the built-in 8 or 12 GiB session targets. Preview the provider available on your computer and review its memory budget. Omit `--dry-run` on the chosen command when ready.

## Remember a project

In **Memory → This project → Project inventory**, choose a folder. The preview recognizes markers such as lockfiles and test directories without reading file contents. Choose **Discard preview** or **Save for 7 days**.

For a terminal preview, run the first command inside your project. To save a fresh scan, repeat it with `--save --ttl-days 7`.

```sh
nautical memory scan --project workshop --path .
nautical memory list --project workshop
nautical memory map
```

The map compares saved inventories. Add, correct or remove notes in **Memory**. Project notes stay in their project. Shared notes and an optional `nautical memory snapshot` are available across projects. Keep credentials and private logs out of chat and notes. The app provides no separate storage encryption.

To resume a saved conversation, turn on **Save chat history** and run `nautical chat --project workshop --shared-history`. In the terminal, `/clear` resets this session and stops sharing. The saved transcript remains until you clear it separately.

## Preview and cancel a change

Try this in an interactive terminal. The preview uses cached package information. Replace `CODE` with the one-use code it displays. Keep the code out of chat.

```sh
nautical plan --project workshop update
nautical cancel --project workshop -- CODE
nautical audit --project workshop
```

An executable preview lasts five minutes. An advisory preview cannot run. To proceed with an intended change, review a fresh preview and use `nautical approve --project workshop --confirm -- CODE`. Always match the project used for the preview. A chat reply cannot authorize it.

**Package changes** require an interactive terminal. Leave `--json` off when approving a package change. A rejected approval can consume the code. `nautical plan --project workshop install NAME` and the update example preview a full synchronized upgrade. Approval uses sudo and pacman with configured repositories, which may require network access. `nautical plan --project workshop remove NAME` targets one package. Keep a tested backup. Decline unexpected changes at pacman's final prompt. There is no automatic rollback.

**Restarts** require an active, loaded system service. The installed defaults allow `bluetooth.service` and `cups.service`. Preview with `nautical plan --project workshop restart cups.service`. Restarts can interrupt work. Systemd and polkit control authorization. In chat, request a restart by exact service name. An executable proposal offers **Review and approve**, then **Approve**. **Dismiss** cancels it.

Expired codes or changed conditions require a new preview. Nautical separately verifies activation time and service state, package presence or remaining upgrades. If verification fails, the change may already have happened. Check the current state and project activity before retrying.

## Control automatic features

Press **Ctrl+,** for Settings. Choose **Save settings** after editing.

| Control | What to change |
| --- | --- |
| Assistant | Edit the master prompt and style. Put key instructions in the first 1,100 characters. Instructions cannot grant permissions. |
| Privacy | **Use saved memory** and **Use indexed documentation** start on. Switch either off to omit that context. Existing records remain. |
| History | **Save chat history** starts off. This setting applies to all projects. Turning it off keeps existing transcripts. **Clear this project’s chat history** removes its transcript and keeps notes. |
| Voice | Press **Super+Shift+A** anywhere in Hyprland, or hold **Alt+Shift+A** inside chat to dictate a draft (**Esc** cancels; Openbox also accepts **Super+Shift+A**). **Show local wake listening** starts off and listening requires a manual start. |
| Diagnostics | **Scheduled checks** start off. Choose **Disable** to stop daily quick reports from replacing your baseline. **Explain with the local model** or `--explain` requests a separate explanation without tools. |
| Idle unloading | `nautical-model config set idle_unload_minutes 0` disables automatic unloading. Set it to `30` to restore the default before the next launch. |

## Check permissions

**Settings → Permissions** shows allowed operations and project activity. `nautical --json operations` lists arguments, enabled state and model access.

| Purpose | Operation IDs |
| --- | --- |
| System and graphics | `system.information`, `system.resources`, `hardware.gpu`, `desktop.status` |
| Packages | `packages.query`, `packages.ownership`, `packages.integrity` |
| Services and journal | `services.status`, `services.failed`, `logs.read_filtered` |
| Disks and containers | `storage.usage`, `storage.inodes`, `containers.status`, `containers.health` |
| References and notes | `documentation.search`, `documentation.read`, `memory.lookup` |
| Maintenance | `maintenance.preview`, `maintenance.verify` |

Administrators control `/etc/nautical/assistant-policy.toml`. They can deny operation IDs with `disabled_operations`, restrict `restart_services`, set `package_actions = false` or set `allow_online_manuals = false`. Live media and a missing policy disable package changes and restarts. The assistant cannot run arbitrary shell commands, execute AUR recipes, rewrite system configuration or recreate containers.
