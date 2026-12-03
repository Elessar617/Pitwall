"""AC-34: a login value that cannot be encoded as UTF-8 is a usage error, and no part of it is shown."""

import traceback

import pytest

from pitwall.openf1.auth import CredentialsEncodingError, CredentialsError, credentials_from_env

ENC_U = "OPENF1_USERNAME is not valid UTF-8 text. Set it to plain text and start again."
ENC_P = "OPENF1_PASSWORD is not valid UTF-8 text. Set it to plain text and start again."
HALF_P = "OPENF1_PASSWORD is not set, but OPENF1_USERNAME is set. Set both or neither."
BAD_VALUES = ["\udcff", "pw-\udcff-SECRET-1"]
GOOD_USER = "user-SECRET-0"
GOOD_PASSWORD = "pw-SECRET-1"  # noqa: S105 - made-up test value
NON_ASCII_PASSWORD = "pässwörd-日本"  # noqa: S105 - made-up test value


def _error(environ: dict[str, str]) -> CredentialsEncodingError:
    with pytest.raises(CredentialsEncodingError) as info:
        credentials_from_env(environ)
    return info.value


@pytest.mark.parametrize("bad", BAD_VALUES)
def test_a_bad_username_gives_the_username_text_and_shows_no_value(bad):
    error = _error({"OPENF1_USERNAME": bad, "OPENF1_PASSWORD": GOOD_PASSWORD})

    text = f"{error!s}{error!r}{error.args!r}" + "".join(traceback.format_exception(error))
    assert str(error) == ENC_U
    assert isinstance(error, CredentialsError)
    assert (error.__cause__, error.__context__) == (None, None)
    assert "\udcff" not in text
    assert "SECRET" not in text


@pytest.mark.parametrize("bad", BAD_VALUES)
def test_a_bad_password_gives_the_password_text_and_shows_no_value(bad):
    error = _error({"OPENF1_USERNAME": GOOD_USER, "OPENF1_PASSWORD": bad})

    text = f"{error!s}{error!r}{error.args!r}" + "".join(traceback.format_exception(error))
    assert str(error) == ENC_P
    assert (error.__cause__, error.__context__) == (None, None)
    assert "\udcff" not in text
    assert "SECRET-1" not in text


def test_the_username_is_checked_before_the_password():
    error = _error({"OPENF1_USERNAME": "\udcff", "OPENF1_PASSWORD": "\udcff"})

    assert str(error) == ENC_U


def test_a_half_configuration_keeps_its_own_text_even_with_a_bad_value():
    with pytest.raises(CredentialsError) as info:
        credentials_from_env({"OPENF1_USERNAME": "\udcff"})

    assert str(info.value) == HALF_P
    assert not isinstance(info.value, CredentialsEncodingError)


def test_a_valid_non_ascii_value_still_gives_credentials():
    creds = credentials_from_env({"OPENF1_USERNAME": GOOD_USER, "OPENF1_PASSWORD": NON_ASCII_PASSWORD})

    assert creds is not None
    assert creds.password == NON_ASCII_PASSWORD


HALF_U = "OPENF1_USERNAME is not set, but OPENF1_PASSWORD is set. Set both or neither."
FOUR_ERRORS = [
    ({"OPENF1_USERNAME": GOOD_USER}, HALF_P),
    ({"OPENF1_PASSWORD": GOOD_PASSWORD}, HALF_U),
    ({"OPENF1_USERNAME": "\udcff", "OPENF1_PASSWORD": GOOD_PASSWORD}, ENC_U),
    ({"OPENF1_USERNAME": GOOD_USER, "OPENF1_PASSWORD": "\udcff"}, ENC_P),
]


def test_the_encoding_error_calls_the_init_of_its_parent_once(monkeypatch):
    original = CredentialsError.__init__
    calls: list[tuple[object, ...]] = []

    def spy(self, *args):
        calls.append(args)
        original(self, *args)

    monkeypatch.setattr(CredentialsError, "__init__", spy)

    error = CredentialsEncodingError("OPENF1_USERNAME")

    assert calls == [(ENC_U,)]
    assert str(error) == ENC_U


@pytest.mark.parametrize(
    ("environ", "text"), FOUR_ERRORS, ids=["half_username", "half_password", "bad_username", "bad_password"]
)
def test_each_login_error_keeps_its_text_class_args_and_no_chain(environ, text):
    with pytest.raises(CredentialsError) as info:
        credentials_from_env(environ)

    error = info.value
    assert str(error) == text
    assert error.args == (text,)
    assert isinstance(error, CredentialsError)
    assert (error.__cause__, error.__context__) == (None, None)
