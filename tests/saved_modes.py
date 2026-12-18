"""The family of saved modes that the lock tests save and check, held once for the test files that import it.

A swap mutant exchanges two bits of a mode at one code point of the lock tests. A test sees that mutant only when its saved mode
holds different values in the two bits. The family tells each pair of the 10 swept bits apart, so each swap fails a test that
saves each mode of the family. Each mode keeps the owner read bit: pytest cannot delete an empty folder with no owner read bit,
and a hard kill after a give-back leaves the saved mode on the folder. No mode clears that bit, so a change that sets it
fails no test: the sweep of single bits keeps one stated gap for it.
"""

from collections.abc import Sequence
from itertools import combinations

OWNER_READ = 0o400
# The sticky bit and the 9 permission bits. The setuid and setgid bits are not swept.
SWEPT_BITS = (0o1000, OWNER_READ, 0o200, 0o100, 0o040, 0o020, 0o010, 0o004, 0o002, 0o001)
# The two modes of iteration 37. They complement each other on the sticky bit and on 8 of the 9 permission bits.
STICKY_MODE = 0o1750
COMPLEMENT_MODE = 0o427
FAMILY = (STICKY_MODE, COMPLEMENT_MODE, 0o614, 0o512, 0o451)
FAMILY_IDS = tuple(format(mode, "04o") for mode in FAMILY)


def blind_pairs(modes: Sequence[int]) -> list[tuple[int, int]]:
    """The pairs of swept bits that no mode tells apart: each mode holds the same value in both bits of the pair."""
    return [
        (one, other)
        for one, other in combinations(SWEPT_BITS, 2)
        if all(bool(mode & one) == bool(mode & other) for mode in modes)
    ]


def fixed_bits(modes: Sequence[int]) -> list[int]:
    """The swept bits other than the owner read bit that no mode sets, or that each mode sets."""
    return [bit for bit in SWEPT_BITS if bit != OWNER_READ and len({bool(mode & bit) for mode in modes}) < 2]
