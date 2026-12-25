# Pitwall roadmap

Pitwall has three parts, and each one works today: the season tracker (v0.1.0), live timing with the track map (v0.2.0), and the strategy game (v0.3.0). This page lists open work only. Each item says if it will happen.

## State of the release

| Item | State |
|---|---|
| PyPI release | Not planned now. Version 0.5.0 is complete, and users start it from GitHub. The name `pitwall` belongs to another project, so the package name is `pitwall-f1`. A release stays possible, and `ship/release-checklist.md` lists its steps. Do not push the tag `v0.5.0` before the first steps of this list, because the tag starts the release workflow. |
| Check at a real live session | Open. The [live checklist](ship/live-validation-checklist.md) lists the manual checks at a real session on the free feed. The unattended recorder for the free feed is `scripts/schedule_feed_recorder.py`. Run `uv run python scripts/schedule_feed_refresh.py install` one time. A launchd job then installs the recorder jobs every 3 hours, so no person runs `install` before a race weekend. The next live sessions are in the 2027 season. |

## Near term

- **Live strategy game.** Today the game plays on a recorded session. A plan before the start conflicts with the way the live screen finds a session and loads its first data. The game needs a design for that first.
- **New recordings with all drivers.** The track map shows each car of a recorded session. `scripts/capture_openf1_session.py` captures a session and records each gap in its manifest. A procedure that makes the demo recording again each season does not exist yet.

## Later, if the project grows

- **Tyre degradation for each stint, and undercut and overcut hints** in the strategy game. This needs a source of degradation data.
- **Sector colors and mini-sector times** in the live tower, if OpenF1 gives them reliably.
- **Themes** other than the team colors.
- **World Endurance Championship (WEC)**, after the F1 parts are stable. The first step is a reliable data source. Endurance sessions have more than one class, so they need a model of their own. F1 stays the reference.

## Not planned

- **A layout below 80×24.** Pitwall is for a standard terminal. The fixed split is a design decision.
- **The speed of the official feeds.** Pitwall reads the official live feed of F1. It shows the age of its data and does not hide the delay.
- **A mobile or graphical version.** Pitwall is a terminal program on purpose.

## Code follow-ups

- **One module for the shared parse error.** `DataParseError` is a subclass of `JolpicaError`, and the OpenF1 code uses it too. `OpenF1DataError` joins the two families of errors. A module for the shared error makes the families separate. No user sees the difference.
