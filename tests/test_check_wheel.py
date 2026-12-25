"""The pure checks of scripts/check_wheel.py: archive layouts, metadata, version lines and the probe result.

The name lists below come from a real `uv build` of the package. Each negative case changes one name or one line
of a good sample, so each check shows that it can fail.
"""

import json
from pathlib import Path

import pytest
from check_wheel import (
    Probe,
    check_metadata_text,
    check_probe,
    check_record,
    check_sdist_names,
    check_version_output,
    check_wheel_names,
    parse_probe_line,
)

VERSION = "0.4.0"
ROOT = Path(__file__).resolve().parents[1]
RECORDING = "pitwall/demo_data/1285_11291_excerpt"
TRACK_FILE = "pitwall/trackmodel/data/yas-marina-70.json"
PACKAGE_FILES = (
    "pitwall/__init__.py",
    "pitwall/app.py",
    "pitwall/cli.py",
    "pitwall/config.py",
    "pitwall/demo.py",
    "pitwall/errors.py",
    "pitwall/http_cap.py",
    "pitwall/models.py",
    "pitwall/py.typed",
    "pitwall/api/__init__.py",
    "pitwall/api/jolpica.py",
    "pitwall/cache/__init__.py",
    "pitwall/cache/db.py",
    "pitwall/cache/entities.py",
    "pitwall/cache/freshness.py",
    "pitwall/cache/store.py",
    f"{RECORDING}/drivers.json",
    f"{RECORDING}/intervals.json",
    f"{RECORDING}/laps.json",
    f"{RECORDING}/location.json",
    f"{RECORDING}/location_all.json",
    f"{RECORDING}/manifest.json",
    f"{RECORDING}/pit.json",
    f"{RECORDING}/position.json",
    f"{RECORDING}/race_control.json",
    f"{RECORDING}/stints.json",
    "pitwall/game/__init__.py",
    "pitwall/game/model.py",
    "pitwall/game/score.py",
    "pitwall/game/wizard.py",
    "pitwall/openf1/__init__.py",
    "pitwall/openf1/errors.py",
    "pitwall/openf1/location.py",
    "pitwall/openf1/models.py",
    "pitwall/openf1/replay.py",
    "pitwall/trackmodel/__init__.py",
    "pitwall/trackmodel/data.py",
    TRACK_FILE,
    "pitwall/screens/__init__.py",
    "pitwall/screens/base.py",
    "pitwall/screens/cells.py",
    "pitwall/screens/live_status.py",
    "pitwall/screens/live_timing.py",
    "pitwall/screens/live_views.py",
    "pitwall/screens/profiles.py",
    "pitwall/screens/results.py",
    "pitwall/screens/schedule.py",
    "pitwall/screens/standings.py",
    "pitwall/screens/strategy.py",
    "pitwall/screens/track_map.py",
    "pitwall/workers/__init__.py",
    "pitwall/workers/season.py",
)
DIST_INFO = f"pitwall_f1-{VERSION}.dist-info"
WHEEL_NAMES = (
    *PACKAGE_FILES,
    f"{DIST_INFO}/METADATA",
    f"{DIST_INFO}/WHEEL",
    f"{DIST_INFO}/entry_points.txt",
    f"{DIST_INFO}/licenses/LICENSE",
    f"{DIST_INFO}/licenses/LICENSE-DATA.md",
    f"{DIST_INFO}/RECORD",
)
SDIST_ROOT = f"pitwall_f1-{VERSION}"
SDIST_NAMES = (
    *(f"{SDIST_ROOT}/src/{name}" for name in PACKAGE_FILES),
    f"{SDIST_ROOT}/.gitignore",
    f"{SDIST_ROOT}/LICENSE",
    f"{SDIST_ROOT}/LICENSE-DATA.md",
    f"{SDIST_ROOT}/README.md",
    f"{SDIST_ROOT}/pyproject.toml",
    f"{SDIST_ROOT}/PKG-INFO",
)
METADATA_TEXT = """Metadata-Version: 2.5
Name: pitwall-f1
Version: 0.4.0
Summary: Terminal-UI companion for Formula 1
Author: Pitwall contributors
License-Expression: MIT AND CC-BY-NC-SA-4.0
License-File: LICENSE
License-File: LICENSE-DATA.md
Requires-Python: >=3.13
Requires-Dist: httpx>=0.28.1
Requires-Dist: platformdirs>=4.10
Requires-Dist: textual>=8.2.7
Description-Content-Type: text/markdown

# Pitwall

The body of the README. A line such as Name: other is not a header line.
"""
GOOD_PROBE = {
    "module": "/v/lib/python3.13/site-packages/pitwall/__init__.py",
    "rows": 22,
    "db": "/h/.cache/pitwall/pitwall.db",
}
# A file that the wheel must hold: each file of the recording, the package start and four files of the dist-info folder.
RECORDING_NAMES = ("drivers", "intervals", "laps", "location", "location_all")
RECORDING_NAMES += ("manifest", "pit", "position", "race_control", "stints")
MUST_HOLD = [f"{RECORDING}/{name}.json" for name in RECORDING_NAMES]
MUST_HOLD += ["pitwall/__init__.py", TRACK_FILE, f"{DIST_INFO}/entry_points.txt", f"{DIST_INFO}/METADATA"]
MUST_HOLD += [f"{DIST_INFO}/licenses/LICENSE", f"{DIST_INFO}/licenses/LICENSE-DATA.md"]


