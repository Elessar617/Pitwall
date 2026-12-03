"""A ledger line that is nested too deeply gives the ValueError that names the file and the line."""

import json
from pathlib import Path

import pytest
from live_probe import read_ledger

GOOD = json.dumps({"kind": "event", "name": "ok"}).encode()
# 200000 brackets are far past the nesting depth that the JSON decoder accepts.
DEEP = b"[" * 200000


def test_read_ledger_names_the_file_and_line_of_a_too_deeply_nested_line(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    path.write_bytes(GOOD + b"\n" + DEEP + b"\n" + GOOD + b"\n")

    with pytest.raises(ValueError, match=r"^.*ledger\.jsonl:2: not valid JSON$"):
        read_ledger(path)


def test_read_ledger_does_not_skip_a_too_deeply_nested_last_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "ledger.jsonl"
    path.write_bytes(GOOD + b"\n" + DEEP + b"\n")

    with pytest.raises(ValueError, match=r"ledger\.jsonl:2: not valid JSON"):
        read_ledger(path)

    assert capsys.readouterr().err == ""


def test_read_ledger_still_skips_a_last_line_cut_short(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "ledger.jsonl"
    path.write_bytes(GOOD + b"\n" + b'{"kind": "sam')

    records = read_ledger(path)

    assert records == [{"kind": "event", "name": "ok"}]
    assert len(capsys.readouterr().err.splitlines()) == 1
