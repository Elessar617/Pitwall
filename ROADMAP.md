# Pitwall roadmap

Pitwall has three parts, and each one works today: the season tracker (v0.1.0), live timing with the track map (v0.2.0), and the strategy game (v0.3.0). This page lists open work only. Each item says if it will happen.

## State of the release

| Item | State |
|---|---|
| PyPI release | Version 0.4.0 is ready, and it is not published. The name `pitwall` belongs to another project, so the package name is `pitwall-f1`. The tag `v0.4.0` starts the release workflow. Before the tag, the owner does the first steps of `ship/release-checklist.md`. |
| Check at a real live session | Open. `scripts/live_probe.py` does the [live checklist](ship/live-validation-checklist.md) with no person present and writes one verdict for each check. A full check needs an OpenF1 subscription, because OpenF1 refuses a client with no login during a session. The last sessions of 2026 are on 4 to 6 December in Abu Dhabi. |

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
- **The speed of the official feeds.** The public data of OpenF1 arrives later than the official feeds. Pitwall shows the age of its data and does not hide the delay.
- **A mobile or graphical version.** Pitwall is a terminal program on purpose.

## Code follow-ups

- **One module for the shared parse error.** `DataParseError` is a subclass of `JolpicaError`, and the OpenF1 code uses it too. `OpenF1DataError` joins the two families of errors. A module for the shared error makes the families separate. No user sees the difference.
