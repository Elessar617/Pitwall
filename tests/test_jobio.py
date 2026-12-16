"""The output helpers that the job programs share: the scheduler uses them, and the module imports the standard library only."""

import argparse
import ast
import contextlib
import os
import sys
from pathlib import Path

import pytest
import schedule_feed_recorder as sched

import pitwall.jobio as jobio


def test_the_scheduler_uses_the_output_helpers_of_pitwall_jobio():
    names = ("write_stderr", "Output", "open_without_waiting", "point_at_null_device")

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
