# Security policy

## Supported versions

Security fixes are applied to the latest version on the default branch.

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting feature for this
repository. Do not open a public issue containing exploit details, secrets, or
personal data.

Include a concise description, affected version, reproduction steps, impact,
and any suggested mitigation. Reports will be acknowledged as soon as
practical.

## Local data

The standalone Windows EXE stores `sessions.json` in `%LOCALAPPDATA%\liteVDM\state`. Running from source stores it beside the script. It can contain full
paths to locally installed programs. Restoring a desktop can launch those
programs under the current Windows account. Install in a private per-user
folder and restrict write access to the application, its Python environment
and its session files. Settings and logs can also contain private local data.
