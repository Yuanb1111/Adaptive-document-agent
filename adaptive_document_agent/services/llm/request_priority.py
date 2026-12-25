"""Keep optional publication work separate from mandatory evidence checks."""
from contextlib import contextmanager
from contextvars import ContextVar

_optional = ContextVar("optional_document_request", default=False)


def is_optional() -> bool:
    return _optional.get()


@contextmanager
def optional_requests():
    token = _optional.set(True)
    try:
        yield
    finally:
        _optional.reset(token)
