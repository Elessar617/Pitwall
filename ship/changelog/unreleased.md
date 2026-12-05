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

### Steadier live screen

- While the data is fresh, the status line stays on one row at a width of 80 columns. Pitwall cuts a long session name to 21 columns at most, with `…` at the end. A run of spaces, tabs or line breaks in the name shows as one space.
- A feed time at the date limit shows `--:--:--`, and the screen keeps running.
- When the feed connects, the data time of the status line comes from the feed heartbeat. A missing or bad heartbeat gives the local clock.
- After a session switch with no new name, the status line shows no name. A later change of the session data does not bring back the old name.
- Each session other than the race now stays open for one hour after its planned end (before: 15 minutes), so a late finish keeps the live data. The race keeps its 30 minutes.
- A key frame of the feed does not repeat a pit event. A race-control message at a reused number shows again when its time or text changes.
- Each feed restart shows its own warning toast, also when two restarts come before the next update. The map title clears when the map pane shows a message in place of the map.
- The app exits with no error trace when you leave the Live screen during a feed update.
- A gap value with characters other than plain ASCII shows as no gap, so the tower columns stay aligned. A lap with no lap number shows no number, not 0.
- After the first time stamp, one bad time stamp moves the map clock 150 seconds at most, so the map markers cannot jump far ahead.

## Upgrade notes

- Pitwall has no login now. The variables `OPENF1_USERNAME` and `OPENF1_PASSWORD` have no effect. Pitwall does not read them, and it needs no OpenF1 account.
- An earlier probe script could store a login in the macOS Keychain. To remove it, delete the Keychain items with the service name `dev.pitwall.openf1`, one for the account `username` and one for the account `password`. Run `security delete-generic-password -s dev.pitwall.openf1 -a username` and then the same command with `-a password`.
- The OpenF1 login, the request pacer, the live poller and the live-probe scripts are gone. The replay of a recorded session still reads OpenF1 data files.

## Known limitations

- The estimated map has shipped track data for one circuit only. Other circuits show the fixed text of the map pane.
- The map shows estimated positions. They are not exact car positions.
- The feed is not an official data source. Its availability can change without notice.
- At a width of 80 columns, the status line can take two rows when the data is stale, or when a tower view other than "all" is on.
- If the first time stamp after the map opens is far off, the map clock stays wrong until the map opens again: at the next reconnect or session switch.