def test_wheel_names_flag_a_missing_track_file():
    names = [name for name in WHEEL_NAMES if name != TRACK_FILE]

    findings = check_wheel_names(names, VERSION)

    assert len(findings) == 1
    assert TRACK_FILE in findings[0]


def test_wheel_names_accept_the_expected_layout():
    assert check_wheel_names(WHEEL_NAMES, VERSION) == []


@pytest.mark.parametrize("missing", MUST_HOLD, ids=lambda name: name.rsplit("/", 1)[-1])
def test_wheel_names_flag_a_missing_file(missing):
    names = [name for name in WHEEL_NAMES if name != missing]

    findings = check_wheel_names(names, VERSION)

    assert len(findings) == 1
    assert missing in findings[0]


@pytest.mark.parametrize("extra", ["tests/x.py", "CLAUDE.md", ".claude/x", "src/pitwall/cli.py"])
def test_wheel_names_flag_a_path_outside_the_package(extra):
    findings = check_wheel_names([*WHEEL_NAMES, extra], VERSION)

    assert len(findings) == 1
    assert extra in findings[0]


@pytest.mark.parametrize("folder", ["pitwall-0.4.0.dist-info", "pitwall_f1-0.3.0.dist-info"])
def test_wheel_names_flag_a_wrong_dist_info_name(folder):
    names = [name.replace(DIST_INFO, folder) for name in WHEEL_NAMES]

    findings = check_wheel_names(names, VERSION)

    assert any(folder in finding for finding in findings)
    assert any(f"{DIST_INFO}/METADATA" in finding for finding in findings)


def test_wheel_names_ignore_a_directory_entry():
    assert check_wheel_names([*WHEEL_NAMES, "pitwall/api/"], VERSION) == []


def test_sdist_names_accept_the_expected_layout():
    assert check_sdist_names(SDIST_NAMES, VERSION) == []


@pytest.mark.parametrize(
    "extra",
    [
        "CLAUDE.md",
        "AGENTS.md",
        ".standards/x",
        ".claude/x",
        "build/x",
        "tests/x",
        "www/x",
        "ship/x",
        "uv.lock",
        "src/README.md",
    ],
)
def test_sdist_names_flag_each_scaffold_path(extra):
    findings = check_sdist_names([*SDIST_NAMES, f"{SDIST_ROOT}/{extra}"], VERSION)

    assert len(findings) == 1
    assert extra in findings[0]


def test_sdist_names_flag_a_wrong_root_folder():
    names = [name.replace(SDIST_ROOT, "pitwall-0.4.0", 1) for name in SDIST_NAMES]

    findings = check_sdist_names(names, VERSION)

    assert any("pitwall-0.4.0/" in finding for finding in findings)
    assert any("PKG-INFO" in finding for finding in findings)


def test_sdist_names_flag_a_missing_recording_file():
    names = [name for name in SDIST_NAMES if not name.endswith("/pit.json")]

    findings = check_sdist_names(names, VERSION)

    assert len(findings) == 1
    assert "pit.json" in findings[0]


