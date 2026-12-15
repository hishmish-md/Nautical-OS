# Offline assistant session check

Run this optional smoke test from the repository root as a regular user on an installed Nautical system. It needs Python 3.10 or later and the system `libseccomp.so.2`. No Python packages, GPU or model are required.

```sh
python3 -I -B qa/assistant-session/smoke.py
python3 -I -B qa/assistant-session/smoke.py --binary /usr/bin/nautical --json
```

`--binary` must name a trusted local executable. Add `--report FILE` to create a new owner-only JSON file. An existing destination is refused. Results contain counts and fixed case IDs. Exit status 0 means every check passed, 1 means at least one check failed and 2 indicates a setup or report error.

The 45 checks include 17 independently worded guide questions, direct RAM and storage readings, package queries, service state, security report shape, project isolation, disabled history, a synthetic directory preview, local document validation, redaction, version filtering and an empty maintenance audit. A missing service or unavailable security reading can be valid. This suite checks the response shape and routing without rating the machine's security.

The runner creates a private tree under `/tmp` for HOME, XDG directories and disposable notes and manuals. It drops the caller's environment, keeps normal assistant defaults and system policy, and points inference at numeric loopback port zero. Before launching the CLI it blocks non-Unix socket creation with seccomp and verifies both IP families are denied. Local systemd IPC remains available. An unmatched question must reach the unavailable-model response. Guide examples are never executed. The runner uses the CLI's normal local read permissions, captures replies in memory and discards the temporary profile on exit.

This suite includes the “What information does…” phrasing missed by the package release 8 classifier. Use package release 9 or newer. A pass covers the named checks and wording only. It cannot establish model quality, behavior with a user's existing data, or coverage of every paraphrase.

Run the harness fixtures without calling Nautical from the repository root.

```sh
python3 -B -m unittest discover -s qa/assistant-session -p 'test_*.py'
```

The Linux-specific fixture checks socket isolation in a child process. Other platforms skip that fixture and refuse the live run.
