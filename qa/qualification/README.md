# Compare Nautical hardware trials offline

Use `qualify.py` on Windows or Linux with Python 3.11 or newer. It compares one to six existing [hardware checker](../hardware/README.md) exports and creates a printable, private summary. The script stands alone and uses only the Python standard library. It never runs the checker, probes devices, starts a service or contacts a network.

The live USB and installed desktop include `nautical-hardware-check`. The standalone `qualify.py` and `idle.py` scripts come from `qa/qualification` in the matching source tree. Transfer a trusted copy of `idle.py` to the test account for optional Hyprland measurements. Both scripts work with standard Python and no extra packages. Only hardware checker exports are valid inputs to `qualify.py`.

## Read an existing export

Run these commands from the repository root with local copies of the JSON files. On Windows, `py -3` can replace `python`.

```sh
python -ISB qa/qualification/qualify.py linux.json
python -ISB qa/qualification/qualify.py -o trial.html live.json linux.json lts.json recovery.json
python -ISB qa/qualification/qualify.py -o load.txt idle.json loading.json answering.json stopped.json
```

The first file is **A**, the baseline. Additional letters follow the command line order. Keep a separate private note of the order, build and workload. To compare model memory, put the idle measurement first. Avoid mixing machines or builds when interpreting performance.

Open the HTML file locally. It contains all styles, no scripts and no external resources. Print in portrait on A4. Disable browser headers and footers to keep local paths off the page. The physical checklist starts on a fresh sheet with space for handwritten results. Leave missing evidence open and explain skipped tests.

## Collect comparable reports later

Follow [the dedicated SSD guide](../../docs/hardware.md) first. Verify backups and the signed ISO. Physically disconnect the original Windows and Arch disks and backup drives. If isolation is uncertain, use a disposable VM. A report cannot confirm disk identity, firmware independence, data safety or whether a system is virtual.

Use a regular terminal in a private folder in the session being assessed. Choose a fresh filename for each report. This shell example restricts permissions and refuses to overwrite an existing file. Preserve live results before shutdown. Avoid copying raw logs, account details or device listings. Test only trusted expendable storage. The installed graphical session can mount supported external USB data drives automatically. Eject them in Files before unplugging.

```sh
(
  umask 077
  set -C
  nautical-hardware-check --json > linux.json
)
```

- Capture the live ISO, installed Linux desktop, installed Linux LTS desktop and LTS text recovery separately. Use the [hardware checklist](../hardware/README.md) for manual checks. The script counts normal desktop evidence only when the primary session check passes.
- Use `--no-gpu-query` on the live USB. The default installed check can request NVIDIA counters. Skipping that query also leaves sleep storage capacity unverified. Before suspend, verify free space on the configured disk covers total NVIDIA VRAM plus 5%. The default directory is `/var/tmp`.
- On the Desktop USB, Light and Full can be suggestions for a later download. A bundled profile of `none` is expected in that case. When a model is available, compare idle, load, a long response and the stopped state. Record the active provider separately. A CPU response leaves CUDA unverified.
- Stop on a recurring boot problem, blank display, GPU fault or failed resume. Keep the original disks disconnected while investigating.

## Read the comparison

A failure blocks acceptance for the affected check. Warnings need review. Skips can indicate unavailable evidence or a feature outside that session, such as the installed LTS kernel on live media. A dash means the check has no record. An asterisk marks a value or status that differs from A. The difference table counts fresh failures, direct fail-to-pass transitions, newly unavailable checks and changed package revisions known in both runs. A skip never resolves a failure.

The report omits input paths, free-form messages, raw versions and identifiers. It retains coarse readings, selected service and session labels and status counts. Treat the resulting summary as private. VRAM measurements can miss startup peaks and the budget estimates use default settings. Neither an automated pass nor a matching baseline certifies physical compatibility.

Older v1 exports lack NVIDIA sleep backing-store or service enablement evidence. The comparison reclassifies those power-policy passes as skipped, or as requiring review when memory preservation was explicitly off. This changes the displayed counts without changing the source files. Repeat with the current checker before testing suspend.

## Input and exit rules