@pytest.mark.parametrize("missing", ["LICENSE", "LICENSE-DATA.md"])
def test_sdist_names_flag_a_missing_license_file(missing):
    names = [name for name in SDIST_NAMES if name != f"{SDIST_ROOT}/{missing}"]

    findings = check_sdist_names(names, VERSION)

    assert findings == [f"missing from the source archive: {missing}"]


def test_metadata_check_accepts_the_expected_text():
    assert check_metadata_text(METADATA_TEXT, VERSION) == []


def _with_line(old: str, new: str) -> str:
    assert old in METADATA_TEXT
    return METADATA_TEXT.replace(old, new)


METADATA_BREAKS = {
    "wrong name": (_with_line("Name: pitwall-f1", "Name: pitwall"), "Name: pitwall-f1"),
    "wrong version": (_with_line("Version: 0.4.0", "Version: 0.3.0"), "Version: 0.4.0"),
    "no platformdirs": (_with_line("Requires-Dist: platformdirs>=4.10\n", ""), "platformdirs>=4.10"),
    "an Author-email line": (
        _with_line(
            "Author: Pitwall contributors\n",
            "Author: Pitwall contributors\nAuthor-email: Someone <s" + "@" + "x.org>\n",
        ),
        "Author-email",
    ),
    "no License-Expression": (
        _with_line("License-Expression: MIT AND CC-BY-NC-SA-4.0\n", ""),
        "License-Expression: MIT AND CC-BY-NC-SA-4.0",
    ),
    "only the license of the code": (
        _with_line("License-Expression: MIT AND CC-BY-NC-SA-4.0", "License-Expression: MIT"),
        "License-Expression: MIT AND CC-BY-NC-SA-4.0",
    ),
    "no License-File for the code": (_with_line("License-File: LICENSE\n", ""), "License-File: LICENSE"),
    "no License-File for the data": (
        _with_line("License-File: LICENSE-DATA.md\n", ""),
        "License-File: LICENSE-DATA.md",
    ),
    "Author: Someone Else": (
        _with_line("Author: Pitwall contributors", "Author: Someone Else"),
        "Author: Pitwall contributors",
    ),
}


@pytest.mark.parametrize(("text", "named"), METADATA_BREAKS.values(), ids=METADATA_BREAKS.keys())
def test_metadata_check_flags(text, named):
    findings = check_metadata_text(text, VERSION)

    assert len(findings) == 1
    assert named in findings[0]


# uv reads the name of a header in any case. A line that starts with a space or a tab goes on with the line before it.
@pytest.mark.parametrize(
    "line",
    [
        "Requires-Dist: other>=1",
        "License-File: OTHER",
        "Requires-Dist: httpx>=0.28.1",
        "requires-dist: other>=1",
        "AUTHOR-EMAIL: Someone",
        " , other>=1",
        "\t, other>=1",
    ],
)
def test_metadata_check_flags_one_line_more_than_the_project_sets(line):
    text = _with_line("Description-Content-Type: text/markdown\n", f"Description-Content-Type: text/markdown\n{line}\n")

    assert check_metadata_text(text, VERSION) == [f"metadata holds a line that must not be there: {line}"]


def test_metadata_check_reads_the_header_only():
    assert check_metadata_text(METADATA_TEXT + "Author-email: in the body\n", VERSION) == []


def test_a_name_that_occurs_two_times_is_a_finding():
    wheel_name, sdist_name = "pitwall/__init__.py", f"{SDIST_ROOT}/PKG-INFO"

    wheel_findings = check_wheel_names([*WHEEL_NAMES, wheel_name], VERSION)
    sdist_findings = check_sdist_names([*SDIST_NAMES, sdist_name], VERSION)

    assert wheel_findings == [f"two entries with one name in the wheel: {wheel_name}"]
    assert sdist_findings == [f"two entries with one name in the source archive: {sdist_name}"]


