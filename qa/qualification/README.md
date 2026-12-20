# Compare Nautical hardware trials offline

Use `qualify.py` on Windows or Linux with Python 3.11 or newer. It compares one to six existing [hardware checker](../hardware/README.md) exports and creates a printable, private summary. The script stands alone and uses only the Python standard library. It never runs the checker, probes devices, starts a service or contacts a network.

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

The following command is a separate, manual step on Nautical. Use a regular terminal in the session being assessed. Choose a fresh filename for every capture because shell redirection replaces an existing file. Preserve live-session results before shutdown.

```sh
nautical-hardware-check --json > linux.json
```

- Capture the live ISO, installed Linux desktop, installed Linux LTS desktop and LTS text recovery separately. Use the [hardware checklist](../hardware/README.md) for manual checks. The script counts normal desktop evidence only when the primary session check passes.
- The default checker can request NVIDIA counters. `--no-gpu-query` skips that request. For optional inference testing, compare idle, load, a long response and the stopped state. Record the active provider separately. A CPU response leaves CUDA unverified.
- Stop on a recurring boot problem, blank display, GPU fault or failed resume. Keep the original disks disconnected while investigating.

## Read the comparison

A failure blocks acceptance for the affected check. Warnings need review. Skips can indicate unavailable evidence or a feature outside that session, such as the installed LTS kernel on live media. A dash means the check has no record. An asterisk marks a value or status that differs from A. The difference table counts fresh failures, direct fail-to-pass transitions, newly unavailable checks and changed package revisions known in both runs. A skip never resolves a failure.

The report omits input paths, free-form messages, raw versions and identifiers. It retains coarse readings, selected service and session labels and status counts. Treat the resulting summary as private. VRAM measurements can miss startup peaks and the budget estimates use default settings. Neither an automated pass nor a matching baseline certifies physical compatibility.

## Input and exit rules

- Inputs must be current `nautical-hardware-v1` exports in plain UTF-8 `.json` files up to 256 KiB each. Unsupported schemas, duplicate keys, unknown check IDs, invalid fields, inconsistent counts and contradictory measurements are refused. Older GPU estimates may require fresh exports.
- Use regular files in a trusted local directory. Avoid network or cloud mounts, links, junctions and parent references. The script cannot identify the backing storage of a mapped drive. Output files must be new `.html` or `.txt` files. On POSIX they are created with owner-only permissions.
- Exit **0** means the report was generated and no automated failures were recorded. Warnings, skips and manual tests can remain. Exit **1** means a report was generated with at least one failed check in any run, including earlier runs. Exit **2** indicates invalid input or an output error.

## Idle resource budget (without local LLM)

After boot with no browser tabs or local LLM running, verify desktop resource usage stays within budget:
- Total used RAM: `<= 2048 MiB` (`free -m` / `nautical diagnose --quick`)
- Total idle CPU: `<= 5%` average over 10 seconds
- Waybar metrics helper (`nautical-bar-metrics --watch`): single persistent process, `<= 2%` CPU (`ps -C python3 -o pid,pcpu,rss,args`)
- `nautical-ui`: exits cleanly when its window is closed (do not leave resident after `--welcome-once`)

## Fixture checks

```sh
python -ISB qa/qualification/test_qualify.py
```

The tests use the checker's synthetic host fixture. They cover valid sessions, malformed input, comparison semantics, privacy, safe HTML and output-file protection. No live hardware or exported personal reports are needed.

## Sample idle resources and monitor settings

Run `python -ISB idle.py --seconds 60` as the signed-in desktop user. Leave the system idle with inference stopped. The script samples CPU counters once a second and estimates used memory as total minus available. It reports the busiest single logical CPU separately from the aggregate CPU peak. A short spike between samples may be missed. Compare runs with the same kernel, applications and display settings. The script reports observations without assigning a hardware pass.

For a monitor check, supply `--plan displays.json`. Each key is a connector. Each value lists the panel width, height, Hz, scale and Hyprland transform. For example, `{"DP-1":[1920,1080,144,1,0]}`. It reads active modes once from Hyprland without applying settings. Refresh tolerance is 0.25 Hz. A rotated output can report either dimension order. Exit 1 means an expected display differed. Exit 2 indicates invalid arguments or unavailable monitor data. Unlisted displays are ignored. VRR state is informational. Verify smoothness and adaptive sync separately.

The default output contains only requested display fields, kernel release and summary measurements. Use `--processes` to include process names, one-core CPU percentages, peak RSS, final readable PSS and top-level cgroup memory. RSS double-counts shared pages. PSS can be unavailable for other users. The sampler ignores processes that exit between readings. Review names before sharing a report. No arguments, cgroup paths, PIDs or usernames are exported.

Run `python -ISB idle.py --seconds 60 --gate` on a settled Hyprland session after closing the welcome screen. This includes process measurements, evaluates the highest moving ten-second CPU average and peak used RAM against the limits above, and exits 1 if a budget is exceeded, a core reaches 100%, the metrics process disappears or duplicates, or the model or UI is still running at the end. Inspect spikes and repeat after ruling out login activity. This does not replace a physical hardware test.
