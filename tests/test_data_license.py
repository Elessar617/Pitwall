"""LICENSE-DATA.md has a row for each data file and image from another project, and the pages name its license."""

import json
import re
import subprocess
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
NOTICE = "LICENSE-DATA.md"
NOTICE_LINK = f"https://github.com/Elessar617/Pitwall/blob/main/{NOTICE}"
LICENSE_NAME = "CC BY-NC-SA 4.0"
LICENSE_LINK = "https://creativecommons.org/licenses/by-nc-sa/4.0/"
DEMO = "src/pitwall/demo_data/1285_11291_excerpt/"
MAP = "src/pitwall/trackmodel/data/yas-marina-70.json"
FEED = "F1 live-timing feed"
# The folders that can hold data or an image. Each file in them needs a row, except the files of OWN_WORK.
DATA_FOLDERS = ("src/pitwall", "tests/fixtures", "www/assets")
# Code, the marker file for type checkers, a README, and the table definitions of the cache hold no outside data.
OWN_WORK = re.compile(r"\.py$|/py\.typed$|/README\.md$|^tests/fixtures/schema/")
# The first cell of a table row holds one path in backticks. The path of a folder ends with a slash.
ROW = re.compile(r"^\| `([^`]+)` \| ([^|]+) \| ([^|]+) \|$", re.MULTILINE)
# What section 3(a) of the license asks for when somebody shares the data. The license and its conditions are complete
# sentences, because the name of the license also occurs in the sentence that says where the license does not apply.
TERMS = {
    "the files of the license": "The files in the first two tables hold data of other projects, or Pitwall made them "
    "from this data.",
    "the license": f"The MIT license does not cover them. Their license is [{LICENSE_NAME}]({LICENSE_LINK}).",
    "the condition about the source": "1. Name the source and the license, and say what you changed.",
    "the condition about commerce": "2. Do not use the data for a commercial purpose.",
    "the condition about a changed copy": "3. Share a changed copy under the same license.",
    "the copyright line of OpenF1": "© OpenF1",
    "the link to OpenF1": "https://openf1.org/",
    "the link to Jolpica-F1": "https://github.com/jolpica/jolpica-f1",
    "the note about the warranty": "The data comes with no warranty.",
    "the changes": "| What Pitwall changed |",
    "the values outside the tables": "These values keep the license of their source.",
}


class Row(NamedTuple):
    path: str
    source: str
    change: str


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def rows(text: str) -> list[Row]:
    return [Row(*cells) for cells in ROW.findall(text)]


def section(title: str) -> str:
    return read(NOTICE).partition(f"\n## {title}\n")[2].partition("\n## ")[0]


def tracked(*folders: str) -> list[str]:
    listing = subprocess.run(  # noqa: S603 - a fixed command with the folder names of this file
        ["git", "ls-files", *folders],  # noqa: S607 - git comes from the PATH of the developer
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return listing.stdout.splitlines()


def has_row(name: str, paths: Iterable[str]) -> bool:
    return any(name == path or (path.endswith("/") and name.startswith(path)) for path in paths)


def without_row(names: Sequence[str]) -> list[str]:
    paths = [row.path for row in rows(read(NOTICE))]
    return [name for name in names if not has_row(name, paths)]


def seconds(window: dict[str, str]) -> float:
    return (datetime.fromisoformat(window["end"]) - datetime.fromisoformat(window["start"])).total_seconds()


def test_each_data_file_has_a_row():
    names = [name for name in tracked(*DATA_FOLDERS) if not OWN_WORK.search(name)]

    assert MAP in names
    assert without_row(names) == []


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("src/pitwall/trackmodel/data/monza-39.json", id="a map of one more circuit"),
        pytest.param("src/pitwall/demo_data/1287_11307_excerpt/laps.json", id="one more demo recording"),
        pytest.param("tests/fixtures/openf1/laps.json", id="one more test recording"),
    ],
)
def test_a_new_data_file_has_no_row(name):
    assert without_row([name]) == [name]


def test_each_row_names_a_path_that_git_tracks():
    files = tracked()
    paths = [row.path for row in rows(read(NOTICE))]

    assert paths
    assert [path for path in paths if not any(has_row(name, [path]) for name in files)] == []


def test_the_section_of_the_package_holds_the_rows_of_the_package():
    of_the_package = [row for row in rows(read(NOTICE)) if row.path.startswith("src/pitwall/")]

    assert [row.path for row in of_the_package] == [DEMO, MAP]
    assert rows(section("Data in the package")) == of_the_package
    assert [row.path for row in of_the_package if not row.source.startswith("OpenF1: ")] == []


def test_the_row_of_the_demo_says_what_the_script_kept():
    manifest = json.loads(read(f"{DEMO}manifest.json"))
    cars_with_each_position = {point["driver_number"] for point in json.loads(read(f"{DEMO}location.json"))}
    (change,) = [row.change for row in rows(read(NOTICE)) if row.path == DEMO]
    earlier = "For the laps, the race order and the car positions, it also kept the last earlier record of each car."

    assert earlier in change
    assert seconds(manifest["replay_window"]) == 60
    assert "and the race messages to one minute." in change
    assert "the drivers and the stints of the complete race." in change
    assert seconds(manifest["location_window"]) == 150
    assert "It kept 150 seconds of car positions" in change
    # tests/test_replay.py checks that location_all.json holds at most one position of each car per second.
    assert "at most one position of each car per second" in change
    assert cars_with_each_position == {1}
    assert "each position of car 1." in change


def test_the_section_of_the_feed_names_each_row_with_times_of_the_feed():
    # The contributors know of no license for the feed, so the license of the first two tables cannot cover its times.
    # The recordings come only from the feed, so their row stays out of these two tables.
    with_feed = [row.path for row in rows(read(NOTICE)) if FEED in row.source]
    of_the_feed = section(f"Data of the {FEED}")
    text = " ".join(of_the_feed.split())

    assert with_feed == [MAP, "tests/fixtures/trackmodel/", "tests/fixtures/f1feed/"]
    assert [row.path for row in rows(of_the_feed)] == ["tests/fixtures/f1feed/"]
    assert [path for path in with_feed if f"`{path}`" not in text] == []
    assert f"So neither the MIT license nor {LICENSE_NAME} covers the recordings in `tests/fixtures/f1feed/`." in text
    assert "Some other files of the repository quote values from this feed" in text
    assert "This page gives no license for what comes from the feed." in text
    assert f"This license does not cover what comes from the {FEED}." in " ".join(read(NOTICE).split())


@pytest.mark.parametrize("term", TERMS.values(), ids=TERMS.keys())
def test_the_notice_holds_each_term_that_the_license_asks_for(term):
    assert term in " ".join(read(NOTICE).split())


@pytest.mark.parametrize("name", ["README.md", "www/reference/credits.md"])
def test_each_page_names_the_license_of_the_data_and_links_to_the_notice(name):
    page = " ".join(read(name).split())

    assert f"[{LICENSE_NAME}]({LICENSE_LINK})" in page
    assert f"[`{NOTICE}`]({NOTICE_LINK}) names the data files and images that hold data of another project." in page
    assert "MIT license" in page
