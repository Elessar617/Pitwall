"""Caption of the map on the Live screen. Pure: no Textual import."""

import re
import unicodedata

_CLOCK = re.compile(r"\b\d{2}:\d{2}:\d{2}\b")
# The map pane is 58 cells wide, and Textual keeps 6 of them for the border and its blanks. Textual cuts a longer
# caption at its end, where the time stands, so the label is cut here first.
CAPTION_CELLS = 52
# A run of characters that are not Latin text. A character of Latin text is one cell wide in every table of Rich. A
# terminal can draw another character wider than Textual counts it, for example a skin tone of an emoji. The caption
# stands at the right end of its pane, so such a character would move the time out of the pane.
_OTHER_TEXT = re.compile(r"[^ -~\u00a1-\u00ac\u00ae-\u02ff\u1e00-\u1eff\u2010-\u2027]+")


def _latin_text(label: str) -> str:
    """Return the Latin text of a label, with one space in place of each run of other characters.

    The normal form comes first. It makes one character of a letter and the accent that follows it.
    """
    return " ".join(_OTHER_TEXT.sub(" ", unicodedata.normalize("NFC", label)).split())


def map_caption(status_base: str, circuit_label: str | None) -> str:
    """Caption of the map: the circuit label and the data time of the status. Empty without a time.

    The caption is at most CAPTION_CELLS cells wide. The time keeps its text, and the label gives way: it shows its
    Latin text only, and a label that is too wide ends with `…`. A label with no Latin text gives the time only.
    """
    match = _CLOCK.search(status_base)
    if match is None:
        return ""
    clock_text = f"{match.group(0)} UTC"
    label = _latin_text(circuit_label or "")
    if not label:
        return clock_text
    # Each character of the label is one cell wide, so its length is its width.
    room = CAPTION_CELLS - len(f" · {clock_text}")
    shown = label if len(label) <= room else f"{label[: room - 1]}…"
    return f"{shown} · {clock_text}"
