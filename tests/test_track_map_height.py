"""The track map has the height that its pane asks for. A lower map shows the complete circuit in its true shape."""

from dataclasses import dataclass

import pytest
from rich.text import Span

from pitwall.screens.track_map import MAP_GRID_WIDTH, TrackMap
from pitwall.trackmodel import MapPoint

BLANK = "\u2800"
# A square circuit in maps of 1, 2 and 3 rows. One cell has 2 dots across and 4 dots down.
SQUARES = {
    1: ["⣏⣹"],
    2: ["⡏⠉⠉⢹", "⣇⣀⣀⣸"],
    3: ["⡏⠉⠉⠉⠉⢹", "⡇⠀⠀⠀⠀⢸", "⣇⣀⣀⣀⣀⣸"],
}


@dataclass
class CountedPoint:
    """A point of a circuit. It adds its x to `log` each time the map reads it."""

    place: MapPoint
    log: list[float]

    @property
    def x(self) -> float:
        self.log.append(self.place.x)
        return self.place.x

    @property
    def y(self) -> float:
        return self.place.y


def rectangle(width: int, height: int) -> list[MapPoint]:
    """Return a circuit with four straight sides. It has one point for each unit of its length."""
    level = [MapPoint(x, y) for x in range(width + 1) for y in (0, height)]
    upright = [MapPoint(x, y) for x in (0, width) for y in range(height + 1)]
    return level + upright


def in_the_middle(rows: list[str]) -> str:
    return "\n".join(row.center(MAP_GRID_WIDTH, BLANK) for row in rows)


@pytest.mark.parametrize(("rows", "square"), SQUARES.items())
def test_a_square_circuit_stays_a_complete_square_at_each_height(rows, square):
    assert TrackMap(rectangle(100, 100)).draw(rows, {}, {}).plain == in_the_middle(square)


def test_a_wide_circuit_keeps_the_full_width_in_a_lower_map():
    # The width limits this circuit. It is 7 rows high, so 19 rows leave 6 blank rows above it and 6 below it.
    inside = MAP_GRID_WIDTH - 2
    circuit = ["⡏" + "⠉" * inside + "⢹", *["⡇" + BLANK * inside + "⢸"] * 5, "⣇" + "⣀" * inside + "⣸"]

    drawn = TrackMap(rectangle(400, 100)).draw(19, {}, {}).plain

    assert drawn.split("\n") == [BLANK * MAP_GRID_WIDTH] * 6 + circuit + [BLANK * MAP_GRID_WIDTH] * 6


def test_a_car_stands_on_the_circuit_of_a_lower_map_in_its_own_color():
    drawn = TrackMap(rectangle(100, 100)).draw(3, {4: MapPoint(0, 0)}, {4: "#F47600"})

    assert drawn.plain == in_the_middle([*SQUARES[3][:2], "●⣀⣀⣀⣀⣸"])
    # Each row has 56 cells and a line break. The car is in the third row, after 25 blank cells.
    assert drawn.spans == [Span(2 * 57 + 25, 2 * 57 + 26, "#F47600")]


def test_a_car_below_the_circuit_shows_no_marker_in_a_lower_map():
    # The car is in the fourth row, and this map has 3 rows. A limit of 32 rows lets the car in.
    drawn = TrackMap(rectangle(100, 100)).draw(3, {4: MapPoint(50, -20)}, {4: "#F47600"})

    assert drawn.plain == in_the_middle(SQUARES[3])
    assert drawn.spans == []


def test_a_height_that_the_map_had_before_reads_no_point_of_the_circuit_again():
    log: list[float] = []
    circuit = TrackMap([CountedPoint(point, log) for point in rectangle(100, 100)])
    first = [circuit.draw(rows, {}, {}).plain for rows in (3, 2)]
    reads = len(log)

    again = [circuit.draw(rows, {}, {}).plain for rows in (3, 2)]

    assert again == first
    assert len(log) == reads > 0


def test_a_place_that_the_cars_pass_five_times_costs_a_new_height_no_more_than_one_time():
    reads = []
    for laps in (1, 5):
        log: list[float] = []
        circuit = TrackMap([CountedPoint(point, log) for point in rectangle(100, 100) * laps])
        log.clear()

        circuit.draw(3, {}, {})
        reads.append(len(log))

    assert reads[1] == reads[0] > 0
