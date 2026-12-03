# Live Validation Checklist

> [!IMPORTANT]
> This checklist runs at a real, live F1 session and never in CI. An operator does the manual steps. The probe in "Unattended run" does the same checks with no person present.

## Purpose

This document is the validation procedure for Pitwall live timing. The procedure tests four functions with the live OpenF1 API during a session: session discovery, the status states of the screen, the request rate, and the behavior with late or missing data.

## Preconditions

1. An internet connection that can get to `api.openf1.org`.
2. Pitwall, installed so that `uv` can run it.
3. An F1 session that is in progress, or one that ended a short time ago.

## Launch

Start Pitwall in live mode:

```bash
uv run pitwall --live
```

## What to verify

1. **Discovery**: Make sure that the first request goes to `sessions?session_key=latest`. The app must read the numeric `session_key` from the answer. Each later request must use that number (for example `drivers?session_key=<session_key>`), not the text `latest`.
2. **Request rate**: Make sure that the app stays inside the OpenF1 limits of 30 requests per minute and 3 requests per second, with the login. The default interval is 15.0 seconds. One tick sends six streams, and tick 0 sends at most 8 requests. The app sends a request only when the request pacer allows it, so a retry cannot break the limits. The probe measures the app against the account limit (see `ship/docs/2026-07-12-research-openf1-rate-limits.md`).
3. **Location lag**: Location data (the car coordinates) can be hours or days later than the other data. The braille track map needs a minimum span and a minimum number of points to draw the outline. Without them, the map does not show, and the screen must show the timing tower only, with no error. It is correct if the map never shows.
4. **HTTP 404 as empty**: Make sure that the app reads an HTTP 404 answer for a stream as an empty stream (`events == ()`). A 404 must not cause an error message or a crash.
5. **Status strings**: Make sure that each status the screen shows is exactly one of the strings in the table below:

### Verification Table

| Scenario / State | Expected Status String (Verbatim) | Description / Trigger |
|---|---|---|
| Discovery in flight | `Connecting to live session…` | Initial connection state when starting in live mode. |
| No live session (Replay/No-session regression) | `No live session — start pitwall with --live or --replay <fixtures-dir>.` | App started without live flag or fixtures directory. |
| Open window, no data | `Live: Race — waiting for data…` | Session discovered but no stream records yielded yet. |
| Healthy ticking | `Live · data to 20:32:29 UTC` | Data head exists; updates to match the latest playhead timestamp. |
| Failing poll after healthy tick | `Live · data to 20:32:29 UTC · retrying (1)` | Telemetry stream failed to fetch; suffix scales to `retrying (N)`. |
| Window closed / Loop ended | `Live ended · data to 20:32:29 UTC` | Session is completed and overrun grace period expired. |
| Discovery transport error | `Live unavailable — could not reach OpenF1.` | Network/host down during initial discovery call. |
| Discovery empty/404 | `Live unavailable — no session found.` | API returned empty or 404 response for session list. |
| Upcoming session | `Live: Race has not started — begins 19:00 UTC.` | Clock time is before `date_start` minus pre-session grace. |
| Ended session | `Live unavailable — latest session (Race) ended 21:00 UTC.` | Clock time is past `date_end` plus overrun grace. |
| Refused, no login | `Live unavailable — OpenF1 refused access (HTTP 401). Live data needs an OpenF1 subscription: set OPENF1_USERNAME and OPENF1_PASSWORD.` | The discovery request got HTTP 401 or 403, and no login is set. |
| Refused, with login | `Live unavailable — OpenF1 refused access (HTTP 403). Check that the account has an OpenF1 subscription.` | The discovery request got HTTP 401 or 403, and a login is set. |
| Login rejected | `Live unavailable — OpenF1 login failed (HTTP 401). Check OPENF1_USERNAME and OPENF1_PASSWORD.` | The token request got an HTTP 4xx answer other than 429. The app shows one error notification. |
| Login failed, other cause | `Live unavailable — OpenF1 login failed (HTTP 500).` | The token request got HTTP 429 or 5xx, or a 200 answer with no token. The app shows one error notification. |
| Loop stopped after a refusal | `Live stopped — OpenF1 refused access (HTTP 403).` | Every request of one tick got HTTP 401 or 403. The loop ends, and the table and map stay as they were. |
| Loop stopped after a rejected login | `Live stopped — OpenF1 login failed (HTTP 401).` | Every request of one tick failed with a rejected login. The loop ends. |

