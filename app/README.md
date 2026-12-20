# Nautical desktop assistant

Start with `nautical-ui --welcome`. Preview 17 includes the GTK4 app, llama.cpp with Vulkan and local English speech recognition. It ships without language model weights, a vLLM environment, Docker or Podman. Choose **Continue without a model** to use the desktop, quick reference, installed manuals, diagnostics and project notes offline.

## Launchers

| Command | Opens |
| --- | --- |
| `nautical-ui` | Main workspace |
| `nautical-ui --sidebar` | Compact sidebar, app ID `org.nautical.Sidebar` |
| `nautical-ui --float` | Floating panel, app ID `org.nautical.Float` |
| `nautical-ui --voice` | Floating panel and an eight-second local recording |
| `nautical-ui --diagnostics` | On-demand checks and optional user timer |
| `nautical-ui --tools` | Offline updates, hardware readiness, companion apps and Workbench examples |
| `nautical-ui --models` | Model downloads, imports, launch checks and local engine settings |
| `nautical-ui --docs` | Quick reference, manuals, local imports and optional online references |
| `nautical-ui --docs=cargo-lockfile` | Quick reference filtered by a built-in topic ID |
| `nautical-ui --memory` | Project notes, folder inventories, shared notes and project overview |
| `nautical-ui --settings` | Prompt, style, privacy, permissions and appearance |
| `nautical-ui --welcome` | Setup guide |
| `nautical-ui --welcome-once` | Setup guide only before the first visit |

The main application ID is `org.nautical.Assistant`. Hyprland places the sidebar and floating windows using these IDs. The XDG autostart entry uses an internal `--session-welcome` mode to check for Hyprland or Openbox before showing the guide. Each view can run independently when the session bus is unavailable.

## Everyday controls

- Press **Ctrl+L** to focus a message. **Enter** sends and **Shift+Enter** adds a line. **Ctrl+N** starts a new conversation and **Ctrl+,** opens settings.
- Use the project selector to switch between projects or create one. Names can contain up to 64 ASCII letters, digits, underscores, periods or dashes. A single or double period is reserved.
- Use **Memory** to save a confirmed fact. Shared notes are visible to every project. Notes support expiry, correction, removal and private JSON export. Under **System**, save a hardware and package snapshot for seven days. Turning off memory leaves existing notes in place.
- Saved chat history is off initially. When enabled, the clock button reopens up to 40 saved exchanges for this project. The next question can include up to five recent exchanges, capped at 8 KiB. Use **Settings → Privacy** to clear saved messages. Keep secrets out of all prompts. Filtering common credential patterns cannot catch everything.
- Use **Documentation** to index installed tools, import a local document, inspect sources or search the index. Only the explicit online fetch contacts a documentation host.
- **Diagnostics** runs without inference. You can optionally save the latest report, request a local explanation, or enable the user timer `nautical-diagnostics.timer`.
- **Tools** opens Host overview, Desktop settings, the offline Nautical handbook and Recovery in their own windows. Missing launchers show as unavailable. Developer Workbench offers copy-only terminal examples for installed tools and the development and hosting catalogs. Opening Tools runs no commands.
- In the default assistant mode, try “How much RAM is available right now?” or “Is cups.service active?” for direct local checks. With local documentation enabled, try “Why keep Cargo.lock in version control?” for a built-in explanation. For a short writing task with a running model, try “Please write a short README introduction for a Rust CLI called Tide.” Include the needed facts in the request. Recognized drafting requests use no operations, earlier turns, notes or manuals.
- **Settings → Assistant** controls style and the master prompt. **Chat only** is for ordinary conversational models. It disables model-selected operations. Explicit checks and manual browsing remain available on their own pages. The prompt cannot grant permissions.
- In **Settings → Privacy**, use **Use saved memory**, **Use indexed documentation** and **Save chat history** independently. Save your settings. Disabling history keeps old conversations. Choose **Clear this project’s chat history** to remove the selected transcript. Saved replies may include details from notes or documents.
- Approvals require a structured executable proposal, a valid unexpired identifier and a separate on-screen confirmation. The assistant validates the approval again. An answer, transcript or stored conversation cannot act as an approval.

## Quick reference

In **Documentation → Quick reference**, type a few words or choose **Browse**. Search by title, topic ID, keyword, source or explanation. Select a topic from the menu or use the arrows to move between matches. **Clear** restores the list. The manual search below works independently. Empty chats in the full window and sidebar also offer **Quick reference** under **Quick actions**.

When the assistant answers from a built-in guide, choose **Open in Quick reference** to revisit that topic. The compact windows pass only the topic ID to the main window. The reader highlights inline terms and **Copy answer** keeps the original text, including code fences.

