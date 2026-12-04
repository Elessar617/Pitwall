"""The bounds of the feed client. Each value comes from a measurement of the Practice 2 recording."""

# The deepest container nesting in the recording is 9. A merged state can extend a leaf again and again, so the limit also applies to the state.
MAX_DEPTH = 16
# The largest line in the recording has 74371 bytes. A mid-race snapshot is larger than a practice snapshot.
MAX_LINE_BYTES = 1_048_576
# The negotiate answer has a few hundred bytes. Each POST answer is smaller.
MAX_ANSWER_BYTES = 16_384
# The longest list in the recording has 108 items. A dropped index keeps the indices of later updates stable.
MAX_LIST_ITEMS = 2_000
# The widest dict in the recording has 22 keys.
MAX_DICT_KEYS = 1_000
# A replay of Practice 2 gives 5146 nodes at the end (a node is a dict, a list or a leaf value). The budget is about 39 times that.
MAX_STATE_NODES = 200_000