6. **Return to the Live screen**: Press `s`, then `l`. Make sure that the status goes back to `Connecting to live session…` and that live data shows again after the next poll.

## Known degradations

* **Location lag**: The map does not show when location data is late or answers 404. Location data can be days late, so it is correct if the map never shows.
* **Short API failures**: The status gets the suffix ` · retrying (N)`.
* **Records out of order**: Location records can arrive out of order. The app accepts them and does not crash.

## Failure drill

1. **Disconnect the network**: Disconnect the network cable or the Wi-Fi. Make sure that the status changes to `Live · data to 20:32:29 UTC · retrying (1)`.
2. **Connect the network again**: Make sure that the status goes back to `Live · data to 20:32:29 UTC` with no `retrying` suffix.
3. **Discovery failure**: Block access to the sessions endpoint. Make sure that the status shows `Live unavailable — could not reach OpenF1.` and that the app shows one error notification.

## Unattended run

`scripts/live_probe.py` runs these checks with no person present. The probe starts the real app without a terminal, records each OpenF1 request and each status string, and writes one verdict for each check.

The probe reads `OPENF1_USERNAME` and `OPENF1_PASSWORD` from its environment. It exits with code 2 when only one of the two is set. When both are set, the probe and each app run log in and share one request budget.

If `OPENF1_USERNAME` or `OPENF1_PASSWORD` is not valid UTF-8 text, the probe exits with 2 and sends no request.

A scheduled job does not get the variables of a shell. When its environment holds no login value, the job reads the login from the macOS Keychain. Store the login one time. The `security` program asks for each value, so no value goes into the shell history:

```bash
security add-generic-password -U -s dev.pitwall.openf1 -a username -w
```

```bash
security add-generic-password -U -s dev.pitwall.openf1 -a password -w
```

Check the stored login. The check logs in to OpenF1 and asks for the latest session, which is two requests:

```bash
uv run python scripts/check_openf1_login.py
```

The check prints one line and no stored value. The exit code gives the result:

| Code | Meaning |
|---|---|
| 0 | OpenF1 accepted the login. |
| 1 | Internal error. The traceback is on stderr. |
| 2 | Usage error: an argument, or only one of the two login values. |
| 3 | No login: the environment has none, and the Keychain has none. |
| 4 | Not checked: OpenF1 gave no usable answer. |
| 5 | The Keychain could not be read. |
| 6 | OpenF1 refused the login. |
| 7 | OpenF1 accepted the login, then refused the request. |

A job that finds no login runs the probe without a login. A job that cannot read the Keychain does the same. A locked Keychain gives no answer, and the job stops the read after 10 seconds. The job writes the cause to its `.err.log` file.

Schedule one probe run for each session in the next 7 days (macOS, launchd):

```bash
uv run python scripts/schedule_live_probe.py install
```

Show the scheduled jobs:

```bash
uv run python scripts/schedule_live_probe.py status
```

Prove the launchd chain with one short smoke run, about 2 minutes ahead:

```bash
uv run python scripts/schedule_live_probe.py selftest
```

Remove the scheduled jobs:

```bash
uv run python scripts/schedule_live_probe.py uninstall
```

Each job starts 20 minutes before its session, holds the Mac awake, and removes itself after the run. `install` does not replace a job that is in the middle of a run.

A job uses the Python program and the script of the checkout that ran `install`. To keep later edits away from a scheduled job, run `install` from a separate git worktree.

A job runs only in these conditions:

- The Mac is on, and the user is logged in. A locked screen is permitted.
- The Mac has a network connection.
- The time zone of the Mac is the same as at the time of `install`. launchd reads the start time as local time, so run `install` again after a time-zone change.

A Mac that is asleep at the start time runs the job when it wakes. A job that starts after the end of its session does not run the probe.

In the `status` output, `loaded` shows that launchd holds the job. `runnable` shows that the Python program and the script of the job are on disk.

Each run writes one folder, `data/live-validation/<UTC time>-<session key>/`:

| File | Content |
|---|---|
| `REPORT.md` | One verdict for each check, with the evidence. |
| `summary.json` | The same verdicts and the request statistics. |
| `ledger.jsonl` | Each request, screen sample, and event, in time order. |
| `pitwall.db` | The season cache of the app for this run. |

