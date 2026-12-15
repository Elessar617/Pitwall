"""The plan of the feed recorder jobs: the label, the fire and end times, the window and the property list."""

import plistlib
import re
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
import record_feed
import schedule_feed_recorder as sched
from schedule_feed_fakes import (  # noqa: F401 - pytest finds the fixture by name
    NOW,
    TZ,
    abu_dhabi_weekend,
    at,
    make_race,
    no_real_world,
)

from pitwall import jobfile
from pitwall.feedsource.sessions import LEAD_S, SESSION_KINDS

pytestmark = pytest.mark.usefixtures("no_real_world")

PREFIX = "dev.pitwall.feed-recorder."
SLUGS = ["practice-1", "practice-2", "practice-3", "sprint-qualifying", "sprint", "qualifying", "race"]

# One line of tools/expected-literals.txt for each session of the SPEC weekend: label suffix, fire time, end text.
WEEKEND_LITERALS = {
    "practice-1": (at(4, 9, 10), "2026-12-04T11:30:00"),
    "practice-2": (at(4, 12, 40), "2026-12-04T15:00:00"),
    "practice-3": (at(5, 10, 10), "2026-12-05T12:30:00"),
    "qualifying": (at(5, 13, 40), "2026-12-05T16:00:00"),
    "race": (at(6, 12, 40), "2026-12-06T16:30:00"),
}


def plan(*races, now=NOW, days=7):
    return sched.plan_jobs(list(races), now, days)


def host_of(tmp_path: Path) -> sched.Host:
    return sched.Host(repo=tmp_path / "repo", agents_dir=tmp_path / "agents", uid=501)


def test_each_session_kind_gets_one_distinct_slug():
    slugs = [sched.slug(kind.label) for kind in SESSION_KINDS]

    assert slugs == SLUGS
    assert all(re.fullmatch(r"[a-z0-9-]+", slug) for slug in slugs)
    assert len(set(slugs)) == len(SESSION_KINDS)


def test_the_window_end_comes_from_the_session_kinds():
    start = at(6, 13)

    for kind in SESSION_KINDS:
        (job,) = plan(replace(make_race(), **{kind.field: start}))
        assert job.end_at == start + timedelta(seconds=kind.run_s + kind.trail_s)
    (race,) = plan(abu_dhabi_weekend())[-1:]
    assert race.end_text == "2026-12-06T16:30:00"


def test_the_plan_reads_the_kinds_from_the_session_table(monkeypatch):
    odd_kind = SimpleNamespace(field="fp1", label="Odd Session", run_s=100, trail_s=20)
    monkeypatch.setattr(sched, "SESSION_KINDS", (odd_kind,))

    jobs = plan(abu_dhabi_weekend())

    assert [job.label for job in jobs] == [f"{PREFIX}2026-23-odd-session"]
    assert jobs[0].end_at == at(4, 9, 30) + timedelta(seconds=120)


def test_a_job_label_has_the_season_the_round_and_the_slug():
    jobs = {job.label: job for job in plan(make_race(fp1=at(4, 9, 30), sprint_qualifying=at(4, 13), start=at(6, 13)))}

    assert sorted(jobs) == sorted(f"{PREFIX}2026-23-{slug}" for slug in ("practice-1", "sprint-qualifying", "race"))
    assert all(record_feed.check_label(label) == label for label in jobs)


# Python reads each of these as the digits 2026 in a pattern with \d, so the pattern must use [0-9].
ARABIC_INDIC_2026 = "".join(chr(0x0660 + int(digit)) for digit in "2026")
FULLWIDTH_2026 = "".join(chr(0xFF10 + int(digit)) for digit in "2026")

# A label of the right shape and 129 characters, one more than the recorder takes. The shortest accepted label is 128.
TOO_LONG_LABEL = f"{PREFIX}2026-1-{'a' * 96}"
LONGEST_LABEL = f"{PREFIX}2026-1-{'a' * 95}"

BAD_LABELS = {
    "other-prefix": "dev.pitwall.live-probe.2026-23-race",
    "upper-case": f"{PREFIX}2026-23-Race",
    "dot-dot-slash": "../x",
    "slash": f"{PREFIX}2026-23/race",
    "trailing-line-feed": f"{PREFIX}2026-23-race\n",
    "empty-suffix": PREFIX,
    "selftest-2": f"{PREFIX}selftest-2",
    "round-of-3-digits": f"{PREFIX}2026-123-race",
    "season-of-5-digits": f"{PREFIX}20267-23-race",
    "129-characters": TOO_LONG_LABEL,
    "arabic-indic-digits": f"{PREFIX}{ARABIC_INDIC_2026}-1-race",
    "fullwidth-digits": f"{PREFIX}{FULLWIDTH_2026}-1-race",
}