def test_two_names_that_differ_only_in_upper_and_lower_case_are_a_finding():
    # On a disk of macOS or Windows, the second file replaces the first one.
    wheel_name, sdist_name = "pitwall/App.py", f"{SDIST_ROOT}/src/pitwall/App.py"

    wheel_findings = check_wheel_names([*WHEEL_NAMES, wheel_name], VERSION)
    sdist_findings = check_sdist_names([*SDIST_NAMES, sdist_name], VERSION)

    assert wheel_findings == [
        f"two entries with one name in the wheel: pitwall/{name}" for name in ("app.py", "App.py")
    ]
    assert sdist_findings == [
        f"two entries with one name in the source archive: {SDIST_ROOT}/src/pitwall/{name}"
        for name in ("app.py", "App.py")
    ]


# Each path starts in the right folder, and a tool of some system can still write the file to another place.
@pytest.mark.parametrize(
    "path",
    [
        "../evil.pth",
        "../evil/",
        "./app.py",
        "/app.py",
        "..\\..\\evil.pth",
        "C:evil.pth",
        "app.py\nb.py",
        "a b.py",
        "\u00e9.py",
    ],
)
def test_a_path_with_a_part_that_is_no_plain_name_is_a_finding(path):
    wheel_name, sdist_name = f"pitwall/{path}", f"{SDIST_ROOT}/src/pitwall/{path}"

    wheel_findings = check_wheel_names([*WHEEL_NAMES, wheel_name], VERSION)
    sdist_findings = check_sdist_names([*SDIST_NAMES, sdist_name], VERSION)

    assert wheel_findings == [f"not a plain path in the wheel: {wheel_name}"]
    assert sdist_findings == [f"not a plain path in the source archive: {sdist_name}"]


RECORD = f"{DIST_INFO}/RECORD"
# openssl made the two checksums: `openssl dgst -sha256 -binary`, then base64 in the form for addresses with no `=`.
RECORD_FILES = {
    "pitwall/__init__.py": b"",
    "pitwall/app.py": b"x = 1\n",
    RECORD: (
        "pitwall/__init__.py,sha256=47DEQpj8HBSa-_TImW-5JCeuQeRkm5NMpJWZG3hSuFU,0\n"
        "pitwall/app.py,sha256=nia_NpkRxFwkPGhBR7I_yeHc_PJX0pmhxjIBam_NM_Q,6\n"
        f"{RECORD},,\n"
    ).encode(),
}


def test_record_check_accepts_a_line_for_each_file():
    assert check_record(RECORD_FILES, VERSION) == []


def test_record_check_leaves_a_missing_record_to_the_check_of_the_names():
    files = {name: data for name, data in RECORD_FILES.items() if name != RECORD}

    assert check_record(files, VERSION) == []
    assert check_wheel_names([name for name in WHEEL_NAMES if name != RECORD], VERSION) == [
        f"missing from the wheel: {RECORD}"
    ]


RECORD_BREAKS = {
    "other-content": ({"pitwall/app.py": b"x = 2\n"}, "pitwall/app.py"),
    "no-content": ({"pitwall/app.py": b""}, "pitwall/app.py"),
    "a-file-with-no-line": ({"pitwall/new.py": b""}, "pitwall/new.py"),
    "a-line-with-no-file": ({RECORD: RECORD_FILES[RECORD] + b"pitwall/new.py,sha256=x,0\n"}, "pitwall/new.py"),
    "no-line-for-record": ({RECORD: RECORD_FILES[RECORD].replace(RECORD.encode() + b",,\n", b"")}, RECORD),
    "a-byte-that-is-no-text": ({RECORD: RECORD_FILES[RECORD].replace(b",6\n", b",6\xff\n")}, "pitwall/app.py"),
}


@pytest.mark.parametrize(("changed", "named"), RECORD_BREAKS.values(), ids=RECORD_BREAKS.keys())
def test_record_check_flags_each_file_that_does_not_fit_its_line(changed, named):
    assert check_record(RECORD_FILES | changed, VERSION) == [f"a file of the wheel does not fit RECORD: {named}"]


