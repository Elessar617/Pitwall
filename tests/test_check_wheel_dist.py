"""check_wheel.main with --dist: it reads the two archives of a build that exists, and it starts no program."""

import gzip
import re
import struct
import tarfile
import zipfile
from pathlib import Path

import pytest
from check_wheel import main
from test_check_wheel import METADATA_TEXT, SDIST_NAMES, VERSION, WHEEL_NAMES
from test_check_wheel_run import BREAKS, REASONS, FakeRunner

ARCHIVE_CHECKS = ("wheel-layout", "sdist-layout", "metadata")
WHEEL = f"pitwall_f1-{VERSION}-py3-none-any.whl"
SDIST = f"pitwall_f1-{VERSION}.tar.gz"
METADATA, PKG_INFO = f"pitwall_f1-{VERSION}.dist-info/METADATA", f"pitwall_f1-{VERSION}/PKG-INFO"


@pytest.fixture
def project(tmp_path):
    path = tmp_path / "pyproject.toml"
    path.write_text(f'[project]\nversion = "{VERSION}"\n', encoding="utf-8")
    return path


@pytest.fixture
def dist(tmp_path):
    return make_build(tmp_path / "dist")


def make_build(folder: Path, **options) -> Path:
    """Write the two archives of a build, and the hidden file that `uv build` adds to its folder."""
    FakeRunner(**options)(["uv", "build", "--out-dir", str(folder)], None, None, 1)
    (folder / ".gitignore").write_text("*", encoding="utf-8")
    return folder


def check(folder, project, capsys, *options):
    runner = FakeRunner()

    code = main(["--dist", str(folder), *options], runner=runner, pyproject=project)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert runner.calls == []
    return code, captured.err


def test_a_good_build_passes_and_stays_as_it_is(dist, project, capsys):
    before = {path.name: path.read_bytes() for path in dist.iterdir()}

    assert check(dist, project, capsys) == (0, "")

    assert {path.name: path.read_bytes() for path in dist.iterdir()} == before


def test_verbose_names_the_three_checks_of_the_archives(dist, project, capsys):
    code, err = check(dist, project, capsys, "--verbose")

    assert code == 0
    assert err.splitlines() == [f"check_wheel: {name} ok" for name in ARCHIVE_CHECKS]


@pytest.mark.parametrize("name", ARCHIVE_CHECKS)
def test_a_wrong_archive_exits_1_and_names_the_check(tmp_path, project, capsys, name):
    dist = make_build(tmp_path / "dist", **BREAKS[name])

    code, err = check(dist, project, capsys)

    assert code == 1
    assert re.fullmatch(f"check_wheel: FAIL {name}: {REASONS[name]}\n", err)


def test_archives_that_hold_another_version_exit_1(tmp_path, project, capsys):
    # The names of both files are right, and the folders and the metadata in them are of version 0.4.0.
    dist = make_build(tmp_path / "dist", version="9.9.9")
    project.write_text('[project]\nversion = "9.9.9"\n', encoding="utf-8")

    code, err = check(dist, project, capsys)

    assert code == 1
    assert "check_wheel: FAIL metadata: metadata has no line: Version: 9.9.9\n" in err


# The right text stands first in the archive, and only the file at its right place is wrong.
def test_metadata_in_another_folder_of_the_wheel_does_not_count(tmp_path, project, capsys):
    bad = METADATA_TEXT.replace("Name: pitwall-f1\n", "").encode()
    names = ["pitwall/a.dist-info/METADATA", *WHEEL_NAMES]
    dist = make_build(tmp_path / "dist", wheel_names=names, contents={METADATA: bad, PKG_INFO: bad})

    code, err = check(dist, project, capsys)

    assert (code, err) == (1, "check_wheel: FAIL metadata: metadata has no line: Name: pitwall-f1\n")


def test_pkg_info_in_another_folder_of_the_source_archive_does_not_count(tmp_path, project, capsys):
    names = [f"pitwall_f1-{VERSION}/src/pitwall/PKG-INFO", *SDIST_NAMES]
    dist = make_build(tmp_path / "dist", sdist_names=names, contents={PKG_INFO: b"other"})

    code, err = check(dist, project, capsys)

    assert code == 1
    assert err == "check_wheel: FAIL metadata: PKG-INFO of the source archive differs from METADATA of the wheel\n"


