# Review an AUR recipe

A PKGBUILD is a community-maintained shell script. Workbench can display one
as text and compare it later. It never sources, builds or installs the
recipe. Use a local terminal as a regular user. Requests require a connection
to the AUR. The rest of Workbench can run offline.

## Save one comparison copy

Replace `example` with the package base name. Use the same name for both
requests, including packages that produce several binary packages.

```sh
nautical-workbench aur review --opt-in --save example
```

1. Read the numbered text. Review the maintainer, source locations, checksums,
   commands and referenced files. Backslashes appear doubled. Control and
   non-ASCII characters appear as escapes.
2. Type `SAVE example` with the exact name to save that text. Press Enter
   alone to cancel. Without `--save`, review only displays the text.
3. Keep the copy private. Workbench creates
   `~/.config/nautical-workbench/aur-baselines/example.txt` with mode `0600`
   in a `0700` directory. A configured `XDG_CONFIG_HOME` replaces `~/.config`.
   The file includes a short header and the escaped text without line numbers.

## Compare a later version

```sh
nautical-workbench aur diff --opt-in example
```

Workbench checks the local copy before contacting the AUR. A `-` line gives
the old line number. A `+` line gives the new one. It also reports a change to
the final newline. If a comparison would need more than one million table
cells, the entire changed section appears as one replacement block.

A match says only that the PKGBUILD text matches your local copy. A user can
edit that copy. The comparison cannot authenticate it, verify sources, or
cover patches, installation hooks, changes in dependencies or other files.
Review those separately. Both changed and unchanged results return success.

A saved copy stays in place until you move it yourself. To start over, move
the specific file to a private archive, then repeat the first command.
If Workbench reports unsafe storage, inspect ownership, permissions and
links. It refuses redirected directories, linked files and public baselines.

## Control network consent

`--opt-in` permits one request. To remember consent, run
`nautical-workbench aur opt-in`. Check it with `nautical-workbench aur status`.
Use `nautical-workbench aur opt-out` to remove the `aur-opt-in` marker without
deleting saved comparisons.

Review and diff accept one base name of 1–64 characters. Start with a
lowercase ASCII letter or digit. Further characters may also include
`@._+-`. Consecutive dots are refused. The only source is
`https://aur.archlinux.org/cgit/aur.git/plain/PKGBUILD?h=<name>`.
Workbench uses the system curl with no user configuration, redirects or
proxies. It requires HTTPS with TLS 1.2 or newer and a direct HTTP 200
response. Limits are 10 seconds to connect, 20 seconds total, 256 KiB and
16,384 lines of UTF-8. Pipes, SSH sessions and root requests are refused.
