from __future__ import annotations

from collections.abc import Iterable, Iterator
from itertools import islice


def batches[T](items: Iterable[T], size: int) -> Iterator[list[T]]:
    iterator = iter(items)
    while block := list(islice(iterator, size)):
        yield block
