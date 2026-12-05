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

## Upgrade notes

- Pitwall has no login now. The variables `OPENF1_USERNAME` and `OPENF1_PASSWORD` have no effect. Pitwall does not read them, and it needs no OpenF1 account.
- An earlier probe script could store a login in the macOS Keychain. To remove it, delete the Keychain items with the service name `dev.pitwall.openf1`, one for the account `username` and one for the account `password`. Run `security delete-generic-password -s dev.pitwall.openf1 -a username` and then the same command with `-a password`.
- The OpenF1 login, the request pacer, the live poller and the live-probe scripts are gone. The replay of a recorded session still reads OpenF1 data files.

## Known limitations

- The estimated map has shipped track data for one circuit only. Other circuits show the fixed text of the map pane.
- The map shows estimated positions. They are not exact car positions.
- The feed is not an official data source. Its availability can change without notice.
