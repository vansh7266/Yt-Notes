from collections import OrderedDict


class NotesCache:
    """Small in-memory cache so the same video is only paid for once."""

    def __init__(self, max_items: int = 200) -> None:
        self._items: OrderedDict[str, str] = OrderedDict()
        self._max_items = max_items

    def get(self, key: str) -> str | None:
        if key not in self._items:
            return None
        self._items.move_to_end(key)
        return self._items[key]

    def put(self, key: str, value: str) -> None:
        self._items[key] = value
        self._items.move_to_end(key)
        while len(self._items) > self._max_items:
            self._items.popitem(last=False)