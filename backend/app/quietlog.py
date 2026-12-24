"""Tracebacks without the error's own text.

The text of an exception often names a patient: a missing file's path, or the
values of a failed database statement. The log keeps the kind of error and
where it happened, which is what is needed to find the cause.
"""

from __future__ import annotations

import logging
import traceback

_make = logging.getLogRecordFactory()


def describe(exc: BaseException | None) -> str:
    out, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        code = getattr(getattr(exc, "orig", None), "sqlstate", None)  # what the database called it
        kind = f"{type(exc).__module__}.{type(exc).__qualname__}" + (f" [{code}]" if isinstance(code, str) else "")
        out.append("Traceback (most recent call last):\n" + "".join(traceback.format_tb(exc.__traceback__)) + kind)
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    return "\nwhile handling, or caused by:\n".join(out)


def _record(*args, **kwargs) -> logging.LogRecord:
    record = _make(*args, **kwargs)
    if record.exc_info:
        record.exc_text = describe(record.exc_info[1])
        record.exc_info = None
    return record


def install() -> None:
    """For every logger in the process, the web server's included."""
    logging.setLogRecordFactory(_record)
