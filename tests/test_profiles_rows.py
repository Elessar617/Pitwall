import datetime

from pitwall.models import Constructor, Driver, parse_constructors, parse_drivers
from pitwall.screens.cells import EM_DASH
from pitwall.screens.profiles import build_constructor_rows, build_driver_rows

# (driver_id, permanent_number, code, given_name, family_name, date_of_birth, nationality)
_SORTING_DRIVER_ROWS = [
    ("alonso", 14, "ALO", "Fernando", "Alonso", datetime.date(1981, 7, 29), "Spanish"),
    ("albon", 23, "ALB", "Alexander", "Albon", datetime.date(1996, 3, 23), "Thai"),
    ("hamilton", 44, "HAM", "Lewis", "Hamilton", datetime.date(1985, 1, 7), "British"),
    ("hulkenberg", 27, "HUL", "Nico", "Hülkenberg", datetime.date(1987, 8, 19), "German"),
    ("piastri", 81, "PIA", "Oscar", "Piastri", datetime.date(2001, 4, 6), "Australian"),
    ("perez", 11, "PER", "Sergio", "Pérez", datetime.date(1990, 1, 26), "Mexican"),
]


def _sorting_drivers():
    """Six drivers in a known order: d1 to d6."""
    return tuple(
        Driver(
            driver_id=driver_id,
            permanent_number=number,
            code=code,
            url="http://...",
            given_name=given,
            family_name=family,
            date_of_birth=born,
            nationality=nationality,
        )
        for driver_id, number, code, given, family, born, nationality in _SORTING_DRIVER_ROWS
    )


def test_build_driver_rows_sorting():
    d1, d2, d3, d4, d5, d6 = _sorting_drivers()
    # Shuffled input
    drivers = [d6, d4, d1, d5, d3, d2]
    rows = build_driver_rows(drivers)
    # Expected sorting by (family_name, given_name) code-point:
    # Albon, Alonso, Hamilton, Hülkenberg, Piastri, Pérez
    expected = [
        ("23", "Alexander Albon", "ALB", "Thai", "1996-03-23"),
        ("14", "Fernando Alonso", "ALO", "Spanish", "1981-07-29"),
        ("44", "Lewis Hamilton", "HAM", "British", "1985-01-07"),
        ("27", "Nico Hülkenberg", "HUL", "German", "1987-08-19"),
        ("81", "Oscar Piastri", "PIA", "Australian", "2001-04-06"),
        ("11", "Sergio Pérez", "PER", "Mexican", "1990-01-26"),
    ]
    assert rows == expected


def test_build_driver_rows_optionals():
    # A driver with all optional fields None
    d = Driver(
        driver_id="crawford",
        permanent_number=None,
        code=None,
        url=None,
        given_name="Jak",
        family_name="Crawford",
        date_of_birth=None,
        nationality=None,
    )
    rows = build_driver_rows([d])
    assert rows == [(EM_DASH, "Jak Crawford", EM_DASH, EM_DASH, EM_DASH)]


def test_build_driver_rows_fixtures(jolpica_payload):
    payload = jolpica_payload("drivers")
    drivers = parse_drivers(payload)
    rows = build_driver_rows(drivers)
    assert len(rows) == 23
    # index 7 Crawford row (all em-dashes for optional fields)
    assert rows[7] == (EM_DASH, "Jak Crawford", EM_DASH, EM_DASH, EM_DASH)
    # index 22 Verstappen
    assert rows[22] == ("3", "Max Verstappen", "VER", "Dutch", "1997-09-30")


def test_build_constructor_rows_sorting():
    c1 = Constructor(
        constructor_id="red_bull",
        url="http://...",
        name="Red Bull",
        nationality="Austrian",
    )
    c2 = Constructor(
        constructor_id="rb",
        url="http://...",
        name="RB F1 Team",
        nationality="Italian",
    )
    c3 = Constructor(
        constructor_id="alpine",
        url="http://...",
        name="Alpine F1 Team",
        nationality="French",
    )
    constructors = [c1, c3, c2]
    rows = build_constructor_rows(constructors)
    expected = [
        ("Alpine F1 Team", "French"),
        ("RB F1 Team", "Italian"),
        ("Red Bull", "Austrian"),
    ]
    assert rows == expected


def test_build_constructor_rows_fixtures(jolpica_payload):
    payload = jolpica_payload("constructors")
    constructors = parse_constructors(payload)
    rows = build_constructor_rows(constructors)
    assert len(rows) == 11
    # Check sorting order: RB F1 Team sorts before Red Bull
    names = [row[0] for row in rows]
    rb_idx = names.index("RB F1 Team")
    redbull_idx = names.index("Red Bull")
    assert rb_idx < redbull_idx
