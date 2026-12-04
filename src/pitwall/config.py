import dataclasses
from datetime import UTC, datetime
from typing import Literal

from pitwall.cache.db import default_db_path

# Season validation boundaries defined by the F1 championship start (1950)
# and a reasonable future limit (2100) to catch input errors.
MIN_SEASON: int = 1950
MAX_SEASON: int = 2100

# Refresh interval constraints. A minimum of 5 seconds is enforced
# to protect the API endpoint from rate limits/excessive traffic.
MIN_REFRESH_INTERVAL_S: int = 5
DEFAULT_REFRESH_INTERVAL_S: int = 30

# The live screen reads either the free live-timing feed or OpenF1. A later iteration removes the OpenF1 value.
LIVE_SOURCES: tuple[str, ...] = ("openf1", "feed")

DEFAULT_REPLAY_SPEED: float = 60.0
MIN_REPLAY_SPEED: float = 1.0
MAX_REPLAY_SPEED: float = 600.0


@dataclasses.dataclass(frozen=True)
class AppConfig:
    """Configuration for the Pitwall application.

    Invariants:
        season: must be in [1950, 2100]
        refresh_interval_s: must be >= 5
        replay_speed: must be in [1.0, 600.0]
        live_source: must be "openf1" or "feed"
    """

    season: int
    refresh_interval_s: int = DEFAULT_REFRESH_INTERVAL_S
    db_path: str = dataclasses.field(default_factory=default_db_path)
    replay_dir: str | None = None
    replay_speed: float = DEFAULT_REPLAY_SPEED
    live: bool = False
    live_source: Literal["openf1", "feed"] = "openf1"

    def __post_init__(self) -> None:
        if not (MIN_SEASON <= self.season <= MAX_SEASON):
            raise ValueError(  # noqa: TRY003 - the message names the season bounds
                f"season must be between {MIN_SEASON} and {MAX_SEASON}"
            )
        if self.refresh_interval_s < MIN_REFRESH_INTERVAL_S:
            raise ValueError(  # noqa: TRY003 - the message names the minimum interval
                f"refresh_interval_s must be at least {MIN_REFRESH_INTERVAL_S}"
            )
        if not (MIN_REPLAY_SPEED <= self.replay_speed <= MAX_REPLAY_SPEED):
            raise ValueError(  # noqa: TRY003 - the message names the speed bounds
                f"replay_speed must be between {MIN_REPLAY_SPEED} and {MAX_REPLAY_SPEED}"
            )
        if self.live_source not in LIVE_SOURCES:
            raise ValueError(f"live_source must be one of {LIVE_SOURCES}")  # noqa: TRY003 - the message names the allowed values
        if self.live and self.replay_dir is not None:
            raise ValueError("cannot enable live mode with replay_dir set")  # noqa: TRY003 - the message names the two clashing options


def default_season(now: datetime | None = None) -> int:
    """Determine the default season based on the current UTC year."""
    if now is None:
        now = datetime.now(UTC)
    return now.year