The first search or **Browse** request reads `nautical --json guide` once. Filtering and browsing stay in memory. Examples are selectable text. No command runs from an example, no model is started, and no guide search is sent over the network or added to history. If the guide is unavailable, check for a compatible Nautical assistant package.

## Installed manuals

Expand **Documentation → Installed tools → Find installed manuals**. Enter a name or a purpose such as **compress**, or leave the field blank to browse. Choose **Find** to list matches from the local manual directories. **Previous** and **Next** request eight entries per page. A partial scan can miss matches. **Indexed** indicates an existing reference for that tool.

Choose **Use** to fill the tool field. Review the name and choose **Index manual** separately if you want to add it to the local search index. Discovery sends search terms to the local assistant through standard input. It never executes the listed tools, calls a model or writes to the index. **Cancel** stops the current scan. Closing the finder or leaving Documentation also cancels a pending scan.

## Reading and copying answers

A failed or offline question keeps the assistant’s message visible. Choose **Models**, **Manuals** or **Diagnostics** to investigate locally. When a manual is unavailable, **Open Documentation** takes you to the index and import controls. Opening these pages never resends your question.

**Copy answer** copies the complete plain-text reply, including its original code fences. **Copy code** copies one snippet with indentation, internal line endings and blank lines intact. It omits the opening and closing fence lines and the single line break that separates code from the closing fence. Review everything before pasting into a terminal, especially multi-line commands. Clipboard history and other apps may retain copied text.

Use **Tab** or **Shift+Tab** to reach a copy button, then **Enter** or **Space** to activate it. Press **Ctrl+L** to return to the composer. The same controls work in saved project history, the floating window and the sidebar. Neither opening an answer nor moving through the controls copies or runs it.

Fenced blocks start with at least three backticks or tildes and end with a matching fence. Links, inline markup and unmatched fences stay literal. After 16 snippets in a reply, the remaining text stays plain. Long lines wrap on screen. Exceptionally long text is split into parts with navigation arrows. Copy includes all parts. Hidden terminal controls and directional overrides appear as visible character codes. Copy is disabled for affected text, while clean snippets can still be copied.

## Local model setup

1. The setup guide reads the installer's suggestion from `/etc/nautical/model-suggestion`. Review the repository and model terms. **Download** contacts Hugging Face. The standard Light 3B and Full 7B GGUF files need about 3.06 GiB and 5.82 GiB respectively. Allow extra room for an existing copy during an update.
2. Choose **Open Models & start** or open **Models** directly. Select the downloaded alias. In **Launch options**, use **GGUF · Auto (GPU/CPU)** or **GGUF · CPU only**. The GPU memory fraction applies to vLLM. **Check launch** previews the files, provider and settings without starting a service. Changing the selection or options clears the preview.
3. Choose **Start model**. This can interrupt an existing model. A successful preview cannot guarantee that the model will load. **Model ready** means the selected model is running and its health check passed. Open **Assistant** to chat.

During startup the page checks local status about every five seconds for up to five minutes. Leaving **Models** stops that follow-up. Use **Refresh** to check again. For a failure, open **Server details and model inventory** and review the launch options. Closing the window leaves inference running. **Stop** releases the managed service and keeps the files.

The default idle timeout is 30 minutes. A user timer checks model activity about once per minute. Missing metrics can delay unloading. To keep a managed model loaded, run `nautical-model config set idle_unload_minutes 0`. Restore `30` before the next start to resume automatic checks. The diagnostic schedule is separate.

### Download, update or import

- **Models → Download or update from Hugging Face** reads the local catalog. Use **Cancel download** in setup or **Cancel** in Models to interrupt a transfer. Check the inventory afterward. Retry with the same entry and alias to resume a checksum-pinned download when possible. Unpinned transfers start over. Only one download runs at a time.
- For a matching import or other protected copy, **Select installed** chooses its local alias. It makes no network request and leaves launch to you. Catalog matches use recorded metadata.
- **Update** can replace the registered download. Check the alias, repository, file and revision first. The manager rejects conflicting imports, unrelated sources, shared files and unregistered destination files. If a name is occupied, use a fresh one, for example `nautical-model pull nautical-light-3b --name light-test`, then **Refresh**.
- Under **Import an existing model**, choose **GGUF file** or **HF folder** and give it an unused name. **Import** can reassign an existing name. Keep the source in place. GGUF files under `/tmp` or `/var/tmp` are copied to managed storage. A Hugging Face folder needs a separately installed compatible vLLM runtime and a persistent location.
- Stop the active model before removing it. **Remove** can delete an unshared GGUF under `~/.local/share/nautical/models/`. To keep the file and unregister its alias, run `nautical-model forget ALIAS` with the chosen name.
- **Legacy Complete ISO only** shows terminal examples for earlier signed Complete media. The system Light and Full profiles from those installations are separate from named downloads.