- Inputs must be current `nautical-hardware-v1` exports in plain UTF-8 `.json` files up to 256 KiB each. Unsupported schemas, duplicate keys, unknown check IDs, invalid fields, inconsistent counts and contradictory measurements are refused. Older GPU estimates may require fresh exports.
- Use regular files in a trusted local directory. Avoid network or cloud mounts, links, junctions and parent references. The script cannot identify the backing storage of a mapped drive. Output files must be new `.html` or `.txt` files. On POSIX they are created with owner-only permissions.
- Exit **0** means the report was generated and no automated failures were recorded. Warnings, skips and manual tests can remain. Exit **1** means a report was generated with at least one failed check in any run, including earlier runs. Exit **2** indicates invalid input or an output error.

## Idle resource budget (without local LLM)

After boot, close the browser and assistant windows and stop local inference. Check these limits on a settled desktop.

- Peak used RAM stays at or below 2,048 MiB.
- Every ten-second CPU average stays at or below 5%. No individual core reaches 100% for a sampling interval.
- One continuous `nautical-bar-metrics --watch` process averages at most 2% of one core.
- `nautical-ui` exits after the welcome screen and the last assistant window close.

## Fixture checks

```sh
python -ISB qa/qualification/test_qualify.py
python -ISB qa/qualification/test_idle.py
```

The tests use the checker's synthetic host fixture. They cover valid sessions, malformed input, comparison semantics, privacy, safe HTML and output-file protection. No live hardware or exported personal reports are needed.

## Sample idle resources and monitor settings

From the directory containing `idle.py`, run `python -ISB idle.py --seconds 60` as the signed-in desktop user. Leave the system idle with inference stopped. The script samples CPU counters once a second and estimates used memory as total minus available. It reports the busiest single logical CPU separately from the aggregate CPU peak. A short spike between samples may be missed. Compare runs with the same kernel, applications and display settings. The script reports observations without assigning a hardware pass.

For a monitor check, supply `--plan displays.json`. Use a local UTF-8 JSON object up to 64 KiB, with each connector listed once. Each value lists panel width, height, Hz, scale and Hyprland transform. This example checks an upside-down 4K panel and a portrait panel. Substitute the actual connector names and desired modes. Connector names appear in the result.

```json
{"DP-3":[3840,2160,160,1.5,2],"DP-4":[1920,1080,165,1,3]}
```

Run `python -ISB idle.py --seconds 1 --plan displays.json`. The checker reads active modes once from Hyprland without applying settings. Refresh tolerance is 0.25 Hz, so 164.955 Hz matches 165 Hz. Scale tolerance is 0.01. A quarter-turn can report either dimension order and must match the exact transform. Unlisted displays are ignored. Verify smoothness and adaptive sync separately. Exit 1 indicates a missing or mismatched output. Exit 2 indicates invalid arguments or unavailable monitor data.

The default output contains only requested display fields, kernel release and summary measurements. Use `--processes` to include process names, one-core CPU percentages, peak RSS, final readable PSS and top-level cgroup memory. RSS double-counts shared pages. PSS can be unavailable for other users. The sampler ignores processes that exit between readings. Review names before sharing a report. No arguments, cgroup paths, PIDs or usernames are exported.

Run `python -ISB idle.py --seconds 60 --gate` after closing the welcome screen. This includes process measurements, checks limits before rounding and exits 1 on a budget breach, incomplete per-core readings, missing or duplicate metrics helpers, or a recognized llama-server, vLLM or Nautical UI process at the end. Confirm the model is stopped separately. A renamed or short-lived process can escape detection. Inspect spikes and repeat after ruling out login activity.

## Check keyboard layout before authentication

Run `python -ISB idle.py --seconds 1 --keyboard` in Hyprland. Repeat after changing layouts. This optional check reads the main keyboard or a lone device. The result contains only a count, coarse layout labels (`us`, `arabic` or `other`) and available Caps Lock and Num Lock indicators. A null indicator means unknown. An ambiguous or unavailable active layout leaves other readings intact and returns 1. A reported layout is an observation at that instant. The login screen, terminal and text console can use different layouts.

For paired US and Arabic groups, use the shortcut selected during installation, usually **Alt + Shift**. Check the active label after each switch. Use harmless text to verify the keys and return to US before passwords. The early disk unlock prompt and text console use US for paired layouts.

If sudo rejects a password, stop retrying. Verify the intended layout and lock indicators in the affected session with harmless letters and punctuation in a blank editor. Never type a password into an editor or include credentials, account names, device listings or login logs in a report. On the installed system use `id -nG` privately to check for the expected `wheel` membership. This alone cannot establish permission. Allow any temporary lockout to clear and ask the system administrator to review persistent access failures. The helpers never try a password or invoke sudo.
