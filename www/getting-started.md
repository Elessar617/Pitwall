# Getting started

Pitwall is a Python app built on [Textual](https://textual.textualize.io/). Run
the newest code straight from GitHub.

## Run it

=== "uvx (no install)"

    ```console
    $ uvx --from git+https://github.com/Elessar617/Pitwall pitwall
    ```

=== "Clone + uv"

    ```console
    $ git clone https://github.com/Elessar617/Pitwall
    $ cd Pitwall
    $ uv run pitwall
    ```

Requires Python 3.13+ (uv provisions it for you) and a terminal with Unicode
support — the track map is drawn in braille characters.

Inside a clone, prefix the commands below with `uv run`.

## Three ways to watch

**Season mode (default).** Live season data — schedule, standings, results,
profiles — fetched from the Jolpica F1 API and cached locally, so it degrades
gracefully offline. The cache database lives in your user cache folder. Use
`--db-path PATH` to choose another file.

```console
$ pitwall
```

**Replay mode.** Play back a recorded session window. A 60-second excerpt of
the 2026 Canadian Grand Prix ships in the package — this is the fastest way to see
the live timing tower, the track map, and the strategy game without waiting for
a race weekend:

```console
$ pitwall --demo
```

Add `--replay-speed 10` to slow the demo relative to the default ×60 playback.
To play another recording, use `pitwall --replay DIR`.

**Live mode.** Follow an in-progress session from the OpenF1 live API. Live data
needs an OpenF1 subscription. Set the two login variables before you start
Pitwall:

```console
$ export OPENF1_USERNAME=<your OpenF1 username>
$ export OPENF1_PASSWORD=<your OpenF1 password>
$ pitwall --live
```

Set both or neither. Without a login, OpenF1 refuses Pitwall during a session,
and the screen shows `Live unavailable — OpenF1 refused access (HTTP 401).` with
the names of the two variables.

Outside a session you'll get an honest status line instead of a spinner — for
example `Live unavailable — latest session (Race) ended 15:00 UTC.`

!!! note "Data freshness"
    OpenF1's location telemetry can lag a session by days, so the track map may
    legitimately sit out a live race even while timing flows. The replay mode
    is the reliable demo.

## Exit codes

Pitwall ends with exit code 0 after a normal quit. It ends with exit code 1 when
an error stops the app after the start. It ends with exit code 2 when it does not
start, for example after a usage error, a bad login value, or a cache database
that it cannot open.

## First keys

Press <span class="pitwall-key">l</span> for live timing,
<span class="pitwall-key">g</span> for the strategy game,
<span class="pitwall-key">q</span> to quit — the full map is on the
[keyboard reference](reference/keys.md).
