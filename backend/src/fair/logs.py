"""Log a failure without its message: database errors can quote the row that failed, and rows hold what people typed."""
from __future__ import annotations

__all__ = ["log_failure"]


def log_failure(logger, what: str, exc: BaseException) -> None:
    """One line: what failed, the exception class and the database error code. Never the message or the traceback text."""
    logger.error("%s failed: %s (pgcode %s)", what, type(exc).__name__, getattr(exc, "pgcode", None))
