"""Stop a release when the tag is not `v` plus the package version.

    uv run python scripts/check_release_tag.py TAG

The version comes from `project.version` in pyproject.toml. A tag that matches gives no output.
"""

import argparse
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"
EXIT_MATCH, EXIT_MISMATCH, EXIT_NO_VERSION = 0, 1, 3
EPILOG = """exit codes:
  0  the tag matches
  1  the tag does not match
  2  usage error
  3  the version cannot be read
"""


def tag_matches(tag: str, version: str) -> bool:
    """Return True only when the version is not empty and the tag is `v` plus the version."""
    return version != "" and tag == "v" + version


def read_version(path: Path) -> str | None:
    """Return the project version, or None when the file is missing, is not TOML, or holds no version."""
    try:
        version = tomllib.loads(path.read_text(encoding="utf-8"))["project"]["version"]
    # tomllib reads nested arrays with recursion, so a deep nesting ends in a RecursionError.
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    return version if isinstance(version, str) else None


def main(argv: Sequence[str] | None = None, *, pyproject: Path = PYPROJECT) -> int:
    parser = argparse.ArgumentParser(
        prog="check_release_tag.py",
        description="Check that a release tag is v plus the package version.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("tag", help="The tag name, for example v1.2.3.")
    args = parser.parse_args(argv)
    version = read_version(pyproject)
    if version is None:
        sys.stderr.write(f"check_release_tag: cannot read the version from {pyproject}\n")
        return EXIT_NO_VERSION
    if tag_matches(args.tag, version):
        return EXIT_MATCH
    sys.stderr.write(f"check_release_tag: tag {args.tag} does not match version {version}\n")
    return EXIT_MISMATCH


if __name__ == "__main__":
    sys.exit(main())