@pytest.mark.parametrize("label", BAD_LABELS.values(), ids=BAD_LABELS.keys())
def test_the_label_pattern_refuses_each_bad_label(label):
    # The long label has the right shape, so only the length bound refuses it.
    assert (sched.LABEL_PATTERN.fullmatch(label) is not None) is (label == TOO_LONG_LABEL)
    assert sched.is_job_label(label) is False
    assert sched.LABEL_PATTERN.fullmatch(f"{PREFIX}selftest")
    assert sched.LABEL_PATTERN.fullmatch(f"{PREFIX}2026-1-race")
    assert sched.is_job_label(f"{PREFIX}selftest")
    assert sched.is_job_label(f"{PREFIX}2026-1-race")


def test_a_label_of_128_characters_is_a_job_label_and_the_recorder_agrees():
    assert (len(LONGEST_LABEL), len(TOO_LONG_LABEL), sched.MAX_LABEL_CHARS) == (128, 129, 128)
    assert sched.is_job_label(LONGEST_LABEL) is True
    assert record_feed.check_label(LONGEST_LABEL) == LONGEST_LABEL
    with pytest.raises(ValueError, match="label"):
        record_feed.check_label(TOO_LONG_LABEL)


def test_a_job_fires_twenty_minutes_before_the_start_and_ends_at_the_window_end():
    jobs = {job.label.removeprefix(f"{PREFIX}2026-23-"): job for job in plan(abu_dhabi_weekend())}
    odd = plan(make_race(start=at(6, 13, 0, 30)))

    assert {slug: (job.fire_at, job.end_text) for slug, job in jobs.items()} == WEEKEND_LITERALS
    assert (sched.FIRE_LEAD_S, sched.FIRE_EARLY_S) == (1200, 300)
    assert sched.FIRE_LEAD_S == LEAD_S + sched.FIRE_EARLY_S
    assert (odd[0].fire_at, odd[0].end_text) == (at(6, 12, 40), "2026-12-06T16:30:30")


@pytest.mark.parametrize(
    ("now", "fire"),
    [(at(6, 12, 55, 30), at(6, 12, 57)), (at(6, 12, 55), at(6, 12, 56)), (at(6, 16, 28), at(6, 16, 29))],
    ids=["12:55:30", "12:55:00", "16:28:00"],
)
def test_a_session_that_is_already_live_fires_at_the_next_whole_minute(now, fire):
    (job,) = plan(make_race(start=at(6, 13)), now=now, days=1)

    assert job.fire_at == fire
    assert job.fire_at >= now + timedelta(seconds=60)


@pytest.mark.parametrize(
    "now",
    [at(6, 16, 28, 59), at(6, 16, 29), at(6, 16, 30), at(6, 16, 31)],
    ids=["16:28:59", "16:29:00", "16:30:00", "16:31:00"],
)
def test_a_session_whose_job_could_only_fire_after_its_end_is_not_planned(now):
    dropped = plan(make_race(start=at(6, 13)), now=now, days=1)
    one_second_later_end = plan(make_race(start=at(6, 13, 0, 1)), now=at(6, 16, 28, 59), days=1)

    assert dropped == []
    assert [job.fire_at for job in one_second_later_end] == [at(6, 16, 30)]


@pytest.mark.parametrize("days", [1, 7, 30])
def test_a_session_after_the_window_is_not_planned(days):
    edge = NOW + timedelta(days=days)

    kept = plan(make_race(start=edge), days=days)
    dropped = plan(make_race(start=edge + timedelta(seconds=1)), days=days)

    assert len(kept) == 1
    assert dropped == []


def test_a_start_in_the_year_9999_is_outside_the_window():
    # The last start that a datetime holds. Its end time would overflow, so the window test must come first.
    last = at(31, 23, 59, month=12).replace(year=9999)
    far = make_race(
        season=9999,
        round_number=1,
        fp1=last,
        fp2=last,
        fp3=last,
        qualifying=last,
        sprint=last,
        sprint_qualifying=last,
        start=last,
    )

    jobs = plan(abu_dhabi_weekend(), far)

    assert jobs == plan(abu_dhabi_weekend())
    assert len(jobs) == 5


def test_a_missing_session_gives_no_job_and_the_plan_is_in_fire_order():
    first = make_race(round_number=10, fp3=at(5, 10, 30), start=at(6, 13))
    second = make_race(round_number=5, fp1=at(4, 9, 30), start=at(6, 13))

    jobs = plan(first, second)

    assert [job.label.removeprefix(PREFIX) for job in jobs] == [
        "2026-5-practice-1",
        "2026-10-practice-3",
        "2026-10-race",
        "2026-5-race",
    ]


