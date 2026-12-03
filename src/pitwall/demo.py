"""Location of the recorded session that ships inside the package."""

from pathlib import Path

DEMO_NAME = "1285_11291_excerpt"


def demo_dir() -> Path:
    """Return the folder of the recording.

    Invariant: the folder is a real directory next to this module, in a source tree and in an installed wheel.
    """
    return Path(__file__).resolve().parent / "demo_data" / DEMO_NAME
