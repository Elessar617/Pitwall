"""Changes the mode of paths with real mode bits, and puts every mode back."""

import stat
from pathlib import Path


class Locker:
    """Changes the mode of paths and puts every mode back."""

    def __init__(self) -> None:
        self._saved: list[tuple[Path, int]] = []

    def lock(self, path: Path, mode: int) -> None:
        self._saved.append((path, stat.S_IMODE(path.stat().st_mode)))
        path.chmod(mode)

    def restore(self) -> None:
        while self._saved:
            path, mode = self._saved.pop()
            path.chmod(mode)
