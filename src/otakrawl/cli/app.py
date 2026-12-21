"""The entry point: runs a command, writes its output and turns errors into exit codes."""

from __future__ import annotations

import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from ..exceptions import OtakrawlError
from .commands import EXIT_EMPTY, EXIT_INTERRUPTED, EXIT_OK, EXIT_PARTIAL, EXIT_USAGE, Outcome
from .parser import PROG, build_parser


def _configure_logging(verbose: int) -> None:
    level = {0: logging.WARNING, 1: logging.INFO}.get(verbose, logging.DEBUG)
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s")
    if verbose < 2:
        logging.getLogger("httpx").setLevel(logging.WARNING)


def _output_problem(path: str) -> str | None:
    """Why ``path`` cannot be written, as far as can be told without touching it."""
    target = Path(path)
    if target.is_dir():
        return f"cannot write to {path}: it is a folder"
    if not target.parent.is_dir():
        return f"cannot write to {path}: the folder {target.parent} does not exist"
    return None


def _write(text: str, path: str | None) -> None:
    """UTF-8 always: titles are often Japanese, and a Windows pipe defaults to a code page."""
    if path:
        Path(path).write_text(text, encoding="utf-8", errors="replace")
        return
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is None:  # replaced by a text-only stream, e.g. in tests
        sys.stdout.write(text)
        return
    sys.stdout.flush()
    buffer.write(text.encode("utf-8", errors="replace"))
    buffer.flush()


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _configure_logging(args.verbose)
    # Before the crawl, which may take long and whose results would be lost.
    if args.output and (problem := _output_problem(args.output)):
        print(f"{PROG}: error: {problem}", file=sys.stderr)
        return EXIT_USAGE
    try:
        outcome: Outcome = args.func(args)
    except ValueError as exc:  # argument combinations the parser cannot see, e.g. MangaDex for anime
        print(f"{PROG}: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except OtakrawlError as exc:
        print(f"{PROG}: error: {exc}", file=sys.stderr)
        return EXIT_EMPTY
    except KeyboardInterrupt:
        print(f"{PROG}: interrupted", file=sys.stderr)
        return EXIT_INTERRUPTED
    if outcome.error:
        print(f"{PROG}: error: {outcome.error}", file=sys.stderr)
    # A failed command leaves an existing --output file as it was.
    if outcome.code in (EXIT_OK, EXIT_PARTIAL):
        try:
            _write(outcome.text, args.output)
        except OSError as exc:
            if not args.output:
                raise
            print(f"{PROG}: error: cannot write to {args.output}: {exc}", file=sys.stderr)
            return EXIT_EMPTY
    return outcome.code
