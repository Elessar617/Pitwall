"""The output helpers that the job programs share: the scheduler uses them, and the module imports the standard library only."""

import argparse
import ast
import contextlib
import io
import os
import sys
from pathlib import Path

import pytest
import schedule_feed_recorder as sched
from schedule_feed_fakes import World, closed_stringio, no_real_world  # noqa: F401 - pytest finds the fixture by name

import pitwall.jobio as jobio


def test_the_scheduler_uses_the_output_helpers_of_pitwall_jobio():
    names = ("hide_closed_stdout", "write_stderr", "Output", "open_without_waiting", "point_at_null_device")

    assert [getattr(sched, name) is getattr(jobio, name) for name in names] == [True] * len(names)


def test_the_scheduler_uses_the_count_check_of_pitwall_jobio():
    assert sched.whole_number is jobio.whole_number


# One text for each id, and the count that `whole_number(1, 30)` takes from it (None: the check refuses the text).
COUNT_CASES = {
    "one-digit": ("7", 7),
    "the-high-limit": ("30", 30),
    "above-the-high-limit": ("31", None),
    "below-the-low-limit": ("0", None),
    "with-a-sign": ("+7", None),
    "with-a-point": ("7.0", None),
    "with-digits-of-another-script": ("\u0667", None),
    "five-digits": ("00007", None),
}


@pytest.mark.parametrize(("text", "expected"), COUNT_CASES.values(), ids=COUNT_CASES.keys())
def test_whole_number_takes_ascii_digits_in_its_range_only(text, expected):
    check = jobio.whole_number(1, 30)

    if expected is None:
        with pytest.raises(argparse.ArgumentTypeError, match="must be a whole number from 1 to 30"):
            check(text)
    else:
        assert check(text) == expected


def closed_file() -> io.TextIOBase:
    with Path(os.devnull).open("w", encoding="utf-8") as stream:
        return stream


def detached_stream() -> io.TextIOBase:
    """A stream without its buffer: each use raises ValueError, also the read of `closed`."""
    stream = io.TextIOWrapper(io.BytesIO())
    stream.detach()
    return stream


CLOSED_STREAMS = {"closed-file": closed_file, "closed-stream": closed_stringio, "detached-stream": detached_stream}
# Each variable that decides the color before argparse of Python 3.14 asks stdout if it is a terminal.
COLOR_VARIABLES = ("PYTHON_COLORS", "NO_COLOR", "FORCE_COLOR", "TERM")


@pytest.mark.usefixtures("no_real_world")
@pytest.mark.parametrize(("argv", "code"), [(["--help"], 0), (["frobnicate"], 2)], ids=["help", "bad-argument"])
@pytest.mark.parametrize("make_stdout", CLOSED_STREAMS.values(), ids=CLOSED_STREAMS.keys())
@pytest.mark.parametrize("program", ["main", "refresh"])
def test_a_job_program_with_a_closed_stdout_answers_on_stderr(
    tmp_path, capsys, monkeypatch, program, make_stdout, argv, code
):
    for name in COLOR_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    stdout = make_stdout()
    monkeypatch.setattr(sys, "stdout", stdout)

    with pytest.raises(SystemExit) as done:
        getattr(World(tmp_path), program)(*argv)

    assert done.value.code == code
    assert "usage: " in capsys.readouterr().err
    # The run after the parser meets the closed stream itself, and `Output` marks it.
    assert sys.stdout is stdout


def test_the_null_device_helper_leaves_a_descriptor_open_when_the_null_device_gets_the_same_number():
    # The lowest free descriptor is the one that the helper opens next, so the null device gets the number of the stream.
    descriptor = os.open(os.devnull, os.O_RDONLY)
    os.close(descriptor)

    class Stream:
        def fileno(self) -> int:
            return descriptor

    try:
        result = jobio.point_at_null_device(Stream())
        os.fstat(descriptor)
    finally:
        with contextlib.suppress(OSError):
            os.close(descriptor)

    assert result is None


def test_the_output_module_imports_only_the_standard_library():
    tree = ast.parse(Path(jobio.__file__).read_text(encoding="utf-8"))
    roots = {
        alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    }
    roots |= {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}

    assert roots
    assert roots <= set(sys.stdlib_module_names)
