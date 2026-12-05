"""The shipped track data and its table-driven loader (SPEC 24, criteria 4 and 5)."""

import json
from pathlib import Path
from typing import Any

import pytest
from trackmodel_fakes import golden, valid_track_dict

from pitwall.trackmodel import shipped
from pitwall.trackmodel.data import TrackDataError, TrackModel
from pitwall.trackmodel.shipped import DATA_DIR, SHIPPED, TrackProblem, load_shipped

SHIPPED_FILE = DATA_DIR / "yas-marina-70.json"
NAME = "yas-marina-70.json"


def test_load_shipped_returns_yas_marina_for_key_70():
    model = load_shipped(70)

    assert isinstance(model, TrackModel)
    assert (model.key, model.lap_length_m, model.layout) == (70, 5281.0, (5, 9, 10))
    assert len(model.outline) == 334
    assert len(model.lines) == 24


@pytest.mark.parametrize("key", [71, 0, -1, 10**30])
def test_load_shipped_reports_unknown_for_keys_without_data(key):
    assert load_shipped(key) == TrackProblem("unknown")


def _folder_with(tmp_path: Path, content: Any) -> Path:
    if content is not None:
        (tmp_path / NAME).write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())
    return tmp_path


BAD_FILES = {
    "missing": None,
    "empty": b"",
    "not-json": b"{nope",
    "not-utf-8": b"\xff\xfe",
    "wrong-shape": {"schema": 2},
    "list": [1, 2, 3],
    "key-differs": valid_track_dict() | {"circuit_key": 71},
}


@pytest.mark.parametrize("content", BAD_FILES.values(), ids=BAD_FILES.keys())
def test_load_shipped_reports_bad_file_and_never_raises(tmp_path, content):
    assert load_shipped(70, _folder_with(tmp_path, content)) == TrackProblem("bad_file")


def test_load_shipped_reports_bad_file_when_the_name_is_a_directory(tmp_path):
    (tmp_path / NAME).mkdir()

    assert load_shipped(70, tmp_path) == TrackProblem("bad_file")


def test_load_shipped_reads_the_file_of_the_folder_argument(tmp_path):
    folder = _folder_with(tmp_path, valid_track_dict())

    model = load_shipped(70, folder)

    assert isinstance(model, TrackModel)
    assert model.layout == (2, 2)


class _NoPath:
    """A folder that fails the test when the loader builds a path from it."""

    def __truediv__(self, other: object) -> Path:
        raise AssertionError(other)


@pytest.mark.parametrize("key", [True, False, "../x", "70", 70.5, 70.0, None, b"70", [70], {70: 1}, (70,)])
def test_load_shipped_builds_no_path_from_hostile_keys(key):
    assert load_shipped(key, _NoPath()) == TrackProblem("unknown")  # ty: ignore[invalid-argument-type] - hostile arguments on purpose


def test_the_shipped_table_names_one_file_inside_the_package_folder():
    assert dict(SHIPPED) == {70: NAME}
    assert DATA_DIR.name == "data"
    assert DATA_DIR.parent.name == "trackmodel"
    assert SHIPPED_FILE.is_file()
    with pytest.raises(TypeError):
        SHIPPED[71] = "other.json"  # ty: ignore[invalid-assignment] - the table is read only


def test_shipped_yas_marina_holds_the_pinned_facts():
    raw = SHIPPED_FILE.read_bytes()
    data = json.loads(raw)

    assert len(raw) <= 262_144
    assert raw.endswith(b"}\n")
    assert not raw.endswith(b"\n\n")
    assert list(data) == ["schema", "circuit_key", "lap_length_m", "layout", "outline", "lines"]
    assert (data["schema"], data["circuit_key"], data["lap_length_m"], data["layout"]) == (1, 70, 5281.0, [5, 9, 10])
    assert len(data["outline"]) == 334
    assert (data["outline"][0], data["outline"][-1]) == ([227.0, 2047.0], [1111.0, 2143.0])
    assert [line["id"] for line in data["lines"]] == list(range(24))
    assert all(line["reference_s"] is not None for line in data["lines"])
    lines = data["lines"]
    assert (lines[0]["distance_m"], lines[0]["reference_s"]) == (
        pytest.approx(195.605, abs=5e-4),
        pytest.approx(2.287, abs=5e-4),
    )
    assert lines[11]["distance_m"] == pytest.approx(2819.758, abs=5e-4)
    assert (lines[23]["distance_m"], lines[23]["reference_s"]) == (
        pytest.approx(5146.416, abs=5e-4),
        pytest.approx(1.051, abs=5e-4),
    )


def test_shipped_lines_equal_the_spike_lines_in_the_golden_table():
    shipped = json.loads(SHIPPED_FILE.read_text(encoding="utf-8"))["lines"]
    spike = golden()["track"]["lines"]

    assert [line["id"] for line in shipped] == [line["id"] for line in spike]
    for mine, theirs in zip(shipped, spike, strict=True):
        assert abs(mine["distance_m"] - theirs["distance_m"]) <= 1e-6
        assert abs(mine["reference_s"] - theirs["reference_s"]) <= 1e-9
    assert json.loads(SHIPPED_FILE.read_text(encoding="utf-8"))["outline"] == golden()["track"]["outline"]


def test_load_shipped_parses_a_key_once(monkeypatch):
    shipped._default_model.cache_clear()
    calls = []
    real = shipped.load_track_file

    def counting(path, key):
        calls.append(key)
        return real(path, key)

    monkeypatch.setattr(shipped, "load_track_file", counting)

    first, second = load_shipped(70), load_shipped(70)

    assert first is second
    assert isinstance(first, TrackModel)
    assert calls == [70]


def test_a_failed_shipped_load_is_not_cached(monkeypatch):
    shipped._default_model.cache_clear()
    real = shipped.load_track_file
    answers = [TrackDataError("track data: file is not valid"), None]

    def flaky(path, key):
        answer = answers.pop(0)
        if answer is not None:
            raise answer
        return real(path, key)

    monkeypatch.setattr(shipped, "load_track_file", flaky)

    failed, recovered = load_shipped(70), load_shipped(70)

    assert failed == TrackProblem("bad_file")
    assert isinstance(recovered, TrackModel)
