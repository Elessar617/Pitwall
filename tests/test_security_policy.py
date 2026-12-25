"""SECURITY.md describes Pitwall: a private path for a report, the limits of the app, and the scripts that install jobs."""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "pitwall"
REPOSITORY = "https://github.com/Elessar617/Pitwall"
CODE = re.compile(r"`([^`\n]+)`")
ADDRESS = re.compile(r"\b(https?|wss?)://([A-Za-z0-9.-]+)")
MAIL_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# The order matters: the button for a private report comes first, and an issue without details is only the second way.
REPORT_STEPS = (
    "Do not put the details of a security problem in a public issue.",
    f"({REPOSITORY}/security)",
    'If it shows the button "Report a vulnerability", use this button and stop here.',
    f"({REPOSITORY}/issues/new)",
    "Write only that you have a security report.",
    "The maintainer then opens a draft security advisory on GitHub and adds you to it.",
)
# The words of each limit. The tests of the app check the behavior, and this table keeps the meaning of the text.
LIMITS = {
    "no login": "Pitwall has no login. It never asks for a password, an API key or a token.",
    "two hosts": "The app connects to two hosts, both over HTTPS.",
    "live data": "`livetiming.formula1.com` gives the live data, and the app connects to it only with `--live`.",
    "control characters": "The app removes control characters, except tab and line feed, from network text before it "
    "shows the text.",
    "one database": "The app keeps its data in one database file in your user cache folder.",
    "screenshot": "The app writes one more file only when you ask for it. The command `Screenshot` of the command "
    "palette (Ctrl+P) saves a picture of the screen in your downloads folder.",
    "no background job": "The app installs no background job.",
    "jobs of the scripts": "They do this only after you run their command `install` or `selftest`.",
    "scripts outside the package": "The package does not hold these scripts.",
}
# On macOS, launchd holds the background jobs of a user. A file with one of these words works with such jobs, and so
# does a script that imports one of the two schedulers.
LAUNCHD = re.compile(r"launchctl|LaunchAgents|^\s*(?:import|from)\s+schedule_feed_", re.MULTILINE)
# The recorder uses launchctl only to remove its own job after the recording.
REMOVES_ITS_JOB = "scripts/record_feed.py"


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def policy() -> str:
    return " ".join(read("SECURITY.md").split())


def tracked() -> list[str]:
    listing = subprocess.run(
        ["git", "ls-files"],  # noqa: S607 - git comes from the PATH of the developer
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return listing.stdout.splitlines()


def test_the_policy_covers_the_code_that_the_readme_starts():
    # GitHub holds only the old tag v0.3.0, and PyPI holds nothing. So "newest release" leads a reader to old code.
    assert "Only the newest code of the branch `main` gets security corrections." in policy()
    assert "newest release" not in policy()
    # An address with no branch and no tag gives the newest commit of the default branch.
    assert f"\nuvx --from git+{REPOSITORY} pitwall\n" in read("README.md")


def test_the_policy_gives_the_steps_of_a_private_report_in_order():
    text = policy()

    places = [text.find(step) for step in REPORT_STEPS]

    assert -1 not in places
    assert places == sorted(places)


@pytest.mark.parametrize("limit", LIMITS.values(), ids=LIMITS.keys())
def test_the_policy_states_each_limit(limit):
    assert limit in policy()


def test_the_policy_names_each_host_of_the_app():
    modules = {path: path.read_text(encoding="utf-8") for path in PACKAGE.rglob("*.py")}
    addresses = {found for text in modules.values() for found in ADDRESS.findall(text)}

    assert len(addresses) == 2
    assert [address for address in addresses if address[0] != "https" or f"`{address[1]}`" not in policy()] == []
    # The search reads only a complete address. So each address of the code names its host, and f"https://{HOST}" fails.
    assert [path for path, text in modules.items() if text.count("://") != len(ADDRESS.findall(text))] == []


def test_the_policy_names_each_script_that_installs_a_launchd_job():
    with_launchd = [name for name in tracked() if name.startswith("scripts/") and LAUNCHD.search(read(name))]
    named = [name for name in CODE.findall(policy()) if name.startswith("scripts/")]

    assert REMOVES_ITS_JOB in with_launchd
    assert "bootstrap" not in read(REMOVES_ITS_JOB)
    assert named == [name for name in with_launchd if name != REMOVES_ITS_JOB]


def test_the_package_holds_no_code_that_works_with_launchd():
    modules = [path for path in PACKAGE.rglob("*.py") if LAUNCHD.search(path.read_text(encoding="utf-8"))]

    assert modules == []


def test_each_path_in_the_policy_is_a_file_that_git_tracks():
    paths = [text for text in CODE.findall(policy()) if "/" in text]

    assert paths
    assert [path for path in paths if path not in tracked()] == []


@pytest.mark.parametrize("word", ["npm", "scaffold", ".claude", "MCP"])
def test_the_policy_names_nothing_of_the_old_scaffold(word):
    assert word not in policy()


def test_the_policy_holds_no_mail_address():
    assert MAIL_ADDRESS.findall(policy()) == []
