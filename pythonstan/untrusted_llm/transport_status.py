"""Read bounded bodies from streams the live adapter has already acquired."""

from contextlib import AbstractContextManager
from typing import BinaryIO


def read_body(stream: BinaryIO, limit: int) -> bytes:
    """Keep ordinary I/O failures retryable. A malformed body is a failed response."""
    try:
        return stream.read(limit)
    except OSError:
        raise
    except Exception as exc:
        # Protocol-specific decoders can raise their own incomplete-read exceptions.
        raise ValueError(f"Invalid response body ({type(exc).__name__})") from exc


def http_reason(code: int, error: AbstractContextManager[BinaryIO]) -> str:
    """Keep the daily quota signal without copying provider diagnostics to last_error."""
    status = f"HTTP {code}"
    try:
        with error as stream:
            data = read_body(stream, 1024)
    except (OSError, ValueError):
        return status + " (error body unavailable)"
    return status + (" per_day" if b"per_day" in data else "")