def test_a_source_archive_with_other_metadata_than_the_wheel_exits_1(tmp_path, project, capsys):
    other = METADATA_TEXT.replace("Summary: ", "Summary: Not the ").encode()
    dist = make_build(tmp_path / "dist", contents={PKG_INFO: other})

    code, err = check(dist, project, capsys)

    assert code == 1
    assert err == "check_wheel: FAIL metadata: PKG-INFO of the source archive differs from METADATA of the wheel\n"


@pytest.mark.parametrize("kind", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.DIRTYPE, tarfile.FIFOTYPE])
def test_an_entry_of_the_source_archive_that_is_no_file_exits_1(tmp_path, project, capsys, kind):
    name = f"pitwall_f1-{VERSION}/src/pitwall/odd"
    dist = make_build(tmp_path / "dist", odd_entries={name: kind})

    code, err = check(dist, project, capsys)

    assert (code, err) == (1, f"check_wheel: FAIL sdist-layout: not a plain file in the source archive: {name}\n")


def test_a_link_in_the_place_of_pkg_info_exits_1(tmp_path, project, capsys):
    # The target of the link is not in the archive, so nobody can read it.
    names = [name for name in SDIST_NAMES if name != PKG_INFO]
    dist = make_build(tmp_path / "dist", sdist_names=names, odd_entries={PKG_INFO: tarfile.SYMTYPE})

    code, err = check(dist, project, capsys)

    assert code == 1
    assert err.splitlines() == [
        "check_wheel: FAIL sdist-layout: missing from the source archive: PKG-INFO",
        f"check_wheel: FAIL sdist-layout: not a plain file in the source archive: {PKG_INFO}",
        "check_wheel: FAIL metadata: PKG-INFO of the source archive differs from METADATA of the wheel",
    ]


def test_a_sparse_entry_of_the_source_archive_exits_1(dist, project, capsys):
    # Such an entry holds only the parts of a file that are not zero. Its header names the full size, here 8 EiB.
    with tarfile.open(dist / SDIST, "w:gz", format=tarfile.PAX_FORMAT) as sdist:
        entry = tarfile.TarInfo(PKG_INFO)
        entry.pax_headers = {"GNU.sparse.map": "0,1", "GNU.sparse.size": str(2**63)}
        sdist.addfile(entry)

    code, err = check(dist, project, capsys)

    assert code == 1
    assert f"check_wheel: FAIL sdist-layout: not a plain file in the source archive: {PKG_INFO}\n" in err


def test_a_hidden_file_beside_the_two_archives_does_not_count(dist, project, capsys):
    # macOS writes this file into a folder that a person opens.
    (dist / ".DS_Store").write_bytes(b"")

    assert check(dist, project, capsys) == (0, "")


# `uv publish` sends each wheel and each source archive of the folder, and it takes the names as they are.
FOLDERS = {
    "empty": ([WHEEL, SDIST], []),
    "no-wheel": ([WHEEL], []),
    "no-source-archive": ([SDIST], []),
    "a-second-wheel": ([], ["pitwall_f1-0.3.0-py3-none-any.whl"]),
    "a-second-source-archive": ([], ["pitwall_f1-0.3.0.tar.gz"]),
    "a-zip-file": ([], [f"pitwall_f1-{VERSION}.zip"]),
    "a-text-file": ([], ["notes.txt"]),
    "a-signature": ([], [f"{WHEEL}.publish.attestation"]),
    "a-wheel-with-large-letters": ([], ["OTHER.WHL"]),
    "a-name-that-starts-with-a-low-line": ([], ["_other-0.4.0.tar.gz"]),
    "a-wheel-of-another-version": ([WHEEL], ["pitwall_f1-9.9.9-py3-none-any.whl"]),
    "a-wheel-of-another-project": ([WHEEL], [f"other-{VERSION}-py3-none-any.whl"]),
    "a-wheel-for-one-system": ([WHEEL], [f"pitwall_f1-{VERSION}-cp313-cp313-win_amd64.whl"]),
    "a-source-archive-of-another-version": ([SDIST], ["pitwall_f1-9.9.9.tar.gz"]),
}


@pytest.mark.parametrize("case", FOLDERS)
def test_a_folder_with_other_files_than_the_two_archives_exits_3(dist, project, capsys, case):
    removed, added = FOLDERS[case]
    for name in removed:
        (dist / name).unlink()
    for name in added:
        (dist / name).write_bytes(b"")
    names = ", ".join(sorted({WHEEL, SDIST} - set(removed) | set(added))) or "no file"

    code, err = check(dist, project, capsys)

    assert code == 3
    assert err == f"check_wheel: tool step failed: read: expected only {WHEEL} and {SDIST}, found {names}\n"


