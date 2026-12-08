"""Readers that turn a source into a snapshot. Each returns a `Scan`."""
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Scan:
    snapshot: dict
    #: (item key, file key) → where the bytes are locally, for the uploads.
    local: dict[tuple[str, str], Path] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
