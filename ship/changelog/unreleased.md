# Pitwall — next release (draft)

> This release makes live timing and the track map free. `pitwall --live` reads the free F1 live-timing feed. It needs no login, no paid source and no F1 TV.

## What's new

### Free live timing

- `pitwall --live` reads the free F1 live-timing feed. The help text of `--live` names the feed.
- Outside a session, the Live screen shows the next session and its start time in UTC.
- The status line shows the time of the latest data and its age. It adds `stale` when the age is 120 seconds or more.
- A feed problem shows a warning toast when the feed restarts. When the feed stops, the screen shows a fixed text.
- Pitwall removes lone surrogates, bidirectional control characters and line separators from network text before it shows the text.

### Estimated track map

- The Live screen draws an estimated track map at Yas Marina, with one marker for each running car. The title is "Track · positions estimated".
- For a circuit with no shipped data, the map pane shows "No estimated map. Pitwall has no data for this circuit."
- A circuit that the feed describes with another mini-sector layout, and circuit data that is not valid, each show their own fixed text. The tower stays.

### Session switch

- The feed switches to the next session on the open connection. The Live screen then clears the tower and the map and shows only the rows of the new session.
- The status line ends with the session name that the feed reports. A stale status adds `stale` after the name.
- After a switch, the first pit stop of each car gives a pit event.
- After a switch, the tower waits for the first full update of the new session before it shows rows. If no full update comes, the wait ends at the first timing update after 60 seconds of feed time.

### Steadier live screen

- The status line stays on one row at a width of 80 columns: with fresh or stale data, and with each tower view. Pitwall cuts a long session name to 21 columns at most, with `…` at the end. When the view text does not fit in full, it drops the word `view:`. A run of spaces, tabs or line breaks in the name shows as one space.
- The session name shows no invisible format character, such as a zero-width joiner. An accented Latin letter takes one column, so Pitwall cuts such a name no earlier than a plain name.
- Pitwall reads the first 1,024 characters of each name and tower text from the feed. Spaces or control characters at the start no longer count toward the length cap of the text.
- Each text of the tower and of the race-control list shows on one line. Pitwall folds tabs and line breaks to one space, and it removes invisible format characters with no double space.
- A feed time at the date limit shows `--:--:--`, and the screen keeps running.
- When the feed connects, the data time of the status line comes from the feed heartbeat. A missing or bad heartbeat gives the local clock.
- After a session switch with no new name, the status line shows no name. A later change of the session data does not bring back the old name.
- Each session other than the race now stays open for one hour after its planned end (before: 15 minutes), so a late finish keeps the live data. The race keeps its 30 minutes.
- A key frame of the feed does not repeat a pit event. A race-control message at a reused number shows again when its time or text changes.
- Each pit stop gives one pit event. A pit count that jumps by more than 8 in one update gives no event, and the later stops of that car still show. After a feed restart into the same session, the pit events do not repeat.
- Each feed restart shows its own warning toast, also when two restarts come before the next update. The map title clears when the map pane shows a message in place of the map.
- The app exits with no error trace when you leave the Live screen during a feed update.
- A gap value with characters other than plain ASCII shows as no gap, so the tower columns stay aligned.
- When the feed connects with a heartbeat within 10 minutes of the local clock, the map clock starts at the heartbeat time. Then one bad time stamp, the first one included, moves the map clock 150 seconds at most, so the map markers cannot jump far ahead.

### Bad input

- On Python 3.14 and 3.15, a very deep JSON value in the season data now shows `load failed`. Such a value in a recording shows `Replay unavailable`. Before, the screen stayed in its loading state and showed no error.
- On Python 3.13, `--replay` with a folder that you cannot reach now gives the usage error `replay directory does not exist`. Before, Pitwall ended with a Python traceback.

### For contributors

