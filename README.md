# liteVDM

A lightweight virtual desktop manager for Windows 10 and Windows 11.

![liteVDM desktop strip](docs/vdm-screenshot.png)

VDM provides a small, always-on-top strip of live desktop previews. Use it to switch desktops, move windows between them, create or close desktops, and restore apps saved for each desktop.

## Features

- Live preview pane for each Windows virtual desktop
- One-click desktop switching
- Context menus for moving one window or every window from another desktop
- Double-click restore for apps previously open on a desktop
- Middle-click desktop removal and a button for creating desktops
- Automatic local session snapshots
- Pin an app's windows across all desktops
- Optional auto focus: follow a desktop that starts showing activity

## Requirements

- Windows 10 or Windows 11
- Python 3.11 or newer at a current security patch level. Tested on Python 3.12.16.

## Install and run

Use a per-user folder such as `%LOCALAPPDATA%\liteVDM\app` or a checkout where
only your account and trusted administrators can change files.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\vdm.cmd
```

The launcher uses the checkout's `.venv` first, then an activated virtual
environment, then the Windows Python launcher. To run with a console, use
`.\.venv\Scripts\python.exe vdm.py`.

## Controls

| Input | Action |
| --- | --- |
| Left-click a preview | Switch to that desktop |
| Double-click a preview | Restore its saved apps |
| Right-click a preview | Move windows to it or close it |
| Middle-click a preview | Close that desktop |
| Drag the strip | Move the manager |
| Click `+` | Create a desktop |
| Right-click → Settings | Toggle options (highlight active desktop, auto focus) |

## Keep actions on the current desktop

A normal taskbar app click uses a window on the desktop where you clicked.
If a new window opens there, the app's other windows stay in place. For a
single-instance app that reactivates a window elsewhere, liteVDM brings that
window to the desktop you clicked from. If the app only flashes its button,
liteVDM gives it 1.5 seconds to open locally, then brings its topmost matching
window across. Further keyboard or mouse input cancels the pending action.

At startup, liteVDM sets the Windows taskbar and Alt+Tab lists to **Only on the
desktop I'm using**. On OpenTaskbar, also enable **Only windows on this
desktop** in its own settings. liteVDM recognises standard Windows taskbar app
buttons with an application ID and OpenTaskbar's app buttons. It uses the
Windows app ID or the executable recorded in the pin to identify the selected
app. Modified clicks, Task View and desktop navigation keep their usual actions.

Windows can refuse a move, for example for a protected window. If an app
switches desktops itself, there can be a brief switch before its window is
brought back. An unidentified button is left to the taskbar.

To use Windows' own behaviour, set `local_task_switching` to `false` in
`settings.json` and restart liteVDM. The per-user Windows filters remain at
their last setting. You can change them under **Windows Settings → System →
Multitasking → Desktops**.

## Auto focus

Off by default. When enabled from **Right-click → Settings → Auto focus active desktop**, VDM watches the windows on the desktops you are *not* looking at and switches to one that starts doing real work — a build, a long-running command, anything producing sustained output.

A desktop you are not on cannot be captured, so activity is measured from signals that are readable anyway: how much CPU each window's process burns, and how often its title changes. Ordinary background chatter scores well below the threshold.

It is deliberately hard to provoke, because an unrequested desktop switch is worse than a late one:

- it never switches while you are typing or clicking (only after a few seconds of input idle),
- the same desktop must stay busy for two consecutive polls before it wins,
- a cooldown prevents it from bouncing between desktops.

Thresholds live in the config block at the top of `vdm.py` (`AUTO_FOCUS_*`).

## Local data and privacy

VDM writes `sessions.json`, `settings.json` and `vdm.log` beside the script. Sessions contain full executable paths for apps saved on each desktop; settings store UI preferences. All are intentionally ignored by Git. Delete any of them at any time to reset; VDM will recreate them when needed.

## Troubleshooting

VDM normally runs under `pythonw`, which has no console, so failures are written to `vdm.log` beside the script rather than printed. If an action appears to do nothing, check the tail of that file — closing a desktop, moving a window and launching an app all log what they attempted and why they stopped.

No telemetry or network service is used.

## Security

Double-clicking a desktop preview can launch programs listed in `sessions.json`
with your Windows permissions. Protect the application folder and its saved
sessions from changes by other users.

Please report suspected vulnerabilities privately as described in
[`SECURITY.md`](SECURITY.md).

## License

MIT. See [`LICENSE`](LICENSE).