ENTRIES = {"folder": lambda path: path.mkdir(), "link": lambda path: path.symlink_to("elsewhere")}


@pytest.mark.parametrize("kind", ENTRIES)
def test_an_entry_beside_the_two_archives_that_is_no_file_exits_3(dist, project, capsys, kind):
    ENTRIES[kind](dist / "odd")

    code, err = check(dist, project, capsys)

    assert code == 3
    assert (
        err == f"check_wheel: tool step failed: read: expected only {WHEEL} and {SDIST}, found odd, {WHEEL}, {SDIST}\n"
    )


def test_a_long_list_of_other_files_gives_a_short_reason(dist, project, capsys):
    for number in range(60):
        (dist / f"notes-{number:02}.txt").write_bytes(b"")

    code, err = check(dist, project, capsys)

    names = ", ".join(f"notes-{number:02}.txt" for number in range(60))[:200]
    assert code == 3
    assert err == f"check_wheel: tool step failed: read: expected only {WHEEL} and {SDIST}, found {names}\n"


def test_a_folder_that_does_not_exist_exits_3(tmp_path, project, capsys):
    code, err = check(tmp_path / "missing", project, capsys)

    assert code == 3
    assert err == "check_wheel: tool step failed: read: cannot read the folder: No such file or directory\n"


def test_a_folder_with_the_name_of_the_wheel_exits_3(dist, project, capsys):
    (dist / WHEEL).unlink()
    (dist / WHEEL).mkdir()

    code, err = check(dist, project, capsys)

    assert code == 3
    assert err.startswith(f"check_wheel: tool step failed: read: cannot read {WHEEL}: IsADirectoryError: ")


def _changed(data: bytes, place: int) -> bytes:
    """Return the data with other bits in the byte at `place`."""
    return data[:place] + bytes([data[place] ^ 0xFF]) + data[place:][1:]


