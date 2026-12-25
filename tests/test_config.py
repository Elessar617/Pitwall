import ast
import dataclasses
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pitwall.config import AppConfig, default_season

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "pitwall"
# cli.py fills the settings and config.py defines them. The reader of a setting is another module.
NO_READERS = (PACKAGE / "cli.py", PACKAGE / "config.py")


def test_frozen():
    config = AppConfig(season=2026, db_path="data/pitwall.db")

    with pytest.raises(dataclasses.FrozenInstanceError):
        config.season = 2027  # ty: ignore[invalid-assignment] - intentional frozen mutation check


@pytest.mark.parametrize("season", [1949, 2101])
def test_validation_rejects_a_season_outside_the_limits(season):
    with pytest.raises(ValueError, match="season must be between 1950 and 2100"):
        AppConfig(season=season)


def _settings_read_in(path: Path) -> set[str]:
    """Return each name that the code reads as `config.<name>`. A comment, a text or a write does not count."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    reads = [node for node in ast.walk(tree) if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load)]
    return {node.attr for node in reads if ast.unparse(node.value).split(".")[-1] == "config"}


def test_a_write_to_a_setting_is_no_reader(tmp_path):
    module = tmp_path / "module.py"
    module.write_text("app.config.season = 2027\n", encoding="utf-8")

    assert _settings_read_in(module) == set()


def test_each_setting_has_a_reader_in_the_app():
    # A setting that no module reads has no effect, and then the help text of its option is wrong.
    read = set().union(*(_settings_read_in(path) for path in PACKAGE.rglob("*.py") if path not in NO_READERS))

    assert [field.name for field in dataclasses.fields(AppConfig) if field.name not in read] == []


def test_default_season_clock_injection():
    fixed_time = datetime(2026, 6, 10, 12, 0, 0, tzinfo=UTC)

    season = default_season(now=fixed_time)

    assert season == 2026


def test_live_mode_validation():
    # AppConfig(season=2026, live=True) valid
    config = AppConfig(season=2026, live=True)
    assert config.live is True

    # AppConfig(season=2026, live=True, replay_dir="x") raises ValueError
    with pytest.raises(ValueError) as exc_info:
        AppConfig(season=2026, live=True, replay_dir="x")
    assert "cannot enable live mode with replay_dir set" in str(exc_info.value)

    # default live is False
    config_default = AppConfig(season=2026)
    assert config_default.live is False
