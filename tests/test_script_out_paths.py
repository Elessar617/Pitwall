"""Three scripts write one file at `--out`, in one step. A failure gives exit 2, one line on stderr and no change."""

import contextlib
import errno
import os
import resource
import stat
from collections.abc import Iterator
from pathlib import Path

import derive_circuit_lines
import make_f1feed_fixture
import make_session_switch_fixture
import pytest
from schedule_feed_fakes import locked_folder
from test_derive_circuit_lines import build

FIXTURE_SCRIPTS = (make_f1feed_fixture, make_session_switch_fixture)
SCRIPTS = (*FIXTURE_SCRIPTS, derive_circuit_lines)
LONGEST_NAME = "n" * 255  # the limit of a name on macOS and Linux, in bytes

# Each path is below a folder that holds the file `file` and the locked folder `locked`.
UNWRITABLE = [
    pytest.param(script, out, cause, id=f"{script.__name__}-{name}")
    for name, scripts, out, cause in (
        ("in-a-locked-folder", SCRIPTS, "locked/out", errno.EACCES),
        ("a-name-above-the-limit", SCRIPTS, LONGEST_NAME + "n", errno.ENAMETOOLONG),
        # The fixture scripts make the folder of --out first. The circuit script does not.
        ("below-a-file", FIXTURE_SCRIPTS, "file/out", errno.EEXIST),
        ("below-a-file", (derive_circuit_lines,), "file/out", errno.ENOTDIR),
        ("in-a-missing-folder", (derive_circuit_lines,), "none/out", errno.ENOENT),
    )
    for script in scripts
]
WRITABLE = [
    *(pytest.param(script, LONGEST_NAME, id=f"{script.__name__}-the-longest-name") for script in SCRIPTS),
    *(pytest.param(script, "new/sub/out", id=f"{script.__name__}-in-a-new-folder") for script in FIXTURE_SCRIPTS),
]


def good_inputs(script, folder: Path) -> list[str]:
    """Return the arguments of a run with valid inputs, without `--out`."""
    if script is derive_circuit_lines:
        return build(folder).argv()[:-2]
    raw = folder / "raw.txt"
    raw.write_text('{}\n{"type":3,"result":{}}\n', encoding="utf-8")
    return [str(raw)]


def write_error(script, cause: int) -> str:
    """Return the one line of a failed write. It names the cause, and it holds no path."""
    text = "cannot write --out or make its folder" if script in FIXTURE_SCRIPTS else "cannot write --out"
    return f"{script.__name__}: {text}: {os.strerror(cause)}\n"


@contextlib.contextmanager
def file_size_limit(size: int) -> Iterator[None]:
    """Limit each file to `size` bytes. A longer write then fails in the middle, as on a full disk."""
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))


@pytest.mark.parametrize(("script", "out", "cause"), UNWRITABLE)
def test_script_names_the_cause_when_it_cannot_write_out(tmp_path, capsys, script, out, cause):
    argv = good_inputs(script, tmp_path)
    place = tmp_path / "place"
    place.mkdir()
    (place / "file").write_text("keep me\n", encoding="utf-8")

    with locked_folder(place / "locked"):
        code = script.main([*argv, "--out", str(place / out)])

    shown = capsys.readouterr()
    assert (code, shown.out, shown.err) == (2, "", write_error(script, cause))
    assert sorted(path.name for path in place.rglob("*")) == ["file", "locked"]
    assert (place / "file").read_text(encoding="utf-8") == "keep me\n"


@pytest.mark.parametrize("script", SCRIPTS)
def test_a_write_that_fails_in_the_middle_leaves_the_old_out_file(tmp_path, capsys, script):
    argv = good_inputs(script, tmp_path)
    out = tmp_path / "place" / "out"
    out.parent.mkdir()
    out.write_text("old\n", encoding="utf-8")

    with file_size_limit(10):
        code = script.main([*argv, "--out", str(out)])

    shown = capsys.readouterr()
    assert (code, shown.out, shown.err) == (2, "", write_error(script, errno.EFBIG))
    assert out.read_text(encoding="utf-8") == "old\n"
    assert list(out.parent.iterdir()) == [out]


@pytest.mark.parametrize("script", SCRIPTS)
@pytest.mark.parametrize("name", ["folder", "pipe", "link-to-a-file"])
def test_script_refuses_an_out_that_is_no_plain_file(tmp_path, capsys, script, name):
    argv = good_inputs(script, tmp_path)
    (tmp_path / "folder").mkdir()
    os.mkfifo(tmp_path / "pipe")
    (tmp_path / "file").write_text("keep me\n", encoding="utf-8")
    (tmp_path / "link-to-a-file").symlink_to(tmp_path / "file")

    # The reader is there so that a script that opens the pipe does not wait without end.
    reader = os.open(tmp_path / "pipe", os.O_RDONLY | os.O_NONBLOCK)
    try:
        code = script.main([*argv, "--out", str(tmp_path / name)])
    finally:
        os.close(reader)

    shown = capsys.readouterr()
    owner = "an" if script is derive_circuit_lines else "the"
    text = f"--out must be a new path or a plain file, and not a symlink or {owner} input file"
    assert (code, shown.out, shown.err) == (2, "", f"{script.__name__}: {text}\n")
    assert list((tmp_path / "folder").iterdir()) == []
    assert (tmp_path / "pipe").is_fifo()
    assert (tmp_path / "link-to-a-file").is_symlink()
    assert (tmp_path / "file").read_text(encoding="utf-8") == "keep me\n"


@pytest.mark.parametrize(("script", "out"), WRITABLE)
def test_script_writes_one_file_that_each_user_can_read(tmp_path, capsys, script, out):
    argv = good_inputs(script, tmp_path)
    place = tmp_path / "place"
    place.mkdir()

    code = script.main([*argv, "--out", str(place / out)])

    assert (code, capsys.readouterr().err) == (0, "")
    assert [path for path in place.rglob("*") if path.is_file()] == [place / out]
    assert stat.S_IMODE((place / out).stat().st_mode) == 0o644


@pytest.mark.parametrize("script", SCRIPTS)
def test_script_keeps_an_input_whose_name_is_that_of_out_plus_tmp(tmp_path, script):
    argv = good_inputs(script, tmp_path)
    index = argv.index("--recording") + 1 if script is derive_circuit_lines else 0
    recording = Path(argv[index]).rename(tmp_path / "out.tmp")
    argv[index] = str(recording)
    before = recording.read_bytes()

    assert script.main([*argv, "--out", str(tmp_path / "out")]) == 0

    assert (tmp_path / "out").is_file()
    assert recording.read_bytes() == before