- CI runs the full test suite on Python 3.13, 3.14 and 3.15, and the package metadata names the three versions.
- `scripts/record_feed.py OUT_DIR END_UTC` records the free feed into `OUT_DIR` until `END_UTC` (UTC). `--dry-run` prints the plan and changes nothing. The exit code is 0 with at least one record, 1 with none, 2 for a bad command line, and 3 when the run or the job removal fails.
- `scripts/schedule_feed_recorder.py` schedules `scripts/record_feed.py` with launchd on macOS: one job for each session of the next days, so the recorder runs with no person present. The commands `install`, `selftest`, `status` and `uninstall` manage the jobs, and each job removes itself at the end. Each command prints one JSON line for each job. The exit codes are 0 done, 1 launchd refused a job or a job could not be stored or the run reached its time limit or `status` found a bad job, 2 usage or too many jobs, 3 nothing to do, 4 the schedule could not be read or took too long, 70 internal error, 74 the output closed before all rows printed.
- `scripts/schedule_feed_refresh.py` installs a launchd job that runs `schedule_feed_recorder.py install` every 3 hours and at each login, so no person runs `install` before a race weekend. The first run starts when `install` ends. The commands `install`, `uninstall`, `status` and `selftest` manage the job, and each command prints one JSON line for each job. The exit codes are 0 done, 1 launchd refused a job or a job file could not be stored or deleted or `status` found no job or a bad job, 2 usage, 70 internal error, 74 the output closed before all rows printed.
- `scripts/schedule_feed_recorder.py install` ends at its time limit of 600 seconds, and it reads one season for 120 seconds at most. It refuses a run that would install more than 200 jobs, with exit 2. The scripts `scripts/schedule_feed_recorder.py` and `scripts/record_feed.py` ignore the proxy and certificate variables of the environment. `scripts/schedule_feed_refresh.py status` exits with 1 when no job file exists and when launchd does not hold the job.
- `scripts/schedule_feed_recorder.py status` reads at most 64 KiB of a job file. It shows a longer file as an unreadable property list, and it exits with 1.
- `scripts/schedule_feed_recorder.py status` marks a job as not runnable when the path of the Python or of the recorder is not absolute.
- When `scripts/schedule_feed_recorder.py install` reaches its time limit after launchd accepted the bootout of a loaded job, the error line names what launchd showed last about the job. The time limit goes on while the Mac sleeps, so a run that wakes after its limit stops.
- `scripts/schedule_feed_recorder.py status` and `scripts/schedule_feed_refresh.py status` mark a job as not runnable when the Python or the program is a folder, and when the Python has no execute bit. Both commands read a regular job file only, so a FIFO gives an error row.
- `scripts/schedule_feed_recorder.py status` and `scripts/schedule_feed_refresh.py status` mark a job as not runnable when the program has no read bit, and when the user cannot reach a path of the job, for example a name that is too long or a folder with no search bit. Such a job no longer shows as an unreadable property list.
- When `install` of `scripts/schedule_feed_recorder.py` or of `scripts/schedule_feed_refresh.py`, or `selftest` of the recorder script, fails, the error line ends with the state that launchd showed last about the job. The words are `, launchd accepted the bootout of <label>` after launchd accepted the bootout of a loaded job, `, launchd no longer holds <label>` after launchd then showed that the job is gone, and `, the state of <label> in launchd is not known` after a bootout or a bootstrap call that timed out. An error with none of these events gets no words. A job that launchd still holds keeps its error line. `selftest` of the refresh script removes its old job before the install, so only a bootstrap call that timed out adds words to its error line.
- `scripts/schedule_feed_refresh.py status` marks the job as not runnable when launchd cannot open the err log of the job: the err log is a folder or a file that the user cannot write, or it is a new file in a folder that the user cannot write or search. A path with a NUL byte or a name that is too long gives the same result.
- `scripts/schedule_feed_recorder.py status` and `scripts/schedule_feed_refresh.py status` mark a job as not runnable when the path of the Python or of the program ends with `/` or `/.`. `scripts/schedule_feed_refresh.py status` also marks the job as not runnable for an err log that ends with `/` or `/.`, for an err log that is a FIFO, and for an err log that is a link with no target.

## Upgrade notes

- Pitwall has no login now. The variables `OPENF1_USERNAME` and `OPENF1_PASSWORD` have no effect. Pitwall does not read them, and it needs no OpenF1 account.
- An earlier probe script could store a login in the macOS Keychain. To remove it, delete the Keychain items with the service name `dev.pitwall.openf1`, one for the account `username` and one for the account `password`. Run `security delete-generic-password -s dev.pitwall.openf1 -a username` and then the same command with `-a password`.
- The OpenF1 login, the request pacer, the live poller and the live-probe scripts are gone. The replay of a recorded session still reads OpenF1 data files.

## Known limitations

- The estimated map has shipped track data for one circuit only. Other circuits show the fixed text of the map pane.
- The map shows estimated positions. They are not exact car positions.
- The feed is not an official data source. Its availability can change without notice.
- If the feed sends no heartbeat, or one more than 10 minutes from the local clock, and the first time stamp after the map opens is far in the future, the map clock stays wrong until the map opens again: at the next reconnect or session switch.
