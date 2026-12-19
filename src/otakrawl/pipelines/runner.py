"""Passing a crawl's items through its pipelines."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import Counter
from collections.abc import AsyncIterator
from typing import Any

from ..core.models import Item
from .base import Pipeline

log = logging.getLogger(__name__)


class PipelineRunner:
    """Opens the pipelines, runs items through them, and can hold items back for a checkpoint."""

    def __init__(self, pipelines: list[Pipeline], stats: Counter[str]) -> None:
        self.pipelines = pipelines
        self.stats = stats
        #: The pipelines that did open, which are the ones to close.
        self.opened: list[Pipeline] = []
        # Items inside the pipelines, and the gate a checkpoint closes to let them drain.
        self._busy = 0
        self._idle = asyncio.Event()
        self._gate = asyncio.Event()
        self._gate.set()

    async def open(self) -> None:
        for p in self.pipelines:
            p.stats = self.stats
            await p.open()
            self.opened.append(p)

    def restore(self, states: list[Any]) -> None:
        """Mark every pipeline as resumed and give each its saved state back."""
        matching = len(states) == len(self.pipelines)
        if states and not matching:
            log.warning(
                "The saved crawl had %d pipeline(s) and this one has %d; their state is not restored",
                len(states),
                len(self.pipelines),
            )
        for i, p in enumerate(self.pipelines):
            p.resumed = True
            if matching and states[i] is not None:
                p.set_state(states[i])

    def states(self) -> list[Any]:
        """Each pipeline's state, for a saved job."""
        return [p.get_state() for p in self.pipelines]

    @contextlib.asynccontextmanager
    async def paused(self) -> AsyncIterator[None]:
        """Let the items being processed through and hold new ones back until the block ends."""
        self._gate.clear()
        try:
            while self._busy:
                self._idle.clear()
                await self._idle.wait()
            yield
        finally:
            self._gate.set()

    async def run(self, item: Item) -> Item | None:
        """Pass ``item`` through the pipelines; ``None`` if one dropped it or failed."""
        while not self._gate.is_set():  # a checkpoint is being taken
            await self._gate.wait()
        self._busy += 1
        try:
            for p in self.pipelines:
                try:
                    processed = await p.process_item(item)
                except Exception:
                    # One bad item must not cost the rest of the page (CancelledError is not caught).
                    self.stats["pipeline_errors"] += 1
                    log.exception("Pipeline %r failed on %s", p, item.get("url", "an item"))
                    return None
                if processed is None:
                    self.stats["dropped"] += 1
                    return None
                item = processed
            return item
        finally:
            self._busy -= 1
            if not self._busy:
                self._idle.set()
