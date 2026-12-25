# Security

Pitwall is a terminal app that runs on your own computer. The project runs no server.

## Supported versions

Only the newest code of the branch `main` gets security corrections. The start command in the README takes this code. Look for the problem in it before you report it.

## Report a security problem

Do not put the details of a security problem in a public issue.

1. Open the [security page](https://github.com/Elessar617/Pitwall/security) of the repository. If it shows the button "Report a vulnerability", use this button and stop here. That report is private.
2. If the page does not show the button, open an [issue](https://github.com/Elessar617/Pitwall/issues/new). Write only that you have a security report.
3. The maintainer then opens a draft security advisory on GitHub and adds you to it. The draft is private, so write the details there.

Name the output of `pitwall --version`, your operating system, and the steps that show the problem.

## Limits that Pitwall keeps

A way to break one of these limits is a security problem.

- Pitwall has no login. It never asks for a password, an API key or a token.
- The app connects to two hosts, both over HTTPS. `api.jolpi.ca` gives the season data. `livetiming.formula1.com` gives the live data, and the app connects to it only with `--live`.
- The app removes control characters, except tab and line feed, from network text before it shows the text. Thus a server cannot send a command to your terminal.
- The app keeps its data in one database file in your user cache folder. The option `--db-path PATH` sets another file.
- The app writes one more file only when you ask for it. The command `Screenshot` of the command palette (Ctrl+P) saves a picture of the screen in your downloads folder.
- The app installs no background job. On macOS, two scripts for contributors install launchd jobs: `scripts/schedule_feed_recorder.py` and `scripts/schedule_feed_refresh.py`. They do this only after you run their command `install` or `selftest`. The package does not hold these scripts.

## For contributors

- Do not commit a password, an API key or a token. Pitwall and its tests need none.
- The release workflow holds no PyPI password and no PyPI token. `ship/release-checklist.md` tells how the upload works.
