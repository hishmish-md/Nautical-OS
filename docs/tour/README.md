# Nautical desktop tour

Build a portable, offline HTML tour from approved captures of an installed guest. The renderer uses Python 3.10 or later and its standard library. The output contains the selected PNGs, layout, navigation and icons. No web server, downloads or extra folders are needed to view it.

## Build

Run these commands from the repository root. Use ``python3`` where that is the Python executable.

```sh
python -B docs/tour/render.py --input tour.json --check
python -B docs/tour/render.py --input tour.json --output "Nautical Tour.html"
```

The output directory must already exist. An existing page is preserved unless you add ``--force``. Validation or rendering errors leave an existing output untouched. On Unix, creating a new file without ``--force`` uses an exclusive hard link, so render on a filesystem with hard-link support, then copy the finished HTML to removable media.

## Manifest

Use a UTF-8 JSON file beside the folder of approved captures. Author each field in English. The example illustrates the format and requires a real, reviewed capture at the indicated path.

```json
{
  "schema": 1,
  "title": "Explore Nautical",
  "intro": "Follow the tour in order or choose a chapter.",
  "slides": [
    {
      "chapter": "First steps",
      "title": "Start with the welcome screen",
      "image": "screens/welcome.png",
      "alt": "The Welcome page has a navigation column on the left and setup choices on the right.",
      "caption": "Choose a setup task or continue to the assistant.",
      "notes": [
        "Use Welcome in the sidebar to return to this guide."
      ]
    }
  ]
}
```

Keep each text value on one line. Only ``notes`` is optional. The renderer rejects unknown keys, duplicate keys, unsupported schemas, hidden controls and repeated chapters that are out of order.

| Field | Limit or convention |
| --- | --- |
| ``title``, ``intro`` | 90 and 240 characters |
| ``slides`` | 1–36 in reading order |
| ``chapter`` | 48 characters. Group a chapter's slides together with identical spelling. |
| Slide ``title`` | 100 characters. Short headings fit best. |
| ``image`` | Relative PNG path below the manifest folder. Use forward slashes and ASCII letters, digits, spaces, dots, underscores or hyphens. Begin each path component with a letter or digit. |
| ``alt`` | Up to 400 characters describing what the screenshot shows for a reader who cannot see it |
| ``caption`` | Up to 800 characters explaining the task or decision, ideally one or two sentences |
| ``notes`` | Up to four short annotations of at most 180 characters each |

Keep the manifest below 256 KiB. Each PNG may be up to 16 MiB and 20 megapixels, with a maximum of 8192 pixels along either edge. Combined limits are 96 MiB and 128 megapixels. Reusing a capture counts each time. Keep the input folder stable during generation. Absolute paths, traversal, symbolic links, Windows junctions, alternate data streams, animated PNGs and trailing bytes are rejected.

**Review the visible pixels and text before sharing.** Use a clean guest. Keep usernames, credentials, notifications, private paths, identifiers and unrelated windows out of the captures. The PNG reader strips embedded text, timestamps, EXIF and custom color profiles. It does not inspect or redact the visible screen. Use ordinary sRGB captures and check color in the rendered page. The generated file embeds every approved image at its original resolution. Distribute only the reviewed HTML.

## Using the tour

Open the HTML in a modern browser. Choose a chapter, use the thumbnail strip or select Next. Select a screenshot or **Full image** to expand it. **Actual size** switches between a fitted view and native pixels. At actual size, scroll or use the arrow keys to pan. The Twilight toggle starts from the browser's preferred color scheme. The page uses no browser storage, clipboard, network requests or external navigation.

| Key | Action |
| --- | --- |
| Left or right arrow | Move one slide or navigate the thumbnail strip |
| Home or End | Jump to the first or last slide |
| F | Open the full image |
| Z | Toggle actual size in the image dialog |
| ? | Show keyboard shortcuts |
| Esc | Close a dialog |
| Tab or Shift+Tab | Move among controls |

The chapter menu keeps its native keyboard behavior. Without JavaScript the page presents the slides in reading order. Printing includes all slides. Styles and scripts are covered by content hashes in the page's security policy. Regenerate the page after editing source files.

## Verification

```sh
python -B -m unittest discover -s docs/tour -v
```

The tests create temporary synthetic PNGs and manifests. Link-specific checks are conditional on platform support. Before distribution, review the final artifact offline in both themes, check every slide against its source, try keyboard and narrow-screen navigation, and inspect a full-size image.
