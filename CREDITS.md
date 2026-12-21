# Nautical OS — Credits, Attribution & Third-Party Notices

Nautical OS is an independent Arch Linux-based distribution. This file records third-party artwork, fonts, icons, cursors, and bundled software attributions carried in the repository and installed into `/usr/share/licenses/nautical-identity/CREDITS.md`.

---

## Visual Assets & Wallpapers

### Deep Space Minimal — Twilight Starfield (`nautical-twilight.jpg` & GRUB `background.png`)

- **Title:** Hubble image of MACS J0717 with mass overlay (`heic1215a`)
- **Source:** https://esahubble.org/images/heic1215a/
- **Credit (unaltered):** NASA, ESA, Harald Ebeling (University of Hawaii at Manoa) & Jean-Paul Kneib (LAM) — Source: ESA/Hubble
- **License:** Creative Commons Attribution 4.0 International (**CC BY 4.0**) per https://esahubble.org/copyright/ (see `LICENSES/CC-BY-4.0.txt`). Note: the 2012 Wikimedia Commons mirror lists Creative Commons Attribution 3.0 Unported (CC BY 3.0).
- **Non-endorsement notice:** Neither ESA, NASA, the Hubble Space Telescope project, nor the original authors endorse Nautical OS or its use of this image.
- **Documented modifications:**
  - Source file `heic1215a.jpg` (`4000 x 2246 px`, SHA-256 `4905ebff46079bcfd1347f514ee572b87a174aecbe3fc75cc79e4b69daac1edb`): center-cropped 7 px horizontally (`3 px` left, `4 px` right → `3993 x 2246 px` for exact 16:9) and Lanczos-scaled to `3840 x 2160 px` baseline RGB JPEG (`desktop/overlay/usr/share/nautical/wallpapers/nautical-twilight.jpg`, SHA-256 `e9e87c678e3f909a504752ee9876742b6acd67247339819b89984de31445027e`). No recoloring, compositing, or filtering applied to the desktop wallpaper.
  - GRUB boot backdrop (`art/grub-background.png`, rendered to `background.png` at `1920 x 1080 px`, SHA-256 `f403260f1c3f57c93b513f723df6ba82877d5a9f3520b49e5a5de6f29030584a`): Lanczos-downscaled 2× from the `3840 x 2160` starfield with a 36% `#080D16` dark readability scrim behind the GRUB boot menu.

### First Light

The installed Light theme uses the AI-generated Nautical sail illustration (`first-light.png`, 1672 × 941). The optional lighthouse artwork (`first-light-portrait.png`, 1024 × 1536) is available in the same wallpaper directory. The desktop scales these images to fit. The live environment retains the original daylight background.

### Deep Space Minimal — Light Daylight Counterpart (`nautical-light.svg`, `nautical-light.png`)

- **Provenance:** Original Nautical OS project artwork (clean pale-blue and silver daylight atmospheric horizon, generated locally for Nautical OS; license-free original project asset, no third-party restrictions).
- **Files:** `desktop/overlay/usr/share/nautical/wallpapers/nautical-light.svg` and `desktop/overlay/usr/share/nautical/wallpapers/nautical-light.png` (`3840 x 2160 px`, SHA-256 `feb20eb318570fbc55bf179ea7001d3ed4593a13e391f1b755155cabeccda1a8`).

---

## Third-Party Software, Fonts, Icons & Cursors

| Component | Upstream / Package | License | Notes |
|---|---|---|---|
| IBM Plex Sans & Arabic | `ttf-ibm-plex` (Arch `[extra]`) | OFL-1.1 | Primary UI and Arabic fallback typography; license installed via Arch package |
| CaskaydiaCove Nerd Font | `ttf-cascadia-code-nerd` (Arch `[extra]`) | OFL-1.1 | Monospace terminal and status bar glyphs; license installed via Arch package |
| Papirus Icon Theme | `papirus-icon-theme` (Arch `[extra]`) | GPL-3.0-or-later | Base `Papirus-Dark` / `Papirus-Light` icons; packaged by Arch with `/usr/share/licenses/papirus-icon-theme/` |
| Papirus Folders | `PapirusDevelopmentTeam/papirus-folders` `v1.14.0` | MIT | Applied offline during target image assembly (`nordic` for `Papirus-Dark`, `blue` for `Papirus-Light`); license at `/usr/share/licenses/nautical-desktop/papirus-folders/LICENSE` |
| Bibata-Modern-Ice Cursors | `ful1e5/Bibata_Cursor` `v2.0.7` | GPL-3.0-or-later | Packaged into signed local repo (`nautical-desktop`) with dereferenced regular files (`0755`/`0644`); license at `/usr/share/licenses/nautical-desktop/bibata/LICENSE` |
| Calamares Installer | `nautical-calamares` (`installer/package/PKGBUILD`) | GPL-3.0-or-later | Built with Nautical disk selection and label contrast patches |
| Whisper Base English Model | `nautical-voice-en` (`ggml-base.en.bin`) | MIT | License installed at `/usr/share/licenses/nautical-voice-en/WHISPER-LICENSE` |
| llama.cpp, GGML and the Vulkan backend | `llama-cpp`, `ggml`, `ggml-vulkan` | MIT | Arch packages for local inference |
| whisper.cpp | `whisper-cpp` | MIT | Offline speech recognition |
| eSpeak NG | `espeak-ng` | GPL-3.0-or-later | Offline speech synthesis |
| Inter & JetBrainsMono Nerd Font | `inter-font`, `ttf-jetbrains-mono-nerd` (Arch `[extra]`) | OFL-1.1 | Legacy/fallback font packages |