@pytest.mark.parametrize("races_flipped", [False, True], ids=["races-in-label-order", "races-in-the-other-order"])
def test_two_jobs_with_one_fire_time_come_in_label_order(races_flipped):
    ten = make_race(round_number=10, start=at(6, 13))
    five = make_race(round_number=5, start=at(6, 13))

    jobs = plan(five, ten) if races_flipped else plan(ten, five)

    assert jobs[0].fire_at == jobs[1].fire_at
    assert [job.label for job in jobs] == [f"{PREFIX}2026-10-race", f"{PREFIX}2026-5-race"]


def skip_line(count: int) -> str:
    """The one stderr line of a plan that skipped `count` races. It holds the count and no race number."""
    return f"schedule_feed_recorder: races skipped because the season or the round is out of range: {count}\n"


@pytest.mark.parametrize(
    ("season", "round_number"),
    [(1949, 1), (10000, 1), (2026, 0), (2026, 100), (2026, -1)],
    ids=["1949-1", "10000-1", "2026-0", "2026-100", "2026--1"],
)
def test_a_race_with_a_season_or_round_out_of_range_is_skipped_with_one_line(capsys, season, round_number):
    jobs = plan(make_race(season, round_number, start=at(6, 13)))

    assert jobs == []
    assert capsys.readouterr().err == skip_line(1)


NINES = int("9" * 4300)  # The most digits that Python turns into text with its default limit.
SKIP_CASES = {
    "none": ([make_race(start=at(6, 13))], 0, 1),
    "one": ([make_race(1949, 1, start=at(6, 13))], 1, 0),
    "three": (
        [
            make_race(10000, 1, start=at(6, 13)),
            make_race(2026, 100, start=at(6, 13)),
            make_race(2026, -1, start=at(6, 13)),
            make_race(start=at(6, 13)),
        ],
        3,
        1,
    ),
    "huge-numbers": ([make_race(NINES, NINES, start=at(6, 13))], 1, 0),
}


@pytest.mark.parametrize(("races", "skipped", "planned"), SKIP_CASES.values(), ids=SKIP_CASES.keys())
def test_the_plan_writes_one_line_with_the_count_of_skipped_races(capsys, races, skipped, planned):
    jobs = plan(*races)

    assert len(jobs) == planned
    assert capsys.readouterr().err == (skip_line(skipped) if skipped else "")


MOST_SKIPPED_RACES = 2 * 5235  # One answer of Jolpica holds at most 5,235 races, and a run reads at most 2 answers.


def test_the_skip_line_of_a_run_with_10470_skipped_races_is_one_line_of_93_bytes(capsys):
    races = [make_race(1949, 1, start=at(6, 13)) for _ in range(MOST_SKIPPED_RACES)]

    jobs = plan(*races)

    shown = capsys.readouterr().err
    assert jobs == []
    assert shown == skip_line(10470)
    assert shown.count("\n") == 1
    assert len(shown.encode()) == 93


def test_the_limits_of_the_season_and_the_round_are_kept(capsys):
    races = [
        make_race(1950, 1, start=at(6, 13)),
        make_race(9999, 99, start=at(6, 13)),
        make_race(2026, 99, start=at(6, 13)),
    ]

    jobs = plan(*races)

    assert sorted(job.label.removeprefix(PREFIX) for job in jobs) == ["1950-1-race", "2026-99-race", "9999-99-race"]
    assert capsys.readouterr().err == ""


def test_the_output_folder_is_the_utc_start_date_and_the_slug(tmp_path):
    (plain,) = plan(make_race(start=at(6, 13)))
    (late,) = plan(make_race(start=at(6, 23, 30)))
    local_date = at(6, 23, 30).astimezone(TZ).date()

    assert plain.folder == "2026-12-06-race"
    assert late.folder == "2026-12-06-race"
    assert local_date.day == 7
    assert str(sched.build_plist(late, host_of(tmp_path), TZ)["ProgramArguments"][5]).endswith(
        "/data/live-validation/feed/2026-12-06-race"
    )


def test_a_duplicate_label_in_the_schedule_is_an_error():
    twice = [make_race(start=at(6, 13)), make_race(name="Copy", start=at(6, 13))]

    with pytest.raises(sched.ScheduleReadError) as raised:
        plan(*twice)

    assert str(raised.value) == f"the schedule gives the job {PREFIX}2026-23-race twice"
    assert raised.value.exit_code == 4


