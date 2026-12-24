# Live Validation Checklist

> [!IMPORTANT]
> This checklist runs at a real, live F1 session and never in CI. An operator does the steps by hand. The unattended recorder for the free feed is `scripts/schedule_feed_recorder.py`. Run `uv run python scripts/schedule_feed_refresh.py install` one time. A launchd job then installs the recorder jobs every 3 hours, so no person runs `install` before a race weekend.
> The refresh job runs every 3 hours, at 00:00, 03:00, 06:00, 09:00, 12:00, 15:00, 18:00 and 21:00 local time, and each time the macOS user session starts. The first run starts when `install` ends, and the recorder jobs of the next 7 days then appear with no other command. A week with no session gives no job.
> A launch agent runs only while the macOS user session of its user is open. The Mac must be on and awake, with that user session open, at the start time of each session.
> Do not run `scripts/schedule_feed_recorder.py install` by hand at the same time as the refresh job, for example in the first minute after `scripts/schedule_feed_refresh.py install`. Two runs at the same time can leave one job half installed. The next run puts it right.
> A run plans a session again when its recorder stopped early and the window of the session is still open. The new recorder adds to `raw-1.txt` and `log.txt` of the same folder and replaces `summary.json`.
> To stop all jobs, run `uv run python scripts/schedule_feed_refresh.py uninstall` first, and then `uv run python scripts/schedule_feed_recorder.py uninstall`. The refresh `uninstall` also removes the job of the refresh selftest.
> To prove that a launchd job can load a recorder job, run `uv run python scripts/schedule_feed_refresh.py selftest`. The out log `data/live-validation/feed/logs/dev.pitwall.feed-refresh.selftest.out.log` then holds one row, and the recorder selftest job records for 60 seconds and removes itself.
> If `status` shows `runnable` as false and exits with 1, the project Python, the scheduler or the log folder of the refresh job is gone, the Python or the scheduler is a folder, a FIFO or a device, a path of the job is not absolute, the Python has no execute bit, the scheduler has no read bit, the user cannot reach a path of the job, the path of the Python, of the scheduler or of the err log ends with `/` or `/.`, or the err log is a folder, a FIFO, a link with no target, a file that the user cannot write, or a new file in a folder that the user cannot write. Run `uv sync` in the checkout when the Python is gone. Run `uv run python scripts/schedule_feed_refresh.py install` again for the log folder. It makes the folder again and loads the job again. Run the same command again when the path of the Python, of the scheduler or of the err log ends with `/` or `/.`. It writes the job file again. Remove or move an err log that is a folder, a FIFO or a link with no target. The command `install` does not do it. After that, `status` shows the job as runnable. Give the user the write bit for an err log or a log folder that the user cannot write. If `status` shows `loaded` as false or the error `not installed`, it also exits with 1, and the job does not run. Run `uv run python scripts/schedule_feed_refresh.py install` to load it.
> The refresh job runs the code of this checkout at each run. After a checkout of a branch that has no `scripts/schedule_feed_recorder.py`, each run fails, and the err log `data/live-validation/feed/logs/dev.pitwall.feed-refresh.err.log` holds the error. Check out the branch with the two scripts again, or run `uv run python scripts/schedule_feed_refresh.py uninstall` from a checkout that has them.

## Purpose

This document is the validation procedure for Pitwall live timing. Live timing and the estimated track map are free. The procedure tests four functions against the free F1 live-timing feed during a session: the choice of the session, the status texts of the screen, the estimated map, and the behavior when the feed stops or sends bad data.

## Preconditions

1. An internet connection that can get to `livetiming.formula1.com`.
2. Pitwall, installed so that `uv` can run it. Pitwall needs no account and no login.
3. An F1 session that is in progress. The season schedule must list it, because Pitwall picks the session from the schedule.

## Launch

Start Pitwall in live mode:

```bash
uv run pitwall --live
```

## What to verify

