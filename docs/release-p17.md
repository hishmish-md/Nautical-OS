# Nautical Desktop · Preview 17 · 0.1.0-23

**Private prerelease for x86-64 UEFI.** This revision adds [Waterfox 6.7.10](https://github.com/BrowserWorks/Waterfox/tree/6.7.10) alongside Firefox on the installed system. After installation, open the launcher and search for **Waterfox**. The live session uses Firefox. Press **Super+Shift+S** to snip a region.

| Hyprland shortcut | Action |
| --- | --- |
| **Super+Shift+S** or **Print** | Drag to select a region. Press **Esc** to cancel. |
| **Shift+Print** | Capture the desktop. |
| **Super+Print** | Capture the focused window. |

The capture goes to the clipboard and, by default, to `~/Pictures/Screenshots`. Existing users can [enable the shortcut without reinstalling](https://github.com/hishmish-md/Nautical/blob/v0.1.0-preview.17.23/desktop/README.md#snip-a-region-in-hyprland).

## Download and verify

Download **all uploaded release assets** into one empty folder on a filesystem that supports files larger than 4 GiB. Allow space for both the parts and assembled ISO. GitHub's automatic source archives contain no bootable image. Each numbered part belongs to this build only.

Open Bash on Linux or Git Bash on Windows in that folder. Run `gpg --show-keys --fingerprint nautical.gpg`. Verify that the keyring contains only the expected builder key. Compare its full fingerprint with an independently trusted copy before continuing.

```text
6B8C60CC7160056619ED750CE2E11BBAD7624097
```

```bash
(
  set -eC
  export LC_ALL=C
  iso=nautical-0.1.0-desktop-x86_64.iso
  gpgv --keyring "$PWD/nautical.gpg" SHA256SUMS.sig SHA256SUMS
  cat "$iso".part-[0-9][0-9] > "$iso"
  sha256sum --check --strict SHA256SUMS
  gpgv --keyring "$PWD/nautical.gpg" "$iso.sig" "$iso"
  echo "Verified $iso"
)
```

Proceed only if both signatures and all hashes pass and the final line confirms verification. If any step fails, stop and retry from a fresh folder. Use only the assembled `.iso` as boot media. Never flash individual parts.

## Existing Preview 17 installs

Run `fastfetch` in a new account to see the Nautical star. For a previous installation, download `nautical-logo.txt` and its signature. Check the builder key as above. Preview the star without changing your settings.

```bash
gpgv --keyring "$PWD/nautical.gpg" nautical-logo.txt.sig nautical-logo.txt &&
  fastfetch --file "$PWD/nautical-logo.txt"
```

The original P17 profile reads `~/.config/fastfetch/logo.txt`. To keep the new star, back up that file and replace it with the verified `nautical-logo.txt`. A custom profile may use another path.

To add only Waterfox, download `nautical-waterfox-0.1.0-23-x86_64.pkg.tar.zst`, its adjacent `.sig` and `nautical.gpg`. Check the builder fingerprint as above. Run these commands from the download folder on Nautical. Review the transaction before confirming it.

```bash
pkg=nautical-waterfox-0.1.0-23-x86_64.pkg.tar.zst
gpgv --keyring "$PWD/nautical.gpg" "$pkg.sig" "$pkg" && sudo pacman -U "./$pkg"
```

Waterfox is managed by the signed Nautical package. Install newer packages for browser fixes. This package alone leaves desktop shortcuts unchanged.

## First boot

- **The installer erases the entire selected drive.** Start in a disposable UEFI VM with Secure Boot off and a blank virtual disk of at least 35 GiB. Before a physical install, verify independent backups, isolate the intended drive and confirm its identity on the last screen.
- Offline setup offers Btrfs with optional LUKS2. EFI and `/boot` remain unencrypted. Choose **No model** to skip the suggestion, or **Light** or **Full** to download later. The ISO carries no GGUF weights.
- **Before browsing on NVIDIA**, review the [decoder compatibility setting](https://github.com/hishmish-md/Nautical/blob/v0.1.0-preview.17.23/desktop/overlay/etc/skel/.config/hypr/hyprland.lua). Hyprland can set `MOZ_DISABLE_RDD_SANDBOX=1` for Firefox. The Waterfox launcher clears this variable. To preserve decoder isolation across the installed session, run `mkdir -p ~/.config/nautical && touch ~/.config/nautical/disable-nvidia-vaapi` and reboot before opening Firefox. Hardware video decoding may be unavailable.

## Optional hardware report

After verifying the release files, copy `checks.tar.gz` to your Nautical home folder. Run `tar -xzf checks.tar.gz` in a fresh directory and then `bash checks/collect.sh` in the installed desktop as your regular user. The collector assumes the original DP-3 and DP-4 monitor plan in `checks/displays.json`. Other layouts can fail that comparison. Reports stay local. Review them for private details before sharing.

## Build and verification

The [image source](https://github.com/hishmish-md/Nautical/tree/bba068ec91214ddd807b0df191bc715e6c06b02a) identifies the exact build. The release tag also includes the final documentation and screenshots.

The ISO is 6,084,483,072 bytes. Download parts `00` through `03`. The assembled ISO SHA-256 is

```text
32f5f393f41b1a8a047b8eb311f32454868c909e93cad319f631520167ec6df8
```

- All 112 tests and the art checks passed. The builder verified the ISO, package signatures and install payload. Git Bash on Windows reassembled the four parts and verified both signatures and all 21 checksums.
- In an offline UEFI VM, the graphical installer completed on a blank 128 GiB virtual disk with plain Btrfs and No Model. With the ISO removed, the installed system reached Hyprland and passed 5/5 quick checks with zero failed system or user units.
- The installed Fastfetch displayed the navigation star. Super+Shift+S saved a PNG identical to the clipboard. Waterfox launched from the app menu and displayed the offline handbook. Its first-run online release notes need a network connection. The assistant reported disk space without a model.

## Scope

The [physical test report](https://github.com/hishmish-md/Nautical/blob/v0.1.0-preview.17.23/docs/preview17-hardware.md) covers **0.1.0-21**. Repeat the install, browser launch, snipping, LTS boot, snapshot boot and suspend checks on **0.1.0-23** before relying on this revision on hardware. Keep this preview private pending the source, notices and redistribution review. See [Waterfox's terms](https://www.waterfox.com/docs/policies/terms/).
