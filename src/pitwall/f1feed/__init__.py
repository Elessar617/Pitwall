"""The free F1 live-timing feed client. It reads the feed and gives a stream of merged events. It has no UI."""

from pitwall.f1feed.client import DEFAULT_TOPICS, FeedClient, FeedEvent, FeedPolicy
from pitwall.f1feed.errors import (
    FeedDroppedError,
    FeedError,
    FeedProtocolError,
    FeedRefusedError,
    FeedTooLargeError,
)
from pitwall.f1feed.merge import FeedState

__all__ = [
    "DEFAULT_TOPICS",
    "FeedClient",
    "FeedDroppedError",
    "FeedError",
    "FeedEvent",
    "FeedPolicy",
    "FeedProtocolError",
    "FeedRefusedError",
    "FeedState",
    "FeedTooLargeError",
]
