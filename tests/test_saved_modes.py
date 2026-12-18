"""Tests for tests/saved_modes.py: the family of saved modes tells each pair of the swept mode bits apart."""

from saved_modes import (
    COMPLEMENT_MODE,
    FAMILY,
    FAMILY_IDS,
    OWNER_READ,
    STICKY_MODE,
    SWEPT_BITS,
    blind_pairs,
    fixed_bits,
)

OLD_PAIR = (STICKY_MODE, COMPLEMENT_MODE)


def test_the_family_holds_the_two_modes_of_iteration_37_and_three_more_modes():
    assert len(FAMILY) == len(set(FAMILY)) == 5
    assert FAMILY[:2] == OLD_PAIR
    assert FAMILY_IDS == ("1750", "0427", "0614", "0512", "0451")


def test_each_mode_of_the_family_keeps_the_owner_read_bit():
    assert [mode for mode in FAMILY if not mode & OWNER_READ] == []


def test_the_family_tells_each_of_the_45_pairs_of_swept_bits_apart():
    assert len(SWEPT_BITS) == 10
    assert blind_pairs(FAMILY) == []


def test_the_family_sets_and_clears_each_swept_bit_but_the_owner_read_bit():
    assert fixed_bits(FAMILY) == []


def test_the_two_modes_of_iteration_37_leave_16_pairs_of_swept_bits_blind():
    blind = blind_pairs(OLD_PAIR)
    assert len(blind) == 16
    assert (0o004, 0o002) in blind
    assert (0o040, 0o010) in blind
    assert (0o200, 0o100) in blind
    assert fixed_bits(OLD_PAIR) == []


def test_a_set_of_modes_names_each_bit_that_all_its_modes_set_or_all_its_modes_clear():
    assert fixed_bits((0o700, 0o750)) == [0o1000, 0o200, 0o100, 0o020, 0o004, 0o002, 0o001]
