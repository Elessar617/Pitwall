# Practice 2 feed fixture

`practice-2-trimmed.txt` is a trimmed recording of the free F1 live-timing feed (`livetiming.formula1.com`, SignalR Core over server-sent events).
The recording is from Practice 2 of 2026-12-04. The recorder wrote one record on each line.
The file has 596 lines and 180601 bytes. The size cap in the tests is 200000 bytes.

## Trim rule

The script `scripts/make_f1feed_fixture.py` keeps these lines and drops all others. The original order stays.

1. Line 1, the handshake answer.
2. Line 2, the full snapshot.
3. The first 3 type 6 pings.
4. Every type 1 record whose topic is not `TimingData`.
5. The first 200 type 1 `TimingData` records.

## How to make the file again

The full recording is not in the repository. It is in a folder that git ignores, under `data`. Run this command:

```
uv run python scripts/make_f1feed_fixture.py <path to the raw recording>
```

Add `--verdict` to print each pinned value as expected and derived. The script writes no file in that mode.

## What the fixture holds

- 1 handshake answer (`{}`), 1 snapshot with 14 topics, 3 pings, and type 1 records for the rest.
- `RaceControlMessages.Messages` has 108 items after a replay. Items 77 and 86 are `None`, because the feed skips two list indices.
- `PitLaneTimeCollection.PitTimes` has the keys 1, 6, 23, 27, 43 and 81 after six `_deleted` updates.
- `TimingData.Lines` has 22 keys.

The fixture has no race-only topic such as `LapCount`. The unit tests cover that path with made-up data.

# Qualifying switch fixture

`qualifying-switch-trimmed.txt` is a trimmed recording of the same feed. The recording is from Qualifying of 2026-12-05.
The connection opened during Practice 3, so the snapshot holds Practice 3 and the feed changes to Qualifying on the same connection.
The file has 91 lines and 140744 bytes. The size cap in the tests is 150000 bytes.

## Trim rule

The script `scripts/make_session_switch_fixture.py` keeps these lines and drops all others. The original order stays.
Stamps compare as times and not as text, because a stamp has 0 to 7 fraction digits.
`LAST_STAMP` is `2026-12-05T14:18:27.373Z`. `BURST_END` is `2026-12-05T13:55:00Z`.

1. Line 1, the handshake answer.
2. Line 2, the snapshot of Practice 3.
3. Every type 1 record with a stamp at or before `BURST_END` (the switch burst).
4. Every type 1 record of `SessionInfo`, `TrackStatus` and `RaceControlMessages` with a stamp at or before `LAST_STAMP`.
5. Every type 1 `TimingData` record with a stamp after `BURST_END` and at or before `LAST_STAMP`, whose `Lines` hold a driver body with the key `NumberOfPitStops`.

The recorder only appends to its file, and `LAST_STAMP` is fixed. So the same rule gives the same bytes from a file that still grows.

## How to make the file again

The full recording is not in the repository. It is in a folder that git ignores. Run this command:

```
.venv/bin/python -I scripts/make_session_switch_fixture.py <path to the raw recording>
```

The script prints one line with the line count and the byte count. The script `scripts/derive_session_switch_literals.py` derives the pins that the tests use from the fixture.

## What the fixture holds

- The snapshot with `SessionInfo` key 11431 (Practice 3) and 22 cars.
- A `SessionInfo` record with key 11432 (Qualifying), then the `TimingData` key frame record and the record that rebuilds the 22 cars.
- The `RaceControlMessages` key frame record, with one new message.
- A first pit count for each of the 22 cars after the switch.
