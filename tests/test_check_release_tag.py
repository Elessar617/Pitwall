"""scripts/check_release_tag.py stops a release when the tag is not `v` plus the package version."""

import tomllib
from pathlib import Path

import pytest
from check_release_tag import main, tag_matches

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def _project_file(tmp_path, body):
    path = tmp_path / "pyproject.toml"
    path.write_text(body, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("tag", "version", "expected"),
    [
        ("v0.4.0", "0.4.0", True),
        ("0.4.0", "0.4.0", False),
        ("v0.4.1", "0.4.0", False),
        ("v0.4.0-rc1", "0.4.0", False),
        ("V0.4.0", "0.4.0", False),
        ("v 0.4.0", "0.4.0", False),
        ("", "0.4.0", False),
        ("v", "", False),
    ],
    ids=["match", "no v", "other patch", "suffix", "capital V", "space", "empty tag", "empty version"],
)
def test_tag_matches(tag, version, expected):
    assert tag_matches(tag, version) is expected


def test_a_match_exits_0_and_prints_nothing(tmp_path, capsys):
    path = _project_file(tmp_path, '[project]\nversion = "0.4.0"\n')

    assert main(["v0.4.0"], pyproject=path) == 0
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")


def test_a_mismatch_exits_1_with_the_message(tmp_path, capsys):
    path = _project_file(tmp_path, '[project]\nversion = "0.4.0"\n')

    assert main(["v0.4.1"], pyproject=path) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "check_release_tag: tag v0.4.1 does not match version 0.4.0\n"


def test_no_argument_exits_2(capsys):
    with pytest.raises(SystemExit) as exc_info:
        main([])

    assert exc_info.value.code == 2
    assert "usage" in capsys.readouterr().err


@pytest.mark.parametrize(
    "body",
    [
        None,
        "[tool]\nx = 1\n",
        "[project]\nname = 'x'\n",
        "not toml [",
        'project = "x"\n',
        "project = [1]\n",
        "[project]\nversion = 4\n",
        pytest.param("x = " + "[" * 5000 + "]" * 5000, id="nested too deep"),
    ],
)
def test_a_missing_version_exits_3(tmp_path, capsys, body):
    path = tmp_path / "pyproject.toml" if body is None else _project_file(tmp_path, body)

    assert main(["v0.4.0"], pyproject=path) == 3
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"check_release_tag: cannot read the version from {path}\n"


def test_help_lists_the_four_codes(capsys):
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])

    out = capsys.readouterr().out
    assert exc_info.value.code == 0
    for line in (
        "  0  the tag matches",
        "  1  the tag does not match",
        "  2  usage error",
        "  3  the version cannot be read",
    ):
        assert line in out
    # A number of this project gets old at each release.
    assert "for example v1.2.3." in out


def test_the_repository_tag_for_the_package_version_matches():
    version = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["version"]

    assert main(["v" + version]) == 0
