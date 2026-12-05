"""Channel labels: which announcement brought a contributor (`?ref=linkedin`)."""
from __future__ import annotations

import re

REF_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def clean_ref(value: str | None) -> str | None:
    """A lower-case label, or None for anything that isn't one.

    The label comes from a link, so a bad one is dropped, not refused: a
    recording must never fail because of the address someone arrived by."""
    value = (value or "").strip().lower()
    return value if REF_RE.match(value) else None
