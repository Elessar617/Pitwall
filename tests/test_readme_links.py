"""Each link and image of the README is an absolute https URL, so the page works on PyPI and in a clone."""

import re
from pathlib import Path

import pytest

README = Path(__file__).resolve().parents[1] / "README.md"
FENCE = re.compile(r"^```.*?^```[^\n]*$", re.DOTALL | re.MULTILINE)
INLINE_CODE = re.compile(r"`[^`\n]*`")
# A target is found in a Markdown link or image, in an HTML src or href attribute, or in a reference definition.
TARGET_PATTERNS = (
    re.compile(r"\]\(\s*<?([^)\s>]+)"),
    re.compile(r"<(?:img|a)\b[^>]*?\b(?:src|href)\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE),
    re.compile(r"^ {0,3}\[[^\]]+\]:\s*<?(\S+?)>?\s*$", re.MULTILINE),
)


def relative_targets(text: str) -> list[str]:
    """Return each link or image target outside code that does not start with https://."""
    prose = INLINE_CODE.sub("", FENCE.sub("", text))
    targets = [match for pattern in TARGET_PATTERNS for match in pattern.findall(prose)]
    return [target for target in targets if not target.startswith("https://")]


def test_readme_has_no_relative_link_or_image():
    assert relative_targets(README.read_text(encoding="utf-8")) == []


def test_readme_makes_no_claim_about_the_release_state():
    # PyPI shows the README of a release for all time, so a sentence such as "Not yet on PyPI" turns false there.
    assert "on PyPI" not in " ".join(README.read_text(encoding="utf-8").split())


@pytest.mark.parametrize(
    ("sample", "target"),
    [
        pytest.param("See [the roadmap](ROADMAP.md) now.", "ROADMAP.md", id="md-link"),
        pytest.param("![The logo](www/assets/logo.svg)", "www/assets/logo.svg", id="md-image"),
        pytest.param('<img src="www/assets/demo.svg" width="200">', "www/assets/demo.svg", id="html-img"),
        pytest.param('<a href="docs/guide.md">Guide</a>', "docs/guide.md", id="html-a"),
        pytest.param("[guide]: docs/guide.md", "docs/guide.md", id="reference"),
        pytest.param("[guide](./docs/guide.md)", "./docs/guide.md", id="dot-slash"),
    ],
)
def test_the_checker_flags_each_relative_form(sample, target):
    assert relative_targets(sample) == [target]


def test_the_checker_accepts_https_and_ignores_code():
    sample = (
        "[site](https://example.org/a) and ![x](https://example.org/x.svg)\n"
        "```bash\n"
        "see [file](docs/guide.md)\n"
        "```\n"
        "Inline `[file](docs/guide.md)` is code too.\n"
        '<a href="https://example.org/">site</a>\n'
    )

    assert relative_targets(sample) == []