### Choose a local engine

**Models → Inference engine (Bring Your Own Engine)** sets the assistant's loopback HTTP endpoint and served model ID. For an existing trusted local server, review both values and choose **Apply to harness**. This leaves server startup, logging and forwarding under that provider's control. It may receive prompts, selected local evidence and prior turns. Use **Reset to Nautical Managed** to return to the default `nautical` alias on port 8787. The managed llama-server uses a private per-user key.

## Project inventory

Choose **Memory → This project → Choose folder** and open the project directory. You can enter an absolute local path and press **Go**. Choose **Preview this folder** to inspect a bounded set of directory entries for development tools, manifests, lockfiles, deployment, documentation, tests, CI and workspaces. File contents and symbolic links are skipped. The labels are clues about the project. They do not verify installed versions, test results or a running service.

The preview is local and unsaved. Choose **Discard preview** to forget it, or **Save for 7 days** to keep a note in the selected project. Saving refreshes the previous unedited inventory and preserves manual notes. If the directory identity or detected markers change between preview and save, review a fresh preview. Empty inventories and disabled memory cannot be saved. Leaving the page discards an open preview.

The picker avoids desktop recent-file history. The app sends the selected path to the local assistant through standard input and keeps it out of command arguments, chat history and saved notes. No background scanner runs.

## On-demand checks

**Models → Test running model** uses `nautical-model check --json` to check the `nautical` alias and send three fixed prompts to the managed port. Changing the assistant’s separate engine preference leaves this test target unchanged. It never starts a model, uses chat history, executes a model-requested operation or changes a preference. Choose **Check launch** separately to validate files and launch options.

| Sample result | What to do |
| --- | --- |
| Server offline | Start the desired model when ready and wait for **Running**. |
| Incompatible endpoint or unsuccessful chat | Check that the local provider serves the `nautical` alias and can answer a basic chat request. |
| Chat only recommended | Select **Review Chat only**, enable the switch in Assistant settings, then choose **Save settings**. |
| All three samples passed | The model answered a short chat prompt and demonstrated structured decisions on two examples. Continue reviewing proposals. These samples cannot establish general reliability or safety. |

**Tools → Check hardware** runs `nautical-hardware-check --json` on demand. It may query an already active NVIDIA GPU. The report shows the local boot environment, available memory, kernel files, desktop indicators and findings needing review. The Light and Full estimates use currently free VRAM after reserving 1 GiB for the desktop. They depend on available drivers, the runtime and model files. Repeat on the installed system and verify actual performance separately.

Both checks have a 105-second limit. Choose **Cancel check** to discard the result. Leaving the page also cancels a running check. The app keeps no check history and never displays raw model output from a test. Missing helpers and unsupported reports leave readiness unconfirmed.

## Reading a diagnostic report

Choose **Quick overview**, **Full report**, **Graphics**, **Storage**, **Desktop**, **Boot** or **Local security** in **Diagnostics** and select **Run check**. **Last saved report** displays the existing report without collecting new readings. The schedule starts disabled. In **Scheduled checks**, choose **Enable** to save a daily Quick report or **Disable** to stop future checks.

The desktop shows **Docker** and Compose filters only when `/usr/bin/docker` is installed. Full skips containers unless you specify a Compose project. The optional check uses the current user’s local rootless Docker socket.

Each report opens on **All**. Checks needing attention come first, followed by unavailable checks and other observations. Select **Attention** or **Unavailable** to narrow the list. Use Tab to reach the filters, arrow keys to move between them and Space to select. Expand a check to see the recorded values or the reason a reading was unavailable.

Filtering keeps expanded rows open and never repeats a check. **Copy report** copies the assistant’s original plain text for all checks, including hidden rows. **Explain with the local model** sends bounded report data to the configured engine with tools disabled. Review the report for local details such as unit names before sharing it. Saving keeps the observations without the generated explanation.

**Local security** checks selected packages, the local package database, firewall services and permissions on Nautical files. A local configuration edit can trigger a backup file warning even with zero altered files. If a checksum could not be calculated, the file contents remain unverified. A checksum mismatch means the current contents differ from the package record. Review intended changes before replacing files. Permission flags alone cannot establish a compromise. A service reading cannot show which firewall rules apply, and an unavailable reading leaves the service state unknown.

## Comparing diagnostic reports

1. In **Diagnostics**, select a check. If available, enter any desired Compose filters for Docker or Full. These labels are independent of the current chat project. A service requires a project.
2. To create a reference, select **Save report locally** and choose **Run check**. Saving replaces the single report for your account. An enabled daily Quick check can also replace it.
3. Later, choose the same mode and filters and select **Compare with saved report**. This separate action runs a fresh comparison once. It ignores the save and explanation checkboxes, leaves the file unchanged and never invokes the model. **Copy comparison** copies the displayed summary only.