def test_the_calendar_interval_is_the_local_wall_clock_time():
    new_york = ZoneInfo("America/New_York")
    zone_cases = [
        (at(6, 21, 10), TZ, (12, 7, 1, 10)),
        (at(14, 6, 40, month=3).replace(year=2027), new_york, (3, 14, 1, 40)),
        (at(14, 7, 20, month=3).replace(year=2027), new_york, (3, 14, 3, 20)),
    ]
    jobs = {job.label.removeprefix(f"{PREFIX}2026-23-"): job for job in plan(abu_dhabi_weekend())}

    local = {slug: jobfile.calendar_interval(job.fire_at, TZ) for slug, job in jobs.items()}

    assert local["practice-1"] == {"Month": 12, "Day": 4, "Hour": 13, "Minute": 10}
    assert local["practice-2"] == {"Month": 12, "Day": 4, "Hour": 16, "Minute": 40}
    assert local["practice-3"] == {"Month": 12, "Day": 5, "Hour": 14, "Minute": 10}
    assert local["qualifying"] == {"Month": 12, "Day": 5, "Hour": 17, "Minute": 40}
    assert local["race"] == {"Month": 12, "Day": 6, "Hour": 16, "Minute": 40}
    for fire, zone, (month, day, hour, minute) in zone_cases:
        assert jobfile.calendar_interval(fire, zone) == {"Month": month, "Day": day, "Hour": hour, "Minute": minute}


def race_job():
    return plan(make_race(start=at(6, 13)))[0]


def test_two_fire_times_of_the_fall_back_night_give_the_same_interval():
    new_york = ZoneInfo("America/New_York")
    first, second = at(1, 5, 30, month=11), at(1, 6, 30, month=11)

    # At the end of daylight saving 01:30 occurs two times, one hour apart: fold 0 is EDT and fold 1 is EST.
    assert [first.astimezone(new_york).fold, second.astimezone(new_york).fold] == [0, 1]
    assert [first.astimezone(new_york).hour, second.astimezone(new_york).hour] == [1, 1]
    assert jobfile.calendar_interval(first, new_york) == {"Month": 11, "Day": 1, "Hour": 1, "Minute": 30}
    assert jobfile.calendar_interval(second, new_york) == jobfile.calendar_interval(first, new_york)


def test_the_property_list_has_exactly_these_keys_and_values(tmp_path):
    host = host_of(tmp_path)
    job = race_job()

    plist = sched.build_plist(job, host, TZ)

    assert set(plist) == {
        "Label",
        "ProgramArguments",
        "StartCalendarInterval",
        "WorkingDirectory",
        "StandardOutPath",
        "StandardErrorPath",
        "KeepAlive",
        "LaunchOnlyOnce",
    }
    assert plist["Label"] == job.label
    assert plist["StartCalendarInterval"] == {"Month": 12, "Day": 6, "Hour": 16, "Minute": 40}
    assert plist["WorkingDirectory"] == str(host.repo)
    assert plist["StandardOutPath"] == f"{host.repo}/data/live-validation/feed/logs/{job.label}.out.log"
    assert plist["StandardErrorPath"] == f"{host.repo}/data/live-validation/feed/logs/{job.label}.err.log"
    assert plist["KeepAlive"] is False
    assert plist["LaunchOnlyOnce"] is True
    assert plistlib.loads(plistlib.dumps(plist)) == plist


def test_the_program_is_one_the_recorder_accepts(tmp_path):
    host = host_of(tmp_path)
    job = race_job()

    argv = sched.build_plist(job, host, TZ)["ProgramArguments"]
    parsed = record_feed._parse(argv[5:])

    assert len(argv) == 9
    assert (argv[0], argv[1], argv[2], argv[3]) == (sched.CAFFEINATE, "-is", f"{host.repo}/.venv/bin/python", "-I")
    assert argv[4] == f"{host.repo}/scripts/record_feed.py"
    assert (parsed.out_dir, parsed.end_utc, parsed.remove_job) == (Path(argv[5]), argv[6], argv[8])
    assert argv[7] == "--remove-job"
    assert argv[8] == job.label
    assert record_feed.parse_end_utc(argv[6]) == job.end_at
    assert parsed.out_dir == host.repo / "data" / "live-validation" / "feed" / "2026-12-06-race"


def test_no_schedule_text_reaches_a_job(tmp_path):
    host = host_of(tmp_path)
    hostile = 'Grand\nPrix ../x "quoted" ' + "z" * 10_000
    plain = plan(abu_dhabi_weekend())
    odd = plan(
        make_race(
            name=hostile, fp1=at(4, 9, 30), fp2=at(4, 13), fp3=at(5, 10, 30), qualifying=at(5, 14), start=at(6, 13)
        )
    )

    assert [job.label for job in odd] == [job.label for job in plain]
    assert [plistlib.dumps(sched.build_plist(job, host, TZ)) for job in odd] == [
        plistlib.dumps(sched.build_plist(job, host, TZ)) for job in plain
    ]
