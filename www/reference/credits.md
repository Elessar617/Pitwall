# Data sources & credits

## Data

- **[Jolpica F1](https://github.com/jolpica/jolpica-f1)** — season data:
  schedule, standings, results, drivers, constructors. The community successor
  to the Ergast API.
- **[OpenF1](https://openf1.org/)** — historical telemetry for the recorded
  replay: laps, intervals, positions, stints, pit stops, race control, and car
  location.
- **F1 live-timing feed** — the free feed that F1 publishes for its own timing
  screens. Pitwall reads it for live timing and the estimated map. F1 does not
  document it for other programs.

Pitwall caches season data locally (SQLite).

## Licenses

The code of Pitwall has the MIT license.

The data of Jolpica F1 and OpenF1 has the license [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). You cannot use it for a commercial purpose. The same license covers the images that Pitwall made from this data, for example the logo. [`LICENSE-DATA.md`](https://github.com/Elessar617/Pitwall/blob/main/LICENSE-DATA.md) names the data files and images that hold data of another project.

## Built with

- **[Textual](https://textual.textualize.io/)** — the Python TUI framework
  that powers every screen.
- **[faceoff](https://github.com/vgreg/faceoff)** by Vincent Grégoire — the
  NHL terminal app whose structure and spirit inspired this project.

## The logo

The mark is not a stylised squiggle — it is the **actual telemetry trace** of a
car lapping Suzuka at the 2026 Japanese Grand Prix: 1,140 location samples from
the OpenF1 API, figure-8 crossover included.

## Disclaimer

Pitwall is an unofficial, fan-made, open-source project. It is not affiliated
with, endorsed by, or associated with Formula 1, the FIA, or any team. F1 and
related marks are trademarks of their respective owners.

Source code is available under the MIT license at
[github.com/Elessar617/Pitwall](https://github.com/Elessar617/Pitwall).