A cleared attention flag alone cannot prove a repair. Choose **Last saved report** to review the reference separately. If a compatible report is missing, the app shows the reason and leaves the earlier result in place. You decide whether to save a new one.

## Offline package updates

Choose **Tools → Check for offline updates** on the installed system. The app runs `nautical-update status --json` to list installed versions and already mounted read-only ISO9660 roots. Discovery reads the mount table without opening the listed media. Choose **Preview** beside a matching Desktop release or a supported legacy Complete release to run `nautical-update preview --media /mnt/release --json` with the selected mount root. The updater checks the signing key, package files, dependencies and installation profile. Status alone cannot verify a release.

A verified preview shows the signer fingerprint, version changes or cache-only refresh, compressed package size and plan code when applicable. Compare against the selected ISO only. Status has a 30-second limit and preview has three minutes. Cancel the check or leave Tools to discard the result. No update runs automatically.

For a change, make a backup and close other package managers. Keep the ISO mounted. Expand **Review in a terminal**, replace `/mnt/release` with the quoted mount path and compare the fresh terminal preview with the displayed plan. Only an interactive administrator terminal can apply changes. Check the plan and any pacman confirmation separately. Keep the previous offline cache until the new system has been checked. See `/usr/share/doc/nautical-update/README.md` for interruption handling.

## Offline voice

The supplied preview and practice VMs have no microphone. Type questions in chat. Playback requires WSLg audio when the VM starts.

Press **Super+Shift+A** anywhere in Hyprland to trigger voice, or press and hold **Ctrl+Alt+V** inside chat for up to 30 seconds, then release to transcribe (Openbox also accepts **Super+Shift+A**). Click the microphone for eight seconds or click again to finish early. **Escape** discards a recording. The transcript is always an editable draft. Send it manually. The speaker button reads up to 2,500 characters of a reply through eSpeak NG.

Optional wake listening is off initially. In **Settings → Privacy**, enable **Show local wake listening** and choose **Save settings**. Click the wake control in the chat composer. While the listening indicator is visible, say “Hey Nautical” followed by a short request or wait for the spoken cue. Listening stops after one request, cancellation, leaving chat, or 29 minutes. The helper checks successive four-second windows on the CPU, so pauses and background noise can affect recognition.

The voice helper uses `arecord` with the default ALSA input, `whisper-cli` from whisper.cpp and a local English model. Preview 17 supplies `/usr/share/nautical/voice/ggml-base.en.bin`. For an alternative, set `NAUTICAL_WHISPER_MODEL` to a trusted local file. Use a whisper.cpp version that supports stdin with explicit text output to stdout. The app passes raw audio through memory and pipes. It does not create audio files or download models.

## Configuration and integration

Paths follow XDG overrides.

| Default location | Purpose |
| --- | --- |
| `~/.config/nautical/ui.json` | Window preferences, project names and onboarding state |
| `~/.config/nautical/theme.toml` | Desktop theme selected by `nautical-theme` |
| `~/.config/nautical/assistant/preferences.toml` | Assistant settings, preserving unrelated options |
| `~/.config/nautical/assistant/master.md` | Master prompt, with the first 1,100 characters used by the assistant |
| `~/.config/nautical/assistant/personalities/custom.md` | Custom style, with the first 320 characters used |
| `~/.local/state/nautical/ui/chat-*.json` | Optional local per-project history |

Backend commands run as the logged-in user. The app uses the assistant's JSON protocol with stdin for questions, previous turns, notes and searches. It never sends model text to a shell. If a component is missing, the relevant panel explains the issue.

## Build and package

Use Linux with GTK4 4.12 or later, Rust 1.89 or later, Cargo, pkg-config, a compiler toolchain and Make. At runtime install GTK4, an icon theme with Adwaita symbolic icons, and a suitable sans-serif font. The assistant CLI, model manager, theme switcher and voice tools are independently installable. For voice on PipeWire, provide `alsa-utils`, `pipewire-alsa`, `espeak-ng`, `whisper-cli` and the model above.

Run in the app directory.

```sh
cargo build --locked --release
cargo test --locked --release
make stage DESTDIR="$PWD/pkg"
```

`make install DESTDIR=...` builds and stages both binaries, the launchers, the icon and this guide. A custom `CARGO_TARGET_DIR` works for all targets. Use `make stage` to package existing release binaries without contacting the crate registry.


To verify the installed speech pack with generated English audio, install FFmpeg and run `cargo test --release --locked --bin nautical-voice -- --include-ignored`. This test uses the local English model without opening a microphone.
