"""The script that derives the data file of a circuit, run on a synthetic recording (SPEC 24, criteria 31 to 34)."""

import ast
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import derive_circuit_lines as script
import pytest
from deep_json import CLOSED_LIST
from schedule_feed_fakes import locked_folder
from trackmodel_fakes import golden

from pitwall.trackmodel.data import parse_track

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "derive_circuit_lines.py"

# The circuit of the tests: a square of 100 units a side, with its first vertex at (10, 10). Cars run along it at
# 20 units a second, so a lap takes 20 s. One unit is 2 m (a lap of 800 m). The 4 lines stand at the middle of the sides.
START = datetime(2026, 12, 4, 10, 0, tzinfo=UTC).timestamp()
SPEED = 20.0
LAP_UNITS = 400.0
LAP_M = 800.0
LINE_UNITS = (50.0, 150.0, 250.0, 350.0)
LAYOUT = (2, 1, 1)
LINE_SEGMENT = ((0, 0), (0, 1), (1, 0), (2, 0))
LAPS = 5
DRIVERS = ((1, 0.0), (2, 3.0), (3, 6.0))
SAMPLE_S = 0.5
SUMMARY = "circuit=70 crossings=60 drivers=3 lines=4 references=4 outline_points=4 spread_median_m=0.0"


def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat()


def xy_at(units: float) -> tuple[float, float]:
    """Return the place on the square after `units` of lap, from the first vertex."""
    s = units % LAP_UNITS
    if s < 100:
        return 10 + s, 10
    if s < 200:
        return 110, 10 + s - 100
    if s < 300:
        return 110 - (s - 200), 110
    return 10, 110 - (s - 300)


def crossing_time(offset: float, lap: int, line: int) -> float:
    return START + offset + (LAP_UNITS * lap + LINE_UNITS[line]) / SPEED


@dataclass
class Built:
    """The files of one synthetic input, and the arguments that name them."""

    root: Path
    recording: Path
    location: Path
    outline: Path
    out: Path
    extra: list[str] = field(default_factory=list)

    def argv(self, *, key: str = "70", lap: str = "800") -> list[str]:
        recording, location, outline, out = self.recording, self.location, self.outline, self.out
        return [
            *("--recording", str(recording)),
            *("--location", str(location)),
            *("--outline", str(outline)),
            *("--lap-m", lap),
            *("--key", key),
            *("--out", str(out)),
        ]


def _record(arguments: list[Any]) -> str:
    return json.dumps({"type": 1, "target": "feed", "arguments": arguments})


def _snapshot(layout: tuple[int, ...] | None) -> str:
    sectors = [{"Segments": [{"Status": 0} for _ in range(size)]} for size in layout or ()]
    timing = {"Lines": {"1": {"Sectors": sectors}}} if layout else {"Lines": {}}
    return json.dumps({"type": 3, "invocationId": "0", "result": {"TimingData": timing}})


def _crossing_record(driver: int, line: int, when: float) -> str:
    sector, segment = LINE_SEGMENT[line]
    change = {"Lines": {str(driver): {"Sectors": {str(sector): {"Segments": {str(segment): {"Status": 2048}}}}}}}
    return _record(["TimingData", change, iso(when)])


Keep = Callable[[int, int, int], bool]


def _keep_all(driver: int, lap: int, line: int) -> bool:
    return True


