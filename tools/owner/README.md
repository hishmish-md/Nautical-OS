# Check a private Nautical delivery

Use Python 3.11 or later and an installed `gpgv`. The checker also recognizes the copy bundled with Git for Windows. It runs offline without importing a key. On Windows, `py -3` can replace `python`.

## Verify before opening the release

Use a trusted copy of `verify_contents.py`, obtained separately or authenticated independently. Get the **full 40-digit signing fingerprint** from a trusted source outside the release folder. A fingerprint printed inside that same folder cannot establish trust.

Run this from the trusted repository root. Replace `TRUSTED_FINGERPRINT` and the quoted folder name.

```sh
python -ISB tools/owner/verify_contents.py verify --folder "Nautical Release" --fingerprint TRUSTED_FINGERPRINT
```

The checker authenticates `Contents.json.sig` with `./nautical.gpg` and requires one matching signer. It then compares the local file list and byte counts and streams SHA-256 for each listed file, including both ISOs. Allow time for a full read. Verification opens no output files. Exit 0 means the requested checks passed, 1 means verification failed and 2 means the command arguments were invalid.

- Add `--quick` for a preliminary check. It checks both ISO sizes while skipping the contents of both ISO payloads. Every other listed file is hashed. A same-size change to an ISO can go undetected in quick mode.
- **Keep `VM login.txt` private.** Its contents are never opened, hashed or authenticated. It may be removed from the folder. The manifest and its detached signature are the only other exclusions.
- Use [verify_media.py](../verify_media.py) separately for the detached signatures on the actual ISO bytes. The folder check authenticates the signed list of file hashes. It does not run each helper or validate each individual detached signature.

For example, use the actual ISO filenames from the signed list.

```sh
python -ISB tools/verify_media.py --fingerprint TRUSTED_FINGERPRINT "Nautical Release/nautical-0.1.0-desktop-x86_64.iso" "Nautical Release/nautical-0.1.0-complete-x86_64.iso"
```

## Prepare the folder

Work in a fully downloaded, private local directory. Keep it unchanged during each operation. Avoid cloud and network drives, concurrent writers, links, junctions and parent references. The checker cannot detect every mapped drive. Review every file for sensitive content before packaging. Filename checks cannot detect a secret inside an ordinary document.

- Include matching original Desktop and Complete ISO names, each with `.sig` and `.sha256` siblings. Include `nautical.gpg`, `nautical-builder.asc`, `signing-fingerprint.txt`, `Try Nautical.cmd` and `Open Installer.cmd`.
- Include `Start Here.html`, `verified.json`, `verify_media.py` and `verify_contents.py`, each with its detached `.sig`.
- Optional extras are `Nautical Tour.html`, `Build Results.html`, `Verify Release.cmd` and `Read Me.txt`. Named helpers can also have `.sig` siblings.
- Optional source consists of `Source/Revision.txt` together with `Source/Nautical-source-abcdef0.tar`, replacing `abcdef0` with seven lowercase hexadecimal revision digits. An optional detached signature uses the identical archive name plus `.sig`.
- Optional `Details/` accepts public TXT, MD, PDF, JSON, HTML, CSV, ASC, SIG, SHA256, PY, TOML, PNG, patch, diff and license files. Use simple ASCII names, up to four subdirectory levels inside Details, 96 characters per component and 225 per relative path. Keep the release within 2,048 listed files.
- The optional `Details/Workspace/Practice Guide.md` may stand alone. Only `Details/Workspace/Practice Nautical.cmd` and `Details/Workspace/GPU Console.cmd` are allowed as command files under Details. Include either, both or neither. Each launcher requires its own nonempty detached signature beside it (`Practice Nautical.cmd.sig` or `GPU Console.cmd.sig`). Full and quick checks hash each included launcher and signature against the signed manifest.
- An optional [Windows launch menu](../launcher/README.md) uses `Details/Workspace/Launcher.py` and `Details/Workspace/Nautical.ico`. Both require detached signatures when present. Use the current companion verifier for deliveries with this icon. A local Windows shortcut outside the delivery remains separate. Check its target before use.

```sh
python -ISB tools/owner/verify_contents.py create --folder "Nautical Release"
```

For a previously verified pair in an unchanged staging folder, the following variant first authenticates `verified.json.sig` against the independent signer. It checks the image pair, version, filenames, sizes and checksum records and reuses only the two signed ISO digests. It cannot detect replacement ISO bytes of the same size.

```sh
python -ISB tools/owner/verify_contents.py create --folder "Nautical Release" --use-verified --fingerprint TRUSTED_FINGERPRINT
```

Creation writes a new `Contents.json` and refuses to replace an existing manifest or signature. Schema 1 uses sorted forward-slash paths, byte counts, lowercase SHA-256, ASCII JSON and a final line feed. It includes no timestamps or machine paths. Have the release signer produce `Contents.json.sig` over those exact bytes, then run full verification.

## Prepare the Windows verification button

On the trusted checkout, generate the optional command before signing the inventory. Copy the two verifier scripts byte for byte from the same checkout with LF line endings. Choose a matching Python installation under Program Files. The default uses Python 3.15.

```powershell
python -ISB tools/owner/render_windows.py --fingerprint TRUSTED_FINGERPRINT --output "Nautical Release\Verify Release.cmd"
```

The command checks the pinned scripts, the signed inventory and both full image signatures and checksums. It refuses an existing output path during generation. If you suspect tampering, use the independent procedure above.

## Synthetic tests

```sh
python -ISB -m unittest discover -s tools/owner
```

The fixtures use disposable files and simulated `gpgv` responses. Real release signatures and media need a separate end-to-end check.