1. **Session choice**: Press `l`. Make sure that the status line names the open session. A session opens 15 minutes before its start time. When no session is open, the status line must show the start time of the next session. The text `Connecting to live session…` can be too short to see, because it shows only while Pitwall reads the schedule.
2. **Data status**: Make sure that the status line shows the time of the newest data, the age of the last change and the session name. Make sure that the age goes back to 0 seconds at each change. The feed sends a heartbeat about every 15 seconds, so the word `stale` shows only when the feed pauses for 2 minutes or more. The word then stands after the session name.
3. **Timing tower**: Make sure that the tower lists each driver with the position, the gaps, the last lap and the tyre. Compare the order with the official timing screen.
4. **Estimated map**: Use a terminal of at least 106 columns, because a narrower one shows no map pane. Only the Yas Marina circuit has map data. At this circuit, make sure that the map pane has the title `Track · positions estimated`. Wait for 1 minute, then make sure that each car that runs on the track has a marker. Cars in the same cell show as one marker. A car gets its first marker when it passes a timing line. A car that passes no timing line for 2 minutes, for example a car in its garage, has no marker. At any other circuit the pane must show a text and no outline, and the tower must still work.
5. **Status texts**: Make sure that each status text has the form of one text in the table below. The times, the names and the numbers in the table are examples. With another tower view (key `v`), a text that starts with `Live · data to` ends with the name of the view. A session name that does not fit in the line ends with `…` or is absent.

### Verification Table

| Scenario / State | Expected Status Text (Example) | Description / Trigger |
|---|---|---|
| Connecting | `Connecting to live session…` | The screen opens in live mode and reads the schedule. |
| Open session, no data | `Live: Practice 2 — waiting for data…` | The session is open, and the feed has sent no timing data yet. |
| Healthy feed | `Live · data to 13:45:38 UTC · last change 5 s ago · Practice 2` | The status shows the time of the newest data, the age of the last change and the session name. |
| Quiet feed | `Live · data to 13:45:38 UTC · last change 2 min 10 s ago · Practice 2 · stale` | The last change is 2 minutes old or older. The word `stale` stands after the session name. |
| Upcoming session | `Live: Race (Abu Dhabi Grand Prix) has not started — begins 2026-12-06 13:00 UTC.` | The next session of the schedule has not started. |
| No upcoming session | `Live unavailable — no upcoming session in the season schedule.` | The schedule has no later session. |
| No schedule | `Live unavailable — could not load the season schedule.` | The season schedule did not load. |
| Restart | `Live: the feed sent data that Pitwall cannot read. Restarting with a new snapshot (1 of 3).` | The feed sent data that Pitwall cannot read. A warning toast shows this text once for each restart. |
| Stop, bad data | `Live stopped — the feed keeps sending data that Pitwall cannot read. F1 may have changed the feed.` | The feed kept sending data that Pitwall cannot read. |
| Stop, refused | `Live stopped — The feed refused the request with status 403. F1 may have restricted the free feed.` | The feed refused the request. |
| Stop, too much data | `Live stopped — the feed sent more data than Pitwall accepts.` | The feed sent more data than Pitwall accepts. |
| Stop, connection lost | `Live stopped — Pitwall lost the feed connection too many times. Leave and open the Live screen again to retry.` | The connection failed too many times in a row. |
| Map title | `Track · positions estimated` | The title of the map pane while the map shows the estimated positions. |
| Map, unknown circuit | `No estimated map. Pitwall has no data for this circuit.` | The circuit of the session has no map data. |
| Map, other layout | `No estimated map. The feed does not show the mini-sector layout that Pitwall has for this circuit.` | The feed lists a mini-sector layout that differs from the layout in Pitwall. |
| Map, bad data file | `No estimated map. The circuit data in Pitwall is not valid.` | The map data file of the circuit is not valid. |

6. **Return to the Live screen**: Press `s`, then `l`. Make sure that live data shows again within 1 minute. Pitwall connects to the feed again, and the feed sends its complete state at once. So the texts `Connecting to live session…` and `Live: Practice 2 — waiting for data…` can be too short to see.

## Known degradations

* **Estimated positions**: The car positions on the map are estimates. A marker can lag or jump while the feed is quiet.
* **Other circuits**: Only the Yas Marina circuit has map data. At any other circuit the map does not show, and the tower works alone.
* **A feed that F1 does not document**: F1 does not document this feed for other programs, so F1 can change or close it. Pitwall then shows one of the stop texts of the table.

## Failure drill

1. **Short network loss**: Disconnect the network cable or the Wi-Fi for 10 seconds, then connect it again. Press no key. Make sure that the age in the status line goes back to a few seconds within 2 minutes.
2. **Long network loss**: Disconnect the network again and leave it disconnected. Make sure that the age in the status line grows. Make sure that the status line shows the text of the row "Stop, connection lost" within 4 minutes and that a toast shows the same text. The tower and the map stay on the screen. The word `stale` shows before the stop only when the age gets to 2 minutes.
3. **Connect the network again**: Connect the network, then wait for 1 minute. Make sure that the stop text stays. Pitwall does not connect to the feed again on its own after a stop.
4. **Leave and return**: Press `s`, then `l`. Make sure that the tower shows again, with a new data time and an age of a few seconds.
