"""The circuits whose data ships in the wheel, and the loader of their data files. Standard library only."""

import functools
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from pitwall.trackmodel.data import TrackDataError, TrackModel, load_track_file

# The folder of the data files. It sits next to this module, and hatchling packs it with the package.
DATA_DIR = Path(__file__).resolve().parent / "data"
# The only way from a circuit key to a file name. The key comes from the network, so no path is built from it.
SHIPPED: Mapping[int, str] = MappingProxyType({70: "yas-marina-70.json"})


@dataclass(frozen=True)
class TrackProblem:
    """The reason that a circuit has no track: no data for its key (`unknown`) or a data file that fails its checks (`bad_file`)."""

    reason: Literal["unknown", "bad_file"]


@functools.lru_cache(maxsize=len(SHIPPED))
def _default_model(key: int) -> TrackModel:
    """Return the model of a listed key from the shipped folder. A raised error is not cached, so a later call retries.

    Bound: the cache holds at most one model for each key of SHIPPED.
    """
    return load_track_file(DATA_DIR / SHIPPED[key], key)


def load_shipped(key: int, folder: Path = DATA_DIR) -> TrackModel | TrackProblem:
    """Return the shipped TrackModel for a circuit key, or a TrackProblem. It never raises for a hostile `key`.

    Only an exact int (not a bool) that SHIPPED lists names a file. Any other key gives TrackProblem("unknown")
    before any path exists. A listed file that is missing or fails its checks gives TrackProblem("bad_file").
    """
    name = SHIPPED.get(key) if type(key) is int else None
    if name is None:
        return TrackProblem("unknown")
    failed = False
    model = None
    try:
        model = _default_model(key) if folder == DATA_DIR else load_track_file(folder / name, key)
    except TrackDataError:
        failed = True
    return TrackProblem("bad_file") if failed or model is None else model
