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

The full recording is not in the repository. It is in the ignored folder `data/live-validation`. Run this command:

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
