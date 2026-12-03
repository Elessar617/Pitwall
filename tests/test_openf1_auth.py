import pytest

import pitwall.openf1 as openf1
from pitwall.openf1.auth import (
    PASSWORD_ENV,
    USERNAME_ENV,
    CredentialsError,
    OpenF1Credentials,
    credentials_from_env,
)

HALF_P = "OPENF1_PASSWORD is not set, but OPENF1_USERNAME is set. Set both or neither."
HALF_U = "OPENF1_USERNAME is not set, but OPENF1_PASSWORD is set. Set both or neither."


def test_variable_names_are_the_pinned_ones():
    assert USERNAME_ENV == "OPENF1_USERNAME"
    assert PASSWORD_ENV == "OPENF1_PASSWORD"  # noqa: S105 - the name of an environment variable


def test_empty_environment_gives_no_credentials():
    assert credentials_from_env({}) is None


def test_both_variables_give_a_credentials_value():
    creds = credentials_from_env({"OPENF1_USERNAME": "me", "OPENF1_PASSWORD": "pw-SECRET-1"})

    assert isinstance(creds, OpenF1Credentials)
    assert creds.username == "me"
    assert creds.password == "pw-SECRET-1"  # noqa: S105 - made-up test value


def test_repr_and_str_of_credentials_hide_the_password():
    creds = OpenF1Credentials(username="me", password="pw-SECRET-1")  # noqa: S106 - made-up test value

    assert "pw-SECRET-1" not in repr(creds)
    assert "pw-SECRET-1" not in str(creds)


def test_username_only_raises_the_password_message():
    with pytest.raises(CredentialsError) as caught:
        credentials_from_env({"OPENF1_USERNAME": "me"})

    assert str(caught.value) == HALF_P


def test_password_only_raises_the_username_message():
    with pytest.raises(CredentialsError) as caught:
        credentials_from_env({"OPENF1_PASSWORD": "pw-SECRET-1"})

    assert str(caught.value) == HALF_U


def test_empty_value_counts_as_not_set():
    with pytest.raises(CredentialsError) as caught:
        credentials_from_env({"OPENF1_USERNAME": "me", "OPENF1_PASSWORD": ""})
    assert str(caught.value) == HALF_P

    with pytest.raises(CredentialsError) as caught:
        credentials_from_env({"OPENF1_USERNAME": "", "OPENF1_PASSWORD": "pw-SECRET-1"})
    assert str(caught.value) == HALF_U

    assert credentials_from_env({"OPENF1_USERNAME": "", "OPENF1_PASSWORD": ""}) is None


def test_credentials_error_message_has_no_secret():
    with pytest.raises(CredentialsError) as caught:
        credentials_from_env({"OPENF1_PASSWORD": "pw-SECRET-1"})

    assert "pw-SECRET-1" not in str(caught.value)


def test_reads_only_the_mapping_it_gets(monkeypatch):
    monkeypatch.setenv("OPENF1_USERNAME", "process-user")
    monkeypatch.setenv("OPENF1_PASSWORD", "pw-SECRET-1")

    assert credentials_from_env({}) is None


def test_credentials_types_are_exported_from_the_package():
    assert openf1.OpenF1Credentials is OpenF1Credentials
    assert openf1.CredentialsError is CredentialsError
    assert openf1.credentials_from_env is credentials_from_env


def test_repr_and_str_hide_the_username_and_the_password():
    creds = OpenF1Credentials(username="user-SECRET-0", password="pw-SECRET-1")  # noqa: S106 - made-up test value

    assert repr(creds) == str(creds) == "OpenF1Credentials()"
    assert (creds.username, creds.password) == ("user-SECRET-0", "pw-SECRET-1")
    assert creds == OpenF1Credentials(username="user-SECRET-0", password="pw-SECRET-1")  # noqa: S106 - made-up test value
