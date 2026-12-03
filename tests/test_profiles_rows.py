import datetime

from pitwall.models import Constructor, Driver, parse_constructors, parse_drivers
from pitwall.screens.cells import EM_DASH
from pitwall.screens.profiles import build_constructor_rows, build_driver_rows


def test_build_driver_rows_sorting():
    d1 = Driver(
        driver_id="alonso",
        permanent_number=14,
        code="ALO",
        url="http://...",
        given_name="Fernando",
        family_name="Alonso",
        date_of_birth=datetime.date(1981, 7, 29),
        nationality="Spanish",
    )
    d2 = Driver(
        driver_id="albon",
        permanent_number=23,
        code="ALB",
        url="http://...",
        given_name="Alexander",
        family_name="Albon",
        date_of_birth=datetime.date(1996, 3, 23),
        nationality="Thai",
    )
    d3 = Driver(
        driver_id="hamilton",
        permanent_number=44,
        code="HAM",
        url="http://...",
        given_name="Lewis",
        family_name="Hamilton",
        date_of_birth=datetime.date(1985, 1, 7),
        nationality="British",
    )
    d4 = Driver(
        driver_id="hulkenberg",
        permanent_number=27,
        code="HUL",
        url="http://...",
        given_name="Nico",
        family_name="Hülkenberg",
        date_of_birth=datetime.date(1987, 8, 19),
        nationality="German",
    )
    d5 = Driver(
        driver_id="piastri",
        permanent_number=81,
        code="PIA",
        url="http://...",
        given_name="Oscar",
        family_name="Piastri",
        date_of_birth=datetime.date(2001, 4, 6),
        nationality="Australian",
    )
    d6 = Driver(
        driver_id="perez",
        permanent_number=11,
        code="PER",
        url="http://...",
        given_name="Sergio",
        family_name="Pérez",
        date_of_birth=datetime.date(1990, 1, 26),
        nationality="Mexican",
    )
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
