"""Typed feed errors. The text of each error is fixed: it never holds payload text, a URL, a token or exception text."""

# Reasons for a protocol error. A call site names one of them, so a payload can never reach a message.
BAD_JSON = "a record is not valid JSON"
NOT_AN_OBJECT = "a record is not a JSON object"
TOO_DEEP = "a record or the state has too many nested levels"
BAD_UTF8 = "the stream holds bytes that are not UTF-8 text"
BAD_INDEX = "a list index in a change is not a number"
BAD_DELETED = "a deleted list in a change has a wrong shape"
NO_CONNECTION_ID = "the negotiate answer has no connection token"
BAD_TIMESTAMP = "a change has a time stamp that the client cannot read"
BAD_RECORD = "a record has a shape or a type that the client does not know"
SERVER_ERROR = "the server sent an error record"
BAD_CODING = "an answer has a content encoding that the client does not read"

_RESTRICTED_STATUSES = frozenset({401, 403})


class FeedError(Exception):
    """Base of every error of the feed client. Its text is safe to show to a user."""


class FeedRefusedError(FeedError):
    """The server refused a request with a status that a retry does not change."""

    def __init__(self, status: int) -> None:
        self.status = status
        text = f"The feed refused the request with status {int(status)}."
        if status in _RESTRICTED_STATUSES:
            text += " F1 may have restricted the free feed."
        super().__init__(text)


class FeedProtocolError(FeedError):
    """The server sent data that the client cannot read. A retry gives the same result."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"The feed sent data that the client cannot read: {reason}.")


class FeedTooLargeError(FeedError):
    """The server sent more data than a bound of the client allows."""

    def __init__(self) -> None:
        super().__init__("The feed sent more data than the client accepts.")


class FeedDroppedError(FeedError):
    """The client used all its reconnect attempts, or the outage lasted too long."""

    def __init__(self, attempts: int) -> None:
        self.attempts = attempts
        super().__init__(f"The feed connection failed {int(attempts)} times in a row. The client stopped.")
