"""Readers that turn a source into a snapshot. Each returns a `Scan`."""
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Scan:
    snapshot: dict
    #: (item key, file key) → where the bytes are locally, for the uploads.
    local: dict[tuple[str, str], Path] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    #: Gets bytes the scan found no local copy of, into a temporary file the sync
    #: deletes after uploading (Zotero's Web API). None: nothing to fetch from.
    fetch: Callable[[str, str], Path] | None = None
