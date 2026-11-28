# liteVDM

A floating workspace switcher for Windows and Linux X11.

**[Download liteVDM for Windows or Linux](https://xak1234.github.io/liteVDM/)** · [Release assets and SHA-256 checksums](https://github.com/xak1234/liteVDM/releases/latest)

| Download | System | Run |
| --- | --- | --- |
| `liteVDM-windows-x64.exe` | Windows 10/11 x64 | Double-click the standalone EXE. Python is bundled. |
| `liteVDM-linux-x86_64` | 64-bit x86 Linux, glibc 2.35+, libX11, EWMH-compatible X11 session | Run `chmod +x liteVDM-linux-x86_64`, then `./liteVDM-linux-x86_64`. |

## Linux edition

The native X11 strip displays a small layout of the windows on each workspace.
Click a workspace to switch to it. Right-click another workspace to move the
active window there while keeping your current workspace on screen. Use the
mouse wheel to switch, drag the grip to reposition the strip, or click the
cross to quit. The plus button adds a workspace. Middle-clicking the last
workspace removes it when the window manager permits changing the count.

The Linux edition requires an X11 login session and uses the window manager's
workspace protocol. Windows-specific features such as session restore and
taskbar activation handling are available in the Windows edition.

## Windows edition

![liteVDM desktop strip](docs/vdm-screenshot.png)

VDM provides a small, always-on-top strip of live desktop previews. Use it to switch desktops, move windows between them, create or close desktops, and restore apps saved for each desktop.

### Features

- Live preview pane for each Windows virtual desktop
- One-click desktop switching
- Context menus for moving one window or every window from another desktop
- Double-click restore for apps previously open on a desktop
- Middle-click desktop removal and a button for creating desktops
- Automatic local session snapshots
- Pin an app's windows across all desktops
- Optional auto focus: follow a desktop that starts showing activity

### Requirements for running from source

- Windows 10 or Windows 11
- Python 3.11 or newer at a current security patch level. Tested on Python 3.12.16.

### Install and run from source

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

Windows 1.0.1 handles taskbar clicks on a dedicated thread, so opening the first
Chrome window on a desktop can run alongside the preview strip.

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

The Windows EXE writes `sessions.json`, `settings.json` and `vdm.log` under `%LOCALAPPDATA%\liteVDM\state`. Running from source writes them beside the script. Sessions contain full executable paths for apps saved on each desktop; settings store UI preferences. All are intentionally ignored by Git. Delete any of them at any time to reset; VDM will recreate them when needed.

## Troubleshooting

VDM normally runs under `pythonw`, which has no console, so failures are written to `vdm.log` beside the script rather than printed. If an action appears to do nothing, check the tail of that file — closing a desktop, moving a window and launching an app all log what they attempted and why they stopped.

No telemetry or network service is used.

## Security

Double-clicking a desktop preview can launch programs listed in `sessions.json`
with your Windows permissions. Protect the application folder and its saved
sessions from changes by other users.

Please report suspected vulnerabilities privately as described in
[`SECURITY.md`](SECURITY.md).

## Building the downloads

The Windows release uses x64 Python 3.12 and PyInstaller. From the project
folder in a dedicated build environment, run

```powershell
python -m pip install -r requirements.txt pyinstaller==6.22.3
.\packaging\build-windows.ps1 -Python (Get-Command python).Source
(Start-Process .\dist\liteVDM-windows-x64.exe -ArgumentList '--self-test' -PassThru -Wait).ExitCode
```

The self-test returns `0` after checking desktop enumeration, taskbar
notifications, UI Automation and thumbnail rendering in a Windows desktop
session. Run the source tests with `python -m unittest discover`.

On x86-64 Linux, install a C compiler, Make and the libX11 development
headers, then run `make -C linux`. The binary is written to
`dist/liteVDM-linux-x86_64`. The Linux workflow runs
`bash linux/test-x11.sh dist/liteVDM-linux-x86_64` with Xvfb, Openbox,
wmctrl, xdotool and X11 utilities. It checks workspace switching, moving an
active window, adding and removing a workspace, and closing the strip.

## License

MIT. See [`LICENSE`](LICENSE).
