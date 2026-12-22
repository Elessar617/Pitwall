"""One copy of the demo recording lives inside the package, and each reader finds it there."""

import importlib
import tomllib
from pathlib import Path

import pytest

import pitwall
from pitwall.demo import demo_dir

ROOT = Path(__file__).resolve().parents[1]
RECORDING_FILES = {
    "drivers.json",
    "intervals.json",
    "laps.json",
    "location.json",
    "location_all.json",
    "manifest.json",
    "pit.json",
    "position.json",
    "race_control.json",
    "stints.json",
}
DERIVE_MODULES = [
    "derive_game_literals",
    "derive_map_literals",
    "derive_tower_literals",
    "derive_view_literals",
]


def test_demo_dir_holds_the_ten_recording_files():
    assert demo_dir().is_dir()
    assert {path.name for path in demo_dir().iterdir()} == RECORDING_FILES


def test_demo_dir_is_inside_the_package_folder():
    assert demo_dir().is_relative_to(Path(pitwall.__file__).parent)


@pytest.mark.parametrize("module_name", DERIVE_MODULES)
def test_every_derive_script_reads_the_packaged_recording(module_name):
    module = importlib.import_module(module_name)

    assert module.EXCERPT_DIR.resolve() == demo_dir()


def test_the_excerpt_script_writes_the_packaged_recording():
    module = importlib.import_module("make_openf1_excerpt")

    assert (ROOT / module.DEFAULT_DEST).resolve() == demo_dir()


def test_the_packaged_manifest_is_the_one_that_the_excerpt_script_writes(tmp_path):
    module = importlib.import_module("make_openf1_excerpt")

    module.write_serialized(tmp_path / "manifest.json", module.build_manifest(module.TARGET_COUNTS))

    assert (demo_dir() / "manifest.json").read_bytes() == (tmp_path / "manifest.json").read_bytes()


def test_the_excerpt_fixture_is_the_packaged_recording(excerpt_dir):
    assert excerpt_dir.resolve() == demo_dir()


def test_the_wheel_config_packages_the_whole_package_folder():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert config["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == ["src/pitwall"]
