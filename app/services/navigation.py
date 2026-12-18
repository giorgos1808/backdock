"""Pure checks for navigation targets a template will echo into a link."""

import posixpath
from urllib.parse import unquote, urlsplit


def _fully_unquote(value: str) -> str:
    """Decode percent-escapes until stable, so ``%252e%252e`` cannot hide ``..``."""
    decoded = value
    for _ in range(5):
        nxt = unquote(decoded)
        if nxt == decoded:
            return decoded
        decoded = nxt
    return decoded


def _unsafe_chars(value: str) -> bool:
    return any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)


def safe_return_to(candidate: object) -> str | None:
    """Return ``candidate`` when it is a safe root-relative ``/v2`` path.

    ``return_to`` is copied into a Back link, so the only values allowed are
    paths this app actually serves under ``/v2``. Absolute URLs (``https://…``),
    protocol-relative URLs (``//host``), backslash tricks, and anything that
    resolves outside ``/v2`` are rejected. A path that stays inside ``/v2``
    after resolving ``..`` is returned in normalized form, never with the
    ``..`` still in it.

    Query strings and fragments are kept. They do not change which host the
    browser loads, and callers nest one ``/v2`` path inside another's query
    so Back can walk back out of a flow.
    """
    if not isinstance(candidate, str):
        return None
    # Reject control characters before stripping. ``strip`` would otherwise
    # hide a trailing newline and turn ``/v2/orders\\n`` into a normal path.
    if any(ord(char) < 32 or ord(char) == 127 for char in candidate) or "\\" in candidate:
        return None

    value = candidate.strip()
    if not value or _unsafe_chars(value):
        return None

    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return None

    path = _fully_unquote(parts.path)
    if path.startswith("//") or "\\" in path or _unsafe_chars(path):
        return None

    normalized = posixpath.normpath(path)
    if normalized != "/v2" and not normalized.startswith("/v2/"):
        return None

    query = f"?{parts.query}" if parts.query else ""
    fragment = f"#{parts.fragment}" if parts.fragment else ""
    return f"{normalized}{query}{fragment}"
