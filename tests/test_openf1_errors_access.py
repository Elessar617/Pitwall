import pytest

import pitwall.openf1 as openf1
from pitwall.openf1.errors import (
    OpenF1AccessDeniedError,
    OpenF1Error,
    OpenF1HttpError,
    OpenF1LoginError,
)


def test_access_denied_error_names_the_refused_status():
    exc = OpenF1AccessDeniedError(401)

    assert exc.status == 401
    assert str(exc) == "OpenF1 refused access (HTTP 401)"


def test_login_error_names_the_failed_status():
    exc = OpenF1LoginError(500)

    assert exc.status == 500
    assert str(exc) == "OpenF1 login failed (HTTP 500)"


@pytest.mark.parametrize("cls", [OpenF1AccessDeniedError, OpenF1LoginError])
def test_new_errors_belong_to_the_http_and_base_families(cls):
    exc = cls(403)

    assert isinstance(exc, OpenF1HttpError)
    assert isinstance(exc, OpenF1Error)


def test_new_errors_are_exported_from_the_package():
    assert openf1.OpenF1AccessDeniedError is OpenF1AccessDeniedError
    assert openf1.OpenF1LoginError is OpenF1LoginError


@pytest.mark.parametrize(
    ("status", "rejected"),
    [
        (400, True),
        (401, True),
        (403, True),
        (422, True),
        (429, False),
        (500, False),
        (503, False),
        (200, False),
    ],
)
def test_login_error_is_rejected_only_for_a_4xx_other_than_429(status, rejected):
    assert OpenF1LoginError(status).rejected is rejected
