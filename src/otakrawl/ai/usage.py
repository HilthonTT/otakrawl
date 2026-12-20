"""Counting the tokens that the Claude-powered parts use."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class TokenUsage:
    """Tokens used so far. Attempts of a fallback model are counted as well."""

    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    #: Input read back from the prompt cache, at a small fraction of the price.
    cache_read_tokens: int = 0

    @property
    def spent(self) -> int:
        """What a ``token_budget`` counts: everything but the cheap cache reads."""
        return self.input_tokens + self.output_tokens + self.cache_write_tokens

    def add(self, usage: Any) -> None:
        """Count the ``usage`` of one API response."""
        self.requests += 1
        # The top-level numbers are those of the model that answered; ``iterations``, when
        # there is one, lists every attempt, the one of a model that declined included.
        for part in getattr(usage, "iterations", None) or [usage]:
            self.input_tokens += part.input_tokens or 0
            self.output_tokens += part.output_tokens or 0
            self.cache_write_tokens += part.cache_creation_input_tokens or 0
            self.cache_read_tokens += part.cache_read_input_tokens or 0


def check_budget(token_budget: int | None) -> int | None:
    if token_budget is not None and token_budget < 1:
        raise ValueError(f"token_budget must be at least 1, got {token_budget}")
    return token_budget
