"""Reading what a spider's callbacks give back."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator
from typing import Any

from .models import Request


async def iterate_outputs(result: Any) -> AsyncIterator[Any]:
    """Normalise every callback style into one async stream of outputs."""
    if inspect.isasyncgen(result):
        async for x in result:
            if x is not None:  # as for the other callback styles
                yield x
        return
    if inspect.iscoroutine(result):
        result = await result
    # A single value; iterating a dict would yield its keys, a string its characters.
    if isinstance(result, (dict, Request, str, bytes)):
        yield result
    elif result is not None:
        for x in result:
            if x is not None:
                yield x
