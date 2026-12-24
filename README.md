<p align="center">
  <img src="https://raw.githubusercontent.com/Elessar617/Pitwall/main/www/assets/logo.svg" alt="Pitwall — the real Suzuka Circuit telemetry trace" width="200">
</p>

<p align="center">
  <em>An open-source terminal companion for following Formula 1, from a fan's pit wall.</em>
</p>

<p align="center">
  <a href="https://elessar617.github.io/Pitwall/"><strong>Website</strong></a> ·
  <a href="https://elessar617.github.io/Pitwall/getting-started/">Getting started</a> ·
  <a href="https://elessar617.github.io/Pitwall/reference/keys/">Keyboard reference</a>
</p>

---

**Pitwall** is a Python TUI for F1: live timing with a braille track-position
map, a full season tracker, and a strategy mini-game you play against a
recorded race.

![Pitwall's live timing screen: a 22-driver timing tower with team-coloured driver codes beside a large bordered braille track map of Circuit Gilles Villeneuve, every car a team-coloured marker, captioned with the circuit and session time](https://raw.githubusercontent.com/Elessar617/Pitwall/main/www/assets/demo.svg)

## Features

- **Season tracker** — schedule with UTC session times, drivers' and
  constructors' standings, per-round results, driver/constructor profiles.
  Cache-first from the [Jolpica F1 API](https://github.com/jolpica/jolpica-f1):
  instant startup, graceful offline degradation.
- **Live timing & track map** — a timing tower with team-coloured driver codes
  beside a track map, rendered in braille at terminal resolution — every car a
  marker in its team colour. Battle views (`v`) focus the lead fight, the
  podium, or the points battle. Works live (`--live`, free) or against a
  recorded replay that ships in the package.
- **Strategy mini-game** — commit a tyre + pit plan before lights out, answer
  pit-window prompts mid-race, get scored against what the driver actually did.
  The game plays on a recorded replay. Play during a live session is on the
  [roadmap](https://github.com/Elessar617/Pitwall/blob/main/ROADMAP.md).

## Run it

Run the newest code straight from GitHub with [uv](https://docs.astral.sh/uv/):

```bash
uvx --from git+https://github.com/Elessar617/Pitwall pitwall
```

Or clone it:

```bash
git clone https://github.com/Elessar617/Pitwall
cd Pitwall
uv run pitwall          # live season data
uv run pitwall --demo   # recorded demo, ships in the package
uv run pitwall --live   # follow a live session
```

Pitwall requires Python 3.13+, and `uv` provisions that interpreter for you.

Pitwall keeps its cache database in your user cache folder. Use `--db-path PATH` to choose another file.

The recorded demo is the fastest tour: press `l` for the timing tower + track
map (press `v` to cycle battle views), `g` to play the strategy game. Keys:
`s` schedule · `n` standings · `r` results · `p` profiles · `l` live ·
`g` game · `v` views · `q` quit.

## Live data is free

Live timing and the estimated track map are free. Pitwall needs no account and no login.

`uv run pitwall --live` reads the free F1 live-timing feed. Pitwall picks the open session from the season schedule.

The car positions on the map are estimates. Only the Yas Marina circuit has map data. At any other circuit the map pane shows a short text, and the tower still works.

F1 does not document this feed for other programs, so F1 can change or close it. If the feed stops, the Live screen says so.

## Development

```bash
uv sync                          # install dev deps
uv run pytest -W error           # full Python suite, warnings as errors, doctests on
uv run ruff check . && uv run ruff format --check .
uv run ty check
uv build
```

Every feature shipped through a TDD pipeline with an adversarial review gate;
tests are offline-deterministic against real recorded API payloads.

For the story behind the build — the decisions, the deep dives, and the dead
ends — see the [dev log](https://elessar617.github.io/Pitwall/dev-log/).

## Data sources

- [**Jolpica-F1**](https://github.com/jolpica/jolpica-f1) — schedule, standings,
  results, rosters (the Ergast successor).
- [**OpenF1**](https://openf1.org/) — laps, intervals, positions, stints, pit
  stops, race control, and car location telemetry for the recorded replay.
- **F1 live-timing feed** — live timing and the estimated map of `--live`. F1
  publishes it for its own timing screens.

## Acknowledgments

- Structurally inspired by [`faceoff`](https://github.com/vgreg/faceoff) (NHL
  TUI) by Vincent Grégoire — same Python + [Textual](https://textual.textualize.io/)
  stack, same love of the terminal.
- Spiritual nods to [F1 MultiViewer](https://multiviewer.app/) and
  [Golden Lap](https://store.steampowered.com/app/2052040/Golden_Lap/).

## Roadmap

Shipped all three pillars (v0.1.0–v0.3.0). See [ROADMAP.md](https://github.com/Elessar617/Pitwall/blob/main/ROADMAP.md) for what's next, what's deferred, and what's explicitly out of scope.

## Disclaimer

This project is not affiliated with, endorsed by, or in any way officially
connected with Formula 1, the FIA, FOM, any team, or their affiliates. All F1
names and trademarks are the property of their respective owners. Pitwall uses
publicly available data for informational and educational purposes only.

## License

The code has the MIT license. [`LICENSE`](https://github.com/Elessar617/Pitwall/blob/main/LICENSE) holds its text.

The recorded demo and the map of Yas Marina hold OpenF1 data. This data has the license [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). You cannot use it for a commercial purpose. [`LICENSE-DATA.md`](https://github.com/Elessar617/Pitwall/blob/main/LICENSE-DATA.md) names the data files and images that hold data of another project.
