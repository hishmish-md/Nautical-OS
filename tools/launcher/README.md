# Launch Nautical on Windows

Open **Launch Nautical** in File Explorer beside your local Release folder. If the shortcut is unavailable, start the corresponding file inside Release. Keep this folder on the prepared PC, outside cloud sync directories. Run one session at a time.

![Four launch choices on the prepared Windows PC](../../docs/images/windows-launch.png)

| Menu choice | What to expect |
| --- | --- |
| Start preview | Use the login shown in the launch window. The offline desktop resets on shutdown. |
| Open installer | Try the Complete installer with one blank virtual disk. Restarting discards the installation. |
| Open practice | Review free space before creating a separate desktop. Your files and settings persist in a virtual disk inside NauticalBuilder in WSL. |
| Choose model | Use L or F for a temporary Light or Full GPU session. Type `/quit` to release the model. |

Leave the launch window open. Use **Power Off** inside the desktop and wait for the session to finish. Forcing a close can damage a practice disk. Back up important files separately.

Use **Verify release** for a routine check of the inventory and both ISO signatures on this PC. The menu checks file locations and availability. It cannot authenticate its own contents. If you suspect changes, use the [independent verifier](../owner/README.md) from a trusted checkout first.

## Rebuild the shortcut

Package `launcher.py` as `Details/Workspace/Launcher.py` inside the signed release folder and sign it with the release manifest. Launch it on the prepared Windows PC with Python 3.11 or later and no extra arguments.

```powershell
pythonw -ISB Details\Workspace\Launcher.py
```

The menu derives the release root strictly from its own fixed location (`Release/Details/Workspace/Launcher.py`) and refuses to start outside Windows, with extra command line arguments, or from another directory structure.

## Fixed allowlist

Every button and footer link opens one fixed local destination inside the verified release root via `os.startfile` on explicit user click only.

- Primary action — `Try Nautical.cmd` (temporary desktop, credentials shown in its launch terminal, changes discarded on exit)
- Secondary actions — `Open Installer.cmd`, `Details/Workspace/Practice Nautical.cmd`, and `Details/Workspace/GPU Console.cmd`
- Footer links — `Start Here.html`, `Nautical Tour.html`, the release root folder in File Explorer, and `Verify Release.cmd`

## Safety boundaries

- Standard library only (`tkinter` and core modules), zero writes, zero network calls, zero timers beyond normal GUI layout handling, and no shell or WSL command composition.
- Never reads, logs, embeds, or passes `VM login.txt` or any credential data.
- Re-checks local path syntax, regular files, real directories, and absence of links, reparse points, and offline placeholders before every launch.
- Folder authentication stays with `Verify Release.cmd` and `verify_contents.py`.

## Synthetic tests

Run the unit tests without opening any GUI or launching external targets.

```powershell
python -ISB -m unittest discover -s tools/launcher -v
```
