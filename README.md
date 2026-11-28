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
- Python 3.10 or newer

## Install and run

```powershell
py -3.10 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python vdm.py
```

Alternatively, after installing the dependencies, run `vdm.cmd`.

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

Volume down switches to the previous desktop and volume up switches to the next.
Press both together to open Task View. This setting uses Windows volume-key
events, including those from keyboards and headsets. To restore normal volume
control, set `jabra_buttons` to `false` in `settings.json` and restart liteVDM.

## Keep actions on the current desktop

At startup, VDM sets Windows' taskbar and Alt+Tab window lists to **Only on
the desktop I'm using**. Clicking File Explorer on the taskbar therefore uses
the current desktop's windows instead of selecting an Explorer window on a
different desktop. These are per-user Windows settings and remain set after
VDM exits. Desktop previews, Win+Ctrl+Arrow and Jabra desktop buttons still
switch desktops deliberately. Apps pinned to all desktops remain visible.

VDM also checks a window's desktop before restoring focus after a context
menu, so moving a window elsewhere cannot pull you along when the menu closes.

To manage the taskbar/Alt+Tab scope yourself, set `local_task_switching` to
`false` in `settings.json`, restart VDM, then choose your preferred settings
under **Windows Settings → System → Multitasking → Desktops**. This does not
override individual applications that deliberately activate their own windows
on other desktops.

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

VDM launches only executable paths recorded from the current user's open
windows, and only when the user double-clicks a desktop preview to restore its
saved apps. Treat `sessions.json` as private local data and do not share it.

Please report suspected vulnerabilities privately as described in
[`SECURITY.md`](SECURITY.md).

## License

MIT. See [`LICENSE`](LICENSE).