The last line of `data/live-validation/logs/<job label>.out.log` gives the exit code and the report path. The file `<job label>.err.log` holds each error message. The exit code gives the result:

| Code | Meaning |
|---|---|
| 0 | Live timing validated: live data during the session, sufficient coverage, the expected session, and each drill passed. |
| 1 | A check failed. |
| 2 | Usage error. |
| 3 | Not validated: no check failed, but the evidence is not sufficient. |
| 4 | OpenF1 refused access (HTTP 401 or 403), and no live data arrived. No run of the app had an unhandled error, and no run showed the refusal as a connection failure. |
| 5 | OpenF1 was unreachable for the whole run. |
| 70 | Internal error in the probe or the scheduler. The traceback is in the `.err.log` file. After an error during the session, the report shows the evidence to that point. |

The probe injects one 45-second network outage 10 minutes after the session start. It restarts the app 25 minutes after the session start. These two drills replace steps 1 and 2 of the failure drill.

The report has one row for each check:

| Check | What a pass shows | Item in this checklist |
|---|---|---|
| The app ran without an unhandled error | No run raised an error, and no run ended with a return code other than 0. The probe had no timeout and no internal error. | None |
| The ledger did not hit its record limit | The probe recorded each request and each sample. | None |
| OpenF1 serves the app during the session | OpenF1 refused no request. An HTTP 401 is not a refusal when the login request and a good second try of the same request follow it. | Preconditions |
| A refusal does not show as a connection failure | No sample showed `Live unavailable — could not reach OpenF1.` while a refusal was the last failed request of its run. `not_observed` is correct when OpenF1 refused no request of the app. | Status strings |
| The app followed the expected session | Each `sessions` answer had the session key of the schedule. | Discovery |
| Discovery uses latest, streams use the numeric key | The first request of each run was `sessions?session_key=latest`. Each stream request had the number. | Discovery |
| Request rate per minute, and per second | The app stayed inside the OpenF1 account limit. | Request rate |
| No HTTP 429 from OpenF1 | OpenF1 did not limit the app. | Request rate |
| Every status string is in the checklist table | Each status on the screen matched one row of the verification table. | Status strings |
| The app showed live timing data | The status had a data time, and the timing table had rows. | Status strings |
| Data head keeps up with the clock during the session | The median delay of the data was 120 seconds or less. | None |
| Live data covered most of the session window | The screen showed live data for 60% or more of the session. | None |
| Each retry status follows a failed request | No `retrying (N)` showed without a failed request. A 404 alone caused none. | HTTP 404 as empty |
| Track map appeared | The map showed. `not_observed` is correct when location data is late. | Location lag |
| Map caption names the session circuit | The caption had the circuit that OpenF1 gave for the session. | None |
| Outage drill: retry shown, then recovery | In the outage the table stayed, a retry showed, and the status recovered in the same run. `not_observed` is correct when the app did not run during the outage. | Failure drill, steps 1 and 2 |
| Rejoin: the restarted app shows live data | The second run showed live data in 120 seconds or less. | None |

Rebuild a report from a saved ledger:

```bash
uv run python scripts/live_probe.py --analyze data/live-validation/<run folder>
```

> [!NOTE]
> OpenF1 answers HTTP 401 to a request without a login while a session is live (see <https://github.com/br-g/openf1/discussions/221>). A run without a login during a session ends with exit code 4. A run with a login ends with 0, 1 or 3, and not with 4, when the account has the subscription.

## Post-session fixture capture

After the session ends, capture the fixture data:

```bash
python3 scripts/capture_openf1_session.py <meeting_key> <session_key>
```

The script sends one request each 2.1 seconds, so the capture of a race takes approximately 10 minutes. The exit code gives the result:

| Code | Meaning |
|---|---|
| 0 | Complete capture. The script prints the path of `manifest.json`. |
| 2 | Usage error. |
| 3 | Incomplete capture. `manifest.json` lists each gap, and the captured files stay on disk. |

## Findings record

Record what you see during the live run in this table. Give the findings to the next planner.

| Observed Behavior | Actual String / Output | Pass/Fail | Notes / Next Actions (Route to Next Planner) |
|---|---|---|---|
| Discovery (`latest` semantics) | | | |
| Window check | | | |
| Ticking states | | | |
| Degradation (404/Retries) | | | |
| Location Lag fallback | | | |
| Subprocess execution | | | |