def write_recording(path: Path, keep: Keep, layout: tuple[int, ...] | None = LAYOUT) -> None:
    lines = ["{}", _snapshot(layout)]
    found = [
        (crossing_time(offset, lap, line), driver, line)
        for driver, offset in DRIVERS
        for lap in range(LAPS)
        for line in range(len(LINE_UNITS))
        if keep(driver, lap, line)
    ]
    lines += [_crossing_record(driver, line, when) for when, driver, line in sorted(found)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_location(folder: Path, origin_line: int | None, with_origin: bool) -> None:
    """Write 3 location files. With `origin_line`, the samples within 0.5 s of its crossings leave out, and
    `with_origin` puts a (0, 0) point at each of those times."""
    folder.mkdir()
    for driver, offset in DRIVERS:
        cut = {crossing_time(offset, lap, origin_line) for lap in range(LAPS)} if origin_line is not None else set()
        points = []
        steps = int((LAPS * LAP_UNITS / SPEED) / SAMPLE_S) + 1
        for step in range(steps):
            when = START + offset + step * SAMPLE_S
            gone = any(abs(when - crossing) <= SAMPLE_S for crossing in cut)
            x, y = (0, 0) if gone else xy_at(step * SAMPLE_S * SPEED)
            if gone and not with_origin:
                continue
            points.append({"date": iso(when), "x": x, "y": y, "driver_number": driver})
        (folder / f"p2_location_{driver}.json").write_text(json.dumps(points), encoding="utf-8")


def write_outline(path: Path, with_origin: bool = False) -> None:
    corners = [(10, 10), (110, 10), (110, 110), (10, 110)]
    points = ([(0, 0)] if with_origin else []) + corners
    rows = [{"date": iso(START - 1000 + index), "x": x, "y": y} for index, (x, y) in enumerate(points)]
    path.write_text(json.dumps(rows), encoding="utf-8")


def build(tmp_path: Path, name: str = "case", *, keep: Keep = _keep_all, origin_line: int | None = None) -> Built:
    root = tmp_path / name
    root.mkdir()
    built = Built(root, root / "raw.txt", root / "location", root / "outline.json", root / "out.json")
    write_recording(built.recording, keep)
    write_location(built.location, origin_line, with_origin=False)
    write_outline(built.outline)
    return built


def run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = script.main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _derived(built: Built, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    code, _, err = run(built.argv(), capsys)
    assert (code, err) == (0, "")
    return json.loads(built.out.read_text(encoding="utf-8"))


def test_script_derives_the_built_lines_from_a_synthetic_recording(tmp_path, capsys):
    data = _derived(build(tmp_path), capsys)

    model = parse_track(data)
    assert (model.key, model.lap_length_m, model.layout) == (70, 800.0, LAYOUT)
    assert [line.id for line in model.lines] == [0, 1, 2, 3]
    for line in model.lines:
        assert abs(line.distance_m - LINE_UNITS[line.id] * LAP_M / LAP_UNITS) <= 1.0
        assert line.reference_s is not None
        assert abs(line.reference_s - 100.0 / SPEED) <= 0.05
    assert model.outline[0] == (10.0, 10.0)


def test_script_skips_a_line_with_fewer_than_5_samples(tmp_path, capsys):
    def keep(driver: int, lap: int, line: int) -> bool:
        return line != 2 or (driver == 1 and lap < 4)

    data = _derived(build(tmp_path, keep=keep), capsys)

    assert [line["id"] for line in data["lines"]] == [0, 1, 3]
    # The line 3 follows the line 1 among the counted lines, so its time is the time of two stretches.
    assert data["lines"][2]["reference_s"] == pytest.approx(10.0, abs=0.05)


def test_script_counts_a_line_with_exactly_5_samples(tmp_path, capsys):
    def keep(driver: int, lap: int, line: int) -> bool:
        return line != 2 or (driver == 1 and lap < 5)

    data = _derived(build(tmp_path, keep=keep), capsys)

    assert [line["id"] for line in data["lines"]] == [0, 1, 2, 3]


def test_script_gives_a_null_reference_for_a_line_with_no_timed_predecessor(tmp_path, capsys):
    def keep(driver: int, lap: int, line: int) -> bool:
        return line == 2 if driver == 3 else line != 2

    data = _derived(build(tmp_path, keep=keep), capsys)

    assert [line["id"] for line in data["lines"]] == [0, 1, 2, 3]
    references = [line["reference_s"] for line in data["lines"]]
    assert references[2] is None
    assert references[3] is None
    assert references[0] == pytest.approx(5.0, abs=0.05)
    assert references[1] == pytest.approx(5.0, abs=0.05)


def _dirty_and_clean(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> tuple[bytes, bytes]:
    clean = build(tmp_path, "clean", origin_line=1)
    dirty = build(tmp_path, "dirty", origin_line=1)
    shutil.rmtree(dirty.location)
    write_location(dirty.location, 1, with_origin=True)
    write_outline(dirty.outline, with_origin=True)
    for built in (clean, dirty):
        assert run(built.argv(), capsys)[0] == 0
    return clean.out.read_bytes(), dirty.out.read_bytes()


def test_script_drops_origin_points_from_the_location_and_the_outline(tmp_path, capsys):
    clean, dirty = _dirty_and_clean(tmp_path, capsys)

    assert clean == dirty
    assert len(json.loads(clean)["lines"]) == 4


def test_the_origin_drop_matters_for_the_synthetic_input(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(script, "is_origin", lambda point: False)

    clean, dirty = _dirty_and_clean(tmp_path, capsys)

    assert clean != dirty


def test_script_output_is_deterministic_and_in_the_pinned_format(tmp_path, capsys):
    first, second = build(tmp_path, "first"), build(tmp_path, "second")
    for built in (first, second):
        assert run(built.argv(), capsys)[0] == 0

    raw = first.out.read_bytes()
    data = json.loads(raw)
    assert raw == second.out.read_bytes()
    assert raw.decode() == json.dumps(data, indent=1) + "\n"
    assert raw.endswith(b"}\n")
    assert list(data) == ["schema", "circuit_key", "lap_length_m", "layout", "outline", "lines"]
    assert all(list(line) == ["id", "distance_m", "reference_s"] for line in data["lines"])
    assert (data["schema"], data["circuit_key"], data["lap_length_m"], data["layout"]) == (1, 70, 800.0, [2, 1, 1])
    assert data["outline"] == [[10.0, 10.0], [110.0, 10.0], [110.0, 110.0], [10.0, 110.0]]


def test_script_prints_one_summary_line(tmp_path, capsys):
    code, out, err = run(build(tmp_path).argv(), capsys)

    assert (code, err) == (0, "")
    assert out == SUMMARY + "\n"
    assert re.fullmatch(
        r"circuit=\d+ crossings=\d+ drivers=\d+ lines=\d+ references=\d+ outline_points=\d+ spread_median_m=\d+\.\d\n",
        out,
    )


def test_script_runs_as_a_command_and_writes_the_same_bytes(tmp_path, capsys):
    built = build(tmp_path, "inprocess")
    other = build(tmp_path, "command")
    assert run(built.argv(), capsys)[0] == 0

    done = subprocess.run(  # noqa: S603 - the interpreter and the script are ours
        [sys.executable, "-I", str(SCRIPT), *other.argv()], capture_output=True, text=True, timeout=60, check=False
    )

    assert (done.returncode, done.stdout, done.stderr) == (0, SUMMARY + "\n", "")
    assert other.out.read_bytes() == built.out.read_bytes()


def _no_argument(built: Built) -> list[str]:
    return built.argv()[:-2]


def _unlink_recording(built: Built) -> list[str]:
    built.recording.unlink()
    return built.argv()


def _rewrite(path_of: Callable[[Built], Path], text: str) -> Callable[[Built], list[str]]:
    def change(built: Built) -> list[str]:
        path_of(built).write_text(text, encoding="utf-8")
        return built.argv()

    return change


def _first_location(built: Built) -> Path:
    return built.location / "p2_location_1.json"


def _symlink_out(built: Built) -> list[str]:
    built.out.symlink_to(built.root / "target-that-must-not-exist.json")
    return built.argv()


def _out_is(path_of: Callable[[Built], Path]) -> Callable[[Built], list[str]]:
    def change(built: Built) -> list[str]:
        argv = built.argv()
        argv[-1] = str(path_of(built))
        return argv

    return change


def _empty_folder(built: Built) -> list[str]:
    for child in built.location.iterdir():
        child.unlink()
    return built.argv()


def _bad_name(built: Built) -> list[str]:
    _first_location(built).rename(built.location / "p2_location_x.json")
    return built.argv()


def _stamp_without_offset(built: Built) -> list[str]:
    text = built.recording.read_text(encoding="utf-8")
    built.recording.write_text(re.sub(r"\+00:00", "", text, count=1), encoding="utf-8")
    return built.argv()


def _short_outline(built: Built) -> list[str]:
    built.outline.write_text(json.dumps([{"date": iso(START), "x": 10, "y": 10}] * 2), encoding="utf-8")
    return built.argv()


def _one_line(built: Built) -> list[str]:
    write_recording(built.recording, lambda driver, lap, line: line == 0)
    return built.argv()


def _no_layout(built: Built) -> list[str]:
    write_recording(built.recording, _keep_all, layout=None)
    return built.argv()


def _no_crossing(built: Built) -> list[str]:
    write_recording(built.recording, lambda driver, lap, line: False)
    return built.argv()


def _wide_layout(built: Built) -> list[str]:
    write_recording(built.recording, _keep_all, layout=(65,))
    return built.argv()


REFUSALS: dict[str, tuple[int, Callable[[Built], list[str]]]] = {
    "usage-missing-argument": (2, _no_argument),
    "usage-lap-zero": (2, lambda built: built.argv(lap="0")),
    "usage-lap-negative": (2, lambda built: built.argv(lap="-5")),
    "usage-lap-nan": (2, lambda built: built.argv(lap="nan")),
    "usage-lap-text": (2, lambda built: built.argv(lap="long")),
    "usage-key-zero": (2, lambda built: built.argv(key="0")),
    "usage-key-too-large": (2, lambda built: built.argv(key="100000")),
    "usage-key-text": (2, lambda built: built.argv(key="x")),
    "out-is-a-symlink": (2, _symlink_out),
    "out-is-the-recording": (2, _out_is(lambda built: built.recording)),
    "out-is-the-outline": (2, _out_is(lambda built: built.outline)),
    "out-is-a-location-file": (2, _out_is(_first_location)),
    "out-is-a-directory": (2, _out_is(lambda built: built.root)),
    "out-folder-is-missing": (2, _out_is(lambda built: built.root / "none" / "out.json")),
    "recording-missing": (3, _unlink_recording),
    "recording-not-json": (3, _rewrite(lambda built: built.recording, "not json\n")),
    "recording-nested-too-deep": (3, _rewrite(lambda built: built.recording, CLOSED_LIST + "\n")),
    "recording-bad-stamp": (3, _rewrite(lambda built: built.recording, _record(["TimingData", {}, "later"]) + "\n")),
    "recording-stamp-without-offset": (3, _stamp_without_offset),
    "location-folder-missing": (3, lambda built: [*built.argv()[:3], str(built.root / "none"), *built.argv()[4:]]),
    "location-folder-empty": (3, _empty_folder),
    "location-not-json": (3, _rewrite(_first_location, "{")),
    "location-nested-too-deep": (3, _rewrite(_first_location, CLOSED_LIST)),
    "location-not-a-list": (3, _rewrite(_first_location, "{}")),
    "location-point-not-a-dict": (3, _rewrite(_first_location, "[1]")),
    "location-x-is-a-text": (3, _rewrite(_first_location, '[{"date": "2026-12-04T10:00:00+00:00", "x": "1", "y": 2}]')),
    "location-bad-date": (3, _rewrite(_first_location, '[{"date": "soon", "x": 1, "y": 2}]')),
    "location-bad-name": (3, _bad_name),
    "outline-missing": (3, lambda built: [*built.argv()[:5], str(built.root / "none.json"), *built.argv()[6:]]),
    "outline-not-json": (3, _rewrite(lambda built: built.outline, "[")),
    "no-layout": (4, _no_layout),
    "no-crossing": (4, _no_crossing),
    "one-line-counted": (4, _one_line),
    "outline-too-short": (4, _short_outline),
    "layout-sector-over-64": (4, _wide_layout),
}


@pytest.mark.parametrize(("code", "change"), REFUSALS.values(), ids=REFUSALS.keys())
def test_script_exit_codes_and_no_output_file_on_refusal(tmp_path, capsys, code, change):
    built = build(tmp_path)
    argv = change(built)
    before = sorted(built.root.rglob("*"))

    got, out, err = run(argv, capsys)

    assert got == code
    assert out == ""
    assert len(err.splitlines()) == 1
    assert err.startswith(script.PREFIX)
    assert not built.out.exists() or built.out.is_symlink()
    assert not (built.root / "target-that-must-not-exist.json").exists()
    assert sorted(built.root.rglob("*")) == before  # so no scratch file stays, whatever its name is


@pytest.mark.parametrize("option", ["--recording", "--location", "--outline"])
@pytest.mark.parametrize("name", ["locked/input", "n" * 256], ids=["in-a-locked-folder", "a-name-above-the-limit"])
def test_script_gives_exit_3_for_an_input_that_it_cannot_reach(tmp_path, capsys, name, option):
    built = build(tmp_path)
    # The script compares an --out that exists with each input, before it reads the inputs.
    built.out.write_text("old", encoding="utf-8")
    argv = built.argv()
    argv[argv.index(option) + 1] = str(tmp_path / name)

    with locked_folder(tmp_path / "locked"):
        got, out, err = run(argv, capsys)

    assert (got, out, len(err.splitlines())) == (3, "", 1)
    assert err.startswith(script.PREFIX)
    assert built.out.read_text(encoding="utf-8") == "old"


def test_script_leaves_a_file_that_it_may_not_overwrite_as_it_was(tmp_path, capsys):
    built = build(tmp_path)
    before = built.recording.read_bytes()

    assert run([*built.argv()[:-1], str(built.recording)], capsys)[0] == 2
    assert built.recording.read_bytes() == before


def test_script_replaces_an_existing_out_file_that_is_a_plain_file(tmp_path, capsys):
    built = build(tmp_path)
    built.out.write_text("old", encoding="utf-8")

    assert run(built.argv(), capsys)[0] == 0
    assert built.out.read_text(encoding="utf-8").startswith("{")


def _imported_names(source: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    return names


def test_script_imports_no_network_module_and_no_lab_module():
    source = SCRIPT.read_text(encoding="utf-8")
    roots = {name.split(".")[0] for name in _imported_names(source)}

    assert roots.isdisjoint(
        {"httpx", "urllib", "socket", "requests", "http", "ssl", "asyncio", "estimate", "explore_tail"}
    )
    assert {name for name in _imported_names(source) if name.startswith("pitwall")} == {
        "pitwall.feedsource.livemap",
        "pitwall.jobfile",
        "pitwall.trackmodel.data",
    }
    # The pattern is built from parts, so that this file does not hold the text that the pinned grep G6 looks for.
    spike_imports = "|".join(
        ["lab" + "/", "import " + "estimate", "import " + "explore_tail", "sys" + r"\.path\.insert"]
    )
    assert not re.search(spike_imports, source)
    assert not re.search(r"httpx|urllib|socket|requests", source)


def test_script_constants_equal_the_spike_constants():
    constants = golden()["header"]["constants"]

    assert script.MIN_LINE_SAMPLES == constants["MIN_LINE_SAMPLES"] == 5
    assert script.PIT_OFFSET_M == constants["PIT_OFFSET_M"] == 25.0
    assert script.MAX_DURATION_S == constants["MAX_DURATION_S"] == 60.0
    assert script.DEDUP_S == constants["DEDUP_S"] == 5.0
    assert script.MAX_GAP_S == 2.0
    assert script.CALIBRATION_TAIL_S == 1.0
