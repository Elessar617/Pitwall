# License of the data

The code of Pitwall has the MIT license. The file [`LICENSE`](LICENSE) holds its text.

The files in the first two tables hold data of other projects, or Pitwall made them from this data. The MIT license does not cover them. Their license is [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). The long name is Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International. This license does not cover what comes from the F1 live-timing feed. The last section describes these parts.

This license lets you share and change the data under three conditions:

1. Name the source and the license, and say what you changed.
2. Do not use the data for a commercial purpose.
3. Share a changed copy under the same license.

The data comes with no warranty. This page is a summary, and only the [text of the license](https://creativecommons.org/licenses/by-nc-sa/4.0/legalcode.en) counts.

The data comes from two projects:

- **OpenF1**, © OpenF1, <https://openf1.org/>. The site names the license at the end of the page.
- **Jolpica-F1**, <https://github.com/jolpica/jolpica-f1>. Its [terms](https://github.com/jolpica/jolpica-f1/blob/main/TERMS.md) name the license.

Some tests, scripts and reports of the repository quote values from this data. These values keep the license of their source.

## Data in the package

| File or folder | Source | What Pitwall changed |
| --- | --- | --- |
| `src/pitwall/demo_data/1285_11291_excerpt/` | OpenF1: the race in Montreal on 2026-05-24. | `scripts/make_openf1_excerpt.py` cut the laps, the race order, the gaps, the pit stops and the race messages to one minute. It kept the drivers and the stints of the complete race. It kept 150 seconds of car positions: at most one position of each car per second, and each position of car 1. For the laps, the race order and the car positions, it also kept the last earlier record of each car. |
| `src/pitwall/trackmodel/data/yas-marina-70.json` | OpenF1: car positions of the practice sessions at Yas Marina on 2026-12-04. F1 live-timing feed: times at the timing lines in Practice 2 of the same day. | The outline of the track holds the car positions of one lap in Practice 1. `scripts/derive_circuit_lines.py` calculated the place and the reference time of each timing line. |

An installed package holds the same two paths without `src/`.

## Data and images in the repository only

| File or folder | Source | What Pitwall changed |
| --- | --- | --- |
| `tests/fixtures/jolpica/` | Jolpica-F1: answers for the season 2026. | Three files are cut or changed for a test. |
| `tests/fixtures/replay/` | OpenF1: the demo recording of the package. | The file holds the texts and the checksums of the replay screens. |
| `tests/fixtures/trackmodel/` | OpenF1 and the F1 live-timing feed: the sources of the Yas Marina file of the package. | The file holds the same map, times of three cars at the timing lines, and values that Pitwall calculated from them for the tests. |
| `www/assets/` | OpenF1 and Jolpica-F1. | The logo and the icon show one lap at Suzuka in 2026. Each other image shows a screen of Pitwall. |

## Data of the F1 live-timing feed

| File or folder | Source | What Pitwall changed |
| --- | --- | --- |
| `tests/fixtures/f1feed/` | F1 live-timing feed: Practice 2 on 2026-12-04, and Practice 3 and Qualifying on 2026-12-05. | Two scripts cut the recordings. The `README.md` of the folder names the rules. |

The Pitwall contributors know of no license for this feed. So neither the MIT license nor CC BY-NC-SA 4.0 covers the recordings in `tests/fixtures/f1feed/`. The package does not hold them.

Two rows of the other tables also name this feed as a source:

- `src/pitwall/trackmodel/data/yas-marina-70.json` holds the timing lines of the track. The feed gives their number and the times at them. Pitwall calculated the place and the reference time of each line from these times and from the car positions of OpenF1.
- `tests/fixtures/trackmodel/` holds the same timing lines. Its times of three cars come directly from the feed.

CC BY-NC-SA 4.0 covers the OpenF1 data and the work of Pitwall in the files of these two rows.

Some other files of the repository quote values from this feed, for example tests and scripts. This page gives no license for what comes from the feed.
