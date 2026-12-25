# Live timing & track map

The live screen pairs a timing tower with a track-position map — both driven by
the same tick stream, whether that stream is a live session or a replay.

<figure class="pitwall-shot" markdown>
![The live screen: a timing tower with position, driver code, interval, gap, last lap and tyre compound columns, beside a braille track map of Circuit Gilles Villeneuve with a car marker](../assets/live.svg)
</figure>

## The timing tower

Position, driver, interval, gap to leader, last lap, and tyre compound — folded
incrementally from lap, interval, position, and stint telemetry. Lapped cars
show `+1 LAP`; retired cars keep their last known state.

## The track map

The circuit outline is **drawn from the cars' own telemetry** — x/y location
samples projected onto a braille grid, so one full lap traces the track at
2×4 dots per terminal cell. **Every covered car** appears as a marker in its
team colour, updated each tick. Cars in the same cell show as one marker.

The track map sits in its own bordered panel, captioned with the circuit
and the current session time. The panel keeps one width, and it needs a
terminal of at least 106 columns. In a narrower terminal, the timing tower
stands alone. For its full size, the map needs a terminal of at least 37
rows. A lower terminal gives a smaller map, and a terminal of 24 rows still
shows the complete circuit. A smaller map has fewer cells, so more cars can
share a marker.

## Team colours

Driver codes in the tower and markers on the map are tinted with each team's
real colour, straight from the timing data — McLaren papaya, Ferrari red,
Mercedes teal. Drivers without a published colour fall back to the default
text style instead of breaking the row.

## Battle views

Press <span class="pitwall-key">v</span> to cycle focused views — the tower
*and* the map filter together, so you watch one fight at a time:

| View | Who's in it |
| --- | --- |
| all | every classified car (and the unclassified, listed last) |
| lead fight | P1–P5 |
| podium fight | P1–P4 |
| points fight | P8–P12, straddling the points cutoff |

<figure class="pitwall-shot" markdown>
![The lead-fight view: the top five drivers in the timing tower beside the track map showing only their five team-coloured markers](../assets/views-lead.svg)
</figure>

<figure class="pitwall-shot" markdown>
![The points-fight view: positions eight through twelve in the tower, the map filtered to those five cars](../assets/views-points.svg)
</figure>

## Replay engine

Replays are first-class: a deterministic engine merges every recorded stream
into one ordered timeline and plays it back at a configurable speed multiplier.
The package ships a 60-second Canadian Grand Prix excerpt:

```console
$ pitwall --demo --replay-speed 10
```

## Live mode

`pitwall --live` follows the open session on the free F1 live-timing feed.
Pitwall picks the session from the season schedule. A session opens 15 minutes
before its start time. Until then, the screen shows the next session and its
start time. A bad answer from the feed never kills the screen.

Live timing and the estimated track map are free. Pitwall needs no account and no login.

The car positions on the map are estimates. Only the Yas Marina circuit has map data. At any other circuit the map pane shows a short text, and the
tower still works.

F1 does not document this feed for other programs, so F1 can change or close it.