# The gzip stream ends with 4 bytes of checksum and 4 bytes of length. A normal read of the files stops before them.
BAD_SOURCE_ARCHIVES = {
    "no-archive": (lambda data: b"not an archive", "BadGzipFile"),
    "no-tar-file": (lambda data: gzip.compress(b"not a tar file"), "ReadError"),
    "a-wrong-checksum": (lambda data: _changed(data, len(data) - 8), "BadGzipFile"),
    "cut-at-the-checksum": (lambda data: data[:-8], "EOFError"),
    "cut-in-the-middle": (lambda data: data[: len(data) // 2], "EOFError"),
}


@pytest.mark.parametrize("case", BAD_SOURCE_ARCHIVES)
def test_a_damaged_source_archive_exits_3(dist, project, capsys, case):
    damage, error = BAD_SOURCE_ARCHIVES[case]
    (dist / SDIST).write_bytes(damage((dist / SDIST).read_bytes()))

    code, err = check(dist, project, capsys)

    assert code == 3
    assert err.startswith(f"check_wheel: tool step failed: read: cannot read {SDIST}: {error}: ")
    assert len(err.splitlines()) == 1


# The header of an entry holds numbers as text.
@pytest.mark.parametrize(
    ("header", "error"),
    [
        pytest.param({"GNU.sparse.map": "a,b"}, "ValueError", id="no-number"),
        pytest.param({"size": str(10**30)}, "OverflowError", id="too-large"),
    ],
)
def test_a_source_archive_with_a_bad_number_in_a_header_exits_3(dist, project, capsys, header, error):
    with tarfile.open(dist / SDIST, "w:gz", format=tarfile.PAX_FORMAT) as sdist:
        entry = tarfile.TarInfo(PKG_INFO)
        entry.pax_headers = header
        sdist.addfile(entry)

    code, err = check(dist, project, capsys)

    assert code == 3
    assert err.startswith(f"check_wheel: tool step failed: read: cannot read {SDIST}: {error}: ")
    assert len(err.splitlines()) == 1


def test_a_source_archive_that_ends_in_the_header_of_a_sparse_file_exits_3(dist, project, capsys):
    entry = tarfile.TarInfo(PKG_INFO)
    entry.type = tarfile.GNUTYPE_SPARSE
    header = bytearray(entry.tobuf(tarfile.GNU_FORMAT))
    # Byte 482 says that one more block of this header follows. The checksum counts its own 8 bytes as spaces.
    header[482] = 1
    header[148:156] = b" " * 8
    header[148:156] = b"%06o\0 " % sum(header)
    (dist / SDIST).write_bytes(gzip.compress(bytes(header)))

    code, err = check(dist, project, capsys)

    assert code == 3
    assert err == f"check_wheel: tool step failed: read: cannot read {SDIST}: IndexError: index out of range\n"


def test_a_wheel_that_is_no_archive_exits_3(dist, project, capsys):
    (dist / WHEEL).write_bytes(b"not an archive")

    code, err = check(dist, project, capsys)

    assert code == 3
    assert err == (f"check_wheel: tool step failed: read: cannot read {WHEEL}: BadZipFile: File is not a zip file\n")


# A damaged file of a wheel: with no compression the checksum is wrong, and with compression the data can end early.
@pytest.mark.parametrize(
    ("compression", "reason"),
    [
        pytest.param(zipfile.ZIP_STORED, "BadZipFile: Bad CRC-32 for file 'pitwall/app.py'\n", id="stored"),
        pytest.param(zipfile.ZIP_DEFLATED, "error: Error -3 while decompressing data: ", id="compressed"),
    ],
)
def test_a_wheel_with_a_damaged_file_exits_3(tmp_path, project, capsys, compression, reason):
    name = "pitwall/app.py"
    dist = make_build(tmp_path / "dist", contents={name: b"x = 1\n" * 40}, compression=compression)
    with zipfile.ZipFile(dist / WHEEL) as wheel:
        # The local header of a file has 30 bytes and the name. The data of the file comes after it.
        start = wheel.getinfo(name).header_offset + 30 + len(name)
    (dist / WHEEL).write_bytes(_changed((dist / WHEEL).read_bytes(), start))

    code, err = check(dist, project, capsys)

    assert code == 3
    assert err.startswith(f"check_wheel: tool step failed: read: cannot read {WHEEL}: {reason}")


def _directory_entry(data: bytes, name: str) -> int:
    """Return the start of the entry of `name` in the directory at the end of a zip file. 46 bytes stand before the name."""
    return data.rindex(name.encode()) - 46


def _mark_entry(wheel: Path, name: str, place: int, value: int) -> None:
    """Write one byte into the entry of `name`. Byte 8 holds the marks of the file, and byte 10 holds its compression."""
    data = wheel.read_bytes()
    start = _directory_entry(data, name) + place
    wheel.write_bytes(data[:start] + bytes([value]) + data[start + 1 :])


def test_a_wheel_with_an_encrypted_file_exits_3(dist, project, capsys):
    _mark_entry(dist / WHEEL, "pitwall/app.py", 8, 1)

    code, err = check(dist, project, capsys)

    assert code == 3
    assert err.startswith(
        f"check_wheel: tool step failed: read: cannot read {WHEEL}: RuntimeError: File 'pitwall/app.py' is encrypted"
    )


def test_a_wheel_with_an_address_that_is_too_large_exits_3(dist, project, capsys):
    # When a size or the address of an entry has only 1 bits, the real number stands in the extra field with the id 1.
    name, far = "pitwall/far.py", zipfile.ZipInfo("pitwall/far.py")
    far.extra = struct.pack("<HHQQQ", 1, 24, 0, 0, 2**63)
    with zipfile.ZipFile(dist / WHEEL, "a") as wheel:
        wheel.writestr(far, b"")
    for place in (*range(20, 28), *range(42, 46)):
        _mark_entry(dist / WHEEL, name, place, 0xFF)

    code, err = check(dist, project, capsys)

    assert code == 3
    assert err.startswith(f"check_wheel: tool step failed: read: cannot read {WHEEL}: ValueError: ")
    assert len(err.splitlines()) == 1


# 12 is bzip2, 14 is LZMA, and 93 is Zstandard, which Python 3.13 cannot read. No Python reads 99.
@pytest.mark.parametrize("method", [12, 14, 93, 99])
def test_a_wheel_with_a_file_in_another_compression_exits_3(dist, project, capsys, method):
    _mark_entry(dist / WHEEL, "pitwall/app.py", 10, method)

    code, err = check(dist, project, capsys)

    reason = f"BadZipFile: pitwall/app.py has the compression method {method}, not 0 or 8"
    assert (code, err) == (3, f"check_wheel: tool step failed: read: cannot read {WHEEL}: {reason}\n")


def test_a_file_that_nobody_can_read_with_a_line_break_in_its_name_gives_one_line(tmp_path, project, capsys):
    name = "pitwall/a\n::error::b"
    dist = make_build(tmp_path / "dist", wheel_names=[*WHEEL_NAMES, name])
    _mark_entry(dist / WHEEL, name, 10, 12)

    code, err = check(dist, project, capsys)

    reason = f"BadZipFile: {name} has the compression method 12, not 0 or 8"
    assert (code, err) == (3, f"check_wheel: tool step failed: read: cannot read {WHEEL}: {reason!r}\n")


def test_a_healthy_wheel_in_another_compression_exits_3(tmp_path, project, capsys):
    dist = make_build(tmp_path / "dist", compression=zipfile.ZIP_LZMA)

    code, err = check(dist, project, capsys)

    reason = f"BadZipFile: {WHEEL_NAMES[0]} has the compression method 14, not 0 or 8"
    assert (code, err) == (3, f"check_wheel: tool step failed: read: cannot read {WHEEL}: {reason}\n")


# Python runs the lines of a `.pth` file at each start. The check must see this file in both archives.
@pytest.mark.parametrize(
    ("option", "names", "finding"),
    [
        pytest.param(
            "wheel_names",
            [*WHEEL_NAMES, "evil.pth"],
            "wheel-layout: outside the package in the wheel: evil.pth",
            id="wheel",
        ),
        pytest.param(
            "sdist_names",
            [*SDIST_NAMES, f"pitwall_f1-{VERSION}/evil.pth"],
            "sdist-layout: not allowed in the source archive: evil.pth",
            id="source-archive",
        ),
    ],
)
def test_a_file_that_python_runs_at_each_start_exits_1(tmp_path, project, capsys, option, names, finding):
    dist = make_build(tmp_path / "dist", **{option: names})

    code, err = check(dist, project, capsys)

    assert (code, err) == (1, f"check_wheel: FAIL {finding}\n")


@pytest.mark.parametrize(("name", "archive"), [(METADATA, WHEEL), (PKG_INFO, SDIST)], ids=["wheel", "source-archive"])
def test_metadata_that_is_no_text_exits_3(tmp_path, project, capsys, name, archive):
    # The header is complete, and no UTF-8 text holds the byte 0xFF.
    dist = make_build(tmp_path / "dist", contents={name: METADATA_TEXT.encode() + b"\xff"})

    code, err = check(dist, project, capsys)

    assert code == 3
    assert err.startswith(f"check_wheel: tool step failed: read: cannot read {archive}: UnicodeDecodeError: ")


def test_a_long_reason_ends_after_200_characters(tmp_path, project, capsys):
    name = f"pitwall/{'x' * 300}.py"
    dist = make_build(tmp_path / "dist", wheel_names=[*WHEEL_NAMES, name], contents={name: b"x = 1\n"})
    data = (dist / WHEEL).read_bytes()
    (dist / WHEEL).write_bytes(_changed(data, data.index(b"x = 1\n")))

    code, err = check(dist, project, capsys)

    reason = f"BadZipFile: Bad CRC-32 for file '{name}'"[:200]
    assert (code, err) == (3, f"check_wheel: tool step failed: read: cannot read {WHEEL}: {reason}\n")


def test_a_wheel_with_a_file_that_reads_as_empty_exits_1(tmp_path, project, capsys):
    # The entry of the file holds its checksum and its two sizes at bytes 16 to 27. When these bytes are 0, the file reads
    # as empty, and the checksum of an empty file is 0. Only RECORD shows it.
    name = "pitwall/app.py"
    dist = make_build(tmp_path / "dist", contents={name: b"x = 1\n"})
    data = (dist / WHEEL).read_bytes()
    start = _directory_entry(data, name) + 16
    (dist / WHEEL).write_bytes(data[:start] + bytes(12) + data[start + 12 :])

    code, err = check(dist, project, capsys)

    assert (code, err) == (1, f"check_wheel: FAIL wheel-layout: a file of the wheel does not fit RECORD: {name}\n")


def test_a_name_with_a_line_break_stays_on_one_line_of_the_output(tmp_path, project, capsys):
    # GitHub reads a line of the log that starts with `::` as a command.
    name = f"pitwall_f1-{VERSION}/src/pitwall/a\n::error::b"
    dist = make_build(tmp_path / "dist", sdist_names=[*SDIST_NAMES, name])

    code, err = check(dist, project, capsys)

    finding = f"not a plain path in the source archive: {name}"
    assert (code, err) == (1, f"check_wheel: FAIL sdist-layout: {finding!r}\n")
