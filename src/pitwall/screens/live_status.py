"""Caption of the map on the Live screen. Pure: no Textual import."""

import re

_CLOCK = re.compile(r"\b\d{2}:\d{2}:\d{2}\b")


def map_caption(status_base: str, circuit_label: str | None) -> str:
    """Caption of the map: the circuit label and the data time of the status. Empty without a time."""
    match = _CLOCK.search(status_base)
    if match is None:
        return ""
    clock_text = f"{match.group(0)} UTC"
    return f"{circuit_label} · {clock_text}" if circuit_label else clock_text
