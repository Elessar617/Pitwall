"""The circuits whose data ships in the wheel, and the loader of their data files. Standard library only."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class TrackProblem:
    """The reason that a circuit has no track: no data for its key (`unknown`) or a data file that fails its checks (`bad_file`)."""

    reason: Literal["unknown", "bad_file"]