def test_version_check_accepts_the_expected_line():
    assert check_version_output(f"pitwall {VERSION}\n", VERSION) == []


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("pitwall 0.3.0\n", id="pitwall 0.3.0"),
        pytest.param("", id="empty"),
        pytest.param("pitwall 0.4.0\nsecond line\n", id="pitwall 0.4.0 plus a second line"),
        pytest.param("pitwall-f1 0.4.0\n", id="pitwall-f1 0.4.0"),
        pytest.param("pitwall 0.4.0\x85", id="pitwall 0.4.0 plus a next line mark"),
        pytest.param("pitwall 0.4.0\x0c", id="pitwall 0.4.0 plus a form feed"),
        pytest.param("pitwall 0.4.0\x1c", id="pitwall 0.4.0 plus a file separator"),
        pytest.param("pitwall 0.4.0", id="pitwall 0.4.0 with no line feed"),
    ],
)
def test_version_check_flags_a_wrong_or_empty_output(text):
    assert len(check_version_output(text, VERSION)) == 1


def test_probe_line_parser_reads_a_good_line():
    probe, findings = parse_probe_line(json.dumps(GOOD_PROBE) + "\n")

    assert findings == []
    assert probe == Probe(
        module="/v/lib/python3.13/site-packages/pitwall/__init__.py", rows=22, db="/h/.cache/pitwall/pitwall.db"
    )


PROBE_BREAKS = {
    "a line that is not JSON": "rows 22\n",
    "a JSON list": "[1, 2, 3]\n",
    "a line with a missing key": json.dumps({"module": "m", "rows": 1}) + "\n",
    "two lines": json.dumps(GOOD_PROBE) + "\n" + json.dumps(GOOD_PROBE) + "\n",
    "rows that are text": json.dumps({**GOOD_PROBE, "rows": "22"}) + "\n",
    "nothing": "",
}


@pytest.mark.parametrize("text", PROBE_BREAKS.values(), ids=PROBE_BREAKS.keys())
def test_probe_line_parser_flags(text):
    probe, findings = parse_probe_line(text)

    assert probe is None
    assert len(findings) == 1


def _good_probe_setup(tmp_path):
    venv, home, cwd = tmp_path / "venv", tmp_path / "home", tmp_path / "cwd"
    db = home / ".cache" / "pitwall" / "pitwall.db"
    db.parent.mkdir(parents=True)
    db.write_text("")
    probe = Probe(module=str(venv / "lib/python3.13/site-packages/pitwall/__init__.py"), rows=22, db=str(db))
    return probe, venv, home, cwd


def test_probe_check_accepts_a_good_result(tmp_path):
    probe, venv, home, _ = _good_probe_setup(tmp_path)

    assert check_probe(probe, venv, home, []) == []


def _other_database(tmp_path):
    other = tmp_path / "other" / "pitwall.db"
    other.parent.mkdir()
    other.write_text("")
    return str(other)


# Each case maps to the check that must fail and a function that breaks the good setup in one place.
PROBE_CHECK_BREAKS = {
    "rows 0": ("demo-rows", lambda probe, home, tmp: (probe._replace(rows=0), [])),
    "module inside the checkout": (
        "import-path",
        lambda probe, home, tmp: (probe._replace(module=str(ROOT / "src" / "pitwall" / "__init__.py")), []),
    ),
    "db outside HOME": ("cache-file", lambda probe, home, tmp: (probe._replace(db=_other_database(tmp)), [])),
    "db that is not a file": (
        "cache-file",
        lambda probe, home, tmp: (probe._replace(db=str(home / "missing.db")), []),
    ),
    "a cwd with one entry": ("working-folder", lambda probe, home, tmp: (probe, ["stray"])),
}


@pytest.mark.parametrize(("check", "breaker"), PROBE_CHECK_BREAKS.values(), ids=PROBE_CHECK_BREAKS.keys())
def test_probe_check_flags(tmp_path, check, breaker):
    probe, venv, home, _ = _good_probe_setup(tmp_path)
    probe, entries = breaker(probe, home, tmp_path)

    findings = check_probe(probe, venv, home, entries)

    assert len(findings) == 1
    assert findings[0].startswith(f"{check}: ")


def test_sdist_names_flag_a_missing_track_file():
    names = [name for name in SDIST_NAMES if not name.endswith(TRACK_FILE)]

    findings = check_sdist_names(names, VERSION)

    assert len(findings) == 1
    assert f"src/{TRACK_FILE}" in findings[0]
